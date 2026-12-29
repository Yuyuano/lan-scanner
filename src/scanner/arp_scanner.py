#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
ARP扫描器 - 通过ARP协议发现设备
"""

import ipaddress
import os
import subprocess
import sys
from typing import Dict, List, Optional

from ..utils.i18n import t
from ..utils.logger import setup_logger
from ..utils.network import (
    get_arp_table,
    parse_network,
    validate_ipv4,
    which_tool,
    windows_system_tool,
)
from .ping_scanner import PingScanner

logger = setup_logger(__name__)


class ARPScanner:
    """ARP扫描器"""

    def __init__(self, max_workers: int = 64, ping_timeout: float = 1.0):
        """
        初始化ARP扫描器

        Args:
            max_workers: 探测存活主机时的并发数
            ping_timeout: 单次探测超时（秒）
        """
        self.arp_cache: Dict[str, str] = {}
        self.ping_scanner = PingScanner(max_workers=max_workers, timeout=ping_timeout)

    def get_arp_table(self) -> List[Dict[str, str]]:
        """
        获取ARP缓存表

        Returns:
            List[Dict]: ARP条目列表
        """
        return [
            {'ip': ip, 'mac': mac}
            for ip, mac in get_arp_table().items()
        ]

    def get_arp_table_map(self) -> Dict[str, str]:
        """
        获取 ARP 表映射（一次子进程调用）

        Returns:
            Dict[str, str]: IP -> MAC
        """
        return get_arp_table()

    def get_mac_by_ip(self, ip: str) -> Optional[str]:
        """
        通过IP获取MAC地址

        Args:
            ip: 目标IP

        Returns:
            Optional[str]: MAC地址
        """
        try:
            ip = validate_ipv4(ip)
        except ValueError as e:
            logger.debug(str(e))
            return None

        # 先检查缓存
        if ip in self.arp_cache:
            return self.arp_cache[ip]

        mac = get_arp_table().get(ip)
        if mac:
            self.arp_cache[ip] = mac

        return mac

    def scan(self, ip_range: str) -> List[Dict[str, str]]:
        """
        扫描网段的ARP信息

        Args:
            ip_range: IP前缀（例如: 192.168.1）或 CIDR

        Returns:
            List[Dict]: ARP条目列表
        """
        net = parse_network(ip_range)
        logger.info(t("开始 ARP 扫描: %s", "Starting ARP scan: %s"), net)

        # 先探测存活主机以填充系统 ARP 缓存（并发数受控）
        hosts = [str(ip) for ip in net.hosts()]
        self.ping_scanner.scan_hosts(hosts)

        # 获取ARP表并按网段过滤（旧实现用 startswith 过滤，
        # 会把 192.168.10.x 误判为 192.168.1.x）
        arp_entries = self.get_arp_table()
        filtered_entries = [
            entry for entry in arp_entries
            if ipaddress.IPv4Address(entry['ip']) in net
        ]

        logger.info(t("ARP 扫描完成: 发现 %d 个条目", "ARP scan complete: %d entries found"),
                    len(filtered_entries))
        return filtered_entries

    def refresh_cache(self, allow_system_flush: bool = False) -> bool:
        """
        刷新ARP缓存

        默认**只清理进程内缓存**。``netsh ... delete arpcache`` /
        ``ip neigh flush all`` / ``arp -d -a`` 属于系统级破坏性操作（会清空
        整台机器的邻居表，影响所有进程的连通性），因此必须由调用方显式
        ``allow_system_flush=True`` 才执行；本仓库当前没有任何自动调用点。

        不调用 ``sudo``，避免扫描工具隐式触发提权。

        Args:
            allow_system_flush: 是否允许刷新系统 ARP 表（默认 False）

        Returns:
            bool: 是否真正刷新了系统 ARP 表
        """
        self.arp_cache.clear()

        if not allow_system_flush:
            logger.debug(t("仅清理进程内 ARP 缓存（未请求系统级刷新）",
                           "Cleared in-process ARP cache only "
                           "(system-wide flush not requested)"))
            return False

        if os.name == 'nt':
            commands = [[windows_system_tool('netsh'), 'interface', 'ip', 'delete', 'arpcache']]
        elif sys.platform == 'darwin':
            # macOS 没有 iproute2；arp -d -a 删除整表（通常需要 root）
            arp = which_tool('arp', '/usr/sbin/arp', '/sbin/arp', '/usr/bin/arp') or 'arp'
            commands = [[arp, '-d', '-a']]
        else:
            ip_tool = which_tool('ip', '/usr/sbin/ip', '/sbin/ip', '/usr/bin/ip')
            arp = which_tool('arp', '/usr/sbin/arp', '/sbin/arp', '/usr/bin/arp') or 'arp'
            commands = []
            if ip_tool:
                commands.append([ip_tool, 'neigh', 'flush', 'all'])
            commands.append([arp, '-d', '-a'])

        refreshed = False
        for cmd in commands:
            try:
                result = subprocess.run(
                    cmd,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    timeout=10,
                )
                if result.returncode == 0:
                    refreshed = True
                    break
            except (subprocess.SubprocessError, OSError) as e:
                logger.debug(t("刷新 ARP 缓存失败（忽略）: %s",
                               "Failed to refresh ARP cache (ignored): %s"), e)

        if refreshed:
            logger.info(t("系统 ARP 缓存已刷新", "System ARP cache refreshed"))
        else:
            logger.debug(t("无权限刷新系统 ARP 缓存，仅清理进程内缓存",
                           "No permission to refresh the system ARP cache; "
                           "cleared in-process cache only"))
        return refreshed

    def get_arp_stats(self) -> Dict[str, int]:
        """
        获取ARP统计信息

        Returns:
            Dict: 统计信息
        """
        arp_entries = self.get_arp_table()

        return {
            'total': len(arp_entries),
            'unique_macs': len({entry['mac'] for entry in arp_entries}),
        }
