#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
设备分析器 - 设备类型识别
"""

from typing import Dict, List, Optional

from ..utils.logger import setup_logger
from ..utils.mac import is_broadcast, is_multicast, normalize_mac
from .mac_analyzer import MacAnalyzer

logger = setup_logger(__name__)

# 厂商分组使用 frozenset，避免每次调用重建列表并提升查找速度
_VIRTUAL_VENDORS = frozenset({
    "VMware", "VirtualBox", "QEMU/KVM", "Xen", "Parallels", "Microsoft Hyper-V",
})
_NETWORK_VENDORS = frozenset({"TP-Link", "华硕", "网件", "D-Link", "Tenda"})
_PC_VENDORS = frozenset({"联想", "戴尔", "惠普", "微软"})
_GAME_VENDORS = frozenset({"索尼PlayStation", "微软Xbox", "任天堂"})
_PRINTER_VENDORS = frozenset({"爱普生"})
_CAMERA_VENDORS = frozenset({"海康威视"})
_BOARD_VENDORS = frozenset({"树莓派"})


class DeviceAnalyzer:
    """设备分析器"""

    def __init__(self):
        """初始化设备分析器"""
        self.mac_analyzer = MacAnalyzer()

    def get_type(self, vendor: str, mac: Optional[str] = None, ip: Optional[str] = None) -> str:
        """
        获取设备类型

        注意：旧实现中 vendor 未知会直接返回“未知设备”，导致后续基于 IP/MAC
        的补充判断永远不会执行（例如网关无法识别为路由器）；现改为逐级回退。

        Args:
            vendor: 厂商名称
            mac: MAC地址
            ip: IP地址

        Returns:
            str: 设备类型
        """
        device_type = self._classify_by_vendor(vendor) if vendor else "未知设备"

        # 根据IP特征进一步判断
        if device_type == "未知设备" and ip:
            device_type = self._classify_by_ip(ip)

        # 根据MAC特征进一步判断
        if device_type == "未知设备" and mac:
            device_type = self._classify_by_mac(mac)

        return device_type

    def _classify_by_vendor(self, vendor: str) -> str:
        """
        根据厂商分类设备

        Args:
            vendor: 厂商名称

        Returns:
            str: 设备类型
        """
        if not vendor or vendor == "未知":
            return "未知设备"

        if vendor in _VIRTUAL_VENDORS:
            return "虚拟机/容器"
        if vendor in _NETWORK_VENDORS:
            return "网络设备/路由器"
        if vendor == "华为":
            return "华为设备"
        if vendor == "小米":
            return "小米设备"
        if vendor == "Apple":
            return "Apple设备"
        if vendor in _PC_VENDORS:
            return "电脑"
        if vendor == "三星":
            return "三星设备"
        if vendor in _GAME_VENDORS:
            return "游戏主机"
        if vendor in _CAMERA_VENDORS:
            return "摄像头"
        if vendor in _PRINTER_VENDORS:
            return "打印机"
        if vendor in _BOARD_VENDORS:
            return "开发板/嵌入式"
        if vendor.startswith("本地管理"):
            return "随机MAC设备"

        return "未知设备"

    def _classify_by_ip(self, ip: str) -> str:
        """
        根据IP地址特征分类设备

        Args:
            ip: IP地址

        Returns:
            str: 设备类型
        """
        # 保留地址优先判断（127.0.0.1 也以 .1 结尾，不能被误判为网关）
        if ip.startswith('127.'):
            return "本机"

        # 网关地址通常是路由器
        if ip.endswith('.1') or ip.endswith('.254'):
            return "网关/路由器"

        return "未知设备"

    def _classify_by_mac(self, mac: str) -> str:
        """
        根据MAC地址特征分类设备

        Args:
            mac: MAC地址

        Returns:
            str: 设备类型
        """
        normalized = normalize_mac(mac)
        if not normalized:
            return "未知设备"

        # 检查是否是虚拟机
        if self.mac_analyzer.is_virtual(normalized):
            return "虚拟机/容器"

        # 检查是否是广播地址
        if is_broadcast(normalized):
            return "广播"

        # 检查是否是多播地址（第一个字节最低位为 1）
        if is_multicast(normalized):
            return "多播"

        # 随机 MAC（本地管理地址）
        if self.mac_analyzer.is_random_mac(normalized):
            return "随机MAC设备"

        return "未知设备"

    def get_device_info(self, ip: str, mac: str, vendor: str, open_ports: List[int]) -> Dict:
        """
        获取设备详细信息

        Args:
            ip: IP地址
            mac: MAC地址
            vendor: 厂商
            open_ports: 开放端口列表

        Returns:
            Dict: 设备信息
        """
        device_type = self.get_type(vendor, mac, ip)

        # 根据开放端口推断服务
        services = self._identify_services(open_ports)

        # 推断操作系统
        os_guess = self._guess_os(mac, vendor, open_ports)

        return {
            'ip': ip,
            'mac': mac,
            'vendor': vendor,
            'device_type': device_type,
            'services': services,
            'os_guess': os_guess,
            'open_ports': open_ports,
        }

    def _identify_services(self, ports: List[int]) -> List[str]:
        """
        识别端口服务

        Args:
            ports: 端口列表

        Returns:
            List[str]: 服务列表
        """
        service_map = {
            21: "FTP",
            22: "SSH",
            23: "Telnet",
            25: "SMTP",
            53: "DNS",
            80: "HTTP",
            110: "POP3",
            135: "RPC",
            139: "NetBIOS",
            143: "IMAP",
            443: "HTTPS",
            445: "SMB",
            993: "IMAPS",
            995: "POP3S",
            1433: "MSSQL",
            1521: "Oracle",
            3306: "MySQL",
            3389: "RDP",
            5432: "PostgreSQL",
            5900: "VNC",
            6379: "Redis",
            8080: "HTTP-Proxy",
            8443: "HTTPS-Alt",
            9090: "Web管理",
            27017: "MongoDB",
        }

        return [service_map[port] for port in ports if port in service_map]

    def _guess_os(self, mac: str, vendor: str, ports: List[int]) -> str:
        """
        推断操作系统

        Args:
            mac: MAC地址
            vendor: 厂商
            ports: 端口列表

        Returns:
            str: 操作系统猜测
        """
        # Apple设备
        if vendor == "Apple":
            return "macOS/iOS"

        # Windows特征端口
        if 135 in ports or 139 in ports or 445 in ports or 3389 in ports:
            return "Windows"

        # Linux特征端口
        if 22 in ports and 135 not in ports:
            return "Linux"

        # 路由器
        if vendor in _NETWORK_VENDORS:
            return "Router OS"

        # 虚拟机
        if self.mac_analyzer.is_virtual(mac):
            return "Virtual Machine"

        return "未知"

    def classify_devices(self, devices: List[Dict]) -> Dict[str, List[Dict]]:
        """
        对设备进行分类

        Args:
            devices: 设备列表

        Returns:
            Dict: 分类后的设备
        """
        classified: Dict[str, List[Dict]] = {}

        for device in devices:
            device_type = device.get('device_type', '未知设备')
            classified.setdefault(device_type, []).append(device)

        return classified

    def get_statistics(self, devices: List[Dict]) -> Dict:
        """
        获取设备统计信息

        Args:
            devices: 设备列表

        Returns:
            Dict: 统计信息
        """
        stats = {
            'total': len(devices),
            'by_type': {},
            'by_vendor': {},
        }

        for device in devices:
            # 按类型统计
            device_type = device.get('device_type', '未知设备')
            stats['by_type'][device_type] = stats['by_type'].get(device_type, 0) + 1

            # 按厂商统计
            vendor = device.get('vendor', '未知')
            stats['by_vendor'][vendor] = stats['by_vendor'].get(vendor, 0) + 1

        return stats
