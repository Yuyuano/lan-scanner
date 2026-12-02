#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""前后对比基准（同一脚本在旧版/新版源码目录下分别运行）"""

import json
import os
import socket
import sys
import tempfile
import threading
from pathlib import Path
import time
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.scanner.ping_scanner import PingScanner
from src.scanner.port_scanner import PortScanner
from src.scanner.network_scanner import NetworkScanner
from src.analyzer.mac_analyzer import MacAnalyzer
from src.utils.export import Exporter

RESULT = {}


class FakeResult:
    returncode = 0

    def __init__(self, stdout=''):
        self.stdout = stdout
        self.stderr = ''


def mac_for(ip):
    last = int(ip.split('.')[-1])
    return 'aa:bb:cc:00:00:%02x' % last


# ---------- A. /24 扫描中的 ARP 子进程调用 ----------
def bench_arp_calls():
    arp_calls = {'n': 0}
    ips = ['192.168.1.%d' % i for i in range(1, 255)]

    def fake_run(cmd, *args, **kwargs):
        if cmd and str(cmd[0]).lower() == 'arp':
            arp_calls['n'] += 1
            time.sleep(0.005)  # 模拟一次进程创建开销（Windows 约 5~15ms）
            if len(cmd) >= 3:
                ip = cmd[2]
                return FakeResult('  %s           %s     动态\n' % (ip, mac_for(ip).replace(':', '-')))
            return FakeResult('\n'.join('  %s           %s     动态' % (ip, mac_for(ip)) for ip in ips))
        return FakeResult()

    with patch('subprocess.run', side_effect=fake_run), \
         patch.object(PingScanner, 'ping', return_value=True), \
         patch('socket.gethostbyaddr', return_value=('host', [], [])):
        scanner = NetworkScanner(max_workers=100, timeout=0.2, scan_ports=False)
        start = time.perf_counter()
        devices = scanner.scan_network('192.168.1.0/24')
        elapsed = time.perf_counter() - start

    RESULT['arp'] = {
        'subprocess_calls': arp_calls['n'],
        'devices': len(devices),
        'seconds': round(elapsed, 3),
    }


# ---------- B. 端口扫描：线程模型与耗时 ----------
def bench_port_scan():
    hosts = ['192.168.1.%d' % i for i in range(1, 41)]
    ports = [21, 22, 23, 80, 135, 139, 443, 445, 1433, 3306, 3389, 5900,
             6379, 8080, 8443, 8888, 9090, 10000, 27017, 5432, 25, 53, 110, 143]

    def fake_scan_port(self, ip, port):
        time.sleep(0.2)  # 模拟一次连接超时
        return port, port == 80

    peak = {'n': 0}
    stop = threading.Event()

    def sampler():
        while not stop.is_set():
            peak['n'] = max(peak['n'], threading.active_count())
            time.sleep(0.001)

    thread = threading.Thread(target=sampler, daemon=True)
    thread.start()

    with patch.object(PortScanner, 'scan_port', fake_scan_port):
        start = time.perf_counter()
        if hasattr(PortScanner, 'scan_many'):
            scanner = PortScanner(timeout=0.2)
            result = scanner.scan_many(hosts, ports)
            mode = 'batch-single-pool'
        else:
            def scan_host(ip):
                return PortScanner(max_workers=100, timeout=0.2).scan(ip, ports)

            with ThreadPoolExecutor(max_workers=40) as executor:
                list(executor.map(scan_host, hosts))
            result = {}
            mode = 'per-host-pool'

        elapsed = time.perf_counter() - start

    stop.set()
    thread.join(timeout=1)

    RESULT['ports'] = {
        'mode': mode,
        'hosts': len(hosts),
        'ports': len(ports),
        'peak_threads': peak['n'],
        'seconds': round(elapsed, 3),
    }


# ---------- C. MAC 厂商查询吞吐（未命中场景） ----------
def bench_mac_lookup():
    analyzer = MacAnalyzer()
    macs = ['02:00:00:%02x:%02x:%02x' % (i // 256, i % 256, i % 7) for i in range(4000)]

    start = time.perf_counter()
    for mac in macs:
        analyzer.get_vendor(mac)
    elapsed = time.perf_counter() - start

    RESULT['mac'] = {
        'lookups': len(macs),
        'seconds': round(elapsed, 3),
        'per_second': int(len(macs) / elapsed) if elapsed else 0,
    }


# ---------- D. HTML 导出 3000 行 ----------
def bench_html_export():
    data = [{
        'ip': '192.168.1.%d' % (i % 254 + 1),
        'mac': 'aa:bb:cc:dd:ee:%02x' % (i % 256),
        'vendor': 'Vendor-%d' % (i % 30),
        'device_type': '电脑',
        'hostname': 'host-%d.local' % i,
        'open_ports': [80, 443],
        'port_info': '80, 443',
    } for i in range(3000)]

    with tempfile.TemporaryDirectory() as tmp:
        exporter = Exporter(output_dir=tmp)
        start = time.perf_counter()
        path = exporter.to_html(data, 'report.html')
        elapsed = time.perf_counter() - start
        size = os.path.getsize(path)

    RESULT['html'] = {
        'rows': len(data),
        'seconds': round(elapsed, 3),
        'size_kb': round(size / 1024, 1),
    }


# ---------- E. 反向 DNS 阻塞（3 台主机，模拟 6 秒无响应） ----------
def bench_dns_block():
    def slow_reverse(ip):
        time.sleep(6)
        return ('host', [], [])

    kwargs = {}
    import inspect
    if 'hostname_timeout' in inspect.signature(NetworkScanner.__init__).parameters:
        kwargs['hostname_timeout'] = 1.0

    with patch('subprocess.run', return_value=FakeResult()), \
         patch.object(PingScanner, 'ping', side_effect=lambda ip: ip in ('192.168.1.1', '192.168.1.2', '192.168.1.3')), \
         patch('socket.gethostbyaddr', side_effect=slow_reverse):
        scanner = NetworkScanner(max_workers=10, timeout=0.2, scan_ports=False, **kwargs)
        start = time.perf_counter()
        devices = scanner.scan_network('192.168.1.0/29')
        elapsed = time.perf_counter() - start

    RESULT['dns'] = {
        'hosts': len(devices),
        'seconds': round(elapsed, 2),
    }


if __name__ == '__main__':
    bench_arp_calls()
    bench_port_scan()
    bench_mac_lookup()
    bench_html_export()
    bench_dns_block()
    print(json.dumps(RESULT, ensure_ascii=False, indent=2))
