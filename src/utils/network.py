#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
网络工具

集中提供 IP 校验、网段解析、ARP 表读取、主机名解析等基础能力，
供 scanner / analyzer 复用，避免同一逻辑在多处实现导致行为不一致。
"""

import ipaddress
import locale
import os
import queue
import re
import socket
import subprocess
import threading
import time
from typing import Dict, Iterable, List, Optional, Union

from .i18n import t
from .logger import setup_logger
from .mac import is_multicast, normalize_mac

logger = setup_logger(__name__)

IPV4_RE = re.compile(r'\b(?:\d{1,3}\.){3}\d{1,3}\b')
MAC_RE = re.compile(
    r'\b(?:[0-9a-fA-F]{2}(?::[0-9a-fA-F]{2}){5}|[0-9a-fA-F]{2}(?:-[0-9a-fA-F]{2}){5})\b'
)

# 单个网段最多展开的主机数，防止误传 /8 之类导致资源耗尽
MAX_HOSTS_PER_NETWORK = 4096

# 强制扫描（allow_large=True）时的硬性上限：/16（65536 个地址）。
# 即使显式要求扫描大网段，/15 及更小前缀仍然拒绝，避免资源耗尽。
MAX_FORCE_HOSTS = 65536

_networks_cache: Optional[List[str]] = None


def _decode_output(data: Union[bytes, str, None]) -> str:
    """
    解码子进程输出

    Windows 中文系统的 arp/ipconfig/route 输出为 GBK(CP936)，而 Python 在
    UTF-8 模式下会按 UTF-8 解码并抛出 UnicodeDecodeError（旧实现即因此崩溃）。
    这里按 UTF-8 → 系统编码 → GBK 依次尝试，全部失败时用替换字符兜底。

    Args:
        data: 子进程原始输出（bytes 或 str）

    Returns:
        str: 解码后的文本
    """
    if isinstance(data, str):
        return data
    if not data:
        return ''

    encodings = ['utf-8', locale.getpreferredencoding(False), 'gbk']
    for encoding in encodings:
        try:
            return data.decode(encoding)
        except (UnicodeDecodeError, LookupError):
            continue

    return data.decode('utf-8', errors='replace')


def run_capture(cmd: List[str], timeout: float) -> tuple:
    """
    执行命令并返回 (returncode, stdout)，自动处理编码问题

    Args:
        cmd: 命令及参数
        timeout: 超时时间

    Returns:
        tuple: (returncode, stdout 文本)
    """
    result = subprocess.run(
        cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        timeout=timeout,
    )
    return result.returncode, _decode_output(result.stdout)


def validate_ipv4(value: str) -> str:
    """
    校验并返回合法的 IPv4 地址

    子进程参数若直接使用外部输入，形如 ``-t`` 的字符串会被 ping/arp 当作选项解析
    （参数注入，CWE-88）。所有进入子进程的地址必须先经过本函数。

    Args:
        value: 待校验的字符串

    Returns:
        str: 规范化后的 IPv4 字符串

    Raises:
        ValueError: 不是合法 IPv4 地址
    """
    if not isinstance(value, str):
        raise ValueError(
            t("无效的IP地址: {value}", "Invalid IP address: {value}", value=repr(value))
        )

    text = value.strip()
    if not text:
        raise ValueError(t("IP地址不能为空", "IP address must not be empty"))

    try:
        return str(ipaddress.IPv4Address(text))
    except ipaddress.AddressValueError as e:
        raise ValueError(
            t("无效的IP地址: {value}", "Invalid IP address: {value}", value=repr(value))
        ) from e


def parse_network(network: str, allow_large: bool = False) -> ipaddress.IPv4Network:
    """
    解析网段表达式

    兼容三种写法：``192.168.1.0/24``、``192.168.1``（补全为 /24）、
    ``192.168.1.10``（视为 /32）。

    Args:
        network: 网段表达式
        allow_large: 是否允许超过 MAX_HOSTS_PER_NETWORK 的大网段（如 /16）。
            即使为 True，超过 MAX_FORCE_HOSTS 的网段仍会被拒绝。

    Returns:
        ipaddress.IPv4Network: 网段对象

    Raises:
        ValueError: 表达式非法或主机数量超过上限
    """
    text = str(network).strip()
    if not text:
        raise ValueError(t("网段不能为空", "Network must not be empty"))

    if '/' not in text:
        parts = text.split('.')
        if len(parts) == 3:
            text = f"{text}.0/24"
        elif len(parts) == 4:
            text = f"{text}/32"
        else:
            raise ValueError(
                t("无效网段: {network}", "Invalid network: {network}", network=repr(network))
            )

    try:
        net = ipaddress.ip_network(text, strict=False)
    except ValueError as e:
        raise ValueError(
            t("无效网段: {network}", "Invalid network: {network}", network=repr(network))
        ) from e

    if net.version != 4:
        raise ValueError(t("仅支持 IPv4 网段", "Only IPv4 networks are supported"))

    if net.num_addresses > MAX_FORCE_HOSTS:
        raise ValueError(
            t(
                "网段过大: {network}（即使强制扫描也最多支持 {max_hosts} 个地址）",
                "Network too large: {network} (even forced scans support at most "
                "{max_hosts} addresses)",
                network=network,
                max_hosts=MAX_FORCE_HOSTS,
            )
        )

    if allow_large:
        return net

    if net.num_addresses > MAX_HOSTS_PER_NETWORK + 2:
        raise ValueError(
            t(
                "网段过大: {network}（最多支持 {max_hosts} 个主机，"
                "可使用强制扫描扫描大网段）",
                "Network too large: {network} (at most {max_hosts} hosts; "
                "use forced scan to scan large networks)",
                network=network,
                max_hosts=MAX_HOSTS_PER_NETWORK,
            )
        )

    return net


def shrink_network(network: str, prefix: int = 24) -> Optional[ipaddress.IPv4Network]:
    """
    将过大的网段缩小为包含该地址的指定前缀网段

    常见场景：主机配置为 /16（如 10.3.0.33/16），逐台扫描 6 万多地址不现实，
    自动发现时降级为 /24。

    Args:
        network: 原始网段
        prefix: 目标前缀长度

    Returns:
        Optional[IPv4Network]: 缩小后的网段；地址非法时返回 None
    """
    host = str(network).split('/')[0].strip()
    try:
        ip = ipaddress.IPv4Address(host)
    except ipaddress.AddressValueError:
        return None

    prefix = max(1, min(32, int(prefix)))
    return ipaddress.ip_network(f"{ip}/{prefix}", strict=False)


def expand_hosts(net: ipaddress.IPv4Network) -> List[str]:
    """
    展开网段内的可用主机地址

    Args:
        net: 网段

    Returns:
        List[str]: 主机地址列表
    """
    return [str(ip) for ip in net.hosts()]


def get_local_ip() -> str:
    """
    获取本机IP地址

    Returns:
        str: IP地址
    """
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("8.8.8.8", 80))
            return s.getsockname()[0]
    except OSError as e:
        logger.error(t("获取本机IP失败: %s", "Failed to get local IP: %s"), e)
        return "127.0.0.1"


def get_gateway(timeout: float = 10.0) -> str:
    """
    获取默认网关

    Args:
        timeout: 命令超时时间

    Returns:
        str: 网关IP
    """
    try:
        if os.name == 'nt':  # Windows
            _, output = run_capture(['netstat', '-rn'], timeout)
            for line in output.splitlines():
                parts = line.split()
                if len(parts) >= 3 and parts[0] == '0.0.0.0' and parts[1] == '0.0.0.0':
                    try:
                        return validate_ipv4(parts[2])
                    except ValueError:
                        return parts[2]
        else:  # Linux/macOS
            _, output = run_capture(['ip', 'route', 'show', 'default'], timeout)
            match = re.search(r'via\s+(\d{1,3}(?:\.\d{1,3}){3})', output)
            if match:
                return match.group(1)
    except (subprocess.SubprocessError, OSError) as e:
        logger.error(t("获取网关失败: %s", "Failed to get gateway: %s"), e)
    return "未知"


def _is_netmask(value: str) -> bool:
    """判断字符串是否是合法的 IPv4 子网掩码"""
    try:
        ipaddress.IPv4Network(f"0.0.0.0/{value}")
        return value != "0.0.0.0"
    except ValueError:
        return False


def _is_usable_host_ip(value: str) -> bool:
    """判断是否是可用于扫描的主机地址（排除回环、APIPA、广播地址）"""
    try:
        ip = ipaddress.IPv4Address(value)
    except ipaddress.AddressValueError:
        return False
    return not (ip.is_loopback or ip.is_link_local or ip.is_multicast
                or ip.is_unspecified or ip == ipaddress.IPv4Address('255.255.255.255'))


def get_networks(refresh: bool = False) -> List[str]:
    """
    获取本地所有网段（结果缓存，避免重复调用 ipconfig/ip）

    Args:
        refresh: 是否强制刷新缓存

    Returns:
        List[str]: 网段列表（CIDR 形式）
    """
    global _networks_cache
    if _networks_cache is not None and not refresh:
        return list(_networks_cache)

    networks: List[str] = []
    try:
        if os.name == 'nt':  # Windows
            _, output = run_capture(['ipconfig'], 10)
            pending_ip: Optional[str] = None
            for line in output.splitlines():
                for addr in IPV4_RE.findall(line):
                    if _is_netmask(addr):
                        if pending_ip:
                            prefix_len = ipaddress.IPv4Network(f"0.0.0.0/{addr}").prefixlen
                            networks.append(f"{pending_ip}/{prefix_len}")
                            pending_ip = None
                    elif _is_usable_host_ip(addr):
                        pending_ip = addr
        else:  # Linux/macOS
            _, output = run_capture(['ip', '-4', 'addr', 'show'], 10)
            for line in output.splitlines():
                match = re.search(r'inet\s+(\d{1,3}(?:\.\d{1,3}){3})/(\d{1,2})', line)
                if not match:
                    continue
                ip, cidr = match.groups()
                if not ip.startswith('127.'):
                    networks.append(f"{ip}/{cidr}")
    except (subprocess.SubprocessError, OSError) as e:
        logger.error(t("获取网段失败: %s", "Failed to get local networks: %s"), e)

    # 去重并保持顺序
    seen = set()
    unique = []
    for net in networks:
        if net not in seen:
            seen.add(net)
            unique.append(net)

    _networks_cache = unique
    return list(unique)


def parse_arp_output(output: str) -> Dict[str, str]:
    """
    解析 ARP 表输出（兼容 Windows ``arp -a`` 与 Linux ``arp -an`` / ``ip neigh``）

    Args:
        output: 命令输出

    Returns:
        Dict[str, str]: IP -> 规范化 MAC
    """
    entries: Dict[str, str] = {}

    for line in output.splitlines():
        ip_match = IPV4_RE.search(line)
        mac_match = MAC_RE.search(line)
        if not ip_match or not mac_match:
            continue

        ip = ip_match.group(0)
        mac = normalize_mac(mac_match.group(0))
        if not mac or is_multicast(mac):
            # 过滤广播/多播 MAC（ARP 表中偶尔会出现伪造或异常条目）
            continue

        try:
            if not _is_usable_host_ip(ip):
                continue
        except ValueError:
            continue

        entries[ip] = mac

    return entries


def get_arp_table(timeout: float = 10.0) -> Dict[str, str]:
    """
    一次性读取系统 ARP 表

    旧实现为每台存活主机执行一次 ``arp -a <ip>``，扫描 /24 网段会产生数百次
    进程创建；改为整表读取后只需一次子进程调用。

    Args:
        timeout: 命令超时时间

    Returns:
        Dict[str, str]: IP -> MAC
    """
    commands = [['arp', '-a']] if os.name == 'nt' else [
        ['arp', '-an'],
        ['ip', 'neigh', 'show'],
    ]

    for cmd in commands:
        try:
            _, output = run_capture(cmd, timeout)
            if output.strip():
                entries = parse_arp_output(output)
                if entries:
                    return entries
        except (subprocess.SubprocessError, OSError) as e:
            logger.debug(
                t("读取 ARP 表失败 %s: %s", "Failed to read ARP table %s: %s"), cmd, e
            )

    return {}


def get_mac_address(ip: str, arp_table: Optional[Dict[str, str]] = None) -> Optional[str]:
    """
    获取指定 IP 的 MAC 地址

    Args:
        ip: IP地址
        arp_table: 已读取的 ARP 表（批量扫描时复用，避免重复读取）

    Returns:
        Optional[str]: 规范化 MAC；未找到返回 None
    """
    try:
        ip = validate_ipv4(ip)
    except ValueError as e:
        logger.debug(str(e))
        return None

    table = arp_table if arp_table is not None else get_arp_table()
    return table.get(ip)


def resolve_hostname(ip: str, timeout: float = 2.0) -> str:
    """
    反向解析主机名（带超时）

    ``socket.gethostbyaddr`` 没有超时参数，DNS 不可达时单次调用可能阻塞
    数秒到数十秒；这里放到守护线程中执行并限制等待时间。

    Args:
        ip: IP地址
        timeout: 最长等待时间（秒）

    Returns:
        str: 主机名；失败或超时返回“未知”
    """
    try:
        ip = validate_ipv4(ip)
    except ValueError:
        return "未知"

    result: Dict[str, str] = {}

    def _worker() -> None:
        try:
            result['hostname'] = socket.gethostbyaddr(ip)[0]
        except (OSError, socket.error):
            result['hostname'] = "未知"

    thread = threading.Thread(target=_worker, name=f"rdns-{ip}", daemon=True)
    thread.start()
    thread.join(timeout)
    return result.get('hostname', "未知")


def resolve_hostnames(
    ips: Iterable[str],
    timeout: float = 3.0,
    workers: int = 32,
) -> Dict[str, str]:
    """
    批量反向解析主机名

    Args:
        ips: IP地址集合
        timeout: 整体超时时间（秒）
        workers: 并发解析数量上限

    Returns:
        Dict[str, str]: IP -> 主机名
    """
    targets = list(ips)
    if not targets:
        return {}

    results: Dict[str, str] = {}
    lock = threading.Lock()
    task_queue: "queue.Queue[str]" = queue.Queue()
    for ip in targets:
        task_queue.put(ip)

    def _worker() -> None:
        while True:
            try:
                ip = task_queue.get_nowait()
            except queue.Empty:
                return

            try:
                hostname = socket.gethostbyaddr(ip)[0]
            except (OSError, socket.error):
                hostname = "未知"

            with lock:
                results[ip] = hostname

    # 固定数量的守护线程消费任务，避免为每台主机创建一个线程
    worker_count = max(1, min(int(workers), len(targets)))
    threads = [
        threading.Thread(target=_worker, name=f"rdns-worker-{index}", daemon=True)
        for index in range(worker_count)
    ]
    for thread in threads:
        thread.start()

    deadline = time.monotonic() + max(0.0, timeout)
    for thread in threads:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            break
        thread.join(remaining)

    return {ip: results.get(ip, "未知") for ip in targets}


def is_port_open(ip: str, port: int, timeout: float = 1.0) -> bool:
    """
    检查端口是否开放

    Args:
        ip: IP地址
        port: 端口号
        timeout: 超时时间

    Returns:
        bool: 是否开放
    """
    try:
        ip = validate_ipv4(ip)
        if not 0 < int(port) < 65536:
            return False
    except (ValueError, TypeError):
        return False

    try:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            sock.settimeout(timeout)
            return sock.connect_ex((ip, port)) == 0
    except OSError as e:
        logger.debug(
            t("端口检测失败 %s:%s: %s", "Port check failed %s:%s: %s"), ip, port, e
        )
        return False


def ping(ip: str, timeout: float = 1.0) -> bool:
    """
    Ping主机

    Args:
        ip: IP地址
        timeout: 超时时间

    Returns:
        bool: 是否可达
    """
    try:
        ip = validate_ipv4(ip)
    except ValueError:
        return False

    try:
        if os.name == 'nt':  # Windows
            cmd = ['ping', '-n', '1', '-w', str(max(1, int(timeout * 1000))), ip]
        else:  # Linux/macOS
            cmd = ['ping', '-c', '1', '-W', str(max(1, int(timeout))), ip]

        result = subprocess.run(
            cmd,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=timeout + 1,
        )
        return result.returncode == 0
    except (subprocess.SubprocessError, OSError) as e:
        logger.debug(t("Ping失败 %s: %s", "Ping failed %s: %s"), ip, e)
        return False


def traceroute(ip: str, max_hops: int = 30) -> List[str]:
    """
    路由追踪

    Args:
        ip: IP地址
        max_hops: 最大跳数

    Returns:
        List[str]: 路由节点列表
    """
    try:
        ip = validate_ipv4(ip)
    except ValueError:
        return []

    try:
        if os.name == 'nt':  # Windows: tracert
            _, output = run_capture(['tracert', '-h', str(max_hops), '-w', '2000', ip], 120)
            hops = []
            for line in output.splitlines():
                line = line.strip()
                if not line or not line[0].isdigit():
                    continue
                match = IPV4_RE.search(line)
                if match:
                    hops.append(match.group(0))
            return hops
        else:  # Linux/macOS: traceroute
            _, output = run_capture(['traceroute', '-m', str(max_hops), '-w', '2', ip], 60)
            hops = []
            for line in output.splitlines()[1:]:
                parts = line.split()
                if len(parts) >= 2:
                    hops.append(parts[1])
            return hops
    except (subprocess.SubprocessError, OSError) as e:
        logger.error(t("路由追踪失败 %s: %s", "Traceroute failed %s: %s"), ip, e)
        return []


def resolve_dns(hostname: str) -> Optional[str]:
    """
    DNS解析

    Args:
        hostname: 主机名

    Returns:
        Optional[str]: IP地址
    """
    try:
        return socket.gethostbyname(hostname)
    except (OSError, socket.error, UnicodeError) as e:
        logger.debug(
            t("DNS解析失败 %s: %s", "DNS resolution failed %s: %s"), hostname, e
        )
        return None


def get_network_interfaces() -> List[dict]:
    """
    获取网络接口信息（仅 Linux/macOS 完整支持）

    Returns:
        List[dict]: 接口列表
    """
    interfaces: List[dict] = []

    if os.name == 'nt':
        # Windows 下 `ip` 命令不存在，直接返回空列表，避免无意义报错
        return interfaces

    try:
        _, output = run_capture(['ip', '-4', 'addr', 'show'], 10)

        current_interface = None
        for line in output.split('\n'):
            if ': ' in line and 'inet ' not in line:
                parts = line.split(':')
                if len(parts) >= 2:
                    current_interface = {
                        'name': parts[1].strip().split('@')[0],
                        'ip': None,
                        'cidr': None,
                    }
            elif 'inet ' in line and current_interface:
                parts = line.strip().split()
                for i, part in enumerate(parts):
                    if part == 'inet':
                        ip_cidr = parts[i + 1]
                        ip, cidr = ip_cidr.split('/')
                        current_interface['ip'] = ip
                        current_interface['cidr'] = int(cidr)
                        interfaces.append(current_interface)
                        current_interface = None
                        break
    except (subprocess.SubprocessError, OSError, ValueError) as e:
        logger.error(
            t("获取网络接口失败: %s", "Failed to get network interfaces: %s"), e
        )

    return interfaces
