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

        def fake_scan(hosts, max_workers=None, progress=None, cancel_event=None):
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

        def fake_scan(hosts, max_workers=None, progress=None, cancel_event=None):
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
        """scan_all_networks 合并所有网段为一轮并发扫描：强制段全量，其余段降级 /24"""
        scanner = make_scanner()
        calls = []

        def fake_scan(hosts, max_workers=None, progress=None, cancel_event=None):
            calls.append((len(hosts), max_workers))
            return set()

        with patch.object(scanner, 'get_networks',
                          return_value=['10.3.0.0/16', '192.168.50.0/24']), \
             patch.object(scanner.ping_scanner, 'scan_hosts', side_effect=fake_scan):
            scanner.scan_all_networks(force_networks=['10.3.0.0/16'])

        # 两个网段合并为一次 Ping 批次：/16 全量 + /24 全量（本机发现的段本就不超上限）
        assert [count for count, _ in calls] == [65534 + 254]
        # 合并后地址数超过默认上限，Ping 并发自动提升
        assert calls[0][1] >= 512


class TestMultiNetworkScan:
    """多网段同时扫描：合并任务、单次 ARP、来源标注"""

    def test_multiple_networks_share_one_pipeline_pass(self):
        """三个网段只走一轮 ping/arp/ports/hostname，而不是逐段串行"""
        scanner = make_scanner()

        with patch.object(scanner.ping_scanner, 'scan_hosts',
                          return_value={'192.168.1.1', '10.0.0.1', '172.16.5.9'}) as ping_mock, \
             patch.object(scanner.arp_scanner, 'get_arp_table_map',
                          return_value={'192.168.1.1': '00-50-56-11-22-33'}) as arp_mock, \
             patch.object(scanner.port_scanner, 'scan_many',
                          return_value={'192.168.1.1': [22], '10.0.0.1': [80],
                                        '172.16.5.9': []}) as port_mock, \
             patch.object(ns, 'resolve_hostnames', return_value={}) as host_mock:
            devices = scanner.scan_networks(
                ['192.168.1.0/24', '10.0.0.0/24', '172.16.5.0/24']
            )

        assert ping_mock.call_count == 1, "所有网段应合并为一次 Ping 批次"
        assert arp_mock.call_count == 1, "ARP 表整轮只读一次"
        assert port_mock.call_count == 1, "端口扫描共用一个线程池"
        assert host_mock.call_count == 1, "主机名解析批量执行一次"

        # 三个网段的地址一起进入同一个 Ping 批次（去重后按 IP 数值排序）
        hosts_arg = list(ping_mock.call_args.args[0])
        assert len(hosts_arg) == 3 * 254
        assert hosts_arg[0] == '10.0.0.1'
        assert hosts_arg[-1] == '192.168.1.254'

        # 结果按 IP 数值排序，并标注每台设备所属网段
        assert [(d['ip'], d['network']) for d in devices] == [
            ('10.0.0.1', '10.0.0.0/24'),
            ('172.16.5.9', '172.16.5.0/24'),
            ('192.168.1.1', '192.168.1.0/24'),
        ]
        assert devices[2]['mac'] == '00:50:56:11:22:33'
        assert devices[0]['port_info'] == '80'
        assert devices[1]['port_info'] == '无'

    def test_accepts_comma_separated_string(self):
        """一个字符串里写多个网段（逗号/分号/空白分隔）也可同时扫描"""
        scanner = make_scanner()
        captured = {}

        def fake_scan(hosts, max_workers=None, progress=None, cancel_event=None):
            captured['hosts'] = list(hosts)
            return set()

        with patch.object(scanner.ping_scanner, 'scan_hosts', side_effect=fake_scan):
            assert scanner.scan_networks('192.168.1.0/25; 10.9.9.0/25') == []

        assert len(captured['hosts']) == 2 * 126

    def test_duplicate_and_overlapping_networks_are_deduped(self):
        """重复网段只扫一次，重叠地址在合并任务中只出现一次"""
        scanner = make_scanner()
        captured = {}

        def fake_scan(hosts, max_workers=None, progress=None, cancel_event=None):
            captured['hosts'] = list(hosts)
            return set()

        with patch.object(scanner.ping_scanner, 'scan_hosts', side_effect=fake_scan):
            scanner.scan_networks(
                ['192.168.1.0/24', '192.168.1.0/24', '192.168.1.100']
            )

        assert len(captured['hosts']) == 254
        assert len(set(captured['hosts'])) == len(captured['hosts'])

    def test_force_networks_only_apply_to_listed_subnets(self):
        """force_networks 中的 /16 全量扫描，未列出的大网段降级为 /24"""
        scanner = make_scanner()
        captured = {}

        def fake_scan(hosts, max_workers=None, progress=None, cancel_event=None):
            captured['hosts'] = list(hosts)
            return set()

        with patch.object(scanner.ping_scanner, 'scan_hosts', side_effect=fake_scan):
            scanner.scan_networks(
                ['10.3.0.0/16', '172.20.0.0/16'],
                force_networks=['10.3.0.0/16'],
                shrink_large=True,
            )

        hosts = captured['hosts']
        assert len(hosts) == 65534 + 254
        assert any(h.startswith('10.3.') for h in hosts)
        # 172.20 被缩小为 172.20.0.0/24
        assert any(h.startswith('172.20.0.') for h in hosts)
        assert not any(h.startswith('172.20.9.') for h in hosts)

    def test_invalid_subnet_in_list_raises(self):
        """多网段列表中任一段非法时报错，不做半程扫描"""
        scanner = make_scanner()
        with pytest.raises(ValueError):
            scanner.scan_networks(['192.168.1.0/24', 'bogus'])

    def test_too_many_subnets_rejected(self):
        """网段数量超过上限时拒绝，避免任务量失控"""
        scanner = make_scanner()
        networks = [f'10.{i}.0.0/28' for i in range(300)]
        with pytest.raises(ValueError):
            scanner.scan_networks(networks)

    def test_total_address_budget_rejected(self):
        """多网段地址总量超过 MAX_TOTAL_HOSTS_PER_SCAN 时拒绝"""
        scanner = make_scanner()
        networks = [f'10.{i}.0.0/16' for i in range(5)]
        with pytest.raises(ValueError):
            scanner.scan_networks(networks, force_networks=networks)

    def test_empty_network_list_raises(self):
        scanner = make_scanner()
        with pytest.raises(ValueError):
            scanner.scan_networks([])

    def test_force_list_matches_alias_subnet_forms(self):
        """强制名单写 CIDR，本机发现的却是地址形式（10.3.0.99/16）时也要生效"""
        scanner = make_scanner()
        captured = {}

        def fake_scan(hosts, max_workers=None, progress=None, cancel_event=None):
            captured['hosts'] = list(hosts)
            return set()

        with patch.object(scanner, 'get_networks', return_value=['10.3.0.99/16']), \
             patch.object(scanner.ping_scanner, 'scan_hosts', side_effect=fake_scan):
            scanner.scan_all_networks(force_networks=['10.3.0.0/16'])

        # get_networks 返回 10.3.0.99/16；命中强制名单 → 完整 /16 而不是缩小 /24
        assert len(captured['hosts']) == 65534
        assert captured['hosts'][0] == '10.3.0.1'


class TestPortScannerCustomPorts:
    """同时扫描多个指定端口"""

    def test_scan_many_covers_every_requested_port(self):
        """所有 (IP, 端口) 组合进入同一线程池：多端口并行而非逐个串行"""
        scanner = PortScanner(max_workers=4, timeout=0.05)
        seen = []

        def fake_scan_port(ip, port):
            seen.append((ip, port))
            return port, port == 443

        with patch.object(scanner, 'scan_port', side_effect=fake_scan_port):
            result = scanner.scan_many(['10.0.0.1', '10.0.0.2'], ports=[22, 443, 3389])

        assert result == {'10.0.0.1': [443], '10.0.0.2': [443]}
        assert len(seen) == 6
        assert {(ip, port) for ip, port in seen} == {
            (ip, port) for ip in ('10.0.0.1', '10.0.0.2') for port in (22, 443, 3389)
        }

    def test_string_port_expressions_accepted(self):
        """扫描器可直接吃下 "22,80,8000-8003" 之类的表达式（宽松解析）"""
        scanner = PortScanner(max_workers=4, timeout=0.05)
        requested = []

        with patch.object(scanner, 'scan_port',
                          side_effect=lambda ip, port: (requested.append(port), (port, False))[1]):
            scanner.scan_many(['10.0.0.1'], ports=['22,80,8000-8003'])

        assert sorted(set(requested)) == [22, 80, 8000, 8001, 8002, 8003]

    def test_progress_reports_full_task_count(self):
        """进度回调按 (IP×端口) 总量上报，多端口时不会只按主机数计"""
        scanner = PortScanner(max_workers=2, timeout=0.05)
        reports = []

        with patch.object(scanner, 'scan_port', return_value=(22, False)):
            scanner.scan_many(['10.0.0.1', '10.0.0.2'], ports=[22, 80],
                              progress=lambda done, total: reports.append((done, total)))

        assert reports[-1] == (4, 4)

    def test_large_port_list_does_not_explode_futures(self):
        """端口数量远超线程数时按窗口提交，结果仍然完整"""
        scanner = PortScanner(max_workers=2, timeout=0.05)
        ports = list(range(1, 2001))

        with patch.object(scanner, 'scan_port',
                          side_effect=lambda ip, port: (port, port in (9, 1999))):
            result = scanner.scan_many(['10.0.0.1'], ports=ports)

        assert result == {'10.0.0.1': [9, 1999]}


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
