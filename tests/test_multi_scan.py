#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""多端口 / 多网段同时扫描的回归测试

覆盖：
- ``parse_port_spec`` / ``sanitize_ports``：同时指定多个端口、范围、分隔符与非法输入；
- ``split_network_tokens`` / ``parse_networks``：多网段输入切分与规范化；
- ``src.main`` 的 CLI 参数（``-n`` 与 ``-p`` 均可一次给出多个）；
- ``PortScanner`` 窗口化提交与 ``NetworkScanner`` 的端口入口。
"""

from unittest.mock import patch

import pytest

from src.main import _summarize_ports, parse_args, parse_ports
from src.scanner import network_scanner as ns
from src.scanner.port_scanner import COMMON_PORTS, PortScanner
from src.utils.network import (
    MAX_HOSTS_PER_NETWORK,
    MAX_NETWORKS_PER_SCAN,
    MAX_TOTAL_HOSTS_PER_SCAN,
    parse_networks,
    parse_port_spec,
    sanitize_ports,
    split_network_tokens,
)


class TestParsePortSpec:
    """同时指定多个端口"""

    @pytest.mark.parametrize('expr,expected', [
        ('22', [22]),
        ('22,80,443', [22, 80, 443]),
        ('22, 80 ,443', [22, 80, 443]),
        ('22;80;443', [22, 80, 443]),
        ('22 80 443', [22, 80, 443]),
        ('22,', [22]),                           # 结尾多余分隔符忽略
        (' 22 , , 80 ', [22, 80]),
        ('443,22,80', [22, 80, 443]),             # 乱序输入 → 升序输出
        ('22,22,80', [22, 80]),                    # 去重
        ('8000-8003', [8000, 8001, 8002, 8003]),   # 范围含两端
        ('22,8000-8002,3389', [22, 3389, 8000, 8001, 8002]),
        ('1-3,7', [1, 2, 3, 7]),
        ('1,65535', [1, 65535]),                   # 边界值
        ([22, '80,443', (8080, 8081)], [22, 80, 443, 8080, 8081]),
        (['22 80', '443'], [22, 80, 443]),
    ])
    def test_valid(self, expr, expected):
        assert parse_port_spec(expr) == expected

    @pytest.mark.parametrize('expr', [
        'abc', 'port22', '-1', '0', '65536', '70000', '22-abc', 'a-b',
        '9000-8000', 100000, [200000], ['22', 'bad'],
    ])
    def test_invalid_raises(self, expr):
        with pytest.raises(ValueError):
            parse_port_spec(expr)

    def test_empty_and_none_use_default(self):
        assert parse_port_spec(None, default=[22]) == [22]
        assert parse_port_spec('   ', default=[80]) == [80]
        assert parse_port_spec([], default=[80]) == [80]
        assert parse_port_spec(None) == []

    def test_full_range_is_accepted(self):
        """1-65535 等价于全端口扫描，语法上允许（耗时由调用方负责）"""
        assert len(parse_port_spec('1-65535')) == 65535


class TestSanitizePorts:
    """扫描器内部的宽松端口解析（脏数据不中断扫描）"""

    def test_drops_invalid_entries(self):
        assert sanitize_ports([0, -1, 70000, 80]) == [80]
        assert sanitize_ports(['abc', 22, None, True]) == [22]
        assert sanitize_ports('22,8000-8002') == [22, 8000, 8001, 8002]
        assert sanitize_ports('9000-8000') == []

    def test_empty_inputs(self):
        assert sanitize_ports(None) == []
        assert sanitize_ports([]) == []
        assert sanitize_ports('') == []
        assert sanitize_ports('bad,input') == []


class TestNetworkTokens:
    """多网段输入切分与规范化"""

    @pytest.mark.parametrize('expr,expected', [
        ('192.168.1.0/24', ['192.168.1.0/24']),
        ('192.168.1.0/24,10.0.0.0/24', ['192.168.1.0/24', '10.0.0.0/24']),
        ('192.168.1.0/24 10.0.0.0/24', ['192.168.1.0/24', '10.0.0.0/24']),
        ('192.168.1.0/24;10.0.0.0/24', ['192.168.1.0/24', '10.0.0.0/24']),
        ('192.168.1.0/24，10.0.0.0/24', ['192.168.1.0/24', '10.0.0.0/24']),  # 中文逗号
        ('192.168.1\n10.0.0.0/24', ['192.168.1', '10.0.0.0/24']),
        (['192.168.1.0/24', '10.0.0.0/24'], ['192.168.1.0/24', '10.0.0.0/24']),
        (['192.168.1.0/24,10.0.0.0/24'], ['192.168.1.0/24', '10.0.0.0/24']),
    ])
    def test_split(self, expr, expected):
        assert split_network_tokens(expr) == expected

    def test_split_edge_cases(self):
        assert split_network_tokens(None) == []
        assert split_network_tokens('  ,, ; ') == []
        assert split_network_tokens([None, '10.0.0.0/24']) == ['10.0.0.0/24']

    def test_parse_networks_normalizes_and_dedupes(self):
        assert parse_networks('192.168.1, 192.168.1.0/24, 10.0.0.5') == [
            '192.168.1.0/24', '10.0.0.5/32',
        ]

    def test_parse_networks_rejects_invalid_chunk(self):
        with pytest.raises(ValueError):
            parse_networks('192.168.1.0/24,bogus')

    def test_parse_networks_rejects_large_by_default(self):
        with pytest.raises(ValueError):
            parse_networks('10.3.0.0/16')
        assert parse_networks('10.3.0.0/16', allow_large=True) == ['10.3.0.0/16']

    def test_too_many_networks_rejected(self):
        expr = [f'10.{i}.0.0/28' for i in range(MAX_NETWORKS_PER_SCAN + 5)]
        with pytest.raises(ValueError):
            parse_networks(expr)

    def test_limits_are_sane(self):
        assert MAX_HOSTS_PER_NETWORK < MAX_TOTAL_HOSTS_PER_SCAN
        assert MAX_NETWORKS_PER_SCAN > 1


class TestCliArguments:
    """命令行：多个网段与多个端口可同时指定"""

    def parse(self, argv, monkeypatch):
        monkeypatch.setattr('sys.argv', ['lan-scanner'] + argv)
        return parse_args()

    def test_single_network(self, monkeypatch):
        args = self.parse(['--network', '192.168.1.0/24'], monkeypatch)
        assert args.network == ['192.168.1.0/24']

    def test_multiple_networks_space_separated(self, monkeypatch):
        args = self.parse(['-n', '192.168.1.0/24', '10.0.0.0/24'], monkeypatch)
        assert args.network == ['192.168.1.0/24', '10.0.0.0/24']

    def test_multiple_networks_comma_separated(self, monkeypatch):
        args = self.parse(['-n', '192.168.1.0/24,10.0.0.0/24'], monkeypatch)
        assert parse_networks(args.network) == ['192.168.1.0/24', '10.0.0.0/24']

    def test_network_flags_accumulate(self, monkeypatch):
        args = self.parse(['-n', '192.168.1.0/24', '-n', '10.0.0.0/24', '172.16.0.0/24'],
                          monkeypatch)
        assert args.network == ['192.168.1.0/24', '10.0.0.0/24', '172.16.0.0/24']

    def test_multiple_ports(self, monkeypatch):
        args = self.parse(['-p', '22,80,443'], monkeypatch)
        assert parse_ports(args.ports) == [22, 80, 443]

    def test_ports_flags_accumulate(self, monkeypatch):
        args = self.parse(['-p', '22,80', '-p', '8000-8002'], monkeypatch)
        assert parse_ports(args.ports) == [22, 80, 8000, 8001, 8002]

    def test_defaults_are_none(self, monkeypatch):
        args = self.parse([], monkeypatch)
        assert args.network is None
        assert args.ports is None

    def test_invalid_port_expression_rejected(self):
        with pytest.raises(ValueError):
            parse_ports('22,abc')


class TestSummarizePorts:
    """端口摘要显示"""

    def test_collapses_ranges(self):
        assert _summarize_ports([22, 80, 81, 82, 443]) == '22, 80-82, 443'

    def test_empty(self):
        assert _summarize_ports([]) == '无'

    def test_truncates_long_lists(self):
        text = _summarize_ports([1, 2, 3, 10, 20], limit=2)
        assert text.startswith('1-3, 10')
        assert '+1' in text


class TestPortScannerWindowing:
    """端口数量远超线程数时仍然完整（窗口化提交）"""

    def test_all_tasks_still_run(self):
        scanner = PortScanner(max_workers=1, timeout=0.05)
        ports = list(range(1, 501))

        with patch.object(scanner, 'scan_port',
                          side_effect=lambda ip, port: (port, port in (1, 500))):
            result = scanner.scan_many(['10.0.0.1'], ports=ports)

        assert result == {'10.0.0.1': [1, 500]}

    def test_single_host_path_shares_pool_logic(self):
        scanner = PortScanner(max_workers=3, timeout=0.05)

        with patch.object(scanner, 'scan_port',
                          side_effect=lambda ip, port: (port, port == 4455)):
            assert scanner.scan('10.0.0.1', [4455, 4456]) == [4455]

    def test_invalid_ip_returns_empty(self):
        scanner = PortScanner(max_workers=2, timeout=0.05)
        assert scanner.scan('not-an-ip', [22]) == []

    def test_effective_ports_public_helper(self):
        scanner = PortScanner()
        assert scanner.effective_ports([443, 22]) == [22, 443]
        assert scanner.effective_ports(None) == sorted(COMMON_PORTS)


@pytest.fixture
def scanner(request):
    ports = getattr(request, 'param', None)
    with patch.object(ns, 'get_local_ip', return_value='192.168.1.100'), \
         patch.object(ns, 'get_gateway', return_value='192.168.1.1'):
        kwargs = {'max_workers': 8, 'timeout': 0.1}
        if ports is not None:
            kwargs['ports'] = ports
        return ns.NetworkScanner(**kwargs)


class TestNetworkScannerPorts:
    """NetworkScanner 直接吃下端口表达式"""

    @pytest.mark.parametrize('scanner', [['443', 80, 80]], indirect=True)
    def test_accepts_string_expression(self, scanner):
        assert scanner.ports == [80, 443]
        assert scanner.effective_ports() == [80, 443]

    def test_accepts_expression_with_range(self):
        with patch.object(ns, 'get_local_ip', return_value='192.168.1.100'), \
             patch.object(ns, 'get_gateway', return_value='192.168.1.1'):
            scanner = ns.NetworkScanner(ports='22,8000-8002')
        assert scanner.ports == [22, 8000, 8001, 8002]

    def test_none_falls_back_to_common_ports(self, scanner):
        with patch.object(ns, 'get_local_ip', return_value='192.168.1.100'), \
             patch.object(ns, 'get_gateway', return_value='192.168.1.1'):
            plain = ns.NetworkScanner(max_workers=8, timeout=0.1)
        assert plain.ports is None
        assert plain.effective_ports() == sorted(COMMON_PORTS)

    def test_no_port_scan_returns_empty(self):
        with patch.object(ns, 'get_local_ip', return_value='192.168.1.100'), \
             patch.object(ns, 'get_gateway', return_value='192.168.1.1'):
            scanner = ns.NetworkScanner(max_workers=8, timeout=0.1,
                                       scan_ports=False, ports=[22])
        assert scanner.effective_ports() == []
