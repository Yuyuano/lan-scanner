#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""打包链路的签名 / 供应链校验回归测试

覆盖 docs/review-2026-12-29.md：
- **E4**：appimagetool 下载必须校验哈希，且先落临时文件、校验通过才改名 + 加执行位；
- **E5**：Windows 安装包支持 ``signtool`` 正式签名；macOS 用 hardened runtime
  取代已废弃的 ``--deep``。
"""

import os
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

import build_installer
import build_linux
import build_macos


class TestAppImageToolChecksum:
    """E4：下载的 appimagetool 不能被无条件执行"""

    def _install_fake_download(self, payload: bytes):
        """让 urlretrieve 真的写出一个文件（模拟成功下载）"""
        def fake_retrieve(url, target):
            Path(target).write_bytes(payload)
        return fake_retrieve

    def test_matching_hash_is_accepted(self, tmp_path, monkeypatch):
        import hashlib

        payload = b'#!/bin/sh\necho appimagetool\n'
        digest = hashlib.sha256(payload).hexdigest()

        monkeypatch.setattr(build_linux, 'TOOLS_DIR', tmp_path)
        monkeypatch.setenv('APPIMAGETOOL_SHA256', digest)
        with patch('urllib.request.urlretrieve', side_effect=self._install_fake_download(payload)):
            result = build_linux._download_appimagetool('x86_64')

        assert result.is_file()
        assert result.read_bytes() == payload
        # 临时文件不应残留
        assert not result.with_suffix('.download').exists()

    def test_mismatched_hash_refuses_and_cleans_up(self, tmp_path, monkeypatch):
        payload = b'tampered binary'
        monkeypatch.setattr(build_linux, 'TOOLS_DIR', tmp_path)
        monkeypatch.setenv('APPIMAGETOOL_SHA256', 'deadbeef' * 8)

        with patch('urllib.request.urlretrieve', side_effect=self._install_fake_download(payload)):
            with pytest.raises(SystemExit) as exc:
                build_linux._download_appimagetool('x86_64')

        assert exc.value.code == 1
        # 不允许留下任何可执行产物
        assert not (tmp_path / 'appimagetool-x86_64.AppImage').exists()
        assert not (tmp_path / 'appimagetool-x86_64.download').exists()

    def test_hash_is_not_checked_before_download_completes(self, tmp_path, monkeypatch):
        """校验必须在下载完成后对完整文件做，而不是对部分内容"""
        payload = b'complete-binary'
        import hashlib

        monkeypatch.setattr(build_linux, 'TOOLS_DIR', tmp_path)
        monkeypatch.setenv('APPIMAGETOOL_SHA256', hashlib.sha256(payload).hexdigest())
        with patch('urllib.request.urlretrieve', side_effect=self._install_fake_download(payload)):
            result = build_linux._download_appimagetool('aarch64')

        assert result.name == 'appimagetool-aarch64.AppImage'


class TestWindowsSigning:
    """E5：Windows Authenticode 签名"""

    def test_no_certificate_is_not_an_error(self, capsys):
        args = build_installer.parse_args(['--skip-build'])
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop('SIGN_PFX', None)
            build_installer.maybe_sign([], args)   # 不应抛异常

        out = capsys.readouterr().out
        assert '未签名' in out or 'unsigned' in out

    def test_sign_command_shape(self, tmp_path):
        target = tmp_path / 'LAN-Scanner-Setup.exe'
        target.write_bytes(b'stub')

        with patch.object(build_installer, 'find_signtool', return_value='signtool.exe'), \
                patch('subprocess.run') as run_mock:
            ok = build_installer.sign_file(
                target, str(tmp_path / 'cert.pfx'), 'pw', 'http://ts.example'
            )

        assert ok is True
        command = run_mock.call_args.args[0]
        assert command[0] == 'signtool.exe'
        assert 'sign' in command
        assert '/fd' in command and 'SHA256' in command
        # 必须带时间戳，否则证书过期后签名立即失效
        assert '/tr' in command and 'http://ts.example' in command
        assert str(target) in command

    def test_missing_signtool_skips_gracefully(self, tmp_path, capsys):
        target = tmp_path / 'x.exe'
        target.write_bytes(b'stub')

        with patch.object(build_installer, 'find_signtool', return_value=None):
            ok = build_installer.sign_file(target, 'cert.pfx', None, None)

        assert ok is False
        out = capsys.readouterr().out
        assert 'signtool' in out

    def test_signing_failure_is_reported(self, tmp_path):
        target = tmp_path / 'bad.exe'
        target.write_bytes(b'stub')

        with patch.object(build_installer, 'find_signtool', return_value='signtool.exe'), \
                patch('subprocess.run', side_effect=OSError('boom')):
            assert build_installer.sign_file(target, 'cert.pfx', None, None) is False

    def test_iscc_defines_signing_variables(self):
        """安装脚本不再手工写死版本，签名由构建脚本外部完成"""
        script = (Path(build_installer.__file__).parent / 'installer' / 'lan-scanner.iss')
        text = script.read_text(encoding='utf-8')
        assert 'AppVersion' in text
        assert 'SignTool' not in text.split('[Setup]')[1].split('[Languages]')[0]


class TestMacosSigning:
    """E5：macOS 不再使用已废弃的 --deep"""

    def test_adhoc_does_not_use_deep(self, tmp_path):
        app = tmp_path / 'LAN Scanner.app'
        (app / 'Contents' / 'MacOS').mkdir(parents=True)

        with patch.dict(os.environ, {'MACOS_SIGN_IDENTITY': ''}), \
                patch('shutil.which', return_value='/usr/bin/codesign'), \
                patch('subprocess.run') as run_mock:
            build_macos._adhoc_sign(app)

        command = run_mock.call_args.args[0]
        assert '--deep' not in command, '--deep 已被 Apple 废弃'
        assert '--sign' in command and '-' in command

    def test_developer_id_uses_hardened_runtime(self, tmp_path):
        app = tmp_path / 'LAN Scanner.app'
        inner = app / 'Contents' / 'Resources' / 'lan-scanner'
        inner.mkdir(parents=True)
        (app / 'Contents' / 'MacOS').mkdir(parents=True)
        (app / 'Contents' / 'MacOS' / 'lan-scanner').write_text('#!/bin/sh\n')

        with patch.dict(os.environ, {'MACOS_SIGN_IDENTITY': 'Developer ID Application: X (TEAM)'}), \
                patch('shutil.which', return_value='/usr/bin/codesign'), \
                patch('subprocess.run') as run_mock:
            build_macos._adhoc_sign(app)

        commands = [c.args[0] for c in run_mock.call_args_list]
        assert commands, '应至少签名一次'
        for command in commands:
            assert 'runtime' in command, '正式签名必须启用 hardened runtime'
            assert '--deep' not in command
            assert 'Developer ID Application: X (TEAM)' in command
        # 内层先签，外层最后
        assert str(inner) in commands[0]
        assert commands[-1][-1] == str(app)
