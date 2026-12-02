#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
端口扫描器 - 检测开放端口和服务
"""

import concurrent.futures
import socket
from typing import Dict, Iterable, List, Optional, Tuple

from ..utils.i18n import localize_value, t
from ..utils.logger import setup_logger
from ..utils.network import validate_ipv4

logger = setup_logger(__name__)

# 常见端口及服务映射
COMMON_PORTS = {
    21: "FTP",
    22: "SSH",
    23: "Telnet",
    25: "SMTP",
    53: "DNS",
    80: "HTTP",
    110: "POP3",
    111: "RPC",
    135: "RPC",
    139: "NetBIOS",
    143: "IMAP",
    443: "HTTPS",
    445: "SMB",
    465: "SMTPS",
    514: "Syslog",
    587: "SMTP",
    636: "LDAPS",
    993: "IMAPS",
    995: "POP3S",
    1080: "SOCKS",
    1433: "MSSQL",
    1434: "MSSQL-Mon",
    1521: "Oracle",
    1723: "PPTP",
    2049: "NFS",
    2181: "ZooKeeper",
    3306: "MySQL",
    3389: "RDP",
    4443: "HTTPS-Alt",
    5432: "PostgreSQL",
    5900: "VNC",
    5901: "VNC-1",
    6379: "Redis",
    6443: "Kubernetes",
    8080: "HTTP-Proxy",
    8443: "HTTPS-Alt",
    8888: "HTTP-Alt",
    9090: "Web管理",
    9200: "Elasticsearch",
    9300: "Elasticsearch",
    10000: "Webmin",
    11211: "Memcached",
    27017: "MongoDB",
}


class PortScanner:
    """端口扫描器"""

    MAX_WORKERS_LIMIT = 1024

    def __init__(self, max_workers: int = 50, timeout: float = 0.5):
        """
        初始化端口扫描器

        Args:
            max_workers: 并发线程数
            timeout: 连接超时时间（秒）
        """
        self.max_workers = max(1, min(int(max_workers), self.MAX_WORKERS_LIMIT))
        self.timeout = max(0.05, float(timeout))

    def scan_port(self, ip: str, port: int) -> Tuple[int, bool]:
        """
        扫描单个端口

        Args:
            ip: 目标IP
            port: 目标端口

        Returns:
            Tuple[int, bool]: (端口号, 是否开放)
        """
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
                sock.settimeout(self.timeout)
                result = sock.connect_ex((ip, port))
                return port, result == 0
        except OSError as e:
            logger.debug(t("端口扫描失败 %s:%s: %s", "Port scan failed %s:%s: %s"), ip, port, e)
            return port, False

    def scan(self, ip: str, ports: Optional[List[int]] = None) -> List[int]:
        """
        扫描指定IP的端口

        Args:
            ip: 目标IP
            ports: 端口列表（默认扫描常见端口）

        Returns:
            List[int]: 开放端口列表
        """
        try:
            ip = validate_ipv4(ip)
        except ValueError as e:
            logger.debug(str(e))
            return []

        normalized_ports = self._normalize_ports(ports)
        if not normalized_ports:
            return []

        open_ports: List[int] = []

        with concurrent.futures.ThreadPoolExecutor(max_workers=self.max_workers) as executor:
            futures = {executor.submit(self.scan_port, ip, port): port for port in normalized_ports}

            for future in concurrent.futures.as_completed(futures):
                try:
                    port, is_open = future.result()
                except Exception as e:  # 单个端口失败不影响整体
                    logger.debug(t("端口扫描异常 %s: %s", "Port scan error %s: %s"), ip, e)
                    continue
                if is_open:
                    open_ports.append(port)

        return sorted(open_ports)

    def scan_many(
        self,
        ips: Iterable[str],
        ports: Optional[List[int]] = None,
        max_workers: int = 1024,
        progress: Optional[callable] = None,
    ) -> Dict[str, List[int]]:
        """
        批量扫描多个 IP 的端口

        旧实现为每台主机创建一个线程池（/24 网段全存活时最多 254×50 个线程），
        这里改为把所有 (IP, 端口) 任务放进同一线程池，线程数固定、开销可控。

        Args:
            ips: 目标 IP 集合
            ports: 端口列表（默认常见端口）
            max_workers: 整体并发线程数
            progress: 可选进度回调 progress(done, total)，节流为约 100 次

        Returns:
            Dict[str, List[int]]: IP -> 开放端口列表
        """
        targets = []
        for ip in ips:
            try:
                targets.append(validate_ipv4(ip))
            except ValueError as e:
                logger.debug(str(e))

        normalized_ports = self._normalize_ports(ports)
        results: Dict[str, List[int]] = {ip: [] for ip in targets}

        if not targets or not normalized_ports:
            return results

        tasks = [(ip, port) for ip in targets for port in normalized_ports]
        workers = max(1, min(int(max_workers), self.MAX_WORKERS_LIMIT, len(tasks)))

        with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as executor:
            futures = {
                executor.submit(self.scan_port, ip, port): (ip, port)
                for ip, port in tasks
            }

            total = len(tasks)
            completed = 0
            progress_step = max(1, total // 100)
            for future in concurrent.futures.as_completed(futures):
                ip, _ = futures[future]
                try:
                    port, is_open = future.result()
                except Exception as e:
                    logger.debug(t("端口扫描异常 %s: %s", "Port scan error %s: %s"), ip, e)
                    continue
                if is_open:
                    results[ip].append(port)

                completed += 1
                if progress is not None and (
                    completed % progress_step == 0 or completed == total
                ):
                    progress(completed, total)

        return {ip: sorted(open_ports) for ip, open_ports in results.items()}

    def scan_batch(self, ips: List[str], ports: Optional[List[int]] = None) -> Dict[str, List[int]]:
        """
        批量扫描多个IP的端口（兼容旧接口）

        Args:
            ips: IP列表
            ports: 端口列表

        Returns:
            Dict[str, List[int]]: IP -> 开放端口列表
        """
        return self.scan_many(ips, ports, max_workers=self.max_workers)

    def get_service_name(self, port: int) -> str:
        """
        获取端口服务名称

        Args:
            port: 端口号

        Returns:
            str: 服务名称
        """
        return localize_value(COMMON_PORTS.get(port, f"Port {port}"))

    def scan_range(self, ip: str, start_port: int = 1, end_port: int = 1024) -> List[int]:
        """
        扫描端口范围

        Args:
            ip: 目标IP
            start_port: 起始端口
            end_port: 结束端口

        Returns:
            List[int]: 开放端口列表
        """
        start_port = max(1, int(start_port))
        end_port = min(65535, int(end_port))
        if start_port > end_port:
            return []
        return self.scan(ip, list(range(start_port, end_port + 1)))

    def banner_grab(self, ip: str, port: int, timeout: float = 2.0) -> str:
        """
        抓取端口Banner

        Args:
            ip: 目标IP
            port: 目标端口
            timeout: 超时时间

        Returns:
            str: Banner信息
        """
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
                sock.settimeout(timeout)
                sock.connect((ip, port))

                # 发送探测数据
                sock.send(b"HEAD / HTTP/1.0\r\n\r\n")

                # 接收响应
                banner = sock.recv(1024).decode('utf-8', errors='ignore').strip()

                return banner
        except (OSError, ValueError) as e:
            logger.debug(t("Banner 抓取失败 %s:%s: %s", "Banner grab failed %s:%s: %s"), ip, port, e)
            return ""

    @staticmethod
    def _normalize_ports(ports: Optional[List[int]]) -> List[int]:
        """
        校验并去重端口列表

        Args:
            ports: 端口列表

        Returns:
            List[int]: 合法端口（升序、去重）
        """
        if ports is None:
            return sorted(COMMON_PORTS)

        normalized = set()
        for port in ports:
            try:
                value = int(port)
            except (TypeError, ValueError):
                continue
            if 0 < value < 65536:
                normalized.add(value)

        return sorted(normalized)
