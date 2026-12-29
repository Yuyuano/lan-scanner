#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
扫描器测试
"""

import pytest
from unittest.mock import patch, MagicMock

from src.scanner.ping_scanner import PingScanner
from src.scanner.port_scanner import PortScanner
from src.scanner.arp_scanner import ARPScanner
from src.utils.network import parse_network


class TestPingScanner:
    """Ping扫描器测试"""

    def setup_method(self):
        """测试前准备"""
        self.scanner = PingScanner(max_workers=10, timeout=1.0)

    @pytest.fixture(autouse=True)
    def _disable_native_icmp(self):
        """禁用 Windows 原生 ICMP，使下方 subprocess mock 生效"""
        with patch('src.scanner.ping_scanner._ICMP_API', None):
            yield

    @patch('subprocess.run')
    def test_ping_success(self, mock_run):
        """测试Ping成功"""
        mock_run.return_value = MagicMock(returncode=0)
        result = self.scanner.ping('192.168.1.1')
        assert result is True
    
    @patch('subprocess.run')
    def test_ping_failure(self, mock_run):
        """测试Ping失败"""
        mock_run.return_value = MagicMock(returncode=1)
        result = self.scanner.ping('192.168.1.999')
        assert result is False
    
    @patch('subprocess.run')
    def test_ping_timeout(self, mock_run):
        """测试Ping超时"""
        mock_run.side_effect = TimeoutError()
        result = self.scanner.ping('192.168.1.1')
        assert result is False
    
    def test_ping_batch(self):
        """测试批量Ping"""
        with patch.object(self.scanner, 'ping') as mock_ping:
            mock_ping.side_effect = [True, False, True]
            results = self.scanner.ping_batch(['192.168.1.1', '192.168.1.2', '192.168.1.3'])
            assert len(results) == 3
            assert results[0] == ('192.168.1.1', True)
            assert results[1] == ('192.168.1.2', False)
            assert results[2] == ('192.168.1.3', True)

    def test_scan_hosts_passes_max_workers(self):
        """测试 scan_hosts 透传并发线程数"""
        with patch.object(self.scanner, 'ping_batch') as mock_batch:
            mock_batch.return_value = [('192.168.1.1', True)]
            alive = self.scanner.scan_hosts(['192.168.1.1'], max_workers=64)
            assert alive == {'192.168.1.1'}
            mock_batch.assert_called_once_with(
                ['192.168.1.1'], max_workers=64, progress=None, cancel_event=None
            )


class TestParseNetwork:
    """大网段解析（强制扫描）测试"""

    def test_default_rejects_large_network(self):
        """默认模式下 /16 应被拒绝"""
        with pytest.raises(ValueError):
            parse_network('172.16.0.0/16')

    def test_allow_large_accepts_slash_16(self):
        """allow_large=True 时 /16 可正常解析"""
        net = parse_network('172.16.0.0/16', allow_large=True)
        assert net.num_addresses == 65536

    def test_allow_large_still_rejects_slash_8(self):
        """即使 allow_large=True，超过 /16 的网段仍被拒绝"""
        with pytest.raises(ValueError):
            parse_network('10.0.0.0/8', allow_large=True)

    def test_small_network_unchanged(self):
        """小网段行为不变"""
        assert parse_network('192.168.1.0/24').num_addresses == 256


class TestPortScanner:
    """端口扫描器测试"""
    
    def setup_method(self):
        """测试前准备"""
        self.scanner = PortScanner(max_workers=10, timeout=0.5)
    
    @patch('socket.socket')
    def test_scan_port_open(self, mock_socket):
        """测试扫描开放端口"""
        mock_sock = MagicMock()
        mock_sock.connect_ex.return_value = 0
        # 代码使用 with socket.socket(...) as sock，需配置上下文管理器返回值
        mock_socket.return_value.__enter__.return_value = mock_sock

        port, is_open = self.scanner.scan_port('192.168.1.1', 80)
        assert port == 80
        assert is_open is True

    @patch('socket.socket')
    def test_scan_port_closed(self, mock_socket):
        """测试扫描关闭端口"""
        mock_sock = MagicMock()
        mock_sock.connect_ex.return_value = 1
        mock_socket.return_value.__enter__.return_value = mock_sock

        port, is_open = self.scanner.scan_port('192.168.1.1', 80)
        assert port == 80
        assert is_open is False
    
    def test_get_service_name(self):
        """测试获取服务名称"""
        assert self.scanner.get_service_name(22) == 'SSH'
        assert self.scanner.get_service_name(80) == 'HTTP'
        assert self.scanner.get_service_name(443) == 'HTTPS'
        assert self.scanner.get_service_name(99999) == 'Port 99999'


class TestARPScanner:
    """ARP扫描器测试"""
    
    def setup_method(self):
        """测试前准备"""
        self.scanner = ARPScanner()
    
    @patch('subprocess.run')
    def test_get_arp_table(self, mock_run):
        """测试获取ARP表"""
        mock_run.return_value = MagicMock(
            stdout='? (192.168.1.1) at aa:bb:cc:dd:ee:ff [ether] on eth0\n'
                   '? (192.168.1.2) at 22:33:44:55:66:77 [ether] on eth0\n'
        )
        
        entries = self.scanner.get_arp_table()
        assert len(entries) == 2
        assert entries[0]['ip'] == '192.168.1.1'
        assert entries[0]['mac'] == 'aa:bb:cc:dd:ee:ff'
    
    @patch('subprocess.run')
    def test_get_mac_by_ip(self, mock_run):
        """测试通过IP获取MAC"""
        mock_run.return_value = MagicMock(
            stdout='? (192.168.1.1) at aa:bb:cc:dd:ee:ff [ether] on eth0\n'
        )
        
        mac = self.scanner.get_mac_by_ip('192.168.1.1')
        assert mac == 'aa:bb:cc:dd:ee:ff'
    
    @patch('subprocess.run')
    def test_get_mac_by_ip_not_found(self, mock_run):
        """测试IP未找到"""
        mock_run.return_value = MagicMock(stdout='')
        
        mac = self.scanner.get_mac_by_ip('192.168.1.999')
        assert mac is None


if __name__ == '__main__':
    pytest.main([__file__, '-v'])
