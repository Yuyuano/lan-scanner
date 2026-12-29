#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
网络扫描器 - 整合所有扫描功能

扫描流程（重构后）：

1. Ping 扫描存活主机（批量并发）；
2. **一次**读取系统 ARP 表，建立 IP→MAC 映射（不再逐台执行 arp 命令）；
3. 将所有 (IP, 端口) 任务放入同一个线程池批量扫描（不再每台主机新建线程池）；
4. 批量反向解析主机名（带整体超时）；
5. 统一做厂商/设备类型分析（OUI 查询带缓存）。
"""

import ipaddress
import re
import socket
import threading
import unicodedata
from typing import Dict, Iterable, List, Optional, Sequence

from ..analyzer import DeviceAnalyzer, MacAnalyzer
from ..analyzer.os_detector import OSDetector
from ..utils.i18n import localize_value, t
from ..utils.logger import setup_logger
from ..utils.mac import normalize_mac
from ..utils.network import (
    MAX_HOSTS_PER_NETWORK,
    MAX_NETWORKS_PER_SCAN,
    MAX_TOTAL_HOSTS_PER_SCAN,
    get_gateway,
    get_local_ip,
    get_mac_address,
    get_networks,
    parse_network,
    resolve_hostnames,
    sanitize_ports,
    shrink_network,
    split_network_tokens,
    validate_ipv4,
)
from .arp_scanner import ARPScanner
from .ping_scanner import PingScanner
from .port_scanner import PortScanner

logger = setup_logger(__name__)

# 终端输出前清除控制字符，避免主机名中的 ANSI 转义序列干扰终端（CWE-117）
_CONTROL_CHARS_RE = re.compile(r'[\x00-\x1f\x7f]')

# 主机名解析的并发上限：DNS 查询是阻塞 IO，但线程数过高会拖垮系统
HOSTNAME_WORKERS_LIMIT = 64


def _is_cancelled(cancel_event: Optional[threading.Event]) -> bool:
    """
    判断取消令牌是否已置位

    Args:
        cancel_event: 取消令牌（可为 None）

    Returns:
        bool: True 表示调用方已请求停止
    """
    return cancel_event is not None and cancel_event.is_set()


def _emit_progress(
    on_progress: Optional[callable],
    phase: str,
    done: int,
    total: int,
) -> None:
    """
    安全地上报阶段进度

    进度回调通常跨线程更新界面（TUI 用 ``call_from_thread``）；App 卸载后该
    调用会抛 ``RuntimeError``。旧实现没有保护，异常会中断整轮扫描，因此这里
    统一吞掉回调异常并降级为调试日志。

    Args:
        on_progress: 阶段进度回调 on_progress(phase, done, total)
        phase: 阶段标识
        done: 已完成数量
        total: 总数量
    """
    if on_progress is None:
        return
    try:
        on_progress(phase, done, total)
    except Exception as e:  # noqa: BLE001 - 回调异常一律不应影响扫描
        logger.debug(t("进度回调异常（已忽略）: %s",
                       "Progress callback error (ignored): %s"), e)


class NetworkScanner:
    """网络扫描器主类"""

    def __init__(
        self,
        max_workers: int = 100,
        timeout: float = 1.0,
        scan_ports: bool = True,
        config_path: Optional[str] = None,
        ports: Optional[Sequence[int]] = None,
        resolve_hostnames: bool = True,
        hostname_timeout: float = 3.0,
        port_timeout: float = 0.5,
        exclude_ips: Optional[Sequence[str]] = None,
        use_arp: bool = True,
        os_detection: bool = False,
        banner_grab: bool = False,
    ):
        """
        初始化扫描器

        Args:
            max_workers: 并发线程数
            timeout: Ping超时时间
            scan_ports: 是否扫描端口
            config_path: 配置文件路径（保留参数，当前由调用方加载）
            ports: 自定义端口，支持列表或 ``"22,80,8000-8100"`` 表达式，
                留空使用常见端口
            resolve_hostnames: 是否反向解析主机名
            hostname_timeout: 主机名解析整体超时（秒）
            port_timeout: 端口连接超时（秒）
            exclude_ips: 扫描时跳过的 IP / 网段列表（``config.yaml`` 的
                ``network.exclude_ips``）；支持单 IP 与 CIDR
            use_arp: 是否读取 ARP 表补全 MAC（``advanced.use_arp``）
            os_detection: 是否按端口特征猜测操作系统并写入 ``os_guess``
                （``advanced.os_detection``）
            banner_grab: 是否对 HTTP 类开放端口抓取服务标识并写入 ``banner``
                （``advanced.banner_grab``）；默认关闭，因为它会额外建连
        """
        self.max_workers = max(1, min(int(max_workers), 1024))
        self.timeout = max(0.1, float(timeout))
        self.scan_ports = scan_ports
        # 端口既可以是列表，也可以是 "22,80,8000-8100" 这样的表达式；
        # 解析后为空时回退为常见端口集合（由 _normalize_ports(None) 决定）
        self.ports = sanitize_ports(ports) or None
        self.resolve_hostnames_enabled = resolve_hostnames
        self.hostname_timeout = max(0.0, float(hostname_timeout))
        self.exclude_networks = self._parse_excludes(exclude_ips)
        self.use_arp = bool(use_arp)
        self.os_detection = bool(os_detection)
        self.banner_grab = bool(banner_grab)

        # 初始化组件
        self.ping_scanner = PingScanner(self.max_workers, self.timeout)
        self.port_scanner = PortScanner(max_workers=min(self.max_workers, 256), timeout=port_timeout)
        self.arp_scanner = ARPScanner(max_workers=self.max_workers, ping_timeout=self.timeout)
        self.mac_analyzer = MacAnalyzer()
        self.device_analyzer = DeviceAnalyzer()
        # 现成的 OSDetector 此前整类无人调用，这里接进 _build_device 产出 os_guess
        self.os_detector = OSDetector()

        # 获取本机信息
        self.local_ip = self._get_local_ip()
        self.gateway = self._get_gateway()
        self.hostname = socket.gethostname()

        logger.info(t("扫描器初始化完成: 本机IP=%s, 网关=%s",
                      "Scanner initialized: local IP=%s, gateway=%s"),
                    self.local_ip, self.gateway)

    # ==================== 排除列表 ====================

    @staticmethod
    def _parse_excludes(exclude_ips: Optional[Sequence[str]]) -> List["ipaddress.IPv4Network"]:
        """
        把 ``network.exclude_ips`` 解析为网段列表

        配置项此前完全没有消费点。支持单 IP（视为 /32）与 CIDR；非法项
        记录警告后跳过，避免一条写错的配置让整轮扫描失败。

        Args:
            exclude_ips: 排除的 IP / 网段表达式

        Returns:
            List[IPv4Network]: 解析后的排除网段
        """
        networks: List["ipaddress.IPv4Network"] = []
        for entry in exclude_ips or ():
            text = str(entry).strip()
            if not text:
                continue
            try:
                networks.append(ipaddress.ip_network(text, strict=False))
            except ValueError:
                logger.warning(t("忽略无法解析的排除项: %s",
                                 "Ignoring unparsable exclusion: %s"), text)
        return networks

    def _is_excluded(self, ip: str) -> bool:
        """
        判断 IP 是否在排除列表内

        Args:
            ip: 待判断的地址

        Returns:
            bool: True 表示应跳过
        """
        if not self.exclude_networks:
            return False
        try:
            address = ipaddress.IPv4Address(ip)
        except ipaddress.AddressValueError:
            return False
        return any(address in net for net in self.exclude_networks)

    # ==================== 本机信息 ====================

    def _get_local_ip(self) -> str:
        """获取本机IP"""
        return get_local_ip()

    def _get_gateway(self) -> str:
        """获取默认网关"""
        return get_gateway()

    def get_networks(self, refresh: bool = False) -> List[str]:
        """
        获取本地所有网段

        Args:
            refresh: 是否强制刷新缓存

        Returns:
            List[str]: 网段列表
        """
        return get_networks(refresh=refresh)

    def effective_ports(self) -> List[int]:
        """
        本轮扫描实际会用的端口列表（已校验、去重、升序）

        供 CLI / TUI 在开始扫描前提示“同时扫描哪些端口”，避免调用方直接
        访问端口扫描器的私有解析逻辑。

        Returns:
            List[int]: 端口列表；关闭端口扫描时为空
        """
        if not self.scan_ports:
            return []
        return self.port_scanner.effective_ports(self.ports)

    # ==================== 单主机操作 ====================

    def get_mac_address(self, ip: str) -> Optional[str]:
        """
        获取MAC地址

        注意：单台查询同样只读取一次 ARP 表；批量扫描请使用 scan_network，
        它会复用同一份表，避免重复调用系统命令。

        Args:
            ip: IP地址

        Returns:
            Optional[str]: MAC地址
        """
        return get_mac_address(ip)

    def get_hostname(self, ip: str) -> str:
        """
        获取主机名

        Args:
            ip: IP地址

        Returns:
            str: 主机名
        """
        if not self.resolve_hostnames_enabled:
            return "未知"
        names = resolve_hostnames([ip], timeout=self.hostname_timeout, workers=1)
        return names.get(ip, "未知")

    def scan_single_host(self, ip: str) -> Optional[Dict]:
        """
        扫描单个主机

        Args:
            ip: IP地址

        Returns:
            Optional[Dict]: 设备信息；主机不可达时返回 None
        """
        try:
            ip = validate_ipv4(ip)
        except ValueError as e:
            logger.debug(str(e))
            return None

        # Ping检测
        if not self.ping_scanner.ping(ip):
            return None

        mac = self.get_mac_address(ip)
        ports_map = {ip: self.port_scanner.scan(ip, self.ports)} if self.scan_ports else {}
        hostnames = {ip: self.get_hostname(ip)}
        return self._build_device(ip, mac, ports_map, hostnames)

    # ==================== 网段扫描 ====================

    def scan_network(
        self,
        network: str,
        shrink_large: bool = False,
        force: bool = False,
        on_progress: Optional[callable] = None,
        cancel_event: Optional[threading.Event] = None,
    ) -> List[Dict]:
        """
        扫描单个网段

        Args:
            network: 网段（192.168.1.0/24、192.168.1 或 192.168.1.10）
            shrink_large: 网段过大时是否自动缩小为 /24（交互式扫描使用）
            force: 强制扫描大网段（如 /16）；为 True 时忽略 shrink_large
            on_progress: 可选阶段进度回调 on_progress(phase, done, total)。
                phase 取值：ping / arp / ports / hostname / analyze
            cancel_event: 可选取消令牌；置位后尽快返回已完成部分

        Returns:
            List[Dict]: 设备列表

        Raises:
            ValueError: 网段表达式非法，或网段超过强制扫描上限（MAX_FORCE_HOSTS）
        """
        planned = self._plan_networks(
            [network],
            force_networks=[network] if force else (),
            shrink_large=shrink_large,
        )
        return self._sweep(planned, on_progress, cancel_event)

    def scan_networks(
        self,
        networks: Sequence[str],
        force_networks: Optional[Sequence[str]] = None,
        shrink_large: bool = False,
        on_progress: Optional[callable] = None,
        cancel_event: Optional[threading.Event] = None,
    ) -> List[Dict]:
        """
        同时扫描多个网段（合并为一批任务，而不是逐段串行）

        与逐个调用 :meth:`scan_network` 相比，这里把所有网段的地址合并成
        一次 Ping 扫描、一次 ARP 表读取、一个共享端口线程池和一批主机名解析，
        因此多网段是**并行**完成的，重复的 ARP/进程开销只发生一次。

        Args:
            networks: 网段列表，或直接给一个含分隔符的字符串
                （如 ``"192.168.1.0/24,10.0.0.0/24"``）
            force_networks: 其中需要强制全扫描的大网段（其余大网段按 shrink_large 处理）
            shrink_large: 未强制的大网段是否自动缩小为 /24
            on_progress: 阶段进度回调 on_progress(phase, done, total)
            cancel_event: 可选取消令牌；置位后尽快返回已完成部分

        Returns:
            List[Dict]: 按 IP 排序、去重后的设备列表（每台附带所属 ``network`` 字段）

        Raises:
            ValueError: 任一段非法、段数或地址总量超出上限
        """
        tokens = split_network_tokens(networks)
        if not tokens:
            raise ValueError(t("未指定要扫描的网段", "No network specified for scanning"))

        planned = self._plan_networks(
            tokens, force_networks=force_networks, shrink_large=shrink_large
        )
        return self._sweep(planned, on_progress, cancel_event)

    def _plan_networks(
        self,
        networks: Sequence[str],
        force_networks: Optional[Sequence[str]] = None,
        shrink_large: bool = False,
    ) -> List["ipaddress.IPv4Network"]:
        """
        把多网段输入解析为待扫描网段列表（去重 + 上限校验）

        Args:
            networks: 网段表达式序列
            force_networks: 允许超过默认上限的大网段集合
            shrink_large: 未强制的大网段是否缩小为 /24

        Returns:
            List[IPv4Network]: 规范化后的网段（保持输入顺序，重叠网段去重）

        Raises:
            ValueError: 表达式非法，或段数 / 地址总量超出上限
        """
        force_keys = self._force_keys(force_networks)
        planned: List["ipaddress.IPv4Network"] = []
        seen: set = set()

        for network in networks:
            text = str(network).strip()
            if not text:
                continue

            if self._matches_keys(text, force_keys):
                net = parse_network(text, allow_large=True)
                logger.warning(
                    t("强制扫描大网段: %s", "Force scanning large network: %s"), net
                )
            else:
                try:
                    net = parse_network(text)
                except ValueError:
                    if not shrink_large:
                        raise
                    net = shrink_network(text, 24)
                    if net is None:
                        raise
                    logger.warning(
                        t("网段 %s 过大，已缩小为 %s", "Network %s too large, shrunk to %s"),
                        text, net,
                    )

            if net in seen:
                continue
            seen.add(net)
            planned.append(net)

        if not planned:
            raise ValueError(t("未指定要扫描的网段", "No network specified for scanning"))

        if len(planned) > MAX_NETWORKS_PER_SCAN:
            raise ValueError(
                t("网段数量过多: {count}（最多 {max_networks} 个）",
                  "Too many networks: {count} (at most {max_networks})",
                  count=len(planned), max_networks=MAX_NETWORKS_PER_SCAN)
            )

        total_hosts = sum(net.num_addresses for net in planned)
        if total_hosts > MAX_TOTAL_HOSTS_PER_SCAN:
            raise ValueError(
                t("多网段地址总数过大: {count}（最多 {max_hosts} 个地址），请减少网段数量",
                  "Total addresses across networks too large: {count} "
                  "(at most {max_hosts}); remove some networks",
                  count=total_hosts, max_hosts=MAX_TOTAL_HOSTS_PER_SCAN)
            )

        return planned

    def _sweep(
        self,
        nets: Sequence["ipaddress.IPv4Network"],
        on_progress: Optional[callable] = None,
        cancel_event: Optional[threading.Event] = None,
    ) -> List[Dict]:
        """
        在合并后的地址集合上执行一轮完整扫描（ping → arp → ports → hostname → analyze）

        Args:
            nets: 已规划的网段列表（长度 > 1 即多网段并发扫描）
            on_progress: 阶段进度回调 on_progress(phase, done, total)
            cancel_event: 可选取消令牌；置位后尽快返回已完成部分

        Returns:
            List[Dict]: 设备列表（按 IP 数值排序，含所属网段）
        """
        label = ', '.join(str(net) for net in nets)
        hosts = self._merge_hosts(nets, self.exclude_networks)

        if len(nets) > 1:
            logger.info(
                t("开始同时扫描 %d 个网段: %s（%d 个地址）",
                  "Scanning %d network(s) at once: %s (%d addresses)"),
                len(nets), label, len(hosts),
            )
        else:
            logger.info(
                t("开始扫描网段: %s（%d 个地址）", "Scanning network %s (%d addresses)"),
                label, len(hosts),
            )

        if not hosts:
            logger.warning(t("所有地址都在排除列表内，本轮无可扫描目标",
                             "All addresses are excluded; nothing to scan"))
            return []

        # 阶段1: 批量存活检测（大网段自动提升并发到上限）
        ping_workers = None
        if len(hosts) > MAX_HOSTS_PER_NETWORK:
            ping_workers = min(1024, max(self.max_workers, 512))
            logger.info(t("大网段扫描，Ping 并发线程数提升为 %d",
                          "Large network scan, ping concurrency raised to %d"), ping_workers)
        _emit_progress(on_progress, 'ping', 0, len(hosts))
        alive = self.ping_scanner.scan_hosts(
            hosts, max_workers=ping_workers,
            progress=(lambda done, total: _emit_progress(on_progress, 'ping', done, total))
            if on_progress else None,
            cancel_event=cancel_event,
        )
        if not alive:
            if cancel_event is not None and cancel_event.is_set():
                logger.info(t("扫描已取消", "Scan cancelled"))
            else:
                logger.info(t("网段 %s 未发现存活主机", "No live host found in network %s"), label)
            return []

        # 阶段2: 一次性读取 ARP 表
        _emit_progress(on_progress, 'arp', 0, 0)
        arp_table = self.arp_scanner.get_arp_table_map() if self.use_arp else {}
        if not self.use_arp:
            logger.info(t("已按配置关闭 ARP 表读取（advanced.use_arp=false）",
                          "ARP table lookup disabled (advanced.use_arp=false)"))

        # 阶段3: 批量端口扫描（单一共享线程池）
        ports_map: Dict[str, List[int]] = {}
        if self.scan_ports:
            # 任务总数由 scan_many 的第一个进度回调给出，这里只发阶段切换事件
            _emit_progress(on_progress, 'ports', 0, 0)
            ports_map = self.port_scanner.scan_many(
                alive, ports=self.ports, max_workers=self.port_scanner.max_workers,
                progress=(lambda done, total: _emit_progress(on_progress, 'ports', done, total))
                if on_progress else None,
                cancel_event=cancel_event,
            )

        # 阶段4: 批量主机名解析（带整体超时；并发按存活数上调，避免 /16 卡在 32 线程）
        hostnames: Dict[str, str] = {}
        if self.resolve_hostnames_enabled and not _is_cancelled(cancel_event):
            workers = max(1, min(HOSTNAME_WORKERS_LIMIT, len(alive)))
            _emit_progress(on_progress, 'hostname', 0, len(alive))
            hostnames = resolve_hostnames(
                alive,
                timeout=self.hostname_timeout,
                workers=workers,
                progress=(lambda done, total: _emit_progress(
                    on_progress, 'hostname', done, total)) if on_progress else None,
                cancel_event=cancel_event,
            )

        # 阶段5: 统一分析
        _emit_progress(on_progress, 'analyze', 0, len(alive))
        owner = self._network_map(alive, nets)
        devices = [
            self._build_device(
                ip, arp_table.get(ip), ports_map, hostnames, source_network=owner.get(ip),
            )
            for ip in sorted(alive, key=self._ip_sort_key)
        ]

        if _is_cancelled(cancel_event):
            logger.info(
                t("扫描已取消，返回已完成的 %d 个设备",
                  "Scan cancelled; returning the %d device(s) found so far"),
                len(devices),
            )
        else:
            logger.info(
                t("网段 %s 扫描完成，发现 %d 个设备",
                  "Network %s scan complete, %d device(s) found"),
                label, len(devices),
            )
        return devices

    @staticmethod
    def _force_keys(force_networks: Optional[Sequence[str]]) -> set:
        """
        把“强制全扫描”名单展开可比对的键集合

        同一段网段有多种写法（``10.3.0.0/16``、``10.3.0.99/16``、``10.3``），
        只比对原始字符串会漏掉强制标记，因此这里同时记录原文与规范化 CIDR。

        Args:
            force_networks: 强制全扫描的网段表达式

        Returns:
            set: 键集合（原文 + 规范化 CIDR）
        """
        keys: set = set()
        for entry in force_networks or ():
            text = str(entry).strip()
            if not text:
                continue
            keys.add(text)
            try:
                keys.add(str(parse_network(text, allow_large=True)))
            except ValueError:
                continue
        return keys

    @staticmethod
    def _matches_keys(text: str, keys: set) -> bool:
        """
        判断网段表达式是否命中键集合（原文或规范化 CIDR 任一命中即可）

        Args:
            text: 网段表达式
            keys: :meth:`_force_keys` 生成的键集合

        Returns:
            bool: 是否命中
        """
        if text in keys:
            return True
        try:
            return str(parse_network(text, allow_large=True)) in keys
        except ValueError:
            return False

    @staticmethod
    def _merge_hosts(
        nets: Sequence["ipaddress.IPv4Network"],
        exclude: Optional[Sequence["ipaddress.IPv4Network"]] = None,
    ) -> List[str]:
        """
        合并多个网段的主机地址（跨网段共享同一批扫描任务，重复地址只保留一次）

        旧实现先构造成千上万个字符串做集合去重，再对每个地址 ``split('.')``
        两次做数值排序；这里改为直接产出 ``IPv4Address``（支持哈希与比较），
        排完序再转字符串，26 万地址时省掉一倍以上的中间对象。

        Args:
            nets: 已规划的网段列表
            exclude: 需要跳过的网段（``config.yaml`` 的 ``network.exclude_ips``）

        Returns:
            List[str]: 去重后的主机地址列表（按 IP 数值升序）
        """
        excluded = list(exclude or ())
        hosts = set()
        for net in nets:
            for address in net.hosts():
                if excluded and any(address in blocked for blocked in excluded):
                    continue
                hosts.add(address)
        return [str(address) for address in sorted(hosts)]

    @staticmethod
    def _network_map(ips: Iterable[str], nets: Sequence["ipaddress.IPv4Network"]) -> Dict[str, str]:
        """
        标出每台设备归属的网段（网段重叠时列出所有包含它的段）

        Args:
            ips: 存活主机地址
            nets: 已规划的网段列表

        Returns:
            Dict[str, str]: IP -> 网段文本（多段命中用逗号连接）；单网段扫描时即该网段
        """
        if len(nets) == 1:
            single = str(nets[0])
            return {ip: single for ip in ips}

        owners: Dict[str, str] = {}
        for ip in ips:
            try:
                address = ipaddress.IPv4Address(ip)
            except ipaddress.AddressValueError:
                continue
            matched = [str(net) for net in nets if address in net]
            owners[ip] = ', '.join(matched) if matched else '未知'
        return owners

    def scan_all_networks(
        self,
        force_networks: Optional[Sequence[str]] = None,
    ) -> List[Dict]:
        """
        同时扫描本机所有网段（合并为一轮并发扫描，而不是逐段串行）

        Args:
            force_networks: 需要强制全扫描的大网段列表（如 /16）；
                列表内的网段完整扫描，其余大网段仍降级为 /24

        Returns:
            List[Dict]: 去重后的设备列表
        """
        networks = self.get_networks()
        if not networks:
            logger.warning(t("未发现可扫描的网段", "No network found to scan"))
            return []

        # 非法段跳过（与旧实现一致：本机发现的网段有问题不应让整轮扫描失败）
        usable: List[str] = []
        for network in networks:
            try:
                parse_network(network, allow_large=True)
            except ValueError as e:
                logger.warning(t("跳过无效网段 %s: %s", "Skipping invalid network %s: %s"), network, e)
                continue
            usable.append(network)

        if not usable:
            return []

        return self.scan_networks(
            usable, force_networks=force_networks, shrink_large=True
        )

    # ==================== 内部工具 ====================

    def _build_device(
        self,
        ip: str,
        mac: Optional[str],
        ports_map: Dict[str, List[int]],
        hostnames: Dict[str, str],
        source_network: Optional[str] = None,
    ) -> Dict:
        """
        组装单台设备信息

        Args:
            ip: IP地址
            mac: MAC地址
            ports_map: IP -> 开放端口
            hostnames: IP -> 主机名
            source_network: 该设备所属网段（多网段扫描时用于区分来源）

        Returns:
            Dict: 设备信息
        """
        vendor = self.mac_analyzer.get_vendor(mac)
        normalized_mac = normalize_mac(mac)
        device_type = self.device_analyzer.get_type(vendor, normalized_mac, ip)
        open_ports = ports_map.get(ip, [])
        hostname = hostnames.get(ip, "未知")

        device = {
            'ip': ip,
            'mac': normalized_mac or '未知',
            'vendor': vendor,
            'device_type': device_type,
            'hostname': hostname,
            'open_ports': open_ports,
            'port_info': ', '.join(str(p) for p in open_ports) if open_ports else '无',
            'network': source_network or '未知',
        }

        if self.os_detection:
            # 走现成的 OSDetector 端口特征判断（不再单独发 ping，TTL 留空）
            detected = self.os_detector.detect(ip, normalized_mac, open_ports)
            device['os_guess'] = detected.get('os') or '未知'

        # HTTP 类端口的服务标识（banner_grab 只对固定端口发探测）
        banner = ''
        if self.banner_grab and open_ports:
            for port in open_ports:
                if port in self.port_scanner.BANNER_HTTP_PORTS:
                    banner = self.port_scanner.banner_grab(ip, port)
                    if banner:
                        break
        device['banner'] = banner

        return device

    @staticmethod
    def _ip_sort_key(ip: str) -> tuple:
        """IP 数值排序键"""
        return tuple(int(part) for part in ip.split('.'))

    @staticmethod
    def _safe_text(value: object) -> str:
        """清除控制字符，防止终端转义序列注入"""
        return _CONTROL_CHARS_RE.sub('?', str(value))

    @staticmethod
    def _display_width(text: str) -> int:
        """计算字符串在终端中的显示宽度（中文按 2 列计）"""
        return sum(2 if unicodedata.east_asian_width(ch) in ('W', 'F') else 1 for ch in text)

    @classmethod
    def _pad(cls, value: object, width: int) -> str:
        """按显示宽度左对齐填充，避免中文列错位"""
        text = cls._safe_text(value)
        return text + ' ' * max(0, width - cls._display_width(text))

    # ==================== 输出 ====================

    def print_results(self, devices: List[Dict]):
        """
        打印扫描结果（列宽按当前语言的实际内容自适应，避免英文长文本错列）

        多网段扫描时自动追加“网段”列，便于看出每台设备来自哪一段。

        Args:
            devices: 设备列表
        """
        headers = [
            t('序号', 'No.'),
            t('IP地址', 'IP Address'),
            t('MAC地址', 'MAC Address'),
            t('厂商', 'Vendor'),
            t('设备类型', 'Device Type'),
            t('主机名', 'Hostname'),
        ]
        # 只有真正跨网段时才展示来源列，避免单网段输出多出一列噪声
        show_network = len({str(device.get('network', '')) for device in devices}) > 1
        if show_network:
            headers.insert(2, t('网段', 'Network'))
        port_header = t('开放端口', 'Open Ports')

        rows: List[List[str]] = []
        port_infos: List[str] = []
        for idx, device in enumerate(devices, 1):
            rows.append([
                str(idx),
                str(device.get('ip', '')),
                *( [localize_value(device.get('network', '未知'))] if show_network else [] ),
                localize_value(device.get('mac', '')),
                localize_value(device.get('vendor', '')),
                localize_value(device.get('device_type', '')),
                localize_value(device.get('hostname', '')),
            ])
            port_infos.append(self._safe_text(localize_value(device.get('port_info', ''))))

        widths = []
        for column, header in enumerate(headers):
            width = self._display_width(header)
            for row in rows:
                width = max(width, self._display_width(row[column]))
            widths.append(width + 2)

        header_line = " ".join(
            self._pad(header, width) for header, width in zip(headers, widths)
        )
        header_line = f"{header_line} {port_header}"
        total_width = self._display_width(header_line)

        print("\n" + "=" * total_width)
        print(header_line)
        print("-" * total_width)
        for row, port_info in zip(rows, port_infos):
            line = " ".join(
                self._pad(value, width) for value, width in zip(row, widths)
            )
            print(f"{line} {port_info}")
        print("=" * total_width)

    def export_results(self, devices: List[Dict], filepath: str, format: str = 'csv'):
        """
        导出扫描结果

        Args:
            devices: 设备列表
            filepath: 文件路径
            format: 导出格式（csv/json/html/markdown）
        """
        from ..utils.export import Exporter

        exporter = Exporter()

        handlers = {
            'csv': exporter.to_csv,
            'json': exporter.to_json,
            'html': exporter.to_html,
            'markdown': exporter.to_markdown,
            'md': exporter.to_markdown,
        }

        handler = handlers.get(format)
        if not handler:
            logger.error(t("不支持的导出格式: %s", "Unsupported export format: %s"), format)
            return None

        result = handler(devices, filepath)
        if result:
            logger.info(t("扫描结果已导出: %s", "Scan results exported: %s"), result)
        return result
