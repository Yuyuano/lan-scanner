#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""TUI 冒烟测试：无头挂载、扫描流程、结果表填充、大网段辅助函数

未安装 textual 时整文件跳过（exe 打包机必装，开发机可选）。
"""

import asyncio
import uuid
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

pytest.importorskip('textual')

from src.tui.app import LanScannerApp, ForceScanModal, LargeNetworksModal, results_columns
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
    'network': '192.168.1.0/24',
}


def make_app():
    """构建测试用 App（配置走内置默认值；历史库用内存库避免污染用户数据）"""
    # 唯一命名的内存库：用例之间不共享历史记录
    uri = f'file:tui_{uuid.uuid4().hex}?mode=memory&cache=shared'
    config = {'database': {'sqlite_path': uri}}
    with patch('src.tui.app.load_tui_config', return_value=config):
        return LanScannerApp(config=config)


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
            assert results_columns()[0] == 'Status'
            assert results_columns()[1] == 'IP address'
            assert phase_label('ping') == 'Ping sweep'
            text = describe_network('10.3.0.0/16')
            assert '65536' in text and 'large subnet' in text

            async def scenario():
                app = make_app()
                async with app.run_test(size=(120, 40)) as pilot:
                    await pilot.pause()
                    assert app.sub_title == 'LAN device discovery'
                    assert app.query_one('#btn-scan').label.plain == '▶ Scan ticked (s)'
                    assert results_columns()[-1] == 'Network'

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
            mock_scanner.scan_networks.return_value = [dict(FAKE_DEVICE)]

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
                    kwargs = mock_scanner.scan_networks.call_args.kwargs
                    assert kwargs['shrink_large'] is True
                    assert kwargs['force_networks'] == set()

        asyncio.run(scenario())

    def test_multiple_networks_scanned_in_one_pass(self):
        """勾选多个网段后只调用一次 scan_networks（同时扫描，不逐段串行）"""

        async def scenario():
            app = make_app()
            env = {
                'local_ip': '192.168.1.100', 'hostname': 'test',
                'gateway': '192.168.1.1',
                'networks': ['192.168.1.0/24', '10.0.0.0/24', '172.16.0.0/24'],
            }
            mock_scanner = MagicMock()
            mock_scanner.scan_networks.return_value = [dict(FAKE_DEVICE)]

            with patch('src.tui.app.collect_environment', return_value=env), \
                 patch('src.tui.app.build_scanner', return_value=mock_scanner):
                async with app.run_test(size=(120, 40)) as pilot:
                    await pilot.pause()
                    app._checked_networks = ['192.168.1.0/24', '10.0.0.0/24']
                    app._run_scan(list(app._checked_networks), set())

                    table = app.query_one('#devices')
                    for _ in range(100):
                        await pilot.pause()
                        if table.row_count == 1:
                            break

                    assert mock_scanner.scan_networks.call_count == 1
                    assert mock_scanner.scan_network.call_count == 0
                    assert list(mock_scanner.scan_networks.call_args.args[0]) == [
                        '192.168.1.0/24', '10.0.0.0/24',
                    ]
                    assert app.scanning is False

        asyncio.run(scenario())

    def test_subnet_picker_modal_returns_selection(self):
        """多网段选择器返回（勾选列表, 强制列表），并可启动一次并发扫描"""

        async def scenario():
            app = make_app()
            mock_scanner = MagicMock()
            mock_scanner.scan_networks.return_value = []
            with patch('src.tui.app.collect_environment', return_value={
                'local_ip': '192.168.1.100', 'hostname': 'test',
                'gateway': '192.168.1.1',
                'networks': ['192.168.1.0/24', '10.3.0.0/16'],
            }), patch('src.tui.app.build_scanner', return_value=mock_scanner):
                async with app.run_test(size=(120, 40)) as pilot:
                    await pilot.pause()
                    app.action_scan_all()
                    await pilot.pause()

                    assert isinstance(app.screen, LargeNetworksModal)
                    # 大网段行额外带一个“强制”开关
                    assert len(app.screen.query('.force-switch')) == 1

                    app._on_multi_decided((['192.168.1.0/24', '10.3.0.0/16'], ['10.3.0.0/16']))

                    # mock 立刻返回，扫描可能已经结束；这里只等待 worker 落地
                    for _ in range(100):
                        await pilot.pause()
                        if mock_scanner.scan_networks.called:
                            break
                    assert mock_scanner.scan_networks.call_count == 1
                    assert list(mock_scanner.scan_networks.call_args.args[0]) == [
                        '192.168.1.0/24', '10.3.0.0/16',
                    ]
                    assert mock_scanner.scan_networks.call_args.kwargs['force_networks'] == {
                        '10.3.0.0/16'
                    }
                    assert mock_scanner.scan_networks.call_args.kwargs['shrink_large'] is True
                    assert app._checked_networks == ['192.168.1.0/24', '10.3.0.0/16']

        asyncio.run(scenario())

    def test_enter_ticks_subnets_additively_and_s_scans_once(self):
        """列表回车累加勾选（☐→☑），s 把勾选的网段合并为一轮同时扫描"""

        async def scenario():
            app = make_app()
            mock_scanner = MagicMock()
            mock_scanner.scan_networks.return_value = []
            env = {
                'local_ip': '192.168.1.100', 'hostname': 'test',
                'gateway': '192.168.1.1',
                'networks': ['192.168.1.0/24', '10.0.0.0/24'],
            }
            with patch('src.tui.app.collect_environment', return_value=env), \
                 patch('src.tui.app.build_scanner', return_value=mock_scanner):
                async with app.run_test(size=(120, 40)) as pilot:
                    await pilot.pause()
                    labels = list(app.query('#net-list Label'))
                    assert labels[0].content.startswith('☐'), '初始未勾选'

                    items = list(app.query('#net-list > ListItem'))
                    for item in items[:2]:
                        app.on_list_view_selected(SimpleNamespace(item=item))
                    await pilot.pause()

                    labels = list(app.query('#net-list Label'))
                    assert all(label.content.startswith('☑') for label in labels[:2]), \
                        "回车后两段都应显示已勾选"
                    assert app._checked_networks == ['192.168.1.0/24', '10.0.0.0/24']

                    app.action_start_scan()
                    for _ in range(100):
                        await pilot.pause()
                        if mock_scanner.scan_networks.called:
                            break

                    assert mock_scanner.scan_networks.call_count == 1, "两段应合并为一次扫描"
                    assert list(mock_scanner.scan_networks.call_args.args[0]) == [
                        '192.168.1.0/24', '10.0.0.0/24',
                    ]

                    # 取消勾选后只保留剩余网段
                    app._toggle_checked('10.0.0.0/24')
                    assert app._checked_networks == ['192.168.1.0/24']

        asyncio.run(scenario())

    def test_invalid_ports_input_blocks_scan(self):
        """端口写法非法时不启动扫描"""

        async def scenario():
            app = make_app()
            mock_scanner = MagicMock()
            with patch('src.tui.app.collect_environment', return_value={
                'local_ip': '192.168.1.100', 'hostname': 'test',
                'gateway': '192.168.1.1', 'networks': [],
            }), patch('src.tui.app.build_scanner', return_value=mock_scanner):
                async with app.run_test(size=(120, 40)) as pilot:
                    await pilot.pause()
                    app.query_one('#ports-input').value = '22,abc'
                    app._run_scan(['192.168.1.0/24'], set())
                    await pilot.pause()

                    assert app.scanning is False, '非法端口输入不应启动扫描'
                    mock_scanner.scan_networks.assert_not_called()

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
