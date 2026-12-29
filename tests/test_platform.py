#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Linux / macOS 平台适配回归测试

覆盖：
- ping 命令的跨平台参数差异（Windows / Linux / macOS）；
- macOS / Linux 的 ifconfig、netstat、arp 输出解析；
- Linux AppImage 与 macOS .app 打包脚本的纯函数与目录结构。
"""

import sys
import tarfile
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import build_linux  # noqa: E402
import build_macos  # noqa: E402
from src.utils import network, paths  # noqa: E402


class TestUserPaths:
    """只读安装目录下的用户目录解析"""

    def test_source_run_uses_project_dir(self, tmp_path):
        with patch.object(paths.sys, 'frozen', False, create=True):
            assert paths.writable_base_dir(tmp_path) == tmp_path

    def test_frozen_linux_uses_xdg_dirs(self, tmp_path):
        with patch.object(paths, '_is_windows', return_value=False), \
                patch.object(paths.sys, 'platform', 'linux'), \
                patch.object(paths.sys, 'frozen', True, create=True), \
                patch.dict(paths.os.environ, {
                    'XDG_DATA_HOME': str(tmp_path / 'data'),
                    'XDG_CONFIG_HOME': str(tmp_path / 'config'),
                }):
            assert paths.user_data_dir() == tmp_path / 'data' / 'lan-scanner'
            assert paths.user_config_dir() == tmp_path / 'config' / 'lan-scanner'
            assert paths.writable_base_dir(Path('/opt/app')) == \
                tmp_path / 'data' / 'lan-scanner'

    def test_frozen_macos_uses_application_support(self, tmp_path, monkeypatch):
        monkeypatch.setattr(paths.Path, 'home', classmethod(lambda cls: tmp_path))
        with patch.object(paths, '_is_windows', return_value=False), \
                patch.object(paths.sys, 'platform', 'darwin'), \
                patch.object(paths.sys, 'frozen', True, create=True):
            expected = tmp_path / 'Library' / 'Application Support' / 'LAN Scanner'
            assert paths.user_data_dir() == expected
            assert paths.user_config_dir() == expected
            assert paths.writable_base_dir(Path('/Applications/LAN Scanner.app')) == expected


class TestPingCommand:
    """build_ping_command 的平台差异"""

    def test_windows_uses_millisecond_timeout(self):
        """Windows 分支必须用 System32 下的绝对路径（防 CWD 劫持，CWE-426）"""
        with patch.object(network.os, 'name', 'nt'), \
                patch.object(network, 'windows_system_tool',
                             side_effect=lambda name: f'C:\\Windows\\System32\\{name}.exe'):
            assert network.build_ping_command('192.168.1.1', 1.5) == [
                'C:\\Windows\\System32\\ping.exe',
                '-n', '1', '-w', '1500', '192.168.1.1',
            ]

    def test_windows_system_tool_never_returns_bare_name_on_windows(self):
        """能定位到 System32 工具时不得回退成裸命令名"""
        with patch.object(network.os, 'name', 'nt'), \
                patch.dict(network.os.environ, {'SystemRoot': r'C:\Windows'}), \
                patch.object(network.os.path, 'isfile', return_value=True):
            resolved = network.windows_system_tool('ping')
            assert resolved.lower().endswith('ping.exe')
            assert 'System32' in resolved or 'system32' in resolved.lower()

    def test_windows_system_tool_falls_back_outside_windows(self):
        """非 Windows 平台直接返回命令名（由 which_tool 负责定位）"""
        with patch.object(network.os, 'name', 'posix'):
            assert network.windows_system_tool('ping') == 'ping'

    def test_macos_wait_is_milliseconds(self):
        with patch.object(network.os, 'name', 'posix'), \
                patch.object(network.sys, 'platform', 'darwin'), \
                patch.object(network, 'which_tool', return_value='/sbin/ping'):
            assert network.build_ping_command('10.0.0.1', 2) == [
                '/sbin/ping', '-n', '-c', '1', '-W', '2000', '10.0.0.1',
            ]

    def test_linux_wait_is_seconds(self):
        with patch.object(network.os, 'name', 'posix'), \
                patch.object(network.sys, 'platform', 'linux'), \
                patch.object(network, 'which_tool', return_value='/bin/ping'):
            assert network.build_ping_command('10.0.0.1', 2.9) == [
                '/bin/ping', '-n', '-c', '1', '-W', '2', '10.0.0.1',
            ]


class TestIfconfigParsing:
    """ifconfig 输出解析（Linux / macOS）"""

    MACOS_OUTPUT = """
lo0: flags=8049<UP,LOOPBACK,RUNNING,MULTICAST> mtu 16384
\tinet 127.0.0.1 netmask 0xff000000
en0: flags=8863<UP,BROADCAST,SMART,RUNNING,SIMPLEX,MULTICAST> mtu 1500
\tinet 192.168.1.23 netmask 0xffffff00 broadcast 192.168.1.255
en1: flags=8863<UP,BROADCAST,SMART,RUNNING,SIMPLEX,MULTICAST> mtu 1500
\tinet 10.3.0.33 netmask 0xffff0000 broadcast 10.3.255.255
"""

    LINUX_OUTPUT = """
eth0: flags=4163<UP,BROADCAST,RUNNING,MULTICAST>  mtu 1500
        inet 172.16.5.20  netmask 255.255.255.0  broadcast 172.16.5.255
        inet6 fe80::1  prefixlen 64  scopeid 0x20<link>
docker0: flags=4099<UP,BROADCAST,MULTICAST>  mtu 1500
        inet 172.17.0.1  netmask 255.255.0.0  broadcast 172.17.255.255
"""

    def test_macos_netmask_hex(self):
        assert network._networks_from_ifconfig(self.MACOS_OUTPUT) == [
            '192.168.1.23/24',
            '10.3.0.33/16',
        ]

    def test_linux_netmask_dotted(self):
        assert network._networks_from_ifconfig(self.LINUX_OUTPUT) == [
            '172.16.5.20/24',
            '172.17.0.1/16',
        ]

    def test_prefix_from_hex_netmask(self):
        assert network._netmask_to_prefix('0xffffff00') == 24
        assert network._netmask_to_prefix('255.255.0.0') == 16


class TestGatewayParsing:
    """netstat -rn 默认网关解析"""

    def test_macos_default_row(self):
        output = (
            "Routing tables\n\n"
            "Internet:\n"
            "Destination        Gateway            Flags        Netif Expire\n"
            "default            192.168.1.1        UGScg          en0\n"
        )
        assert network.gateway_from_netstat(output) == '192.168.1.1'

    def test_linux_zero_row(self):
        output = (
            "Kernel IP routing table\n"
            "Destination     Gateway         Genmask         Flags Metric Ref    Use Iface\n"
            "0.0.0.0         10.0.0.1        0.0.0.0         UG    100    0        0 eth0\n"
        )
        assert network.gateway_from_netstat(output) == '10.0.0.1'

    def test_windows_zero_row_uses_third_column(self):
        output = (
            "===========================================================================\n"
            "IPv4 Route Table\n"
            "===========================================================================\n"
            "          0.0.0.0          0.0.0.0      192.168.1.1    192.168.1.100     25\n"
        )
        assert network.gateway_from_netstat(output) == '192.168.1.1'


class TestArpParsing:
    """macOS arp -an 输出解析"""

    def test_filters_broadcast(self):
        output = (
            "? (192.168.1.1) at aa:bb:cc:dd:ee:ff on en0 ifscope [ethernet]\n"
            "? (192.168.1.255) at ff:ff:ff:ff:ff:ff on en0 ifscope [ethernet]\n"
        )
        assert network.parse_arp_output(output) == {
            '192.168.1.1': 'aa:bb:cc:dd:ee:ff',
        }


class TestLinuxPackaging:
    """Linux 打包脚本的静态产物"""

    def test_desktop_entry_opens_terminal(self):
        entry = build_linux.desktop_entry()
        assert 'Terminal=true' in entry
        assert 'Icon=lan-scanner' in entry
        assert 'Exec=lan-scanner' in entry

    def test_app_run_uses_bundled_payload(self):
        script = build_linux.app_run_script()
        assert 'usr/bin/lan-scanner/lan-scanner' in script
        assert 'LAN_SCANNER_APPIMAGE=1' in script
        # 双击 AppImage 时没有 TTY，必须能自动打开终端
        assert 'x-terminal-emulator' in script
        assert 'LAN_SCANNER_TERM_LAUNCH=1' in script

    def test_arch_mapping(self):
        with patch.object(build_linux.platform, 'machine', return_value='AMD64'):
            assert build_linux.detect_arch() == 'x86_64'
        with patch.object(build_linux.platform, 'machine', return_value='arm64'):
            assert build_linux.detect_arch() == 'aarch64'

    def test_tarball_layout(self, tmp_path, monkeypatch):
        payload = tmp_path / 'payload'
        payload.mkdir()
        (payload / 'lan-scanner').write_text('#!/bin/sh\n', encoding='utf-8')

        monkeypatch.setattr(build_linux, 'DIST', tmp_path)
        monkeypatch.setattr(build_linux, 'PAYLOAD', payload)

        archive = build_linux.build_tarball('1.2.3', 'x86_64')

        with tarfile.open(archive) as tar:
            names = tar.getnames()
        assert 'lan-scanner/lan-scanner' in names
        assert 'lan-scanner/RUNNING.txt' in names
        assert 'lan-scanner/README.md' in names

    def test_appdir_layout(self, tmp_path, monkeypatch):
        payload = tmp_path / 'payload'
        payload.mkdir()
        (payload / 'lan-scanner').write_text('#!/bin/sh\n', encoding='utf-8')

        monkeypatch.setattr(build_linux, 'DIST', tmp_path)
        monkeypatch.setattr(build_linux, 'PAYLOAD', payload)
        monkeypatch.setattr(build_linux, 'ICON_PNG', tmp_path / 'missing.png')

        appdir = build_linux.build_appdir('1.2.3', 'x86_64')

        assert (appdir / 'AppRun').is_file()
        assert (appdir / 'usr' / 'bin' / 'lan-scanner' / 'lan-scanner').is_file()
        desktop = (appdir / 'lan-scanner.desktop').read_text(encoding='utf-8')
        assert 'Terminal=true' in desktop
        assert 'X-AppImage-Version=1.2.3' in desktop

    def test_checksums_are_per_architecture(self, tmp_path, monkeypatch):
        artifact = tmp_path / 'LAN-Scanner-1.2.3-linux-aarch64.AppImage'
        artifact.write_bytes(b'appimage')
        monkeypatch.setattr(build_linux, 'DIST', tmp_path)

        checksum = build_linux.write_checksums([artifact], 'aarch64')

        assert checksum.name == 'SHA256SUMS-linux-aarch64.txt'
        assert f'  {artifact.name}' in checksum.read_text(encoding='utf-8')


class TestMacPackaging:
    """macOS .app 结构生成（不依赖 macOS 主机）"""

    def test_bundle_version_is_three_numeric_parts(self):
        assert build_macos.bundle_version('1.2.0') == '1.2.0'
        assert build_macos.bundle_version('1.2.0-rc1') == '1.2.0'
        assert build_macos.bundle_version('2') == '2.0.0'

    def test_info_plist_fields(self):
        plist = build_macos.info_plist('1.2.3')
        assert plist['CFBundleExecutable'] == 'lan-scanner'
        assert plist['CFBundleIconFile'] == 'lan-scanner.icns'
        assert plist['CFBundleShortVersionString'] == '1.2.3'
        assert plist['CFBundlePackageType'] == 'APPL'

    def test_create_app_bundle_layout(self, tmp_path):
        payload = tmp_path / 'payload'
        payload.mkdir()
        executable = payload / 'lan-scanner'
        executable.write_text('#!/bin/sh\nexit 0\n', encoding='utf-8')

        app_path = tmp_path / 'LAN Scanner.app'
        build_macos.create_app_bundle(
            '1.2.3',
            app_path=app_path,
            payload=payload,
            icon=tmp_path / 'missing.icns',
            codesign=False,
        )

        contents = app_path / 'Contents'
        assert (contents / 'MacOS' / 'lan-scanner').is_file()
        assert (contents / 'Resources' / 'lan-scanner' / 'lan-scanner').is_file()
        assert (contents / 'Resources' / 'launch.command').is_file()
        assert (contents / 'Info.plist').is_file()
        assert (contents / 'PkgInfo').read_text(encoding='ascii') == 'APPL????'

        launcher = (contents / 'MacOS' / 'lan-scanner').read_text(encoding='utf-8')
        assert 'open -a Terminal' in launcher
        assert 'exec "$APP" "$@"' in launcher

    def test_build_zip(self, tmp_path, monkeypatch):
        monkeypatch.setattr(build_macos, 'DIST', tmp_path)
        app_path = tmp_path / 'LAN Scanner.app'
        (app_path / 'Contents').mkdir(parents=True)
        (app_path / 'Contents' / 'Info.plist').write_text('plist', encoding='utf-8')

        archive = build_macos.build_zip('1.2.3', 'arm64', app_path)

        assert archive.name == 'LAN-Scanner-1.2.3-macOS-arm64.zip'
        assert archive.is_file()
