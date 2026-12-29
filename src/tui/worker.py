#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""TUI 后台编排：环境信息收集、扫描线程执行、进度阶段定义"""

import socket
import threading
from typing import Dict, List, Optional, Sequence, Set

from ..scanner import NetworkScanner
from ..utils.config import load_config
from ..utils.i18n import t
from ..utils.logger import setup_logger
from ..utils.network import (
    get_gateway,
    get_local_ip,
    get_networks,
    parse_network,
    parse_port_spec,
    split_network_tokens,
)

logger = setup_logger(__name__)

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
            # 注意：不能把 f-string 当 t() 的中文参数——翻译与审计工具只识别
            # 成对字面量，插值应在 t() 的 kwargs 里完成。
            return t(
                '{network}（大网段，{count} 个地址）',
                '{network} (large subnet, {count} addresses)',
                network=network,
                count=full_net.num_addresses,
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
    ports_text: Optional[str] = None,
) -> NetworkScanner:
    """
    按当前界面开关与配置构建 NetworkScanner（每次扫描新建，开关即时生效）

    Args:
        config: load_tui_config 返回的配置
        scan_ports: 是否扫描端口
        resolve_hostnames: 是否解析主机名
        ports_text: 自定义端口表达式（如 ``22,80,8000-8100``）；
            空值表示使用配置文件的常见端口列表

    Returns:
        NetworkScanner: 扫描器实例

    Raises:
        ValueError: ``ports_text`` 非法
    """
    scanner_cfg = config.get('scanner', {})
    advanced_cfg = config.get('advanced', {}) or {}
    ports = parse_port_spec(ports_text) if (ports_text or '').strip() else scanner_cfg.get('common_ports')
    return NetworkScanner(
        max_workers=scanner_cfg.get('max_workers', 100),
        timeout=scanner_cfg.get('ping_timeout', 1),
        scan_ports=scan_ports,
        resolve_hostnames=resolve_hostnames,
        hostname_timeout=scanner_cfg.get('hostname_timeout', 3),
        port_timeout=scanner_cfg.get('port_timeout', 0.5),
        ports=ports,
        exclude_ips=config.get('network', {}).get('exclude_ips'),
        use_arp=advanced_cfg.get('use_arp', True),
        os_detection=advanced_cfg.get('os_detection', True),
        banner_grab=advanced_cfg.get('banner_grab', False),
    )


def run_scan(
    app,
    scanner: NetworkScanner,
    networks: Sequence[str],
    force_networks: Set[str],
    on_progress: Optional[callable],
    cancel_event: Optional[threading.Event] = None,
) -> Optional[List[Dict]]:
    """
    在后台线程执行多网段并发扫描

    多个网段合并为一轮扫描（共享 Ping 批次、一次 ARP 表读取、一个端口线程池
    与一批主机名解析），不再逐段串行等待。网段之间的执行并行度由
    :meth:`NetworkScanner.scan_networks` 的共享线程池保证。

    Args:
        app: LanScannerApp 实例（通过 call_from_thread 更新 UI）
        scanner: 扫描器
        networks: 待扫描网段列表
        force_networks: 其中需要强制全扫描（不降级 /24）的网段
        on_progress: 阶段进度回调 on_progress(phase, done, total)
        cancel_event: 取消令牌；置位后扫描尽快收尾并返回已发现设备

    Returns:
        Optional[List[Dict]]: 设备列表；出错时返回 None 并已通知 UI
    """
    tokens = split_network_tokens(networks)
    if not tokens:
        app.call_from_thread(
            app.ui_scan_error, t('未发现可扫描的网段', 'No network to scan')
        )
        return None

    force_set = set(force_networks or ())
    try:
        app.call_from_thread(app.ui_network_start, ', '.join(tokens))
        return scanner.scan_networks(
            tokens,
            force_networks=force_set,
            shrink_large=True,
            on_progress=on_progress,
            cancel_event=cancel_event,
        )
    except Exception as e:  # noqa: BLE001 - 后台线程必须把失败反馈到界面
        logger.exception(t('扫描失败: %s', 'Scan failed: %s'), e)
        app.call_from_thread(app.ui_scan_error, str(e))
        return None
