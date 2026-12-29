#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Windows 原生 ICMP（``IcmpSendEcho``）路径的回归测试

`tests/test_scanner.py` 用一个 autouse fixture 把 ``_ICMP_API`` 恒置为 ``None``，
因此**主力路径（Windows 原生 ICMP）此前零覆盖**（docs/review-2026-12-29.md T2）。本文件直接
对 ``_icmp_ping_windows()`` 注入假的 API 三元组，不依赖真实网卡与权限。

同时覆盖两条回退分支：
- 句柄创建失败 → 返回 ``None``，由 ``ping()`` 回退 subprocess；
- ``IcmpSendEcho`` 返回 0（超时/不可达）→ 返回 ``False``。
"""

import ctypes
from unittest.mock import MagicMock, patch

import pytest

from src.scanner import ping_scanner
from src.scanner.ping_scanner import PingScanner, _icmp_ping_windows


def _fake_api(reply_status: int = 0, reply_count: int = 1, handle: int = 1234):
    """
    构造假的 (IcmpCreateFile, IcmpSendEcho, IcmpCloseHandle) 三元组

    ``send`` 会校验 DestinationAddress 是**整数**（与真实 Win32 签名一致）：
    旧实现传的是 ``ctypes.c_ulong`` 对象，构造它时依赖 ``c_ulong`` 的字节宽度
    ——Windows 4 字节、Linux/macOS 8 字节，导致本用例在非 Windows 平台报
    ``Buffer size too small``。这里显式断言，任何平台都能复现该缺陷。

    Args:
        reply_status: 写入回复结构体的 IP_STATUS（0 = IP_SUCCESS）
        reply_count: IcmpSendEcho 的返回值（0 表示失败/超时）
        handle: IcmpCreateFile 返回的句柄

    Returns:
        tuple: (create, send, close) 三个 mock
    """
    create = MagicMock(return_value=handle)
    close = MagicMock()

    def send(handle_arg, address, payload, size, options, buffer, reply_size, timeout):
        """把状态写进回复缓冲区，模拟 iphlpapi 的行为"""
        if not isinstance(address, int):
            raise TypeError(f'DestinationAddress must be int, got {type(address)!r}')
        if reply_count:
            reply = ctypes.cast(buffer, ctypes.POINTER(ping_scanner._ICMP_ECHO_REPLY))
            reply.contents.status = reply_status
        return reply_count

    return (create, send, close)


class TestDestinationAddress:
    """IPAddr 转换必须与平台无关"""

    def test_address_is_plain_int(self):
        assert isinstance(ping_scanner._win_address('10.0.0.1'), int)

    def test_address_keeps_network_byte_order(self):
        """Windows 的 IcmpSendEcho 要的就是网络字节序的 DWORD"""
        import socket as _socket

        raw = _socket.inet_aton('192.168.1.1')
        assert ping_scanner._win_address('192.168.1.1') == int.from_bytes(raw, 'little')

    @pytest.mark.parametrize('ip', ['10.0.0.1', '192.168.1.254', '255.255.255.255'])
    def test_address_never_depends_on_c_ulong_width(self, ip):
        """回归：c_ulong 在 Linux 是 8 字节，不能再用 from_buffer_copy 解析 4 字节"""
        value = ping_scanner._win_address(ip)
        assert 0 <= value <= 0xFFFFFFFF


class TestNativeIcmpSuccess:
    """status == IP_SUCCESS 时判定存活"""

    def test_status_success_returns_true(self):
        api = _fake_api(reply_status=0)
        assert _icmp_ping_windows('10.0.0.1', 1000, api) is True

    def test_nonzero_status_returns_false(self):
        # IP_REQ_TIMED_OUT = 11010
        api = _fake_api(reply_status=11010)
        assert _icmp_ping_windows('10.0.0.1', 1000, api) is False

    def test_zero_reply_count_returns_false(self):
        """IcmpSendEcho 返回 0 表示没有收到任何回复"""
        api = _fake_api(reply_count=0)
        assert _icmp_ping_windows('10.0.0.1', 1000, api) is False

    def test_handle_is_closed_on_success(self):
        api = _fake_api()
        _icmp_ping_windows('10.0.0.1', 1000, api)
        api[2].assert_called_once()

    def test_handle_is_closed_on_exception(self):
        """即使发送过程抛异常，句柄也必须释放（finally 分支）"""
        create, _, close = _fake_api()
        exploding_send = MagicMock(side_effect=OSError('boom'))
        api = (create, exploding_send, close)

        with pytest.raises(OSError):
            _icmp_ping_windows('10.0.0.1', 1000, api)
        close.assert_called_once()


class TestNativeIcmpFallback:
    """句柄创建失败必须回退到 subprocess，而不是把主机判死"""

    def test_invalid_handle_returns_none(self):
        api = _fake_api(handle=0)
        assert _icmp_ping_windows('10.0.0.1', 1000, api) is None

    def test_ping_falls_back_to_subprocess(self):
        scanner = PingScanner(max_workers=2, timeout=0.1)
        api = _fake_api(handle=0)   # 模拟句柄不可用

        with patch.object(ping_scanner, '_ICMP_API', api), \
                patch.object(ping_scanner.os, 'name', 'nt'), \
                patch('subprocess.run', return_value=MagicMock(returncode=0)) as run_mock:
            assert scanner.ping('10.0.0.1') is True

        run_mock.assert_called_once()
        # 回退时用的是 System32 下的绝对路径（CWE-426）
        assert '-n' in run_mock.call_args.args[0]

    def test_native_exception_falls_back(self):
        scanner = PingScanner(max_workers=2, timeout=0.1)
        create, _, close = _fake_api()
        api = (create, MagicMock(side_effect=OSError('icmp broke')), close)

        with patch.object(ping_scanner, '_ICMP_API', api), \
                patch.object(ping_scanner.os, 'name', 'nt'), \
                patch('subprocess.run', return_value=MagicMock(returncode=0)) as run_mock:
            assert scanner.ping('10.0.0.1') is True

        run_mock.assert_called_once()

    def test_native_success_skips_subprocess(self):
        """原生 ICMP 成功时不得再 spawn 一个 ping 进程"""
        scanner = PingScanner(max_workers=2, timeout=0.1)
        api = _fake_api(reply_status=0)

        with patch.object(ping_scanner, '_ICMP_API', api), \
                patch.object(ping_scanner.os, 'name', 'nt'), \
                patch('subprocess.run') as run_mock:
            assert scanner.ping('10.0.0.1') is True

        run_mock.assert_not_called()


class TestIcmpTimeouts:
    """超时参数落到 API 调用上"""

    def test_timeout_is_passed_in_milliseconds(self):
        captured = {}

        create = MagicMock(return_value=1234)
        close = MagicMock()

        def send(handle, address, payload, size, options, buffer, reply_size, timeout):
            captured['timeout'] = timeout
            return 1

        scanner = PingScanner(max_workers=2, timeout=1.5)
        with patch.object(ping_scanner, '_ICMP_API', (create, send, close)), \
                patch.object(ping_scanner.os, 'name', 'nt'):
            scanner.ping('10.0.0.1')

        assert captured['timeout'] == 1500

    def test_timeout_never_below_one_ms(self):
        captured = {}

        create = MagicMock(return_value=1234)
        close = MagicMock()

        def send(handle, address, payload, size, options, buffer, reply_size, timeout):
            captured['timeout'] = timeout
            return 1

        scanner = PingScanner(max_workers=2, timeout=0.1)   # 100ms
        with patch.object(ping_scanner, '_ICMP_API', (create, send, close)), \
                patch.object(ping_scanner.os, 'name', 'nt'):
            scanner.ping('10.0.0.1')

        assert captured['timeout'] >= 1
