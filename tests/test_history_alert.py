#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""扫描历史 / diff / 告警 / CLI 契约的回归测试

覆盖 docs/review-2026-12-29.md 的 P3-1（CLI `--json` + 语义化退出码）、P3-2（历史 + diff）、
P3-3（告警）与 P2-1（配置面）：这些功能此前要么不存在，要么"调了没反应"。
"""

import json
import sqlite3
import subprocess
import sys
import uuid
from pathlib import Path

import pytest

from src.database.history import (
    ScanHistoryStore,
    default_db_path,
    devices_to_snapshots,
    diff_snapshots,
    is_empty_diff,
)

ROOT = Path(__file__).resolve().parent.parent


DEVICE_A = {
    'ip': '10.0.0.1',
    'mac': 'aa:bb:cc:dd:ee:01',
    'hostname': 'gw',
    'vendor': 'Acme',
    'device_type': '网关/路由器',
    'open_ports': [80, 443],
}
DEVICE_B = {
    'ip': '10.0.0.2',
    'mac': 'aa:bb:cc:dd:ee:02',
    'hostname': 'pc',
    'vendor': 'Acme',
    'device_type': '电脑',
    'open_ports': [445],
}


@pytest.fixture
def store():
    """每个用例独立的命名内存库（互不污染，且跨连接可见）"""
    uri = f'file:history_{uuid.uuid4().hex}?mode=memory&cache=shared'
    instance = ScanHistoryStore(uri)
    yield instance
    instance.close()


class TestHistoryStore:
    """历史落库与读取"""

    def test_record_and_read_roundtrip(self, store):
        run_id = store.record_run(['10.0.0.0/24'], [DEVICE_A, DEVICE_B], version='1.3.0')

        meta = store.get_run(run_id)
        assert meta['networks'] == '10.0.0.0/24'
        assert meta['total_devices'] == 2
        assert meta['version'] == '1.3.0'

        observations = store.get_observations(run_id)
        assert set(observations) == {'10.0.0.1', '10.0.0.2'}
        assert observations['10.0.0.1']['open_ports'] == [80, 443]

    def test_latest_run_id_and_exclusion(self, store):
        first = store.record_run(['10.0.0.0/24'], [DEVICE_A])
        second = store.record_run(['10.0.0.0/24'], [DEVICE_B])

        assert store.latest_run_id() == second
        assert store.latest_run_id(exclude_id=second) == first
        assert store.latest_run_id(exclude_id=first) is None

    def test_no_runs(self, store):
        assert store.has_runs() is False
        assert store.latest_run_id() is None

    def test_history_is_newest_first(self, store):
        store.record_run(['10.0.0.0/24'], [DEVICE_A])
        store.record_run(['10.0.0.0/24'], [DEVICE_B])

        rows = store.history(limit=10)
        assert len(rows) == 2
        assert rows[0]['id'] > rows[1]['id']

    def test_empty_run_recorded(self, store):
        """一轮扫描没发现设备也应记录（"因此全部下线"是有效结论）"""
        run_id = store.record_run(['10.0.0.0/24'], [])
        assert store.get_run(run_id)['total_devices'] == 0
        assert store.get_observations(run_id) == {}

    def test_db_path_defaults_to_user_data_dir(self):
        path = default_db_path(None)
        assert path.is_absolute()
        assert path.name == 'lan_scanner.db'

    def test_db_path_allows_explicit_absolute(self, tmp_path):
        target = tmp_path / 'custom.db'
        assert default_db_path(str(target)) == target

    def test_db_path_passes_through_memory(self):
        assert str(default_db_path(':memory:')) == ':memory:'

    def test_relative_path_goes_to_user_dir(self):
        """相对路径不能落到只读的安装目录（AppImage / .app 的风险点）"""
        path = default_db_path('./data/lan_scanner.db')
        assert path.is_absolute()
        assert 'lan_scanner.db' == path.name


class TestDiff:
    """diff 的三类变化与设备身份识别"""

    def test_new_offline_and_port_change(self, store):
        run_a = store.record_run(['10.0.0.0/24'], [DEVICE_A, DEVICE_B])
        run_b = store.record_run(
            ['10.0.0.0/24'],
            [
                dict(DEVICE_A, open_ports=[80, 443, 3389]),
                {'ip': '10.0.0.3', 'mac': 'aa:bb:cc:dd:ee:03', 'hostname': 'nas',
                 'vendor': 'Acme', 'device_type': '未知设备', 'open_ports': [22]},
            ],
        )

        diff = diff_snapshots(
            store.get_observations(run_a), store.get_observations(run_b)
        )

        assert [d['ip'] for d in diff['new']] == ['10.0.0.3']
        assert [d['ip'] for d in diff['offline']] == ['10.0.0.2']
        assert len(diff['changed']) == 1
        change = diff['changed'][0]
        assert change['ip'] == '10.0.0.1'
        assert change['added_ports'] == [3389]
        assert change['removed_ports'] == []
        assert change['previous_ports'] == [80, 443]

    def test_identical_scans_produce_empty_diff(self, store):
        run_a = store.record_run(['10.0.0.0/24'], [DEVICE_A, DEVICE_B])
        run_b = store.record_run(['10.0.0.0/24'], [DEVICE_A, DEVICE_B])

        diff = diff_snapshots(
            store.get_observations(run_a), store.get_observations(run_b)
        )
        assert is_empty_diff(diff) is True

    def test_port_removal_detected(self):
        prev = devices_to_snapshots([dict(DEVICE_A, open_ports=[80, 443, 8080])])
        curr = devices_to_snapshots([dict(DEVICE_A, open_ports=[80])])

        diff = diff_snapshots(prev, curr)
        assert diff['changed'][0]['removed_ports'] == [443, 8080]
        assert diff['changed'][0]['added_ports'] == []

    def test_mac_identity_survives_dhcp_move(self):
        """同一台设备换了 IP 不应被误判为「下线 + 新上线」"""
        prev = devices_to_snapshots([DEVICE_A])
        curr = devices_to_snapshots([dict(DEVICE_A, ip='10.0.0.77')])

        diff = diff_snapshots(prev, curr)
        assert diff['new'] == []
        assert diff['offline'] == []
        assert diff['changed'] == []

    def test_unknown_mac_falls_back_to_ip(self):
        a = {'ip': '10.0.0.9', 'mac': '未知', 'hostname': 'x', 'vendor': 'y',
             'device_type': 'z', 'open_ports': []}
        prev = devices_to_snapshots([a])
        curr = devices_to_snapshots([dict(a, ip='10.0.0.10')])

        diff = diff_snapshots(prev, curr)
        assert len(diff['new']) == 1
        assert len(diff['offline']) == 1

    def test_diff_results_sorted_by_ip(self):
        prev = {}
        curr = devices_to_snapshots([
            {'ip': '10.0.0.20', 'mac': 'aa' * 6, 'open_ports': []},
            {'ip': '10.0.0.3', 'mac': 'bb' * 6, 'open_ports': []},
            {'ip': '10.0.0.100', 'mac': 'cc' * 6, 'open_ports': []},
        ])

        diff = diff_snapshots(prev, curr)
        assert [d['ip'] for d in diff['new']] == [
            '10.0.0.3', '10.0.0.20', '10.0.0.100',
        ]


class TestWebhookSecurity:
    """webhook 的协议与脱敏约束"""

    def test_https_allowed(self):
        from src.alert.notifier import validate_webhook_url

        assert validate_webhook_url('https://example.com/hook')

    def test_http_rejected_by_default(self):
        from src.alert.notifier import validate_webhook_url

        with pytest.raises(ValueError):
            validate_webhook_url('http://example.com/hook')

    def test_http_allowed_with_flag(self):
        from src.alert.notifier import validate_webhook_url

        assert validate_webhook_url('http://127.0.0.1:8000/h', allow_http=True)

    @pytest.mark.parametrize('bad', [
        '', 'ftp://example.com/h', 'https://', 'not-a-url',
    ])
    def test_invalid_urls_rejected(self, bad):
        from src.alert.notifier import validate_webhook_url

        with pytest.raises(ValueError):
            validate_webhook_url(bad)

    def test_token_never_appears_in_redacted_url(self):
        from src.alert.notifier import redact_url

        redacted = redact_url('https://user:pw@example.com/hook?token=SECRET123')
        assert 'SECRET123' not in redacted
        assert 'pw' not in redacted
        assert redacted.startswith('https://example.com')

    def test_invalid_url_raises_at_construction(self):
        """配置错误必须明确报错，不能静默不告警"""
        from src.alert.notifier import AlertNotifier

        with pytest.raises(ValueError):
            AlertNotifier({
                'enabled': True,
                'methods': ['webhook'],
                'webhook': {'url': 'http://insecure.example/hook'},
            })

    def test_disabled_notifier_is_inactive(self):
        from src.alert.notifier import AlertNotifier

        notifier = AlertNotifier({
            'enabled': False,
            'methods': ['webhook'],
            'webhook': {'url': 'https://example.com/hook'},
        })
        assert notifier.active is False
        assert notifier.notify('new_device', ['10.0.0.0/24'], [DEVICE_A]) is False

    def test_non_post_method_rejected(self):
        from src.alert.notifier import WebhookNotifier

        with pytest.raises(ValueError):
            WebhookNotifier('https://example.com/hook', method='GET')


class TestAlertPayload:
    """告警负载结构"""

    def test_payload_shape(self):
        from src.alert.notifier import build_alert_payload

        payload = build_alert_payload('new_device', ['10.0.0.0/24'], [DEVICE_A], run_id=7)
        assert payload['event'] == 'new_device'
        assert payload['networks'] == ['10.0.0.0/24']
        assert payload['scan_run'] == 7
        assert payload['count'] == 1
        assert payload['devices'][0]['ip'] == '10.0.0.1'
        assert payload['devices'][0]['open_ports'] == [80, 443]

    def test_event_flags_respected(self):
        from src.alert.notifier import AlertNotifier

        notifier = AlertNotifier({
            'enabled': True,
            'new_device': False,
            'methods': ['webhook'],
            'webhook': {'url': 'https://example.com/hook'},
        })
        assert notifier.should_notify('new_device') is False
        assert notifier.should_notify('device_offline') is True


class TestCliContract:
    """CLI 的 --json / --ndjson / --version / 退出码"""

    def _run(self, *args, timeout=180):
        return subprocess.run(
            [sys.executable, '-m', 'src.main', *args],
            cwd=str(ROOT), capture_output=True, text=True,
            encoding='utf-8', errors='replace', timeout=timeout,
        )

    # 本机回环网段：只用 127.0.0.1/32，并显式清空 network.exclude_ips。
    #
    # 不能沿用 127.0.0.0/30：该网段的主机是 127.0.0.1 与 127.0.0.2，而默认配置
    # 排除了 127.0.0.1，只剩 127.0.0.2。macOS 的 lo0 只应答 127.0.0.1，对
    # 127.0.0.2 返回 100% packet loss（已在 macos-15 runner 实测确认），
    # 于是 macOS 上扫出 0 台设备、CLI 契约用例误报失败。这是平台差异，不是缺陷。
    _LOOPBACK_ARGS = ('--network', '127.0.0.1/32')

    @staticmethod
    def _loopback_config(tmp_path):
        """写一份只清空 exclude_ips 的临时配置，保证回环地址真的会被探测"""
        path = tmp_path / 'config.yaml'
        path.write_text('network:\n  exclude_ips: []\n', encoding='utf-8')
        return str(path)

    def test_version_flag(self):
        result = self._run('--version', timeout=60)
        assert result.returncode == 0
        assert 'LAN Scanner' in result.stdout

    def test_json_stdout_is_pure_json(self, tmp_path):
        """stdout 必须能被 json.loads 直接解析（日志走 stderr）"""
        result = self._run(
            *self._LOOPBACK_ARGS, '--no-ports', '--json', '--no-history',
            '--config', self._loopback_config(tmp_path),
        )
        payload = json.loads(result.stdout)
        assert 'devices' in payload
        assert 'total_devices' in payload
        assert payload['total_devices'] == len(payload['devices'])

    def test_ndjson_one_object_per_line(self, tmp_path):
        result = self._run(
            *self._LOOPBACK_ARGS, '--no-ports', '--ndjson', '--no-history',
            '--config', self._loopback_config(tmp_path),
        )
        lines = [line for line in result.stdout.splitlines() if line.strip()]
        assert lines, '应至少输出一台设备'
        for line in lines:
            assert isinstance(json.loads(line), dict)

    def test_exit_code_no_device(self):
        """扫描完成但没有设备 → 退出码 1"""
        result = self._run(
            '--network', '192.0.2.0/30', '--no-ports', '--json', '--no-history',
        )
        assert result.returncode == 1

    def test_exit_code_bad_args(self):
        """非法网段 → 退出码 2"""
        result = self._run('--network', 'not-a-network', '--json', '--no-history')
        assert result.returncode == 2


class TestTuiEntryDispatch:
    """打包入口 tui.py 的 argv 分发（让冻结产物有 CLI 出口）"""

    def test_no_args_goes_to_tui(self):
        import tui

        assert tui.wants_cli([]) is False

    @pytest.mark.parametrize('argv', [
        ['--help'], ['-h'], ['--version'], ['--json'], ['--ndjson'],
        ['--network', '10.0.0.0/24'], ['-n', '10.0.0.0/24'],
        ['-p', '22,80'], ['--no-ports'], ['--diff'], ['--watch', '30'],
        ['--network=10.0.0.0/24'],
    ])
    def test_cli_flags_dispatch_to_cli(self, argv):
        import tui

        assert tui.wants_cli(argv) is True

    def test_unknown_args_stay_in_tui(self):
        import tui

        assert tui.wants_cli(['--totally-unknown']) is False


class TestConfigSurface:
    """配置面：不留"调了没反应"的键"""

    def test_default_config_has_no_dead_keys(self):
        from src.utils.config import load_config

        config = load_config(None)
        # 这些键在 REVIEW 里被确认为零消费点，已删除
        for dead in (
            ('scanner', 'scan_interval'),
            ('network', 'auto_discover'),
            ('network', 'scan_bridges'),
            ('export', 'auto_export'),
            ('advanced', 'use_snmp'),
            ('advanced', 'snmp_community'),
            ('advanced', 'fingerprinting'),
        ):
            section, key = dead
            assert key not in config.get(section, {}), f'{section}.{key} 应已删除'

    def test_exclude_ips_defaults_to_list(self):
        from src.utils.config import load_config

        config = load_config(None)
        assert isinstance(config['network']['exclude_ips'], list)

    def test_logging_rotation_keys_are_clamped(self):
        from src.utils.config import _sanitize_config

        config = _sanitize_config({
            'logging': {'max_size': 99999, 'backup_count': -5},
            'scanner': {},
            'export': {},
            'network': {},
        })
        assert config['logging']['max_size'] == 1024
        assert config['logging']['backup_count'] == 0


class TestConfigFileSizeGuard:
    """超大配置文件必须被拒绝（YAML 锚点膨胀）"""

    def test_oversized_config_falls_back(self, tmp_path):
        from src.utils import config as config_module

        path = tmp_path / 'big.yaml'
        path.write_text('language: en\n' + 'x' * (config_module.MAX_CONFIG_BYTES + 10),
                        encoding='utf-8')

        loaded = config_module.load_config(str(path))
        assert loaded['language'] == 'auto'  # 回退默认值

    def test_normal_config_loads(self, tmp_path):
        from src.utils.config import load_config

        path = tmp_path / 'ok.yaml'
        path.write_text('language: en\nscanner:\n  max_workers: 42\n', encoding='utf-8')

        loaded = load_config(str(path))
        assert loaded['language'] == 'en'
        assert loaded['scanner']['max_workers'] == 42


class TestLanguageResolution:
    """--lang 三态语义"""

    def test_none_uses_config(self):
        from src.main import resolve_language

        assert resolve_language(None, 'zh') == 'zh'

    def test_explicit_auto_ignores_config(self):
        """显式 --lang auto 不应被 config 的 language: zh 覆盖"""
        from src.main import resolve_language

        assert resolve_language('auto', 'zh') == 'auto'

    def test_explicit_value_wins(self):
        from src.main import resolve_language

        assert resolve_language('en', 'zh') == 'en'


class TestShellScannerExcludes:
    """network.exclude_ips 的解析健壮性"""

    def test_invalid_entries_skipped(self):
        from src.scanner import network_scanner as ns

        parsed = ns.NetworkScanner._parse_excludes(['not-an-ip', '10.0.0.1', '10.0.1.0/24'])
        assert len(parsed) == 2

    def test_empty_and_none(self):
        from src.scanner import network_scanner as ns

        assert ns.NetworkScanner._parse_excludes(None) == []
        assert ns.NetworkScanner._parse_excludes([]) == []
        assert ns.NetworkScanner._parse_excludes(['', '  ']) == []


class TestSqliteFileDirect:
    """真实文件库可读写（打包后落用户目录的路径也要成立）"""

    def test_file_backed_store(self, tmp_path):
        db = tmp_path / 'history.db'
        with ScanHistoryStore(str(db)) as store:
            run_id = store.record_run(['10.0.0.0/24'], [DEVICE_A])

        assert db.is_file()
        # 直接读取确认表结构与数据都已落盘
        with sqlite3.connect(str(db)) as conn:
            rows = conn.execute(
                'SELECT ip FROM device_observation WHERE run_id = ?', (run_id,)
            ).fetchall()
        assert rows == [('10.0.0.1',)]
