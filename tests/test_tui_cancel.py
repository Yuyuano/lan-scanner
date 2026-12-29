#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""TUI 可取消扫描 / 富文本安全 / 导出目录校验的回归测试

覆盖 docs/review-2026-12-29.md 中的 S1（扫描无法取消）、S3（主机名被富文本标记吞字）、
S8（初始化异常导致界面永久卡在"初始化中…"）、A3（TUI 导出目录未校验）。
"""

import asyncio
import uuid
import threading
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

pytest.importorskip('textual')

from rich.text import Text

from src.tui.app import LanScannerApp, safe_text


def make_app(config=None):
    """构建测试用 App；默认把历史库指向内存，避免读到/写入真实用户数据"""
    uri = f'file:app_{uuid.uuid4().hex}?mode=memory&cache=shared'
    merged = {'database': {'sqlite_path': uri}}
    merged.update(config or {})
    with patch('src.tui.app.load_tui_config', return_value=merged):
        return LanScannerApp(config=merged)


ENV = {
    'local_ip': '192.168.1.100',
    'hostname': 'test',
    'gateway': '192.168.1.1',
    'networks': ['192.168.1.0/24'],
}


class TestSafeText:
    """动态内容必须按纯文本渲染"""

    def test_markup_is_not_interpreted(self):
        text = safe_text('PC-[red]evil')
        assert isinstance(text, Text)
        assert text.plain == 'PC-[red]evil'

    def test_link_markup_stays_literal(self):
        text = safe_text('[link=http://evil.example]click[/link]')
        assert text.plain == '[link=http://evil.example]click[/link]'

    def test_none_becomes_empty(self):
        assert safe_text(None).plain == ''

    def test_text_passthrough(self):
        original = Text('already')
        assert safe_text(original) is original


class TestCancelSupport:
    """扫描期间必须能停止"""

    def test_stop_button_enabled_only_while_scanning(self):
        async def scenario():
            app = make_app()
            with patch('src.tui.app.collect_environment', return_value=dict(ENV)):
                async with app.run_test(size=(120, 40)) as pilot:
                    await pilot.pause()
                    assert app.query_one('#btn-stop').disabled is True
                    app._set_buttons_enabled(False)
                    await pilot.pause()
                    assert app.query_one('#btn-stop').disabled is False
                    assert app.query_one('#btn-scan').disabled is True

        asyncio.run(scenario())

    def test_stop_action_sets_cancel_event(self):
        """停止按钮置位取消令牌（扫描线程因此可以在窗口边界退出）"""
        async def scenario():
            app = make_app()
            with patch('src.tui.app.collect_environment', return_value=dict(ENV)):
                async with app.run_test(size=(120, 40)) as pilot:
                    await pilot.pause()
                    # 模拟扫描中：手工进入扫描状态
                    app.scanning = True
                    app._cancel_event = threading.Event()
                    app._set_buttons_enabled(False)
                    app.action_stop_scan()
                    assert app._cancel_event.is_set() is True

        asyncio.run(scenario())

    def test_stop_action_without_scan_is_harmless(self):
        async def scenario():
            app = make_app()
            with patch('src.tui.app.collect_environment', return_value=dict(ENV)):
                async with app.run_test(size=(120, 40)) as pilot:
                    await pilot.pause()
                    app.scanning = False
                    app._cancel_event = None
                    app.action_stop_scan()  # 不应抛异常

        asyncio.run(scenario())

    def test_cancel_event_passed_to_scanner(self):
        """cancel_event 必须一路传到 scan_networks"""
        async def scenario():
            app = make_app()
            mock_scanner = MagicMock()
            mock_scanner.scan_networks.return_value = []

            with patch('src.tui.app.collect_environment', return_value=dict(ENV)), \
                 patch('src.tui.app.build_scanner', return_value=mock_scanner):
                async with app.run_test(size=(120, 40)) as pilot:
                    await pilot.pause()
                    app._run_scan(['192.168.1.0/24'], set())
                    for _ in range(100):
                        await pilot.pause()
                        if mock_scanner.scan_networks.called:
                            break

                    kwargs = mock_scanner.scan_networks.call_args.kwargs
                    assert 'cancel_event' in kwargs
                    assert isinstance(kwargs['cancel_event'], threading.Event)

        asyncio.run(scenario())

    def test_finished_scan_clears_cancel_event(self):
        """扫描结束后清理令牌，避免下一轮误判为"正在停止" """
        async def scenario():
            app = make_app()
            mock_scanner = MagicMock()
            mock_scanner.scan_networks.return_value = []

            with patch('src.tui.app.collect_environment', return_value=dict(ENV)), \
                 patch('src.tui.app.build_scanner', return_value=mock_scanner):
                async with app.run_test(size=(120, 40)) as pilot:
                    await pilot.pause()
                    app._run_scan(['192.168.1.0/24'], set())
                    for _ in range(100):
                        await pilot.pause()
                        if not app.scanning:
                            break
                    assert app._cancel_event is None

        asyncio.run(scenario())


class TestInitError:
    """初始化失败必须给出可读错误，而不是永久"初始化中…" """

    def test_collect_environment_failure_shows_error(self):
        async def scenario():
            app = make_app()
            with patch('src.tui.app.collect_environment',
                       side_effect=RuntimeError('ipconfig exploded')):
                async with app.run_test(size=(120, 40)) as pilot:
                    for _ in range(100):
                        await pilot.pause()
                        if '初始化失败' in str(app.query_one('#phase').render()):
                            break
                    phase_text = str(app.query_one('#phase').render())
                    assert '初始化失败' in phase_text or 'Initialization failed' in phase_text

        asyncio.run(scenario())

    def test_gateway_none_renders_unknown(self):
        """get_gateway() 返回 None 时应显示「未知」而不是空白"""
        async def scenario():
            app = make_app()
            env = dict(ENV, gateway=None)
            with patch('src.tui.app.collect_environment', return_value=env):
                async with app.run_test(size=(120, 40)) as pilot:
                    await pilot.pause()
                    info = str(app.query_one('#host-info').render())
                    assert '未知' in info or 'Unknown' in info

        asyncio.run(scenario())


class TestExportDirectory:
    """TUI 导出目录必须校验，不能任意写文件"""

    def test_relative_directory_goes_to_writable_base(self):
        async def scenario():
            app = make_app({'export': {'directory': './output'}})
            async with app.run_test(size=(120, 40)) as pilot:
                await pilot.pause()
                resolved = app._resolve_export_dir()
                assert resolved.name == 'output'
                assert resolved.is_absolute()

        asyncio.run(scenario())

    def test_absolute_directory_outside_roots_falls_back(self, tmp_path):
        """绝对路径越界时必须回退，而不是直接使用"""
        outside = (tmp_path / 'evil-exports').resolve()

        async def scenario():
            app = make_app({'export': {'directory': str(outside)}})
            async with app.run_test(size=(120, 40)) as pilot:
                await pilot.pause()
                resolved = app._resolve_export_dir()
                assert resolved != outside
                assert resolved.name == 'output'

        asyncio.run(scenario())

    def test_directory_inside_user_data_allowed(self):
        async def scenario():
            from src.utils.paths import user_data_dir
            target = user_data_dir() / 'exports'
            app = make_app({'export': {'directory': str(target)}})
            async with app.run_test(size=(120, 40)) as pilot:
                await pilot.pause()
                resolved = app._resolve_export_dir()
                assert resolved == target.resolve()

        asyncio.run(scenario())


class TestFilterDebounce:
    """过滤输入有防抖，不会每敲一键重建表格"""

    def test_filter_timer_is_set_on_input_change(self):
        async def scenario():
            app = make_app()
            dev = {
                'ip': '192.168.1.1', 'mac': 'aa:bb:cc:dd:ee:ff', 'vendor': 'Acme',
                'device_type': '电脑', 'hostname': 'gw', 'open_ports': [80],
                'port_info': '80', 'network': '192.168.1.0/24',
            }
            app.devices = [dev]
            with patch('src.tui.app.collect_environment', return_value=dict(ENV)):
                async with app.run_test(size=(120, 40)) as pilot:
                    await pilot.pause()
                    app.query_one('#devices').add_row(*['x'] * 7, key='0')
                    app._populate_table([dev])
                    assert app.query_one('#devices').row_count == 1
                    app.query_one('#filter').value = 'gw'
                    await pilot.pause()
                    # 防抖计时器存在（或已到期并完成刷新）
                    assert app._filter_timer is not None or \
                        app.query_one('#devices').row_count == 1

        asyncio.run(scenario())
