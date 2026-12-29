#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
操作系统检测器 - 通过多种方式识别操作系统
"""

import os
import re
import subprocess
from typing import Dict, List, Optional

from ..utils.i18n import t
from ..utils.logger import setup_logger
from ..utils.network import run_capture, windows_system_tool
from .mac_analyzer import MacAnalyzer

logger = setup_logger(__name__)

# 厂商 -> 操作系统推断（复用 MacAnalyzer，避免维护第二份 OUI 表）
_VENDOR_OS_MAP = {
    "Apple": "macOS/iOS",
    "VMware": "VMware Guest",
    "VirtualBox": "VirtualBox Guest",
    "QEMU/KVM": "QEMU/KVM Guest",
    "Xen": "Xen Guest",
    "Parallels": "Parallels Guest",
    "Microsoft Hyper-V": "Hyper-V Guest",
}


class OSDetector:
    """操作系统检测器"""

    def __init__(self):
        """初始化操作系统检测器"""
        self.mac_analyzer = MacAnalyzer()

    def detect(
        self,
        ip: str,
        mac: Optional[str] = None,
        ports: Optional[List[int]] = None,
        ttl: Optional[int] = None,
    ) -> Dict:
        """
        检测操作系统

        Args:
            ip: 目标IP
            mac: MAC地址
            ports: 开放端口列表
            ttl: 已知的 TTL 值（避免重复发起 ping）

        Returns:
            Dict: 操作系统信息
        """
        result = {
            'os': '未知',
            'os_version': '未知',
            'confidence': 0,
            'detection_method': [],
        }

        # 通过端口特征检测
        if ports:
            port_os = self._detect_by_ports(ports)
            if port_os:
                result['os'] = port_os
                result['confidence'] = 50
                result['detection_method'].append('port_analysis')

        # 通过TTL检测（复用调用方已获得的 TTL，避免重复 ping）
        ttl_os = self._classify_ttl(ttl) if ttl is not None else self._detect_by_ttl(ip)
        if ttl_os:
            if result['os'] == '未知':
                result['os'] = ttl_os
                result['confidence'] = 30
            result['detection_method'].append('ttl_analysis')

        # 通过MAC地址厂商推断
        if mac:
            mac_os = self._detect_by_mac(mac)
            if mac_os:
                if result['os'] == '未知':
                    result['os'] = mac_os
                    result['confidence'] = 40
                result['detection_method'].append('mac_analysis')

        return result

    def _detect_by_ports(self, ports: List[int]) -> Optional[str]:
        """
        通过端口特征检测操作系统

        Args:
            ports: 开放端口列表

        Returns:
            Optional[str]: 操作系统
        """
        # Windows特征端口
        windows_ports = {135, 139, 445, 3389}
        if any(port in ports for port in windows_ports):
            return "Windows"

        # Linux特征端口
        linux_ports = {22}
        if any(port in ports for port in linux_ports) and not any(port in ports for port in windows_ports):
            return "Linux"

        # macOS特征端口
        macos_ports = {548, 631}
        if any(port in ports for port in macos_ports):
            return "macOS"

        return None

    def _detect_by_ttl(self, ip: str) -> Optional[str]:
        """
        通过TTL值检测操作系统

        Args:
            ip: 目标IP

        Returns:
            Optional[str]: 操作系统
        """
        ttl = get_ttl(ip)
        return self._classify_ttl(ttl) if ttl is not None else None

    @staticmethod
    def _classify_ttl(ttl: int) -> Optional[str]:
        """根据 TTL 初始值推断操作系统"""
        if ttl is None:
            return None
        if ttl <= 64:
            return "Linux/macOS"
        if ttl <= 128:
            return "Windows"
        return "网络设备"

    def _detect_by_mac(self, mac: str) -> Optional[str]:
        """
        通过MAC地址厂商推断操作系统

        原先该方法内置了一份 400 条的 Apple 前缀列表，与 MacAnalyzer 的
        OUI 表重复且可能不一致；现统一复用 MacAnalyzer。

        Args:
            mac: MAC地址

        Returns:
            Optional[str]: 操作系统
        """
        if not mac:
            return None

        vendor = self.mac_analyzer.get_vendor(mac)
        return _VENDOR_OS_MAP.get(vendor)

    def get_os_icon(self, os_name: str) -> str:
        """
        获取操作系统图标

        Args:
            os_name: 操作系统名称

        Returns:
            str: 图标标识
        """
        icons = {
            "Windows": "🪟",
            "Linux": "🐧",
            "macOS": "🍎",
            "iOS": "📱",
            "Android": "🤖",
            "Router": "🌐",
            "VMware": "💻",
            "VirtualBox": "📦",
            "QEMU/KVM": "🔧",
        }

        for key, icon in icons.items():
            if key.lower() in os_name.lower():
                return icon

        return "❓"


def get_ttl(ip: str, timeout: float = 1.0, platform: Optional[str] = None) -> Optional[int]:
    """
    获取目标主机的 TTL 值

    Args:
        ip: 目标IP
        timeout: 超时时间（秒）
        platform: 平台标识（测试注入用），默认取 os.name

    Returns:
        Optional[int]: TTL 值；无法获取时返回 None
    """
    platform = platform or os.name
    try:
        if platform == 'nt':
            cmd = [windows_system_tool('ping'), '-n', '1', '-w', str(int(timeout * 1000)), ip]
        else:
            cmd = ['ping', '-c', '1', '-W', str(max(1, int(timeout))), ip]

        returncode, output = run_capture(cmd, timeout + 1)

        if returncode != 0:
            return None

        match = re.search(r'ttl[=:]\s*(\d+)', output, re.IGNORECASE)
        return int(match.group(1)) if match else None
    except (subprocess.SubprocessError, OSError, ValueError) as e:
        logger.debug(t("TTL检测失败 %s: %s", "TTL detection failed %s: %s"), ip, e)
        return None
