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
import shutil
import socket
import subprocess
import sys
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

# 端口合法取值上限（IPv4 TCP/UDP 端口号 1-65535）
MAX_PORT_VALUE = 65535

# 单次扫描允许的端口数量上限（等同全部端口，仅作误输入的兜底保护）
MAX_PORT_COUNT = 65535

# 端口表达式分隔符：逗号 / 分号 / 空白
_PORT_SPLIT_RE = re.compile(r'[,;\s]+')
# 端口范围写法：8000-8100（允许两侧空白）
_PORT_RANGE_RE = re.compile(r'^(\d{1,5})\s*-\s*(\d{1,5})$')

# 多网段输入分隔符：逗号 / 分号 / 空白 / 换行
_NETWORK_SPLIT_RE = re.compile(r'[,;，；\s]+')

# 一次多网段扫描允许的不同网段数量上限。每个网段最多 /16（65536 地址），
# 段数不设上限会让任务总量与内存失去控制；256 段对局域网勘探已绰绰有余。
MAX_NETWORKS_PER_SCAN = 256

# 一次多网段扫描允许展开的地址总数上限（4 个 /16）。多网段是合并成一个
# 任务池同时扫描的，地址总量决定内存与耗时，必须有一道总体闸门。
MAX_TOTAL_HOSTS_PER_SCAN = 262144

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


def which_tool(name: str, *preferred: str) -> Optional[str]:
    """
    定位外部命令，优先使用平台固定路径

    macOS ``.app`` 与 Linux AppImage 从桌面启动时 PATH 往往只有 ``/usr/bin``，
    ``/sbin/ping``、``/usr/sbin/route`` 之类的工具可能找不到。这里先检查
    固定路径，再回退到 PATH。

    Args:
        name: 命令名（用于回退查找）
        preferred: 优先尝试的绝对路径

    Returns:
        Optional[str]: 可执行文件路径；找不到返回 None
    """
    for candidate in preferred:
        if os.path.isfile(candidate) and os.access(candidate, os.X_OK):
            return candidate
    return shutil.which(name)


# ping 常见位置：macOS 在 /sbin，Linux 发行版多在 /bin 或 /usr/bin
_PING_PATHS = ('/sbin/ping', '/usr/sbin/ping', '/bin/ping', '/usr/bin/ping')
# arp / route / traceroute 在 BSD 系通常位于 /usr/sbin
_BSD_TOOL_PATHS = {
    'arp': ('/usr/sbin/arp', '/sbin/arp', '/usr/bin/arp'),
    'route': ('/sbin/route', '/usr/sbin/route'),
    'traceroute': ('/usr/sbin/traceroute', '/usr/bin/traceroute', '/bin/traceroute'),
}


def build_ping_command(ip: str, timeout: float) -> List[str]:
    """
    构造跨平台 ping 命令

    参数差异集中在两处：
    - Windows 使用 ``-n``（次数）/ ``-w``（毫秒超时）；
    - Linux iputils 的 ``-W`` 单位是秒，macOS / BSD 的 ``-W`` 单位是毫秒。
    同时使用 ``-n`` 避免反向解析拖慢批量扫描。

    Args:
        ip: 已校验的目标 IPv4 地址
        timeout: 超时时间（秒）

    Returns:
        List[str]: 可直接交给 subprocess 的命令参数
    """
    if os.name == 'nt':
        return ['ping', '-n', '1', '-w', str(max(1, int(timeout * 1000))), ip]

    ping = which_tool('ping', *_PING_PATHS) or 'ping'
    if sys.platform == 'darwin':
        return [ping, '-n', '-c', '1', '-W', str(max(1, int(timeout * 1000))), ip]

    return [ping, '-n', '-c', '1', '-W', str(max(1, int(timeout))), ip]


def _netmask_to_prefix(mask: str) -> Optional[int]:
    """
    把子网掩码（点分十进制或 ``0xffffff00``）转换为前缀长度

    Args:
        mask: netmask 文本

    Returns:
        Optional[int]: 前缀长度；非法返回 None
    """
    try:
        if mask.lower().startswith('0x'):
            bits = int(mask, 16)
            if bits < 0 or bits > 0xFFFFFFFF:
                return None
            return bin(bits).count('1')
        return ipaddress.IPv4Network(f'0.0.0.0/{mask}').prefixlen
    except (ValueError, TypeError):
        return None


# ifconfig 的 inet 行：macOS 用 netmask 0xffffff00，Linux 用 255.255.255.0，
# 部分实现直接给 CIDR（inet 192.168.1.5/24）
_IFCONFIG_INET_RE = re.compile(
    r'inet\s+(?:addr:)?(\d{1,3}(?:\.\d{1,3}){3})'
    r'(?:/(\d{1,2}))?'
    r'(?:\s+netmask\s+(0x[0-9a-fA-F]+|\d{1,3}(?:\.\d{1,3}){3}))?'
)


def _networks_from_ifconfig(output: str) -> List[str]:
    """
    从 ifconfig 输出解析 IPv4 网段（Linux / macOS 通用）

    Args:
        output: ifconfig 文本

    Returns:
        List[str]: CIDR 网段列表（按出现顺序，未去重）
    """
    networks: List[str] = []
    for line in output.splitlines():
        match = _IFCONFIG_INET_RE.search(line)
        if not match:
            continue
        ip, cidr, netmask = match.groups()
        if ip.startswith('127.'):
            continue
        if cidr:
            prefix = int(cidr)
        elif netmask:
            prefix = _netmask_to_prefix(netmask)
        else:
            prefix = None
        if prefix is not None and 0 < prefix <= 32:
            networks.append(f'{ip}/{prefix}')
    return networks


def gateway_from_netstat(output: str) -> Optional[str]:
    """
    从 ``netstat -rn`` 输出解析默认网关

    兼容 Windows / Linux 的 ``0.0.0.0`` 行与 macOS 的 ``default`` 行。

    Args:
        output: netstat 文本

    Returns:
        Optional[str]: 网关 IPv4；没有默认路由返回 None
    """
    for line in output.splitlines():
        parts = line.split()
        if len(parts) < 2:
            continue
        if parts[0] not in ('0.0.0.0', 'default'):
            continue
        # Windows 的 netstat -rn 行是 “目的地址 掩码 网关 ...”：
        # 0.0.0.0 0.0.0.0 192.168.1.1 ...，网关在第 3 列；
        # Linux / macOS 的 default / 0.0.0.0 行网关在第 2 列。
        candidate = parts[1]
        if candidate == '0.0.0.0' and len(parts) >= 3:
            candidate = parts[2]
        try:
            gateway = validate_ipv4(candidate)
        except ValueError:
            continue
        if gateway != '0.0.0.0':
            return gateway
    return None


def _gateway_windows(timeout: float) -> Optional[str]:
    """Windows：netstat -rn 的 0.0.0.0 行"""
    _, output = run_capture(['netstat', '-rn'], timeout)
    return gateway_from_netstat(output)


def _gateway_darwin(timeout: float) -> Optional[str]:
    """macOS：route -n get default，回退 netstat -rn"""
    route = which_tool('route', *_BSD_TOOL_PATHS['route'])
    if route:
        try:
            _, output = run_capture([route, '-n', 'get', 'default'], timeout)
            match = re.search(
                r'gateway:\s*(\d{1,3}(?:\.\d{1,3}){3})', output
            )
            if match:
                return validate_ipv4(match.group(1))
        except (subprocess.SubprocessError, OSError):
            pass

    netstat = which_tool('netstat', '/usr/sbin/netstat', '/usr/bin/netstat')
    if netstat:
        _, output = run_capture([netstat, '-rn'], timeout)
        return gateway_from_netstat(output)
    return None


def _gateway_linux(timeout: float) -> Optional[str]:
    """Linux：ip route，回退 route -n / netstat -rn（精简系统可能没有 ip）"""
    ip_tool = which_tool('ip', '/usr/sbin/ip', '/sbin/ip', '/usr/bin/ip')
    if ip_tool:
        try:
            _, output = run_capture([ip_tool, 'route', 'show', 'default'], timeout)
            match = re.search(r'default\s+via\s+(\d{1,3}(?:\.\d{1,3}){3})', output)
            if match:
                return validate_ipv4(match.group(1))
        except (subprocess.SubprocessError, OSError):
            pass

    for name, preferred in (
        ('route', ('/sbin/route', '/usr/sbin/route')),
        ('netstat', ('/bin/netstat', '/usr/bin/netstat')),
    ):
        tool = which_tool(name, *preferred)
        if not tool:
            continue
        try:
            _, output = run_capture([tool, '-rn' if name == 'netstat' else '-n'], timeout)
            gateway = gateway_from_netstat(output)
            if gateway:
                return gateway
        except (subprocess.SubprocessError, OSError):
            continue
    return None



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


def _expand_port_chunks(chunks: List[str], strict: bool) -> set:
    """
    把端口文本片段展开为端口集合

    Args:
        chunks: 已按分隔符切开的片段（如 ``['22', '8000-8100']``）
        strict: True 时非法片段抛 :class:`ValueError`；False 时静默丢弃

    Returns:
        set: 端口集合（可能为空）

    Raises:
        ValueError: strict 模式下表达式非法或端口越界
    """
    ports: set = set()

    for chunk in chunks:
        match = _PORT_RANGE_RE.match(chunk)
        if match:
            start, end = int(match.group(1)), int(match.group(2))
            if start > end:
                if not strict:
                    continue
                raise ValueError(
                    t("端口范围非法: {chunk}（起始端口不能大于结束端口）",
                      "Invalid port range: {chunk} (start must not exceed end)", chunk=chunk)
                )
            candidates = set(range(start, end + 1))
        elif chunk.isdigit():
            candidates = {int(chunk)}
        else:
            if strict:
                raise ValueError(
                    t("端口格式非法: {chunk}", "Invalid port format: {chunk}", chunk=chunk)
                )
            continue

        invalid = [p for p in candidates if not 0 < p <= MAX_PORT_VALUE]
        if invalid:
            if strict:
                raise ValueError(
                    t("端口超出范围: {value}（有效范围 1-{max_port}）",
                      "Port out of range: {value} (valid 1-{max_port})",
                      value=min(invalid), max_port=MAX_PORT_VALUE)
                )
            candidates = {p for p in candidates if 0 < p <= MAX_PORT_VALUE}

        ports.update(candidates)

    return ports


def _split_port_chunks(value: Union[str, Iterable[object]]) -> List[str]:
    """
    把端口输入统一切分为文本片段

    列表元素可以是整数（``22``）、字符串（``"22,80"`` / ``"8000-8100"``）
    或二元组（``(8080, 8090)`` 表示范围）。

    Args:
        value: 端口表达式

    Returns:
        List[str]: 非空片段列表
    """
    chunks: List[str] = []

    if isinstance(value, str):
        return [part for part in _PORT_SPLIT_RE.split(value.strip()) if part]

    if isinstance(value, (list, tuple, set, frozenset)):
        for item in value:
            if isinstance(item, bool) or item is None:
                continue
            if isinstance(item, (list, tuple)) and len(item) == 2:
                chunks.append(f"{item[0]}-{item[1]}")
            elif isinstance(item, str):
                chunks.extend(part for part in _PORT_SPLIT_RE.split(item.strip()) if part)
            else:
                chunks.append(str(item))
        return chunks

    text = str(value).strip()
    return [part for part in _PORT_SPLIT_RE.split(text) if part]


def parse_port_spec(value: Union[str, Iterable[object], None], default: Optional[List[int]] = None) -> List[int]:
    """
    严格解析端口表达式为去重升序的端口列表（面向用户输入）

    支持同时指定多个端口，以下写法可自由混用::

        "22,80,443"               逗号 / 分号 / 空白分隔
        "8000-8100"               范围（含两端）
        "22 80 8080-8090"         空白分隔 + 范围
        [22, "80", (8080, 8090)]  调用方直接传入列表

    Args:
        value: 端口表达式（字符串、可迭代对象或 None）
        default: ``value`` 为空时返回的端口列表；None 表示返回空列表

    Returns:
        List[int]: 合法端口（升序、去重）

    Raises:
        ValueError: 表达式非法、端口越界或端口数量超过 MAX_PORT_COUNT
    """
    if value is None:
        return list(default) if default else []

    chunks = _split_port_chunks(value)
    if not chunks:
        return list(default) if default else []

    ports = _expand_port_chunks(chunks, strict=True)

    if len(ports) > MAX_PORT_COUNT:
        raise ValueError(
            t("端口数量过多: {count}（最多 {max_ports} 个）",
              "Too many ports: {count} (at most {max_ports})",
              count=len(ports), max_ports=MAX_PORT_COUNT)
        )

    return sorted(ports)


def sanitize_ports(value: Union[str, Iterable[object], None]) -> List[int]:
    """
    宽松解析端口表达式（供扫描器内部复用）

    与 :func:`parse_port_spec` 语法一致，但非法片段（``0``、``70000``、``abc``）
    静默丢弃而不抛异常：配置文件与旧接口可能带入脏数据，端口扫描不应因此中断。
    ``None`` 与空输入都返回空列表（由调用方决定默认端口集）。

    Args:
        value: 端口表达式

    Returns:
        List[int]: 合法端口（升序、去重）
    """
    if value is None:
        return []
    return sorted(_expand_port_chunks(_split_port_chunks(value), strict=False))


def split_network_tokens(value: Union[str, Iterable[str], None]) -> List[str]:
    """
    把多网段输入切分为原始网段文本片段（不做合法性校验）

    分隔符支持逗号（含中文逗号）、分号、空白与换行；列表元素自身也可以
    再包含分隔符，便于 CLI ``--network a,b`` 与 TUI 输入框共用一套语法。

    Args:
        value: 网段表达式（字符串、可迭代对象或 None）

    Returns:
        List[str]: 非空片段（保持输入顺序，未去重、未规范化）
    """
    if value is None:
        return []

    items: List[str] = []
    if isinstance(value, str):
        items.append(value)
    elif isinstance(value, (list, tuple, set, frozenset)):
        items.extend(str(item) for item in value if item is not None)
    else:
        items.append(str(value))

    tokens: List[str] = []
    for item in items:
        tokens.extend(part for part in _NETWORK_SPLIT_RE.split(item.strip()) if part)
    return tokens


def parse_networks(
    value: Union[str, Iterable[str], None],
    allow_large: bool = False,
) -> List[str]:
    """
    解析多网段输入为网段表达式列表（多网段并发扫描的入口）

    分隔符支持逗号、分号、空白与换行，可混用 CIDR / 简写 / 单 IP::

        "192.168.1.0/24,10.0.0.0/24"
        "192.168.1 172.16.0.0/16"
        ["192.168.1.0/24", "10.3.0.0/16"]

    Args:
        value: 网段表达式（字符串或列表）；None / 空输入返回空列表
        allow_large: 是否允许超过 MAX_HOSTS_PER_NETWORK 的大网段

    Returns:
        List[str]: 规范化后的网段列表（保持输入顺序并去重）

    Raises:
        ValueError: 任一段表达式非法或超出数量上限
    """
    if value is None:
        return []

    chunks = split_network_tokens(value)

    networks: List[str] = []
    seen = set()
    for chunk in chunks:
        net = parse_network(chunk, allow_large=allow_large)
        text = str(net)
        if text not in seen:
            seen.add(text)
            networks.append(text)

    if len(networks) > MAX_NETWORKS_PER_SCAN:
        raise ValueError(
            t("网段数量过多: {count}（最多 {max_networks} 个）",
              "Too many networks: {count} (at most {max_networks})",
              count=len(networks), max_networks=MAX_NETWORKS_PER_SCAN)
        )

    return networks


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
    获取默认网关（Windows / Linux / macOS）

    Args:
        timeout: 命令超时时间

    Returns:
        str: 网关IP；未找到返回“未知”
    """
    try:
        if os.name == 'nt':  # Windows
            gateway = _gateway_windows(timeout)
        elif sys.platform == 'darwin':  # macOS
            gateway = _gateway_darwin(timeout)
        else:  # Linux
            gateway = _gateway_linux(timeout)
        if gateway:
            return gateway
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


def _networks_windows(timeout: float) -> List[str]:
    """从 ipconfig 输出解析网段（地址行 + 掩码行成对出现）"""
    networks: List[str] = []
    _, output = run_capture(['ipconfig'], timeout)
    pending_ip: Optional[str] = None
    for line in output.splitlines():
        for addr in IPV4_RE.findall(line):
            if _is_netmask(addr):
                if pending_ip:
                    prefix_len = ipaddress.IPv4Network(f'0.0.0.0/{addr}').prefixlen
                    networks.append(f'{pending_ip}/{prefix_len}')
                    pending_ip = None
            elif _is_usable_host_ip(addr):
                pending_ip = addr
    return networks


def _networks_linux(timeout: float) -> List[str]:
    """Linux：优先 ip -4 addr，精简系统回退 ifconfig"""
    ip_tool = which_tool('ip', '/usr/sbin/ip', '/sbin/ip', '/usr/bin/ip')
    if ip_tool:
        try:
            _, output = run_capture([ip_tool, '-4', 'addr', 'show'], timeout)
            networks = [
                f'{match.group(1)}/{match.group(2)}'
                for match in re.finditer(
                    r'inet\s+(\d{1,3}(?:\.\d{1,3}){3})/(\d{1,2})', output
                )
                if not match.group(1).startswith('127.')
            ]
            if networks:
                return networks
        except (subprocess.SubprocessError, OSError):
            pass

    ifconfig = which_tool(
        'ifconfig', '/sbin/ifconfig', '/usr/sbin/ifconfig', '/usr/bin/ifconfig'
    )
    if ifconfig:
        _, output = run_capture([ifconfig, '-a'], timeout)
        return _networks_from_ifconfig(output)
    return []


def _networks_darwin(timeout: float) -> List[str]:
    """macOS：ifconfig（没有 iproute2）"""
    ifconfig = which_tool(
        'ifconfig', '/sbin/ifconfig', '/usr/sbin/ifconfig', '/usr/bin/ifconfig'
    )
    if not ifconfig:
        return []
    _, output = run_capture([ifconfig, '-a'], timeout)
    return _networks_from_ifconfig(output)


def get_networks(refresh: bool = False) -> List[str]:
    """
    获取本地所有网段（结果缓存，避免重复调用 ipconfig/ip/ifconfig）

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
            networks = _networks_windows(10)
        elif sys.platform == 'darwin':  # macOS
            networks = _networks_darwin(10)
        else:  # Linux
            networks = _networks_linux(10)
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
    if os.name == 'nt':
        commands = [['arp', '-a']]
    elif sys.platform == 'darwin':
        # macOS 自带 /usr/sbin/arp（没有 iproute2）
        arp = which_tool('arp', *_BSD_TOOL_PATHS['arp']) or 'arp'
        commands = [[arp, '-an']]
    else:
        # Linux：优先 ip neigh（net-tools 可能未安装），回退 arp -an
        ip_tool = which_tool('ip', '/usr/sbin/ip', '/sbin/ip', '/usr/bin/ip')
        arp = which_tool('arp', '/usr/sbin/arp', '/sbin/arp', '/usr/bin/arp') or 'arp'
        commands = []
        if ip_tool:
            commands.append([ip_tool, 'neigh', 'show'])
        commands.append([arp, '-an'])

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
        cmd = build_ping_command(ip, timeout)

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
            traceroute = which_tool(
                'traceroute', *_BSD_TOOL_PATHS['traceroute']
            ) or 'traceroute'
            _, output = run_capture([traceroute, '-m', str(max_hops), '-w', '2', ip], 60)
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


def _interfaces_from_ip_addr(output: str) -> List[dict]:
    """解析 ``ip -4 addr show`` 输出"""
    interfaces: List[dict] = []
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
    return interfaces


def _interfaces_from_ifconfig(output: str) -> List[dict]:
    """解析 ifconfig 输出（Linux / macOS 通用）"""
    interfaces: List[dict] = []
    current: Optional[dict] = None
    for line in output.splitlines():
        header = re.match(r'^([A-Za-z0-9_.\-]+):\s+flags=', line)
        if header:
            current = {'name': header.group(1), 'ip': None, 'cidr': None}
            continue
        match = _IFCONFIG_INET_RE.search(line)
        if not match or current is None:
            continue
        ip, cidr, netmask = match.groups()
        if cidr:
            prefix = int(cidr)
        elif netmask:
            prefix = _netmask_to_prefix(netmask)
        else:
            prefix = None
        if prefix is not None:
            interfaces.append({
                'name': current['name'],
                'ip': ip,
                'cidr': prefix,
            })
    return interfaces


def get_network_interfaces() -> List[dict]:
    """
    获取网络接口信息（Linux / macOS）

    Windows 下没有 ``ip`` / ``ifconfig`` 的统一文本输出，直接返回空列表；
    TUI 的网段发现走 :func:`get_networks`（Windows 使用 ipconfig）。

    Returns:
        List[dict]: 接口列表，元素形如 ``{'name', 'ip', 'cidr'}``
    """
    if os.name == 'nt':
        return []

    try:
        if sys.platform == 'darwin':
            ifconfig = which_tool(
                'ifconfig', '/sbin/ifconfig', '/usr/sbin/ifconfig', '/usr/bin/ifconfig'
            )
            if ifconfig:
                _, output = run_capture([ifconfig, '-a'], 10)
                return _interfaces_from_ifconfig(output)
            return []

        ip_tool = which_tool('ip', '/usr/sbin/ip', '/sbin/ip', '/usr/bin/ip')
        if ip_tool:
            _, output = run_capture([ip_tool, '-4', 'addr', 'show'], 10)
            interfaces = _interfaces_from_ip_addr(output)
            if interfaces:
                return interfaces

        ifconfig = which_tool(
            'ifconfig', '/sbin/ifconfig', '/usr/sbin/ifconfig', '/usr/bin/ifconfig'
        )
        if ifconfig:
            _, output = run_capture([ifconfig, '-a'], 10)
            return _interfaces_from_ifconfig(output)
    except (subprocess.SubprocessError, OSError, ValueError) as e:
        logger.error(
            t("获取网络接口失败: %s", "Failed to get network interfaces: %s"), e
        )

    return []
