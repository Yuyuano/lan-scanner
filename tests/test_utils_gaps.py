#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""补齐 docs/review-2026-12-29.md T4 列出的测试空白

覆盖：``export.to_json``、``config`` 的容错/夹取/合并、``paths`` 的 Windows
分支、``_decode_output`` 的 GBK 回退、``get_arp_table`` 的回退链。
"""

import json
import os
from pathlib import Path
from unittest.mock import patch

import pytest

from src.utils import config as config_module
from src.utils import network, paths
from src.utils.export import Exporter

DEVICE = {
    'ip': '10.0.0.1',
    'mac': 'aa:bb:cc:dd:ee:ff',
    'vendor': 'Acme',
    'device_type': '电脑',
    'hostname': 'host-1',
    'open_ports': [22, 80],
    'port_info': '22, 80',
}


class TestJsonExport:
    """to_json 的结构与本地化"""

    def test_writes_expected_structure(self, tmp_path):
        exporter = Exporter(output_dir=str(tmp_path))
        path = exporter.to_json([DEVICE], 'out.json')

        payload = json.loads(Path(path).read_text(encoding='utf-8'))
        assert payload['total_devices'] == 1
        assert isinstance(payload['scan_time'], str)
        assert payload['devices'][0]['ip'] == '10.0.0.1'
        # 列表字段保持列表，不被压成字符串
        assert payload['devices'][0]['open_ports'] == [22, 80]

    def test_pretty_flag(self, tmp_path):
        exporter = Exporter(output_dir=str(tmp_path))
        pretty = exporter.to_json([DEVICE], 'pretty.json', pretty=True)
        compact = exporter.to_json([DEVICE], 'compact.json', pretty=False)

        pretty_text = Path(pretty).read_text(encoding='utf-8')
        compact_text = Path(compact).read_text(encoding='utf-8')
        assert '\n' in pretty_text
        assert '\n' not in compact_text.strip()
        assert json.loads(pretty_text)['total_devices'] == json.loads(compact_text)['total_devices']

    def test_empty_data(self, tmp_path):
        exporter = Exporter(output_dir=str(tmp_path))
        payload = json.loads(
            Path(exporter.to_json([], 'empty.json')).read_text(encoding='utf-8')
        )
        assert payload['total_devices'] == 0
        assert payload['devices'] == []

    def test_unserializable_value_falls_back_to_str(self, tmp_path):
        """default=str 兜底，不能因为一个怪值整份导出失败"""
        exporter = Exporter(output_dir=str(tmp_path))
        payload = json.loads(
            Path(exporter.to_json([{'ip': '10.0.0.1', 'weird': {1, 2}}],
                                  'weird.json')).read_text(encoding='utf-8')
        )
        assert payload['total_devices'] == 1

    def test_english_mode_localizes_values_not_keys(self, tmp_path, monkeypatch):
        from src.utils import i18n

        # conftest 设了 LAN_SCANNER_LANG=zh，其优先级高于 set_language
        monkeypatch.delenv(i18n.LANGUAGE_ENV, raising=False)
        i18n.reset_language()
        i18n.set_language('en')
        try:
            exporter = Exporter(output_dir=str(tmp_path))
            payload = json.loads(
                Path(exporter.to_json([{'ip': '10.0.0.1', 'device_type': '未知设备'}],
                                      'en.json')).read_text(encoding='utf-8')
            )
            assert payload['devices'][0]['device_type'] == 'Unknown device'
            assert 'total_devices' in payload  # key 不翻译
        finally:
            i18n.reset_language()


class TestConfigRobustness:
    """配置的默认值、容错、夹取与合并"""

    def test_default_config_when_path_none(self):
        cfg = config_module.load_config(None)
        assert cfg['language'] == 'auto'
        assert cfg['scanner']['max_workers'] == 100
        assert isinstance(cfg['network']['exclude_ips'], list)

    def test_missing_file_uses_defaults(self, tmp_path):
        cfg = config_module.load_config(str(tmp_path / 'nope.yaml'))
        assert cfg['scanner']['scan_ports'] is True

    def test_broken_yaml_uses_defaults(self, tmp_path):
        path = tmp_path / 'broken.yaml'
        path.write_text('scanner: [unclosed\n', encoding='utf-8')
        cfg = config_module.load_config(str(path))
        assert cfg['language'] == 'auto'

    def test_root_not_mapping_uses_defaults(self, tmp_path):
        path = tmp_path / 'list.yaml'
        path.write_text('- a\n- b\n', encoding='utf-8')
        cfg = config_module.load_config(str(path))
        assert cfg['language'] == 'auto'

    def test_empty_file_uses_defaults(self, tmp_path):
        path = tmp_path / 'empty.yaml'
        path.write_text('', encoding='utf-8')
        cfg = config_module.load_config(str(path))
        assert cfg['scanner']['max_workers'] == 100

    def test_partial_config_is_merged(self, tmp_path):
        path = tmp_path / 'partial.yaml'
        path.write_text(
            'scanner:\n  max_workers: 7\n  common_ports:\n    - 22\n',
            encoding='utf-8',
        )
        cfg = config_module.load_config(str(path))
        assert cfg['scanner']['max_workers'] == 7
        assert cfg['scanner']['common_ports'] == [22]
        # 未指定的键仍取默认值
        assert cfg['scanner']['ping_timeout'] == 1

    @pytest.mark.parametrize('raw,expected', [
        (0, 1),
        (99999, 1024),
        (-5, 1),
    ])
    def test_max_workers_is_clamped(self, raw, expected):
        cfg = config_module._sanitize_config({'scanner': {'max_workers': raw}})
        assert cfg['scanner']['max_workers'] == expected

    def test_invalid_timeout_keeps_default(self):
        cfg = config_module._sanitize_config({'scanner': {'ping_timeout': 'abc'}})
        assert cfg['scanner']['ping_timeout'] == 1

    def test_invalid_language_falls_back_to_auto(self):
        cfg = config_module._sanitize_config({'language': 'fr'})
        assert cfg['language'] == 'auto'

    def test_logging_level_normalized(self):
        cfg = config_module._sanitize_config({'logging': {'level': 'debug'}})
        assert cfg['logging']['level'] == 'DEBUG'
        cfg = config_module._sanitize_config({'logging': {'level': 'verbose'}})
        assert cfg['logging']['level'] == 'INFO'

    def test_exclude_ips_string_is_wrapped(self):
        cfg = config_module._sanitize_config({'network': {'exclude_ips': '10.0.0.1'}})
        assert cfg['network']['exclude_ips'] == ['10.0.0.1']

    def test_exclude_ips_bad_type_cleared(self):
        cfg = config_module._sanitize_config({'network': {'exclude_ips': 42}})
        assert cfg['network']['exclude_ips'] == []

    def test_export_directory_normalized(self):
        cfg = config_module._sanitize_config({'export': {'directory': '   '}})
        assert cfg['export']['directory'] == './output'

    def test_save_and_reload(self, tmp_path):
        target = tmp_path / 'saved.yaml'
        cfg = config_module.load_config(None)
        cfg['scanner']['max_workers'] = 33
        assert config_module.save_config(cfg, str(target)) is True

        reloaded = config_module.load_config(str(target))
        assert reloaded['scanner']['max_workers'] == 33

    def test_find_config_file_picks_config_dir(self, tmp_path):
        (tmp_path / 'config').mkdir()
        (tmp_path / 'config' / 'config.yaml').write_text('language: en\n', encoding='utf-8')
        assert config_module.find_config_file(tmp_path) == str(
            tmp_path / 'config' / 'config.yaml'
        )

    def test_find_config_file_returns_none(self, tmp_path):
        assert config_module.find_config_file(tmp_path) is None


class TestPathsWindows:
    """paths 的 Windows 分支（源码运行与打包）"""

    def test_windows_user_dirs_use_appdata(self, tmp_path):
        with patch.object(paths, '_is_windows', return_value=True), \
                patch.dict(os.environ, {'APPDATA': str(tmp_path)}):
            assert paths.user_data_dir() == tmp_path / paths.APP_DIR_NAME
            assert paths.user_config_dir() == tmp_path / paths.APP_DIR_NAME

    def test_windows_appdata_missing_falls_back_home(self, tmp_path):
        with patch.object(paths, '_is_windows', return_value=True), \
                patch.dict(os.environ, {}, clear=True), \
                patch.object(paths.Path, 'home', classmethod(lambda cls: tmp_path)):
            expected = tmp_path / 'AppData' / 'Roaming' / paths.APP_DIR_NAME
            assert paths.user_data_dir() == expected

    def test_windows_writable_base_is_install_dir(self, tmp_path):
        """Windows 安装版沿用安装目录（安装包不再给 output 授权，导出会回退）"""
        with patch.object(paths, '_is_windows', return_value=True):
            assert paths.writable_base_dir(tmp_path) == tmp_path

    def test_source_run_uses_project_dir(self, tmp_path):
        with patch.object(paths, '_is_windows', return_value=False), \
                patch.object(paths.sys, 'frozen', False, create=True):
            assert paths.writable_base_dir(tmp_path) == tmp_path


class TestDecodeOutput:
    """子进程输出的解码回退链"""

    def test_utf8_first(self):
        assert network._decode_output('中文'.encode('utf-8')) == '中文'

    def test_gbk_fallback(self):
        """GBK 字节不能被当成 UTF-8 解出来时，必须回退到 GBK"""
        raw = '接口列表'.encode('gbk')
        with patch.object(network.locale, 'getpreferredencoding', return_value='ascii'):
            assert network._decode_output(raw) == '接口列表'

    def test_str_passthrough(self):
        assert network._decode_output('already text') == 'already text'

    def test_none_and_empty(self):
        assert network._decode_output(None) == ''
        assert network._decode_output(b'') == ''

    def test_undecodable_bytes_replaced(self):
        # 0xff 在 UTF-8 与 GBK 下都不是合法序列起点
        result = network._decode_output(b'\xff\xfe\xff')
        assert isinstance(result, str)


class TestGetArpTableFallback:
    """ARP 表读取的回退链"""

    def test_windows_uses_arp_dash_a(self):
        with patch.object(network.os, 'name', 'nt'), \
                patch.object(network, 'run_capture',
                             return_value=(0, '10.0.0.1  aa-bb-cc-dd-ee-ff  dynamic')) as mock:
            table = network.get_arp_table()
        assert table == {'10.0.0.1': 'aa:bb:cc:dd:ee:ff'}
        assert mock.call_args.args[0][-1] == '-a'

    def test_linux_falls_back_to_arp_when_ip_neigh_empty(self):
        calls = []

        def fake_capture(cmd, timeout):
            calls.append(cmd)
            if 'ip' in cmd[0]:
                return 0, ''          # ip neigh 无输出
            return 0, '10.0.0.2  aa:bb:cc:dd:ee:01  REACHABLE'

        with patch.object(network.os, 'name', 'posix'), \
                patch.object(network.sys, 'platform', 'linux'), \
                patch.object(network, 'which_tool',
                             side_effect=lambda name, *a: f'/usr/bin/{name}'), \
                patch.object(network, 'run_capture', side_effect=fake_capture):
            table = network.get_arp_table()

        assert table == {'10.0.0.2': 'aa:bb:cc:dd:ee:01'}
        assert len(calls) == 2, 'ip neigh 为空时应回退到 arp -an'

    def test_all_commands_failing_returns_empty(self):
        with patch.object(network.os, 'name', 'posix'), \
                patch.object(network.sys, 'platform', 'linux'), \
                patch.object(network, 'which_tool', return_value=None), \
                patch.object(network, 'run_capture',
                             side_effect=OSError('no such tool')):
            assert network.get_arp_table() == {}

    def test_macos_uses_arp_dash_an(self):
        with patch.object(network.os, 'name', 'posix'), \
                patch.object(network.sys, 'platform', 'darwin'), \
                patch.object(network, 'which_tool', return_value='/usr/sbin/arp'), \
                patch.object(network, 'run_capture',
                             return_value=(0, '? (10.0.0.3) at aa:bb:cc:dd:ee:02')) as mock:
            table = network.get_arp_table()

        assert table == {'10.0.0.3': 'aa:bb:cc:dd:ee:02'}
        assert mock.call_args.args[0] == ['/usr/sbin/arp', '-an']
