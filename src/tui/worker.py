#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""TUI 后台编排：环境信息收集、扫描线程执行、进度阶段定义"""

import socket
from typing import Dict, List, Optional, Sequence, Set

from ..scanner import NetworkScanner
from ..utils.config import load_config
from ..utils.i18n import t
from ..utils.network import get_gateway, get_local_ip, get_networks, parse_network

# 扫描阶段 -> 中英双语文案（t() 参数顺序：中文在前、英文在后）
_PHASE_LABELS = {
    'ping': ('Ping 存活检测', 'Ping sweep'),
    'arp': ('读取 ARP 表', 'Reading ARP table'),
    'ports': ('端口扫描', 'Port scan'),
    'hostname': ('主机名解析', 'Hostname lookup'),
    'analyze': ('设备分析', 'Device analysis'),
}


def phase_label(phase: str) -> str:
    """
    返回扫描阶段的本地化文案

    Args:
        phase: 阶段标识（ping / arp / ports / hostname / analyze）

    Returns:
        str: 当前语言的阶段文案；未知阶段原样返回
    """
    pair = _PHASE_LABELS.get(phase)
    return t(pair[0], pair[1]) if pair else phase


def describe_network(network: str) -> str:
    """
    生成网段显示文本，大网段附带地址数量提示

    Args:
        network: 网段表达式

    Returns:
        str: 形如 "10.3.0.0/16（大网段，65536 个地址）" 的显示文本
    """
    try:
        parse_network(network)
        return network
    except ValueError:
        try:
            full_net = parse_network(network, allow_large=True)
            return t(
                f"{network}（大网段，{full_net.num_addresses} 个地址）",
                f"{network} (large subnet, {full_net.num_addresses} addresses)",
            )
        except ValueError:
            return network


def is_large_network(network: str) -> bool:
    """
    判断是否为超过默认上限的大网段（如 /16）

    Args:
        network: 网段表达式

    Returns:
        bool: 是否为大网段（表达式非法时返回 False）
    """
    try:
        parse_network(network)
    except ValueError:
        try:
            parse_network(network, allow_large=True)
            return True
        except ValueError:
            return False
    return False


def collect_environment() -> Dict:
    """
    收集本机信息与发现的网段列表（阻塞，应在后台线程调用）

    Returns:
        Dict: local_ip / hostname / gateway / networks
    """
    return {
        'local_ip': get_local_ip(),
        'hostname': socket.gethostname(),
        'gateway': get_gateway(),
        'networks': get_networks(),
    }


def load_tui_config(config_path: Optional[str] = None) -> Dict:
    """
    加载 TUI 使用的配置

    Args:
        config_path: 配置文件路径；None 时使用内置默认值

    Returns:
        Dict: 合并默认值后的配置
    """
    return load_config(config_path)


def build_scanner(
    config: Dict,
    scan_ports: bool,
    resolve_hostnames: bool,
) -> NetworkScanner:
    """
    按当前界面开关与配置构建 NetworkScanner（每次扫描新建，开关即时生效）

    Args:
        config: load_tui_config 返回的配置
        scan_ports: 是否扫描端口
        resolve_hostnames: 是否解析主机名

    Returns:
        NetworkScanner: 扫描器实例
    """
    scanner_cfg = config.get('scanner', {})
    return NetworkScanner(
        max_workers=scanner_cfg.get('max_workers', 100),
        timeout=scanner_cfg.get('ping_timeout', 1),
        scan_ports=scan_ports,
        resolve_hostnames=resolve_hostnames,
        hostname_timeout=scanner_cfg.get('hostname_timeout', 3),
        port_timeout=scanner_cfg.get('port_timeout', 0.5),
        ports=scanner_cfg.get('common_ports'),
    )


def run_scan(
    app,
    scanner: NetworkScanner,
    networks: Sequence[str],
    force_networks: Set[str],
    on_progress: Optional[callable],
) -> Optional[List[Dict]]:
    """
    在后台线程逐网段执行扫描并按 IP 去重

    Args:
        app: LanScannerApp 实例（通过 call_from_thread 更新 UI）
        scanner: 扫描器
        networks: 待扫描网段列表
        force_networks: 其中需要强制全扫描（不降级 /24）的网段
        on_progress: 阶段进度回调 on_progress(phase, done, total)

    Returns:
        Optional[List[Dict]]: 设备列表；出错时返回 None 并已通知 UI
    """
    force_set = set(force_networks or ())
    merged: Dict[str, dict] = {}
    try:
        for net in networks:
            app.call_from_thread(app.ui_network_start, net)
            devices = scanner.scan_network(
                net,
                shrink_large=True,
                force=net in force_set,
                on_progress=on_progress,
            )
            for device in devices:
                merged.setdefault(device['ip'], device)
    except Exception as e:
        app.call_from_thread(app.ui_scan_error, str(e))
        return None
    return list(merged.values())
