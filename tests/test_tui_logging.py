#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""TUI 日志隔离回归测试

覆盖故障场景：TUI 运行期间（以及启动前的配置加载阶段）任何 ``src.*``
logger 都不允许再向终端写原始日志，否则会覆盖 Textual 全屏界面。
"""

import asyncio
import io
import logging
import sys
from unittest.mock import MagicMock, patch

import pytest

pytest.importorskip('textual')

from src.tui import log_bridge
from src.tui.app import LanScannerApp
from src.utils import logger as logger_module
from src.utils.logger import setup_logger

FAKE_DEVICE = {
    'ip': '192.168.1.10',
    'mac': '00:50:56:11:22:33',
    'vendor': 'VMware',
    'device_type': '虚拟机',
    'hostname': 'probe',
    'open_ports': [80],
    'port_info': '80',
    'network': '192.168.1.0/24',
}


@pytest.fixture
def console_stream():
    """把共享控制台流的真实目标替换为 StringIO，并确保闸门开启"""
    stream_wrapper = logger_module.get_console_stream()
    original_stream = stream_wrapper._stream
    original_enabled = logger_module.set_console_enabled(True)
    captured = io.StringIO()
    stream_wrapper._stream = captured
    try:
        yield captured
    finally:
        stream_wrapper._stream = original_stream
        logger_module.set_console_enabled(original_enabled)


def _console_handlers(logger: logging.Logger):
    """返回 logger 上的控制台 handler（排除文件 / TUI 桥接 handler）"""
    return [
        handler for handler in logger.handlers
        if isinstance(handler, logging.StreamHandler)
        and not isinstance(handler, logging.FileHandler)
        and not isinstance(handler, log_bridge.TUILogHandler)
    ]


class TestConsoleGate:
    """共享控制台流闸门"""

    def test_gate_blocks_existing_and_late_loggers(self, console_stream):
        existing = setup_logger('src.tests.logging.existing')
        existing.info('可见日志')
        assert '可见日志' in console_stream.getvalue()

        console_stream.seek(0)
        console_stream.truncate(0)

        previous = logger_module.set_console_enabled(False)
        try:
            existing.info('静音后不应出现')
            # 模拟 TUI 运行期间才首次导入的模块：新建 logger 也必须静音
            late = setup_logger('src.tests.logging.late_module')
            late.warning('迟到的模块日志不应出现')
            assert console_stream.getvalue() == ''
        finally:
            logger_module.set_console_enabled(previous)

        existing.info('恢复后可见')
        assert '恢复后可见' in console_stream.getvalue()


class TestConsoleMute:
    """log_bridge 静音 / 恢复"""

    def test_mute_keeps_handlers_but_silences_output(self, console_stream):
        logger = setup_logger('src.scanner.port_scanner')
        handler_count = len(logger.handlers)
        assert _console_handlers(logger), "setup_logger 应存在控制台 handler"

        token = log_bridge.mute_console_logging()
        try:
            logger.info('静音探针')
            assert console_stream.getvalue() == ''
            assert len(logger.handlers) == handler_count, "静音不应摘掉 handler"
            assert all(
                handler.stream is log_bridge._NULL_STREAM
                for handler in _console_handlers(logger)
            ), "静音期间控制台 handler 应指向哑流"
        finally:
            log_bridge.restore_console_logging(token)

        logger.info('恢复探针')
        assert '恢复探针' in console_stream.getvalue()
        assert all(
            handler.stream is not log_bridge._NULL_STREAM
            for handler in _console_handlers(logger)
        )

    def test_shared_handler_is_restored(self, console_stream):
        """同一个 handler 挂在多个 logger 上时，恢复后不得残留哑流

        pytest 的 LogCaptureHandler 会同时挂到多个 logger；若静音时按
        (handler, stream) 重复记录，恢复阶段会把哑流当成原始流写回。
        """
        shared = logging.StreamHandler(io.StringIO())
        logger_a = setup_logger('src.tests.shared_handler.a')
        logger_b = setup_logger('src.tests.shared_handler.b')
        logger_a.addHandler(shared)
        logger_b.addHandler(shared)
        original = shared.stream
        try:
            token = log_bridge.mute_console_logging()
            try:
                assert shared.stream is log_bridge._NULL_STREAM
            finally:
                log_bridge.restore_console_logging(token)
            assert shared.stream is original
        finally:
            logger_a.removeHandler(shared)
            logger_b.removeHandler(shared)

    def test_mute_disables_last_resort(self, console_stream, monkeypatch):
        """无 handler 的第三方 logger 不得通过 lastResort 写 stderr"""
        stray = logging.getLogger('thirdparty.stray')
        stray.handlers = []
        stray.propagate = False

        fake_stderr = io.StringIO()
        monkeypatch.setattr(sys, 'stderr', fake_stderr)

        token = log_bridge.mute_console_logging()
        try:
            stray.error('不应写到 stderr')
            assert fake_stderr.getvalue() == ''
        finally:
            log_bridge.restore_console_logging(token)

        stray.error('恢复后应写到 stderr')
        assert '恢复后应写到 stderr' in fake_stderr.getvalue()

    def test_nested_mute_restores_once(self, console_stream):
        logger = setup_logger('src.scanner.arp_scanner')
        outer = log_bridge.mute_console_logging()
        inner = log_bridge.mute_console_logging()
        try:
            logger.info('嵌套静音')
            assert console_stream.getvalue() == ''
        finally:
            log_bridge.restore_console_logging(inner)
            logger.info('内层恢复后仍应静音')
            assert console_stream.getvalue() == ''
            log_bridge.restore_console_logging(outer)

        logger.info('全部恢复')
        assert '全部恢复' in console_stream.getvalue()


class TestTUIScanIsolation:
    """真实 App + 扫描线程：终端流不得出现任何日志"""

    def test_scan_never_writes_to_console_stream(self, console_stream):
        async def scenario():
            env = {
                'local_ip': '192.168.1.100',
                'hostname': 'test',
                'gateway': '192.168.1.1',
                'networks': ['192.168.1.0/24'],
            }

            def fake_scan(network, **kwargs):
                """扫描线程内：既有模块日志 + 运行期新建 logger 的日志"""
                logging.getLogger('src.scanner.network_scanner').info('扫描探针')
                late = setup_logger('src.scanner.late_probe')
                late.warning('迟到模块探针')
                return [dict(FAKE_DEVICE)]

            mock_scanner = MagicMock()
            mock_scanner.scan_networks.side_effect = fake_scan

            with patch('src.tui.app.collect_environment', return_value=env), \
                 patch('src.tui.app.build_scanner', return_value=mock_scanner), \
                 patch('src.tui.app.load_tui_config', return_value={}):
                app = LanScannerApp()
                try:
                    async with app.run_test(size=(120, 40)) as pilot:
                        await pilot.pause()
                        app._start_single('192.168.1.0/24')
                        for _ in range(100):
                            await pilot.pause()
                            if not app.scanning:
                                break
                        await pilot.pause()

                        assert app.devices, "扫描结果应写入界面"
                        log_widget = app.query_one('#log')
                        assert log_widget.lines, "扫描日志应进入界面日志面板"
                finally:
                    # 异常时兜底恢复，避免污染后续用例
                    log_bridge.restore_console_logging(app._muted_console)
                    app._muted_console = None

        asyncio.run(scenario())
        assert console_stream.getvalue() == '', "扫描期间不得向终端写日志"
