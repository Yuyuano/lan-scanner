#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
LAN Scanner — 一键打包脚本
用法: python build.py
"""

import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).parent.absolute()
sys.path.insert(0, str(ROOT))

from src.utils.i18n import configure_language, t  # noqa: E402


def _force_utf8_console() -> None:
    """让 Windows 中文控制台（GBK）也能输出 emoji 与中文提示"""
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding='utf-8', errors='replace')
        except (AttributeError, ValueError):
            pass


_force_utf8_console()
configure_language('auto')

DIST = ROOT / "dist" / "lan-scanner"
EXE_NAME = "lan-scanner.exe" if os.name == "nt" else "lan-scanner"
# Windows 的 exe 内嵌 .ico；Linux 不使用 PyInstaller 图标（AppImage 单独带 PNG），
# macOS 的 .icns 由 build_macos.py 写入 .app 的 Info.plist。
ICON = ROOT / "assets" / "lan-scanner.ico" if os.name == "nt" else None

# ============================================================
#  PyInstaller 参数
# ============================================================
PYINSTALLER_ARGS = [
    # 入口脚本（TUI 界面）
    str(ROOT / "tui.py"),

    # 输出模式
    "--onedir",
    "--name", "lan-scanner",
    # 应用图标（仅 Windows；其他平台由各自的安装包脚本处理）
    *(["--icon", str(ICON)] if ICON and ICON.exists() else []),
    "--distpath", str(ROOT / "dist"),
    "--workpath", str(ROOT / "build"),
    "--specpath", str(ROOT),

    # 模块搜索路径
    "--paths", str(ROOT),

    # 数据文件（os.pathsep 在 Windows 为 ';'，Linux/macOS 为 ':'）
    "--add-data", f"{ROOT / 'config' / 'config.yaml'}{os.pathsep}config",

    # 控制台窗口（TUI 需要终端；macOS 的 .app 由启动脚本打开 Terminal）
    "--console",

    # TUI 框架完整收集（Textual 含 CSS 等资源，钩子可能覆盖不全）
    "--collect-all", "textual",

    # 隐藏导入（PyInstaller 可能漏掉的模块）
    "--hidden-import", "yaml",
    "--hidden-import", "src.main",
    "--hidden-import", "src.scanner",
    "--hidden-import", "src.scanner.ping_scanner",
    "--hidden-import", "src.scanner.port_scanner",
    "--hidden-import", "src.scanner.arp_scanner",
    "--hidden-import", "src.scanner.network_scanner",
    "--hidden-import", "src.analyzer",
    "--hidden-import", "src.analyzer.mac_analyzer",
    "--hidden-import", "src.analyzer.vendor_db",
    "--hidden-import", "src.analyzer.oui_corrections",
    "--hidden-import", "src.analyzer.device_analyzer",
    "--hidden-import", "src.analyzer.os_detector",
    "--hidden-import", "src.alert",
    "--hidden-import", "src.alert.notifier",
    "--hidden-import", "src.utils",
    "--hidden-import", "src.utils.logger",
    "--hidden-import", "src.utils.mac",
    "--hidden-import", "src.utils.config",
    "--hidden-import", "src.utils.export",
    "--hidden-import", "src.utils.network",
    "--hidden-import", "src.utils.i18n",
    "--hidden-import", "src.utils.paths",
    "--hidden-import", "src.database",
    # 扫描历史 / diff 只用标准库 sqlite3（不进 SQLAlchemy 的 30MB）
    "--hidden-import", "src.database.history",
    "--hidden-import", "src.tui",
    "--hidden-import", "src.tui.app",
    "--hidden-import", "src.tui.worker",
    "--hidden-import", "src.tui.log_bridge",

    # 预留的 SQLAlchemy ORM 层（src/database/db_manager.py、models.py）不在
    # 主流程中；把它们排除掉，否则每个平台要多背约 30MB 依赖。
    "--exclude-module", "sqlalchemy",
    "--exclude-module", "alembic",
    "--exclude-module", "src.database.db_manager",
    "--exclude-module", "src.database.models",

    # 排除的模块（减小体积）
    "--exclude-module", "matplotlib",
    "--exclude-module", "pandas",
    "--exclude-module", "plotly",
    "--exclude-module", "scapy",
    "--exclude-module", "redis",
    "--exclude-module", "numpy",

    # 优化
    "--noconfirm",
    "--clean",
]


def check_pyinstaller():
    """检查 PyInstaller 是否已安装"""
    try:
        import PyInstaller  # noqa: F401
        return True
    except ImportError:
        return False


def main():
    print("=" * 60)
    print("  " + t("LAN Scanner — 打包工具", "LAN Scanner — build script"))
    print("=" * 60)

    # 检查 PyInstaller：不再自动 pip install（旧实现不锁版本，会悄悄
    # 装上与 constraints.txt 不一致的版本，导致产物不可复现）
    if not check_pyinstaller():
        print("\n" + t("❌ 未安装 PyInstaller", "❌ PyInstaller is not installed"))
        print(t("   请先安装固定版本：python -m pip install -r requirements-dev.txt -c constraints.txt",
                "   Install the pinned version first: "
                "python -m pip install -r requirements-dev.txt -c constraints.txt"))
        sys.exit(1)

    # 检查图标资源（仅 Windows 使用 .ico）
    if ICON and not ICON.exists():
        print(t(f"\n❌ 缺少图标文件: {ICON}", f"\n❌ Icon file not found: {ICON}"))
        sys.exit(1)

    # 打包
    print(t("📦 开始打包...\n", "📦 Building...\n"))
    sys.stdout.flush()
    try:
        subprocess.check_call(
            [sys.executable, "-m", "PyInstaller"] + PYINSTALLER_ARGS,
            cwd=str(ROOT),
        )
    except subprocess.CalledProcessError as e:
        print(t(f"\n❌ 打包失败 (exit code {e.returncode})",
                f"\n❌ Build failed (exit code {e.returncode})"))
        sys.exit(1)

    # 检查输出
    exe = DIST / EXE_NAME
    if exe.exists():
        print("\n" + "=" * 60)
        print(t("  ✅ 打包成功！", "  ✅ Build succeeded!"))
        print(t(f"  📁 输出目录: {DIST}", f"  📁 Output directory: {DIST}"))
        print(t(f"  ⚡ 可执行文件: {exe}", f"  ⚡ Executable: {exe}"))
        print("=" * 60)
    else:
        print(t(f"\n❌ 未找到输出文件: {exe}", f"\n❌ Output file not found: {exe}"))
        sys.exit(1)


if __name__ == "__main__":
    main()
