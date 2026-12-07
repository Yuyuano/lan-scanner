#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""打包一致性回归测试

覆盖：
- PyInstaller 隐藏导入与 src/ 模块同步（build.py ↔ tools 检查脚本）；
- 安装包构建脚本的版本号转换（Inno Setup 需要四段数字版本资源）。
"""

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from build_installer import to_numeric_version  # noqa: E402


def test_pyinstaller_hidden_imports_in_sync():
    """build.py 的 --hidden-import 必须覆盖 src/ 下全部模块且不失效"""
    result = subprocess.run(
        [sys.executable, str(ROOT / "tools" / "check_pyinstaller_hidden_imports.py")],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    assert result.returncode == 0, result.stdout + result.stderr


def test_numeric_version_pads_to_four_parts():
    assert to_numeric_version("1.1.0") == "1.1.0.0"
    assert to_numeric_version("2.0") == "2.0.0.0"
    assert to_numeric_version("1.2.3.4") == "1.2.3.4"


def test_numeric_version_ignores_prerelease_suffix():
    assert to_numeric_version("1.2.0-rc1") == "1.2.0.0"
    assert to_numeric_version("1.2.0+build.5") == "1.2.0.0"


def test_cross_platform_icon_assets_exist():
    """Windows / Linux / macOS 打包所需的图标都必须随仓库提交"""
    for name in ("lan-scanner.ico", "lan-scanner.png", "lan-scanner.icns"):
        icon = ROOT / "assets" / name
        assert icon.is_file(), f"missing icon asset: {icon}"
        assert icon.stat().st_size > 0
