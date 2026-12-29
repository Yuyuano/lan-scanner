#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
LAN Scanner — macOS ``.app`` 构建脚本

前置条件：
- 在 macOS 上运行（PyInstaller 不支持交叉编译）；
- ``python build.py`` 已生成 ``dist/lan-scanner/lan-scanner``（缺失时自动构建）；
- 图标 ``assets/lan-scanner.icns``（由 tools/make_icons.py 从 .ico 生成）。

TUI 需要终端：``.app`` 内是一个启动器，Finder 双击时通过 Terminal 打开界面；
从终端直接执行 ``Contents/MacOS/lan-scanner`` 时则复用当前终端。

用法::

    python build_macos.py                  # 构建 .app + zip
    python build_macos.py --skip-build     # 复用已有 PyInstaller 产物
    python build_macos.py --no-sign        # 跳过 ad-hoc codesign
    python build_macos.py --no-zip         # 只生成 .app

产物（dist/）：
- LAN Scanner.app
- LAN-Scanner-<version>-macOS-<arch>.zip
- SHA256SUMS-macos-<arch>.txt
"""

import argparse
import hashlib
import platform
import plistlib
import os
import re
import shutil
import stat
import subprocess
import sys
import zipfile
from pathlib import Path
from typing import List, Optional

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools"))

import buildlib  # noqa: E402
from build_installer import read_version  # noqa: E402
from src.utils.i18n import configure_language, t  # noqa: E402

DIST = ROOT / "dist"
PAYLOAD = DIST / "lan-scanner"
PAYLOAD_EXE = PAYLOAD / "lan-scanner"
ICNS = ROOT / "assets" / "lan-scanner.icns"
APP_NAME = "LAN Scanner"
APP_BUNDLE = DIST / f"{APP_NAME}.app"
BUNDLE_ID = "io.github.yuyuano.lan-scanner"
MIN_MACOS = "11.0"


def _force_utf8_console() -> None:
    """让终端在非 UTF-8 locale 下也能输出 emoji 与中文提示"""
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass


def detect_arch() -> str:
    """
    返回文件名使用的架构标识

    Returns:
        str: ``arm64`` 或 ``x86_64``
    """
    machine = platform.machine().lower()
    return {
        "arm64": "arm64",
        "aarch64": "arm64",
        "x86_64": "x86_64",
        "amd64": "x86_64",
    }.get(machine, machine or "arm64")


def bundle_version(version: str) -> str:
    """
    把版本号转换为 CFBundleVersion（最多三段数字）

    Args:
        version: 形如 1.2.0 / 1.2.0-rc1 的版本号

    Returns:
        str: 形如 1.2.0 的三段数字版本
    """
    match = re.search(r"(\d+)(?:\.(\d+))?(?:\.(\d+))?", version)
    if not match:
        return "0.0.0"
    return ".".join(str(int(part or 0)) for part in match.groups())


def app_launcher_script() -> str:
    """``Contents/MacOS/lan-scanner``：有 TTY 直接运行，否则用 Terminal 打开"""
    return """#!/bin/bash
set -e
HERE="$(cd "$(dirname "$0")" && pwd)"
CONTENTS="$(cd "$HERE/.." && pwd)"
APP="$CONTENTS/Resources/lan-scanner/lan-scanner"

if [ ! -x "$APP" ]; then
    /usr/bin/osascript -e 'display alert "LAN Scanner" message "Application payload is missing. Please reinstall."'
    exit 1
fi

# 从终端启动时复用当前终端（方便命令行用户与调试）
if [ -t 0 ] && [ -t 1 ]; then
    exec "$APP" "$@"
fi

# Finder 双击启动没有 TTY：打开 Terminal 运行 launch.command
exec /usr/bin/open -a Terminal "$CONTENTS/Resources/launch.command"
"""


def launch_command_script() -> str:
    """``Contents/Resources/launch.command``：Terminal 中执行的入口"""
    return """#!/bin/bash
HERE="$(cd "$(dirname "$0")" && pwd)"
cd "$HOME"
exec "$HERE/lan-scanner/lan-scanner"
"""


def info_plist(version: str) -> dict:
    """
    生成 Info.plist 字典

    Args:
        version: 应用版本号

    Returns:
        dict: plistlib 可直接写出的字典
    """
    return {
        "CFBundleName": APP_NAME,
        "CFBundleDisplayName": APP_NAME,
        "CFBundleIdentifier": BUNDLE_ID,
        "CFBundleExecutable": "lan-scanner",
        "CFBundleIconFile": "lan-scanner.icns",
        "CFBundlePackageType": "APPL",
        "CFBundleSignature": "????",
        "CFBundleInfoDictionaryVersion": "6.0",
        "CFBundleShortVersionString": version,
        "CFBundleVersion": bundle_version(version),
        "CFBundleDevelopmentRegion": "en",
        "LSMinimumSystemVersion": MIN_MACOS,
        "LSApplicationCategoryType": "public.app-category.utilities",
        "NSHighResolutionCapable": True,
        "NSHumanReadableCopyright": "MIT License",
    }


def _make_executable(path: Path) -> None:
    """给脚本添加可执行位"""
    path.chmod(path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)


def ensure_payload(skip_build: bool) -> Path:
    """
    确保 PyInstaller onedir 产物存在

    Args:
        skip_build: 为 True 时不自动调用 build.py

    Returns:
        Path: ``dist/lan-scanner`` 目录

    Raises:
        SystemExit: 产物缺失且不允许自动构建
    """
    if PAYLOAD_EXE.exists():
        return PAYLOAD

    if skip_build:
        print(t(
            f"❌ 未找到 {PAYLOAD_EXE}；去掉 --skip-build 或先运行 python build.py",
            f"❌ {PAYLOAD_EXE} not found; drop --skip-build or run python build.py first",
        ))
        raise SystemExit(1)

    print(t("📦 未找到打包产物，先运行 build.py...\n",
            "📦 No PyInstaller output found, running build.py first...\n"))
    subprocess.check_call([sys.executable, str(ROOT / "build.py")], cwd=str(ROOT))

    if not PAYLOAD_EXE.exists():
        print(t(f"❌ python build.py 未生成 {PAYLOAD_EXE}",
                f"❌ python build.py did not produce {PAYLOAD_EXE}"))
        raise SystemExit(1)
    return PAYLOAD


def create_app_bundle(
    version: str,
    app_path: Path = APP_BUNDLE,
    payload: Path = PAYLOAD,
    icon: Path = ICNS,
    codesign: bool = True,
) -> Path:
    """
    组装 macOS ``.app`` 应用束

    Args:
        version: 应用版本号
        app_path: 输出 .app 路径
        payload: PyInstaller onedir 目录
        icon: .icns 图标路径（不存在时跳过）
        codesign: 是否执行 ad-hoc codesign（仅 macOS 生效）

    Returns:
        Path: .app 路径
    """
    if app_path.exists():
        shutil.rmtree(app_path)

    contents = app_path / "Contents"
    macos_dir = contents / "MacOS"
    resources = contents / "Resources"
    macos_dir.mkdir(parents=True)
    resources.mkdir(parents=True)

    # PyInstaller 产物整体放进 Resources，避免破坏 _internal 相对布局
    shutil.copytree(payload, resources / "lan-scanner", symlinks=True)

    launcher = macos_dir / "lan-scanner"
    launcher.write_text(app_launcher_script(), encoding="utf-8", newline="\n")
    _make_executable(launcher)

    command = resources / "launch.command"
    command.write_text(launch_command_script(), encoding="utf-8", newline="\n")
    _make_executable(command)

    if icon.exists():
        shutil.copy2(icon, resources / "lan-scanner.icns")

    with open(contents / "Info.plist", "wb") as handle:
        plistlib.dump(info_plist(version), handle)
    (contents / "PkgInfo").write_text("APPL????", encoding="ascii")

    if codesign and sys.platform == "darwin":
        _adhoc_sign(app_path)

    print(t(f"✅ .app: {app_path}", f"✅ .app: {app_path}"))
    return app_path


def _adhoc_sign(app_path: Path) -> None:
    """
    对 .app 签名

    两种模式：

    - **Developer ID**（``MACOS_SIGN_IDENTITY`` 已设置）：用 hardened runtime +
      entitlements 做正式签名，可公证（notarize）通过 Gatekeeper；
    - **ad-hoc**（默认）：``codesign -s -``，只是让 bundle 结构自洽，首次打开
      仍会被 Gatekeeper 拦截，需要右键“打开”或
      ``xattr -dr com.apple.quarantine "LAN Scanner.app"``。

    注意 ``--deep`` 已被 Apple 废弃（会对嵌套代码做错误的签名），这里改为先
    签内层 ``Contents/Resources/lan-scanner/`` 再签外层 bundle。

    Args:
        app_path: .app 路径
    """
    codesign = shutil.which("codesign") or "/usr/bin/codesign"
    identity = os.environ.get("MACOS_SIGN_IDENTITY", "").strip()
    inner = app_path / "Contents" / "Resources" / "lan-scanner"
    launcher = app_path / "Contents" / "MacOS" / "lan-scanner"

    if identity:
        # 正式签名：内层 → 启动器 → 外层 bundle
        targets = [p for p in (inner, launcher, app_path) if p.exists()]
        for target in targets:
            command = [
                codesign, "--force", "--timestamp", "--options", "runtime",
                "--sign", identity, str(target),
            ]
            try:
                subprocess.run(command, check=True)
            except (subprocess.CalledProcessError, OSError) as e:
                print(t(f"⚠️  签名失败（忽略）{target.name}: {e}",
                        f"⚠️  Signing failed (ignored) for {target.name}: {e}"))
                return
        print(t("✅ Developer ID 签名完成（hardened runtime）",
                "✅ Developer ID signing complete (hardened runtime)"))
        print(t(
            "   下一步可用 xcrun notarytool submit ... 提交公证",
            "   Next: submit for notarization with xcrun notarytool submit ...",
        ))
        return

    command = [codesign, "--force", "--sign", "-", str(app_path)]
    try:
        subprocess.run(command, check=True)
        print(t("✅ ad-hoc 签名完成", "✅ Ad-hoc signing complete"))
    except (subprocess.CalledProcessError, OSError) as e:
        print(t(f"⚠️  ad-hoc 签名失败（忽略）: {e}",
                f"⚠️  Ad-hoc signing failed (ignored): {e}"))


def build_zip(version: str, arch: str, app_path: Path = APP_BUNDLE) -> Path:
    """
    打包 .app 为 zip（macOS 优先用 ditto，保留符号链接与可执行位）

    Args:
        version: 版本号
        arch: 架构标识
        app_path: .app 路径

    Returns:
        Path: 生成的 zip 路径
    """
    archive = DIST / f"LAN-Scanner-{version}-macOS-{arch}.zip"
    if archive.exists():
        archive.unlink()

    ditto = shutil.which("ditto") or "/usr/bin/ditto"
    if sys.platform == "darwin" and Path(ditto).exists():
        try:
            subprocess.run(
                [ditto, "-c", "-k", "--keepParent", str(app_path), str(archive)],
                check=True,
            )
        except (subprocess.CalledProcessError, OSError) as e:
            print(t(f"❌ ditto 压缩失败: {e}", f"❌ ditto failed: {e}"))
            raise SystemExit(1) from e
    else:
        # 非 macOS 上仅用于测试/预演：zipfile 会跟随符号链接
        with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as bundle:
            for path in sorted(app_path.rglob("*")):
                bundle.write(path, Path(app_path.name) / path.relative_to(app_path))

    print(t(f"✅ zip: {archive}", f"✅ zip: {archive}"))
    return archive


def write_checksums(paths: List[Path], arch: str) -> Path:
    """
    生成 SHA-256 校验和文件

    Args:
        paths: 需要计算校验和的文件
        arch: 架构标识（写入文件名）

    Returns:
        Path: 生成的校验和文件路径
    """
    # 分块计算在 buildlib 里（旧实现一次性 read_bytes 整个 .app 打包产物）
    return buildlib.write_checksums(
        paths, DIST / f"SHA256SUMS-macos-{arch}.txt", arcname=True,
    )


def parse_args(argv: Optional[List[str]] = None) -> argparse.Namespace:
    """解析命令行参数"""
    parser = argparse.ArgumentParser(
        description=t("构建 macOS .app 与 zip", "Build the macOS .app and zip"),
    )
    parser.add_argument(
        "--skip-build", action="store_true",
        help=t("复用 dist/lan-scanner，不重新运行 build.py",
               "Reuse dist/lan-scanner instead of running build.py"),
    )
    parser.add_argument(
        "--no-zip", action="store_true",
        help=t("只生成 .app，不压缩", "Build the .app only"),
    )
    parser.add_argument(
        "--no-sign", action="store_true",
        help=t("跳过 ad-hoc codesign", "Skip ad-hoc codesigning"),
    )
    parser.add_argument(
        "--version", action="store_true",
        help=t("仅打印版本号后退出", "Print the version and exit"),
    )
    return parser.parse_args(argv)


def main(argv: Optional[List[str]] = None) -> int:
    """构建入口"""
    _force_utf8_console()
    configure_language("auto")
    args = parse_args(argv)

    version = read_version()
    if args.version:
        print(version)
        return 0

    if sys.platform != "darwin":
        print(t(
            "❌ macOS .app 必须在 macOS 上构建（PyInstaller 不支持交叉编译）。",
            "❌ macOS .app bundles must be built on macOS (PyInstaller cannot cross-compile).",
        ))
        return 1

    arch = detect_arch()
    print("=" * 60)
    print(t(f"  LAN Scanner {version} — macOS 打包（{arch}）",
            f"  LAN Scanner {version} — macOS packaging ({arch})"))
    print("=" * 60)

    ensure_payload(args.skip_build)
    app_path = create_app_bundle(version, codesign=not args.no_sign)

    outputs: List[Path] = [app_path]
    if not args.no_zip:
        outputs.append(build_zip(version, arch, app_path))

    # .app 是目录，不能直接计算 SHA-256；只对 zip 等文件生成校验和
    checksum_targets = [path for path in outputs if path.is_file()]
    checksums = write_checksums(checksum_targets, arch) if checksum_targets else None

    print("=" * 60)
    print(t("  ✅ macOS 打包完成", "  ✅ macOS packaging complete"))
    print(f"  📦 {app_path}")
    if len(outputs) > 1:
        print(f"  📦 {outputs[-1]}")
    if checksums:
        print(f"  🔐 {checksums}")
    print("=" * 60)
    return 0


if __name__ == "__main__":
    sys.exit(main())
