#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""TUI 冒烟测试：无头挂载、扫描流程、结果表填充、大网段辅助函数

未安装 textual 时整文件跳过（exe 打包机必装，开发机可选）。
"""

import asyncio
from unittest.mock import MagicMock, patch

import pytest

pytest.importorskip('textual')

from src.tui.app import LanScannerApp, ForceScanModal, results_columns
from src.tui.worker import describe_network, is_large_network, phase_label
from src.utils import i18n

FAKE_DEVICE = {
    'ip': '192.168.1.1',
    'mac': '00:50:56:11:22:33',
    'vendor': 'VMware',
    'device_type': '虚拟机',
    'hostname': 'gw',
    'open_ports': [80, 443],
    'port_info': '80, 443',
}


def make_app():
    """构建测试用 App（配置走内置默认值，不读外部文件）"""
    with patch('src.tui.app.load_tui_config', return_value={}):
        return LanScannerApp()


class TestLargeNetworkHelpers:
    """大网段标注与判断"""

    def test_describe_small_network(self):
        assert describe_network('192.168.1.0/24') == '192.168.1.0/24'

    def test_describe_large_network(self):
        text = describe_network('10.3.0.0/16')
        assert '65536' in text and '大网段' in text

    def test_is_large_network(self):
        assert is_large_network('10.3.0.0/16') is True
        assert is_large_network('192.168.1.0/24') is False
        assert is_large_network('bad-input') is False


class TestTUIApp:
    """无头冒烟测试（textual run_test 虚拟终端）"""

    def test_english_ui_strings(self, monkeypatch):
        """英文模式下列名、阶段文案、网段说明均切换为英文"""
        monkeypatch.setenv(i18n.LANGUAGE_ENV, 'en')
        i18n.reset_language()
        try:
            assert results_columns()[0] == 'IP address'
            assert phase_label('ping') == 'Ping sweep'
            text = describe_network('10.3.0.0/16')
            assert '65536' in text and 'large subnet' in text

            async def scenario():
                app = make_app()
                async with app.run_test(size=(120, 40)) as pilot:
                    await pilot.pause()
                    assert app.sub_title == 'LAN device discovery'
                    assert app.query_one('#btn-scan').label.plain == '▶ Scan (s)'

            asyncio.run(scenario())
        finally:
            i18n.reset_language()

    def test_mount_and_widgets(self):
        """应用可无头挂载，核心组件存在"""

        async def scenario():
            app = make_app()
            async with app.run_test(size=(120, 40)) as pilot:
                await pilot.pause()
                assert app.query_one('#devices') is not None
                assert app.query_one('#net-list') is not None
                assert app.query_one('#log') is not None
                assert app.query_one('#progress').total == 1

        asyncio.run(scenario())

    def test_scan_flow_fills_result_table(self):
        """触发扫描后结果表填充、进度完成、按钮恢复"""

        async def scenario():
            app = make_app()

            env = {
                'local_ip': '192.168.1.100',
                'hostname': 'test',
                'gateway': '192.168.1.1',
                'networks': ['192.168.1.0/24'],
            }
            mock_scanner = MagicMock()
            mock_scanner.scan_network.return_value = [dict(FAKE_DEVICE)]

            with patch('src.tui.app.collect_environment', return_value=env), \
                 patch('src.tui.app.build_scanner', return_value=mock_scanner):
                async with app.run_test(size=(120, 40)) as pilot:
                    await pilot.pause()
                    app._start_single('192.168.1.0/24')

                    table = app.query_one('#devices')
                    for _ in range(100):
                        await pilot.pause()
                        if table.row_count == 1:
                            break

                    assert table.row_count == 1, "结果表应出现 1 台设备"
                    assert app.scanning is False
                    assert mock_scanner.scan_network.call_args.kwargs['force'] is False

        asyncio.run(scenario())

    def test_large_network_shows_force_modal(self):
        """手动输入大网段弹出强制扫描确认弹窗"""

        async def scenario():
            app = make_app()
            with patch('src.tui.app.collect_environment', return_value={
                'local_ip': '192.168.1.100', 'hostname': 'test',
                'gateway': '192.168.1.1', 'networks': [],
            }):
                async with app.run_test(size=(120, 40)) as pilot:
                    await pilot.pause()
                    app._start_single('10.3.0.0/16')
                    await pilot.pause()

                    assert isinstance(app.screen, ForceScanModal)
                    assert app.scanning is False

                    # 模拟用户选择「强制全扫描」
                    app._on_force_decided(True)

                    for _ in range(50):
                        await pilot.pause()
                        if app.scanning:
                            break
                    assert app.scanning is True, "确认后应进入扫描状态"

        asyncio.run(scenario())
