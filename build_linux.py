#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
LAN Scanner — Linux 安装包构建脚本（AppImage + tar.gz）

前置条件：
- 在 Linux 上运行（产物是 Linux 可执行文件，不能交叉编译）；
- ``python build.py`` 已生成 ``dist/lan-scanner/lan-scanner``（缺失时自动构建）；
- 构建 AppImage 需要 ``appimagetool``：默认自动下载到 ``build/tools/``，
  也可用 ``--appimagetool`` / 环境变量 ``APPIMAGETOOL`` 指定本地文件。

用法::

    python build_linux.py                     # 构建 tar.gz + AppImage
    python build_linux.py --skip-build        # 复用已有 PyInstaller 产物
    python build_linux.py --no-appimage       # 只构建 tar.gz
    python build_linux.py --appimagetool ./appimagetool-x86_64.AppImage

产物（dist/）：
- LAN-Scanner-<version>-linux-<arch>.tar.gz
- LAN-Scanner-<version>-linux-<arch>.AppImage
- SHA256SUMS-linux-<arch>.txt
"""

import argparse
import hashlib
import os
import platform
import shutil
import stat
import subprocess
import sys
import tarfile
import urllib.error
import urllib.request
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
TOOLS_DIR = ROOT / "build" / "tools"
ICON_PNG = ROOT / "assets" / "lan-scanner.png"

APPIMAGETOOL_URLS = (
    "https://github.com/AppImage/appimagetool/releases/download/continuous/"
    "appimagetool-{arch}.AppImage",
    "https://github.com/AppImage/AppImageKit/releases/download/continuous/"
    "appimagetool-{arch}.AppImage",
)


def _force_utf8_console() -> None:
    """让终端在非 UTF-8 locale 下也能输出 emoji 与中文提示"""
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass


def detect_arch() -> str:
    """
    返回 AppImage / 文件命名使用的架构标识

    Returns:
        str: ``x86_64`` 或 ``aarch64``（其他架构原样返回小写值）
    """
    machine = platform.machine().lower()
    return {
        "x86_64": "x86_64",
        "amd64": "x86_64",
        "aarch64": "aarch64",
        "arm64": "aarch64",
    }.get(machine, machine or "x86_64")


def desktop_entry() -> str:
    """生成 AppImage 使用的 .desktop 文件内容（Terminal=true 让桌面启动终端）"""
    return """[Desktop Entry]
Type=Application
Version=1.0
Name=LAN Scanner
Name[zh_CN]=局域网扫描
GenericName=LAN Device Scanner
GenericName[zh_CN]=局域网设备扫描
Comment=Discover devices on your local network (terminal UI)
Comment[zh_CN]=扫描局域网设备（终端图形界面）
Exec=lan-scanner
Icon=lan-scanner
Terminal=true
Categories=Network;Utility;Security;
Keywords=lan;network;scanner;arp;ports;
StartupNotify=false
"""


def app_run_script() -> str:
    """生成 AppImage 的 AppRun 启动脚本"""
    return """#!/bin/sh
set -e
HERE="$(dirname "$(readlink -f "$0")")"
export LAN_SCANNER_APPIMAGE=1

# 从文件管理器直接双击 AppImage 时没有 TTY；TUI 需要终端，
# 这里自动选择一个可用的终端模拟器重新启动自己。
if [ ! -t 0 ] || [ ! -t 1 ]; then
    if [ "${LAN_SCANNER_TERM_LAUNCH:-0}" != "1" ]; then
        export LAN_SCANNER_TERM_LAUNCH=1
        for term in x-terminal-emulator gnome-terminal konsole xfce4-terminal mate-terminal lxterminal xterm; do
            if command -v "$term" >/dev/null 2>&1; then
                case "$term" in
                    gnome-terminal) exec "$term" -- "$0" ;;
                    *) exec "$term" -e "$0" ;;
                esac
            fi
        done
    fi
fi

exec "$HERE/usr/bin/lan-scanner/lan-scanner" "$@"
"""


def _write_executable(path: Path, content: str) -> None:
    """写入脚本并设置可执行权限"""
    path.write_text(content, encoding="utf-8", newline="\n")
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


def build_tarball(version: str, arch: str) -> Path:
    """
    打包免安装 tar.gz（内含 onedir 产物、README、LICENSE 与运行说明）

    Args:
        version: 版本号
        arch: 架构标识

    Returns:
        Path: 生成的 tar.gz 路径
    """
    staging = DIST / "_stage"
    if staging.exists():
        shutil.rmtree(staging)

    app_dir = staging / "lan-scanner"
    shutil.copytree(PAYLOAD, app_dir, symlinks=True)

    for extra in ("README.md", "LICENSE"):
        source = ROOT / extra
        if source.exists():
            shutil.copy2(source, app_dir / source.name)

    (app_dir / "RUNNING.txt").write_text(
        t(
            """LAN Scanner — Linux 免安装版

运行（需要终端）：

    ./lan-scanner

首次运行提示“权限不足”时：

    chmod +x lan-scanner

说明：扫描结果默认导出到 ~/.local/share/lan-scanner/output/。
""",
            """LAN Scanner — Linux portable build

Run (a terminal is required):

    ./lan-scanner

If the file is not executable:

    chmod +x lan-scanner

Exports are written to ~/.local/share/lan-scanner/output/ by default.
""",
        ),
        encoding="utf-8",
    )

    archive = DIST / f"LAN-Scanner-{version}-linux-{arch}.tar.gz"
    with tarfile.open(archive, "w:gz") as tar:
        tar.add(app_dir, arcname="lan-scanner")

    shutil.rmtree(staging, ignore_errors=True)
    print(t(f"✅ tar.gz: {archive}", f"✅ tar.gz: {archive}"))
    return archive


def build_appdir(version: str, arch: str) -> Path:
    """
    生成 AppImage 的 AppDir 目录结构

    Args:
        version: 版本号（写入 X-AppImage-Version）
        arch: 架构标识

    Returns:
        Path: AppDir 路径
    """
    work = DIST / "_appimage"
    if work.exists():
        shutil.rmtree(work)

    appdir = work / "LAN-Scanner.AppDir"
    bin_dir = appdir / "usr" / "bin"
    bin_dir.mkdir(parents=True)

    shutil.copytree(PAYLOAD, bin_dir / "lan-scanner", symlinks=True)

    _write_executable(appdir / "AppRun", app_run_script())
    (appdir / "lan-scanner.desktop").write_text(desktop_entry(), encoding="utf-8")
    # X-AppImage-Version 让 appimagetool 生成带版本号的文件名/元数据
    desktop = appdir / "lan-scanner.desktop"
    desktop.write_text(
        desktop.read_text(encoding="utf-8")
        + f"X-AppImage-Version={version}\nX-AppImage-Arch={arch}\n",
        encoding="utf-8",
    )

    if ICON_PNG.exists():
        shutil.copy2(ICON_PNG, appdir / "lan-scanner.png")
        shutil.copy2(ICON_PNG, appdir / ".DirIcon")

    return appdir


def _sha256_of(path: Path) -> str:
    """
    计算文件 SHA256（分块读取，复用 buildlib）

    Args:
        path: 文件路径

    Returns:
        str: 十六进制摘要
    """
    return buildlib.file_sha256(path)


def _download_appimagetool(arch: str) -> Path:
    """
    下载 appimagetool 到 build/tools/ 并校验哈希

    供应链风险：旧实现直接 ``urlretrieve`` 到目标路径并 chmod +x，一旦下载源
    被劫持或用了镜像，就会执行任意二进制。这里的策略：

    1. 先下到临时文件，**校验通过后**才改名 + 加执行位（避免半成品被执行）；
    2. 已知架构带内置期望哈希时强校验，不匹配直接拒绝；
    3. 没有期望哈希时（上游 ``continuous`` 每天变化，无法固定）至少打印实际
       哈希并给出 ``APPIMAGETOOL_SHA256`` 环境变量入口，供 CI 固定使用；
    4. 用户通过 ``--appimagetool`` / ``APPIMAGETOOL`` 提供的本地文件是显式
       信任的，不做校验。

    Args:
        arch: 架构标识

    Returns:
        Path: 可执行文件路径

    Raises:
        SystemExit: 所有下载地址都失败，或哈希校验不通过
    """
    TOOLS_DIR.mkdir(parents=True, exist_ok=True)
    target = TOOLS_DIR / f"appimagetool-{arch}.AppImage"
    expected = os.environ.get("APPIMAGETOOL_SHA256", "").strip().lower()
    last_error: Optional[Exception] = None

    for template in APPIMAGETOOL_URLS:
        url = template.format(arch=arch)
        staging = target.with_suffix(".download")
        try:
            print(t(f"⬇️  下载 appimagetool: {url}",
                    f"⬇️  Downloading appimagetool: {url}"))
            urllib.request.urlretrieve(url, staging)

            actual = _sha256_of(staging)
            if expected and actual != expected:
                staging.unlink(missing_ok=True)
                print(t(
                    f"❌ appimagetool 哈希校验失败\n   期望: {expected}\n   实际: {actual}\n"
                    "   已删除下载文件，拒绝执行未经验证的二进制。",
                    f"❌ appimagetool checksum mismatch\n   expected: {expected}\n"
                    f"   actual:   {actual}\n"
                    "   Downloaded file removed; refusing to run unverified binary.",
                ))
                raise SystemExit(1)

            if not expected:
                print(t(
                    f"ℹ️  未设置 APPIMAGETOOL_SHA256，已跳过强校验。实际 SHA256: {actual}",
                    f"ℹ️  APPIMAGETOOL_SHA256 not set; strong verification skipped. "
                    f"Actual SHA256: {actual}",
                ))

            # 校验通过后才落盘 + 加执行位
            staging.replace(target)
            target.chmod(target.stat().st_mode | stat.S_IXUSR)
            return target
        except (OSError, urllib.error.URLError) as e:
            last_error = e
            staging.unlink(missing_ok=True)
            print(t(f"⚠️  下载失败: {e}", f"⚠️  Download failed: {e}"))

    print(t(
        "❌ 无法下载 appimagetool。请手动下载后用 --appimagetool 指定，"
        "例如：--appimagetool ./appimagetool-x86_64.AppImage",
        "❌ Could not download appimagetool. Download it manually and pass "
        "--appimagetool ./appimagetool-x86_64.AppImage",
    ))
    if last_error:
        print(f"   {last_error}")
    raise SystemExit(1)


def resolve_appimagetool(explicit: Optional[str], arch: str) -> Path:
    """
    定位 appimagetool

    顺序：``--appimagetool`` → ``APPIMAGETOOL`` 环境变量 → 本地缓存 → 自动下载。

    Args:
        explicit: 命令行指定的路径
        arch: 架构标识

    Returns:
        Path: appimagetool 可执行文件路径
    """
    for candidate in (explicit, os.environ.get("APPIMAGETOOL")):
        if candidate:
            path = Path(candidate).expanduser()
            if path.is_file():
                path.chmod(path.stat().st_mode | stat.S_IXUSR)
                return path
            print(t(f"❌ 指定的 appimagetool 不存在: {path}",
                    f"❌ appimagetool not found: {path}"))
            raise SystemExit(1)

    cached = TOOLS_DIR / f"appimagetool-{arch}.AppImage"
    if cached.is_file():
        cached.chmod(cached.stat().st_mode | stat.S_IXUSR)
        return cached

    return _download_appimagetool(arch)


def build_appimage(version: str, arch: str, tool: Path) -> Path:
    """
    用 appimagetool 把 AppDir 打包成 AppImage

    Args:
        version: 版本号
        arch: 架构标识
        tool: appimagetool 路径

    Returns:
        Path: 生成的 AppImage 路径

    Raises:
        SystemExit: appimagetool 执行失败
    """
    appdir = build_appdir(version, arch)
    output = DIST / f"LAN-Scanner-{version}-linux-{arch}.AppImage"

    cmd: List[str] = [str(tool)]
    # CI / 无 FUSE 环境：让 AppImage 运行时自行解包执行
    if tool.name.endswith(".AppImage"):
        cmd.append("--appimage-extract-and-run")
    cmd.extend(["--no-appstream", str(appdir), str(output)])

    env = dict(os.environ)
    env.update({"ARCH": arch, "APPIMAGE_EXTRACT_AND_RUN": "1"})

    try:
        subprocess.run(cmd, cwd=str(DIST), env=env, check=True)
    except (subprocess.CalledProcessError, OSError) as e:
        print(t(f"❌ appimagetool 执行失败: {e}",
                f"❌ appimagetool failed: {e}"))
        raise SystemExit(1) from e

    if not output.exists():
        print(t(f"❌ 未生成 AppImage: {output}", f"❌ AppImage not produced: {output}"))
        raise SystemExit(1)

    output.chmod(output.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    print(t(f"✅ AppImage: {output}", f"✅ AppImage: {output}"))
    return output


def write_checksums(paths: List[Path], arch: str) -> Path:
    """
    生成 SHA-256 校验和文件

    Args:
        paths: 需要计算校验和的文件
        arch: 架构标识（写入文件名，避免 x86_64 / aarch64 产物冲突）

    Returns:
        Path: 生成的校验和文件路径
    """
    # 分块计算在 buildlib 里（旧实现一次性 read_bytes 整个 AppImage）
    return buildlib.write_checksums(
        paths, DIST / f"SHA256SUMS-linux-{arch}.txt", arcname=True,
    )


def parse_args(argv: Optional[List[str]] = None) -> argparse.Namespace:
    """解析命令行参数"""
    parser = argparse.ArgumentParser(
        description=t("构建 Linux AppImage 与 tar.gz",
                      "Build the Linux AppImage and tar.gz"),
    )
    parser.add_argument(
        "--skip-build", action="store_true",
        help=t("复用 dist/lan-scanner，不重新运行 build.py",
               "Reuse dist/lan-scanner instead of running build.py"),
    )
    parser.add_argument(
        "--no-appimage", action="store_true",
        help=t("只生成 tar.gz", "Build the tar.gz only"),
    )
    parser.add_argument(
        "--no-tarball", action="store_true",
        help=t("只生成 AppImage", "Build the AppImage only"),
    )
    parser.add_argument(
        "--appimagetool", metavar="PATH", default=None,
        help=t("appimagetool 可执行文件路径（默认自动下载）",
               "Path to appimagetool (downloaded automatically by default)"),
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

    if sys.platform != "linux":
        print(t(
            "❌ Linux 安装包必须在 Linux 上构建（PyInstaller 不支持交叉编译）。",
            "❌ Linux packages must be built on Linux (PyInstaller cannot cross-compile).",
        ))
        return 1

    arch = detect_arch()
    print("=" * 60)
    print(t(f"  LAN Scanner {version} — Linux 打包（{arch}）",
            f"  LAN Scanner {version} — Linux packaging ({arch})"))
    print("=" * 60)

    ensure_payload(args.skip_build)

    outputs: List[Path] = []
    if not args.no_tarball:
        outputs.append(build_tarball(version, arch))
    if not args.no_appimage:
        tool = resolve_appimagetool(args.appimagetool, arch)
        outputs.append(build_appimage(version, arch, tool))

    checksums: Optional[Path] = None
    if outputs:
        checksums = write_checksums(outputs, arch)
    print("=" * 60)
    print(t("  ✅ Linux 打包完成", "  ✅ Linux packaging complete"))
    for path in outputs:
        print(f"  📦 {path}")
    if checksums:
        print(f"  🔐 {checksums}")
    print("=" * 60)
    return 0


if __name__ == "__main__":
    sys.exit(main())
