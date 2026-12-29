#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Windows 原生 ICMP（``IcmpSendEcho``）路径的回归测试

`tests/test_scanner.py` 用一个 autouse fixture 把 ``_ICMP_API`` 恒置为 ``None``，
因此**主力路径（Windows 原生 ICMP）此前零覆盖**（REVIEW.md T2）。本文件直接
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
        if reply_count:
            reply = ctypes.cast(buffer, ctypes.POINTER(ping_scanner._ICMP_ECHO_REPLY))
            reply.contents.status = reply_status
        return reply_count

    return (create, send, close)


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
