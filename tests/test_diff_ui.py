#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""diff 导出（HTML / Markdown）与 TUI 状态列的回归测试

覆盖 docs/review-2026-12-29.md P3-2 的第 4、5 项：``to_diff_html`` / ``to_diff_markdown``
以及 TUI 结果表的「状态」列与 `d` 键"只看变化"。
"""

import asyncio
import uuid
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from src.database.history import diff_snapshots
from src.utils.export import Exporter


PREV = {
    '10.0.0.1': {'ip': '10.0.0.1', 'mac': 'aa:01', 'hostname': 'gw', 'vendor': 'Acme',
                 'device_type': '网关/路由器', 'open_ports': [80]},
    '10.0.0.2': {'ip': '10.0.0.2', 'mac': 'aa:02', 'hostname': 'pc', 'vendor': 'Acme',
                 'device_type': '电脑', 'open_ports': [445]},
}
CURR = {
    '10.0.0.1': {'ip': '10.0.0.1', 'mac': 'aa:01', 'hostname': 'gw', 'vendor': 'Acme',
                 'device_type': '网关/路由器', 'open_ports': [80, 3389]},
    '10.0.0.3': {'ip': '10.0.0.3', 'mac': 'aa:03', 'hostname': 'nas', 'vendor': 'Acme',
                 'device_type': '未知设备', 'open_ports': [22]},
}


def make_diff():
    diff = diff_snapshots(PREV, CURR)
    diff['previous_run'] = 1
    diff['current_run'] = 2
    return diff


class TestDiffHtmlExport:
    """差异 HTML 导出"""

    def test_sections_and_content(self, tmp_path):
        exporter = Exporter(output_dir=str(tmp_path))
        path = exporter.to_diff_html(make_diff(), 'diff.html')

        content = Path(path).read_text(encoding='utf-8')
        assert '10.0.0.3' in content          # 新设备
        assert '10.0.0.2' in content          # 已下线
        assert '+3389' in content             # 端口增量高亮
        assert 'Content-Security-Policy' in content

    def test_dynamic_content_is_escaped(self, tmp_path):
        """主机名等外部内容必须转义（与结果表同一套防 XSS 要求）"""
        diff = diff_snapshots({}, {
            '10.0.0.9': {'ip': '10.0.0.9', 'mac': 'aa:09',
                         'hostname': '<script>alert(1)</script>',
                         'vendor': '<img src=x>', 'device_type': '电脑',
                         'open_ports': []},
        })
        exporter = Exporter(output_dir=str(tmp_path))
        content = Path(exporter.to_diff_html(diff, 'd.html')).read_text(encoding='utf-8')

        assert '<script>alert(1)</script>' not in content
        assert '&lt;script&gt;' in content
        assert '<img src=x>' not in content

    def test_empty_diff_reports_no_changes(self, tmp_path):
        exporter = Exporter(output_dir=str(tmp_path))
        empty = diff_snapshots(PREV, PREV)
        content = Path(exporter.to_diff_html(empty, 'd.html')).read_text(encoding='utf-8')

        assert '没有变化' in content or 'No changes' in content


class TestDiffMarkdownExport:
    """差异 Markdown 导出"""

    def test_sections_present(self, tmp_path):
        exporter = Exporter(output_dir=str(tmp_path))
        content = Path(exporter.to_diff_markdown(make_diff(), 'd.md')).read_text(encoding='utf-8')

        assert '10.0.0.3' in content
        assert '已下线' in content or 'Went offline' in content
        assert '端口变化' in content or 'Port changes' in content

    def test_markdown_escapes_pipes(self, tmp_path):
        diff = diff_snapshots({}, {
            '10.0.0.9': {'ip': '10.0.0.9', 'mac': 'aa:09', 'hostname': 'a|b',
                         'vendor': 'v', 'device_type': '电脑', 'open_ports': []},
        })
        exporter = Exporter(output_dir=str(tmp_path))
        content = Path(exporter.to_diff_markdown(diff, 'd.md')).read_text(encoding='utf-8')
        assert 'a\\|b' in content

    def test_empty_diff(self, tmp_path):
        exporter = Exporter(output_dir=str(tmp_path))
        content = Path(exporter.to_diff_markdown(
            diff_snapshots(PREV, PREV), 'd.md')).read_text(encoding='utf-8')
        assert '没有变化' in content or 'No changes' in content


pytest.importorskip('textual')


def make_app(config=None):
    uri = f'file:app_{uuid.uuid4().hex}?mode=memory&cache=shared'
    merged = {'database': {'sqlite_path': uri}}
    merged.update(config or {})
    from src.tui.app import LanScannerApp

    with patch('src.tui.app.load_tui_config', return_value=merged):
        return LanScannerApp(config=merged)


DEVICE = {
    'ip': '10.0.0.1', 'mac': 'aa:01', 'vendor': 'Acme', 'device_type': '电脑',
    'hostname': 'pc', 'open_ports': [80], 'port_info': '80',
    'network': '10.0.0.0/24',
}


class TestTuiStatusColumn:
    """结果表的「状态」列与 d 键"""

    def test_status_column_is_first(self):
        from src.tui.app import results_columns

        assert results_columns()[0] in ('状态', 'Status')
        assert results_columns()[1] in ('IP地址', 'IP address')

    def test_apply_diff_marks_new_and_offline(self):
        async def scenario():
            app = make_app()
            async with app.run_test(size=(120, 40)) as pilot:
                await pilot.pause()
                app.apply_diff(make_diff())
                assert app._diff_status.get('10.0.0.3')          # 新设备
                assert app._diff_status.get('10.0.0.1')          # 端口变化
                assert len(app._offline_devices) == 1
                assert app._offline_devices[0]['ip'] == '10.0.0.2'

        asyncio.run(scenario())

    def test_offline_rows_rendered(self):
        async def scenario():
            app = make_app()
            async with app.run_test(size=(120, 40)) as pilot:
                await pilot.pause()
                app.apply_diff(make_diff())
                app._populate_table([DEVICE])
                table = app.query_one('#devices')
                # 1 台在线 + 1 台下线
                assert table.row_count == 2

        asyncio.run(scenario())

    def test_toggle_changes_filters_rows(self):
        async def scenario():
            unchanged = dict(DEVICE, ip='10.0.0.50', mac='aa:50', hostname='idle')
            app = make_app()
            async with app.run_test(size=(120, 40)) as pilot:
                await pilot.pause()
                app.devices = [dict(DEVICE), unchanged]
                app.apply_diff(make_diff())
                app._populate_table(app.devices)
                table = app.query_one('#devices')
                total = table.row_count
                # 2 台在线（1 台有变化、1 台无变化）+ 1 台下线
                assert total == 3

                app.action_toggle_changes()
                assert app._only_changes is True
                assert table.row_count == 2, '只看变化时过滤掉无变化的 10.0.0.50'
                assert '10.0.0.50' not in {app._row_map[k]['ip'] for k in app._row_map}

                app.action_toggle_changes()
                assert app._only_changes is False
                assert table.row_count == total

        asyncio.run(scenario())

    def test_toggle_without_diff_is_harmless(self):
        async def scenario():
            app = make_app()
            async with app.run_test(size=(120, 40)) as pilot:
                await pilot.pause()
                app._diff_status = {}
                app._offline_devices = []
                app.action_toggle_changes()   # 不应抛异常，也不切换状态
                assert app._only_changes is False

        asyncio.run(scenario())

    def test_scan_records_history_and_applies_diff(self):
        """一轮扫描结束后应写入历史（第二轮才会产生 diff）"""
        async def scenario():
            app = make_app()
            mock_scanner = MagicMock()
            mock_scanner.scan_networks.return_value = [dict(DEVICE)]
            env = {'local_ip': '10.0.0.5', 'hostname': 'h',
                   'gateway': '10.0.0.1', 'networks': ['10.0.0.0/24']}

            with patch('src.tui.app.collect_environment', return_value=env), \
                 patch('src.tui.app.build_scanner', return_value=mock_scanner):
                async with app.run_test(size=(120, 40)) as pilot:
                    await pilot.pause()

                    # 第一轮：没有上一轮，diff 为空
                    app._run_scan(['10.0.0.0/24'], set())
                    for _ in range(100):
                        await pilot.pause()
                        if not app.scanning:
                            break
                    assert app._last_diff is None

                    # 第二轮：与第一轮相比无变化
                    app._run_scan(['10.0.0.0/24'], set())
                    for _ in range(100):
                        await pilot.pause()
                        if not app.scanning:
                            break
                    assert app._last_diff is not None
                    assert app._last_diff['new'] == []
                    assert app._last_diff['offline'] == []

        asyncio.run(scenario())

    def test_history_failure_does_not_break_scan(self):
        """历史库不可用时扫描结果仍要正常显示"""
        async def scenario():
            app = make_app()
            mock_scanner = MagicMock()
            mock_scanner.scan_networks.return_value = [dict(DEVICE)]
            env = {'local_ip': '10.0.0.5', 'hostname': 'h',
                   'gateway': '10.0.0.1', 'networks': ['10.0.0.0/24']}

            with patch('src.tui.app.collect_environment', return_value=env), \
                 patch('src.tui.app.build_scanner', return_value=mock_scanner), \
                 patch('src.database.history.ScanHistoryStore',
                       side_effect=OSError('read-only fs')):
                async with app.run_test(size=(120, 40)) as pilot:
                    await pilot.pause()
                    app._run_scan(['10.0.0.0/24'], set())
                    for _ in range(100):
                        await pilot.pause()
                        if not app.scanning:
                            break

                    assert app.query_one('#devices').row_count == 1
                    assert app._last_diff is None

        asyncio.run(scenario())
