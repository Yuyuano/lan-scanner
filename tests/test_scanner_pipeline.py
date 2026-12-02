#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""扫描流水线测试：批量 ARP、批量端口扫描、主机名解析开关"""

from unittest.mock import patch

import pytest

from src.scanner import network_scanner as ns
from src.scanner.arp_scanner import ARPScanner
from src.scanner.port_scanner import PortScanner


def make_scanner(**kwargs):
    with patch.object(ns, 'get_local_ip', return_value='192.168.1.100'), \
         patch.object(ns, 'get_gateway', return_value='192.168.1.1'):
        return ns.NetworkScanner(max_workers=8, timeout=0.1, **kwargs)


class TestScanPipeline:
    """单网段扫描的调用次数与结果组装"""

    def test_arp_read_once_and_batch_port_scan(self):
        scanner = make_scanner()

        with patch.object(scanner.ping_scanner, 'scan_hosts',
                          return_value={'192.168.1.1', '192.168.1.20'}), \
             patch.object(scanner.arp_scanner, 'get_arp_table_map',
                          return_value={'192.168.1.1': '00-50-56-11-22-33',
                                        '192.168.1.20': 'A4-5E-60-00-00-01'}) as arp_mock, \
             patch.object(scanner.port_scanner, 'scan_many',
                          return_value={'192.168.1.1': [443], '192.168.1.20': []}) as port_mock, \
             patch.object(ns, 'resolve_hostnames',
                          return_value={'192.168.1.1': 'gw', '192.168.1.20': 'mac'}):
            devices = scanner.scan_network('192.168.1.0/29')

        assert arp_mock.call_count == 1, "ARP 表只应读取一次"
        assert port_mock.call_count == 1, "端口扫描应批量化"

        assert [d['ip'] for d in devices] == ['192.168.1.1', '192.168.1.20']
        assert devices[0]['mac'] == '00:50:56:11:22:33'
        assert devices[0]['vendor'] == 'VMware'
        assert devices[1]['vendor'] == 'Apple'
        assert devices[0]['port_info'] == '443'
        assert devices[1]['port_info'] == '无'

    def test_ports_skipped_when_disabled(self):
        scanner = make_scanner(scan_ports=False)

        with patch.object(scanner.ping_scanner, 'scan_hosts', return_value={'192.168.1.1'}), \
             patch.object(scanner.arp_scanner, 'get_arp_table_map', return_value={}), \
             patch.object(scanner.port_scanner, 'scan_many') as port_mock, \
             patch.object(ns, 'resolve_hostnames', return_value={}):
            devices = scanner.scan_network('192.168.1.0/29')

        port_mock.assert_not_called()
        assert devices[0]['open_ports'] == []

    def test_hostname_resolution_can_be_disabled(self):
        scanner = make_scanner(resolve_hostnames=False)

        with patch.object(scanner.ping_scanner, 'scan_hosts', return_value={'192.168.1.1'}), \
             patch.object(scanner.arp_scanner, 'get_arp_table_map', return_value={}), \
             patch.object(ns, 'resolve_hostnames') as host_mock:
            devices = scanner.scan_network('192.168.1.0/29')

        host_mock.assert_not_called()
        assert devices[0]['hostname'] == '未知'

    def test_invalid_network_raises(self):
        scanner = make_scanner()
        with pytest.raises(ValueError):
            scanner.scan_network('not-a-network')

    def test_large_network_shrinks_when_requested(self):
        scanner = make_scanner()
        captured = {}

        def fake_scan(hosts, max_workers=None, progress=None):
            captured['hosts'] = list(hosts)
            return set()

        with patch.object(scanner.ping_scanner, 'scan_hosts', side_effect=fake_scan):
            assert scanner.scan_network('10.0.0.0/8', shrink_large=True) == []

        assert len(captured['hosts']) == 254
        assert captured['hosts'][0] == '10.0.0.1'

    def test_empty_result_when_no_host_alive(self):
        scanner = make_scanner()
        with patch.object(scanner.ping_scanner, 'scan_hosts', return_value=set()):
            assert scanner.scan_network('192.168.1.0/29') == []

    def test_ip_sorted_numerically(self):
        scanner = make_scanner()
        with patch.object(scanner.ping_scanner, 'scan_hosts',
                          return_value={'192.168.1.10', '192.168.1.2', '192.168.1.100'}), \
             patch.object(scanner.arp_scanner, 'get_arp_table_map', return_value={}), \
             patch.object(ns, 'resolve_hostnames', return_value={}), \
             patch.object(scanner.port_scanner, 'scan_many', return_value={}):
            devices = scanner.scan_network('192.168.1.0/25')

        assert [d['ip'] for d in devices] == ['192.168.1.2', '192.168.1.10', '192.168.1.100']


class TestForceScan:
    """强制扫描大网段（如 /16）"""

    def test_default_rejects_slash_16(self):
        """默认模式下 /16 仍被拒绝"""
        scanner = make_scanner()
        with pytest.raises(ValueError):
            scanner.scan_network('172.16.0.0/16')

    def test_force_scans_full_slash_16(self):
        """force=True 时完整扫描 /16（65534 个主机地址）"""
        scanner = make_scanner()
        captured = {}

        def fake_scan(hosts, max_workers=None, progress=None):
            captured['hosts'] = list(hosts)
            captured['max_workers'] = max_workers
            return set()

        with patch.object(scanner.ping_scanner, 'scan_hosts', side_effect=fake_scan):
            assert scanner.scan_network('172.16.0.0/16', force=True) == []

        assert len(captured['hosts']) == 65534
        assert captured['hosts'][0] == '172.16.0.1'

    def test_force_raises_for_slash_8(self):
        """即使 force=True，超过 /16 的网段仍被拒绝"""
        scanner = make_scanner()
        with pytest.raises(ValueError):
            scanner.scan_network('10.0.0.0/8', force=True)

    def test_force_bumps_ping_workers_for_large_network(self):
        """大网段扫描时 Ping 并发线程数自动提升（不低于 512）"""
        scanner = make_scanner()  # make_scanner 默认 max_workers=8

        with patch.object(scanner.ping_scanner, 'scan_hosts', return_value=set()) as ping_mock:
            scanner.scan_network('172.16.0.0/16', force=True)

        kwargs = ping_mock.call_args.kwargs
        assert kwargs['max_workers'] >= 512

    def test_scan_all_networks_force_networks(self):
        """scan_all_networks 对指定网段强制全扫描，其余大网段仍降级 /24"""
        scanner = make_scanner()
        calls = []

        def fake_scan(hosts, max_workers=None, progress=None):
            calls.append((len(hosts), max_workers))
            return set()

        with patch.object(scanner, 'get_networks',
                          return_value=['10.3.0.0/16', '192.168.50.0/24']), \
             patch.object(scanner.ping_scanner, 'scan_hosts', side_effect=fake_scan):
            scanner.scan_all_networks(force_networks=['10.3.0.0/16'])

        # /16 被完整扫描且并发提升；/24 正常扫描且不提升并发
        assert calls == [(65534, 512), (254, None)]


class TestArpSubnetFilter:
    """ARP 结果必须按真实子网过滤，而不是字符串前缀"""

    def test_startswith_bug_fixed(self):
        scanner = ARPScanner()

        with patch.object(scanner.ping_scanner, 'scan_hosts', return_value=set()), \
             patch('src.scanner.arp_scanner.get_arp_table', return_value={
                 '192.168.1.5': 'aa:bb:cc:dd:ee:01',
                 '192.168.10.5': 'aa:bb:cc:dd:ee:02',
             }):
            entries = scanner.scan('192.168.1')

        assert [e['ip'] for e in entries] == ['192.168.1.5']


class TestPortScannerBatch:
    """批量端口扫描"""

    def test_scan_many_collects_and_sorts(self):
        scanner = PortScanner(max_workers=4, timeout=0.05)

        with patch.object(scanner, 'scan_port',
                          side_effect=lambda ip, port: (port, port in (80, 443))):
            result = scanner.scan_many(
                ['192.168.1.2', '192.168.1.1'],
                ports=[443, 80, 22],
            )

        assert result == {
            '192.168.1.1': [80, 443],
            '192.168.1.2': [80, 443],
        }

    def test_invalid_ports_filtered(self):
        scanner = PortScanner(max_workers=2, timeout=0.05)
        with patch.object(scanner, 'scan_port', return_value=(80, False)) as scan_mock:
            scanner.scan_many(['192.168.1.1'], ports=[0, -1, 70000, 80])
        assert scan_mock.call_count == 1
