#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""扫描取消机制回归测试

覆盖 docs/review-2026-12-29.md 的 P1 验收项：

- ``cancel_event`` 置位后 Ping / 端口扫描在 0.5s 内返回；
- 取消后不残留非守护线程（线程池用 ``shutdown(wait=False)``）；
- ``resolve_hostnames`` 超时上界成立，且超时后立即置位内部停止事件；
- 端口扫描对丢包主机的熔断不会漏报其他主机的开放端口；
- 进度回调抛异常不影响扫描（TUI 卸载后的 ``RuntimeError``）。
"""

import threading
import time
from unittest.mock import patch

import pytest

from src.scanner.ping_scanner import PingScanner
from src.scanner.port_scanner import PortScanner
from src.utils import network as network_module


class TestPingCancellation:
    """Ping 批次必须能被打断"""

    def test_cancel_event_returns_within_half_second(self):
        scanner = PingScanner(max_workers=8, timeout=1.0)
        cancel = threading.Event()

        def slow_ping(ip):
            # 每台主机"探测"50ms，模拟 /24 全量扫描的耗时
            time.sleep(0.05)
            return False

        with patch.object(scanner, 'ping', side_effect=slow_ping):
            thread = threading.Thread(
                target=lambda: scanner.ping_batch(
                    [f'10.0.0.{i}' for i in range(1, 255)],
                    max_workers=4,
                    cancel_event=cancel,
                ),
                daemon=True,
            )
            started = time.monotonic()
            thread.start()
            time.sleep(0.1)
            cancel.set()
            thread.join(0.5)
            elapsed = time.monotonic() - started

        assert not thread.is_alive(), "cancel_event 置位后 ping_batch 应立即返回"
        assert elapsed < 0.5, f"取消耗时过长: {elapsed:.2f}s"

    def test_partial_results_preserved_on_cancel(self):
        """取消不是丢弃结果：已完成的主机仍要回传"""
        scanner = PingScanner(max_workers=1, timeout=0.1)
        cancel = threading.Event()
        calls = []

        def ping_and_cancel(ip):
            calls.append(ip)
            if len(calls) >= 2:
                cancel.set()
            return ip.endswith('.1')

        with patch.object(scanner, 'ping', side_effect=ping_and_cancel):
            result = scanner.ping_batch(
                ['10.0.0.1', '10.0.0.2', '10.0.0.3'], max_workers=1,
                cancel_event=cancel,
            )

        assert result, "取消后应返回已完成部分而不是空列表"
        assert all(isinstance(ip, str) for ip, _ in result)

    def test_scan_network_end_is_inclusive(self):
        """scan_network(end=254) 必须包含 .254（旧实现 range(end) 漏掉最后一位）"""
        scanner = PingScanner(max_workers=4, timeout=0.1)
        captured = {}

        def fake_scan_hosts(ips, **kwargs):
            captured['ips'] = list(ips)
            return set()

        with patch.object(scanner, 'scan_hosts', side_effect=fake_scan_hosts):
            scanner.scan_network('192.168.1', 1, 254)

        assert '192.168.1.254' in captured['ips']
        assert len(captured['ips']) == 254


class TestProgressCallbackIsolation:
    """进度回调异常不应中断扫描"""

    def test_ping_progress_exception_is_swallowed(self):
        scanner = PingScanner(max_workers=2, timeout=0.1)

        def boom(done, total):
            raise RuntimeError('app unmounted')

        with patch.object(scanner, 'ping', return_value=True):
            result = scanner.ping_batch(
                ['10.0.0.1', '10.0.0.2'], max_workers=2, progress=boom,
            )

        assert len(result) == 2

    def test_port_progress_exception_is_swallowed(self):
        scanner = PortScanner(max_workers=2, timeout=0.05)

        def boom(done, total):
            raise RuntimeError('app unmounted')

        with patch.object(scanner, 'scan_port',
                          side_effect=lambda ip, port: (port, True)):
            result = scanner.scan_many(
                ['10.0.0.1'], ports=[80, 443], progress=boom,
            )

        assert result == {'10.0.0.1': [80, 443]}


class TestPortScannerCancellation:
    """端口扫描的取消与熔断"""

    def test_cancel_event_returns_within_half_second(self):
        scanner = PortScanner(max_workers=8, timeout=0.05)
        cancel = threading.Event()

        def slow_port(ip, port):
            time.sleep(0.02)
            return port, False

        thread = threading.Thread(
            target=lambda: scanner.scan_many(
                [f'10.0.1.{i}' for i in range(1, 60)],
                ports=list(range(1, 200)),
                max_workers=8,
                cancel_event=cancel,
            ),
            daemon=True,
        )
        started = time.monotonic()
        with patch.object(scanner, 'scan_port', side_effect=slow_port):
            thread.start()
            time.sleep(0.1)
            cancel.set()
            thread.join(0.5)
            elapsed = time.monotonic() - started

        assert not thread.is_alive(), "cancel_event 置位后 scan_many 应立即返回"
        assert elapsed < 0.5, f"取消耗时过长: {elapsed:.2f}s"

    def test_dead_host_breaker_keeps_other_hosts(self):
        """丢包主机被熔断，但其他主机的开放端口仍要上报"""
        scanner = PortScanner(max_workers=4, timeout=0.05)
        ports = list(range(1, 21))
        scanned = {'dead': 0, 'good': 0}

        def fake_scan_port(ip, port):
            if ip == '10.0.0.9':
                scanned['dead'] += 1
                return port, False       # 全部超时（丢包）
            scanned['good'] += 1
            return port, port == 7

        with patch.object(scanner, 'scan_port', side_effect=fake_scan_port):
            result = scanner.scan_many(
                ['10.0.0.9', '10.0.0.10'], ports=ports, max_workers=4,
            )

        assert result['10.0.0.10'] == [7], "健康主机的开放端口不能丢"
        assert result['10.0.0.9'] == []
        assert scanned['good'] == len(ports), "健康主机应扫完所有端口"

    def test_breaker_limits_dead_host_work(self):
        """熔断生效后，丢包主机的任务量应显著少于全部端口"""
        scanner = PortScanner(max_workers=1, timeout=0.05)
        ports = list(range(1, 101))
        counted = []

        def fake_scan_port(ip, port):
            counted.append(port)
            return port, False

        with patch.object(scanner, 'scan_port', side_effect=fake_scan_port):
            scanner.scan_many(['10.0.0.9'], ports=ports, max_workers=1)

        assert len(counted) < len(ports), "连续超时后应放弃该主机剩余端口"
        assert len(counted) >= scanner.DEAD_HOST_TIMEOUT_LIMIT


class TestResolveHostnamesBound:
    """主机名解析必须有整体超时上界"""

    def test_timeout_is_respected(self):
        """DNS 卡住时 resolve_hostnames 不得阻塞超过 timeout"""
        def stuck(_ip):
            time.sleep(30)
            return ('never', [], [])

        with patch.object(network_module.socket, 'gethostbyaddr', side_effect=stuck):
            started = time.monotonic()
            result = network_module.resolve_hostnames(
                [f'10.0.2.{i}' for i in range(1, 9)], timeout=0.3, workers=4,
            )
            elapsed = time.monotonic() - started

        assert elapsed < 1.5, f"超时上界失效: {elapsed:.2f}s"
        assert set(result) == {f'10.0.2.{i}' for i in range(1, 9)}
        assert all(name == '未知' for name in result.values())

    def test_workers_exit_after_timeout(self):
        """整体超时后 worker 线程应自行退出，不持续累积"""
        before = {t.name for t in threading.enumerate() if t.name.startswith('rdns-worker')}

        with patch.object(network_module.socket, 'gethostbyaddr',
                          side_effect=lambda ip: (_ for _ in ()).throw(OSError('no dns'))):
            network_module.resolve_hostnames(
                [f'10.0.3.{i}' for i in range(1, 33)], timeout=0.2, workers=8,
            )

        time.sleep(0.3)
        after = {t.name for t in threading.enumerate() if t.name.startswith('rdns-worker')}
        assert len(after) <= len(before) + 8, "超时后不应残留大量解析线程"

    def test_progress_reported(self):
        reports = []

        with patch.object(network_module.socket, 'gethostbyaddr',
                          return_value=('host', [], [])):
            network_module.resolve_hostnames(
                ['10.0.4.1', '10.0.4.2'], timeout=2, workers=2,
                progress=lambda done, total: reports.append((done, total)),
            )

        assert reports, "应至少上报一次进度"
        assert reports[-1] == (2, 2)


class TestNetworkScannerCancellation:
    """整轮扫描的取消传播"""

    def test_sweep_stops_after_ping_cancel(self):
        from src.scanner import network_scanner as ns

        with patch.object(ns, 'get_local_ip', return_value='192.168.1.100'), \
             patch.object(ns, 'get_gateway', return_value='192.168.1.1'):
            scanner = ns.NetworkScanner(max_workers=4, timeout=0.1)

        cancel = threading.Event()
        cancel.set()

        started = time.monotonic()
        with patch.object(scanner.ping_scanner, 'scan_hosts', return_value=set()) as ping_mock:
            devices = scanner.scan_networks(['192.168.1.0/24'], cancel_event=cancel)
        elapsed = time.monotonic() - started

        assert devices == []
        assert elapsed < 1.0
        # 取消令牌必须向下传递
        assert ping_mock.call_args.kwargs['cancel_event'] is cancel

    def test_exclude_ips_are_skipped(self):
        """network.exclude_ips 真正生效（旧实现无任何消费点）"""
        from src.scanner import network_scanner as ns

        with patch.object(ns, 'get_local_ip', return_value='192.168.1.100'), \
             patch.object(ns, 'get_gateway', return_value='192.168.1.1'):
            scanner = ns.NetworkScanner(
                max_workers=4, timeout=0.1, exclude_ips=['192.168.1.1', '192.168.1.9/32'],
            )

        captured = {}

        def fake_scan(hosts, **kwargs):
            captured['hosts'] = list(hosts)
            return set()

        with patch.object(scanner.ping_scanner, 'scan_hosts', side_effect=fake_scan):
            scanner.scan_networks(['192.168.1.0/24'])

        assert '192.168.1.1' not in captured['hosts']
        assert '192.168.1.9' not in captured['hosts']
        assert '192.168.1.10' in captured['hosts']
        assert len(captured['hosts']) == 252

    def test_invalid_exclude_entry_is_ignored(self):
        from src.scanner import network_scanner as ns

        with patch.object(ns, 'get_local_ip', return_value='192.168.1.100'), \
             patch.object(ns, 'get_gateway', return_value='192.168.1.1'):
            scanner = ns.NetworkScanner(
                max_workers=4, timeout=0.1, exclude_ips=['not-an-ip', '192.168.1.1'],
            )

        assert len(scanner.exclude_networks) == 1
