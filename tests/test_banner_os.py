#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""banner 抓取与 os_guess 的回归测试

覆盖 docs/review-2026-12-29.md 第 2.6/2.2 节：
- `PortScanner.banner_grab()` 必须校验 IP/端口、只对 HTTP 类端口发探测、
  截断并清洗远端可控内容（A9）；
- `advanced.banner_grab` / `advanced.os_detection` / `advanced.use_arp`
  三个配置项必须有真实消费点（P2-1）。
"""

from unittest.mock import MagicMock, patch

import pytest

from src.scanner.network_scanner import NetworkScanner
from src.scanner.port_scanner import PortScanner


def make_scanner(**kwargs):
    with patch('src.scanner.network_scanner.get_local_ip', return_value='10.0.0.5'), \
         patch('src.scanner.network_scanner.get_gateway', return_value='10.0.0.1'):
        return NetworkScanner(max_workers=4, timeout=0.1, **kwargs)


class TestBannerGrabValidation:
    """banner_grab 的输入校验与端口白名单"""

    @pytest.mark.parametrize('ip', ['', 'nope', '10.0.0.999', '-n', '10.0.0.1; rm -rf /'])
    def test_invalid_ip_returns_empty_without_connecting(self, ip):
        scanner = PortScanner(max_workers=2, timeout=0.05)
        with patch('socket.socket') as sock_mock:
            assert scanner.banner_grab(ip, 80) == ''
        sock_mock.assert_not_called()

    def test_non_http_port_is_skipped(self):
        """22/3306 这类端口不能发 HEAD 探测（会污染服务日志/触发协议错误）"""
        scanner = PortScanner(max_workers=2, timeout=0.05)
        with patch('socket.socket') as sock_mock:
            assert scanner.banner_grab('10.0.0.1', 22) == ''
        sock_mock.assert_not_called()

    def test_out_of_range_port_is_skipped(self):
        scanner = PortScanner(max_workers=2, timeout=0.05)
        with patch('socket.socket') as sock_mock:
            assert scanner.banner_grab('10.0.0.1', 70000) == ''
        sock_mock.assert_not_called()

    def test_connection_error_returns_empty(self):
        scanner = PortScanner(max_workers=2, timeout=0.05)
        with patch('socket.socket') as sock_mock:
            sock_mock.return_value.__enter__.return_value.connect.side_effect = OSError('refused')
            assert scanner.banner_grab('10.0.0.1', 80) == ''


class TestBannerSummarize:
    """远端响应的清洗与截断"""

    def test_server_header_preferred(self):
        raw = 'HTTP/1.1 200 OK\r\nServer: nginx/1.24.0\r\nContent-Length: 0\r\n\r\n'
        assert PortScanner._summarize_banner(raw) == 'nginx/1.24.0'

    def test_status_line_fallback(self):
        raw = 'HTTP/1.1 403 Forbidden\r\nContent-Length: 0\r\n\r\n'
        assert PortScanner._summarize_banner(raw) == '403 Forbidden'

    def test_control_chars_stripped(self):
        """Banner 是远端可控内容，不能带控制字符进 TUI/导出"""
        raw = 'HTTP/1.1 200 OK\r\nServer: evil\x1b[31mhost\r\n'
        summary = PortScanner._summarize_banner(raw)
        assert '\x1b' not in summary
        assert 'evil' in summary

    def test_truncated_to_60_chars(self):
        raw = 'HTTP/1.1 200 OK\r\nServer: ' + 'A' * 500 + '\r\n'
        assert len(PortScanner._summarize_banner(raw)) <= 60

    def test_garbage_returns_empty(self):
        assert PortScanner._summarize_banner('') == ''
        assert PortScanner._summarize_banner('SSH-2.0-OpenSSH_9.0\r\n') == ''


class TestBannerWiring:
    """banner 只在显式开启时写入设备字典"""

    def _device(self, scanner, ports):
        with patch.object(scanner.port_scanner, 'banner_grab', return_value='nginx') as grab:
            device = scanner._build_device(
                '10.0.0.9', 'aa:bb:cc:dd:ee:ff', {'10.0.0.9': ports}, {},
            )
        return device, grab

    def test_disabled_by_default(self):
        scanner = make_scanner()
        device, grab = self._device(scanner, [80])
        assert device['banner'] == ''
        grab.assert_not_called()

    def test_enabled_grabs_http_port(self):
        scanner = make_scanner(banner_grab=True)
        device, grab = self._device(scanner, [22, 80])
        assert device['banner'] == 'nginx'
        grab.assert_called_once_with('10.0.0.9', 80)

    def test_enabled_but_no_http_port_skips(self):
        scanner = make_scanner(banner_grab=True)
        device, grab = self._device(scanner, [22, 3306])
        assert device['banner'] == ''
        grab.assert_not_called()


class TestOsGuessWiring:
    """advanced.os_detection 的真实消费点"""

    def test_disabled_has_no_os_guess_key(self):
        scanner = make_scanner(os_detection=False)
        device = scanner._build_device('10.0.0.9', 'aa:bb:cc:dd:ee:ff',
                                       {'10.0.0.9': [445]}, {})
        assert 'os_guess' not in device

    def test_enabled_detects_windows_by_ports(self):
        scanner = make_scanner(os_detection=True)
        device = scanner._build_device('10.0.0.9', 'aa:bb:cc:dd:ee:ff',
                                       {'10.0.0.9': [135, 445]}, {})
        assert device['os_guess'] == 'Windows'

    def test_enabled_unknown_ports_yields_unknown(self):
        scanner = make_scanner(os_detection=True)
        with patch.object(scanner.os_detector, '_detect_by_mac', return_value=None):
            device = scanner._build_device('10.0.0.9', None, {'10.0.0.9': []}, {})
        assert device['os_guess'] == '未知'


class TestUseArpWiring:
    """advanced.use_arp 的真实消费点"""

    def test_arp_skipped_when_disabled(self):
        scanner = make_scanner(use_arp=False)

        with patch.object(scanner.ping_scanner, 'scan_hosts', return_value={'10.0.0.9'}), \
             patch.object(scanner.arp_scanner, 'get_arp_table_map') as arp_mock, \
             patch.object(scanner.port_scanner, 'scan_many', return_value={}), \
             patch('src.scanner.network_scanner.resolve_hostnames', return_value={}):
            devices = scanner.scan_network('10.0.0.0/29')

        arp_mock.assert_not_called()
        assert devices[0]['mac'] == '未知'

    def test_arp_used_when_enabled(self):
        scanner = make_scanner(use_arp=True)

        with patch.object(scanner.ping_scanner, 'scan_hosts', return_value={'10.0.0.9'}), \
             patch.object(scanner.arp_scanner, 'get_arp_table_map',
                          return_value={'10.0.0.9': '00-50-56-11-22-33'}) as arp_mock, \
             patch.object(scanner.port_scanner, 'scan_many', return_value={}), \
             patch('src.scanner.network_scanner.resolve_hostnames', return_value={}):
            devices = scanner.scan_network('10.0.0.0/29')

        arp_mock.assert_called_once()
        assert devices[0]['mac'] == '00:50:56:11:22:33'
