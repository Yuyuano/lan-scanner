#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
检查 build.py 的 PyInstaller ``--hidden-import`` 是否与 src/ 下的模块保持同步。

AGENTS.md 约定：新增 ``src/`` 模块时必须同步 build.py 的隐藏导入列表，
否则打包后的 exe 可能在运行时才暴露 ``ModuleNotFoundError``。本脚本把这条
约定变成 CI 可执行的检查：

- 缺少：src/ 下存在模块，但 build.py 没有对应 --hidden-import；
- 失效：build.py 指向了已删除 / 已改名的 src. 模块。

用法::

    python tools/check_pyinstaller_hidden_imports.py
"""

import ast
import sys
from pathlib import Path
from typing import Dict, List, Optional

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from src.utils.i18n import configure_language, t  # noqa: E402

BUILD_SCRIPT = ROOT / "build.py"
SRC_DIR = ROOT / "src"

# 明确不进入打包产物的模块：它们在源码里存在，但通过 --exclude-module 排除，
# 因此不应要求出现在 --hidden-import 中。
# 目前只有预留的 SQLAlchemy ORM 层（主流程用 src/database/history.py）。
EXCLUDED_PREFIXES = (
    "src.database.db_manager",
    "src.database.models",
)


def _force_utf8_console() -> None:
    """让 Windows 中文控制台（GBK）也能输出 emoji 与中文提示"""
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass


def extract_hidden_imports(build_script: Path = BUILD_SCRIPT) -> Optional[List[str]]:
    """
    从 build.py 的 PYINSTALLER_ARGS 列表中提取 --hidden-import 值

    Args:
        build_script: build.py 路径

    Returns:
        Optional[List[str]]: 隐藏导入模块名列表；找不到 PYINSTALLER_ARGS 时返回 None
    """
    tree = ast.parse(
        build_script.read_text(encoding="utf-8"),
        filename=str(build_script),
    )
    args_node = None
    for node in tree.body:
        if not isinstance(node, ast.Assign):
            continue
        targets = [target.id for target in node.targets if isinstance(target, ast.Name)]
        if "PYINSTALLER_ARGS" in targets and isinstance(node.value, ast.List):
            args_node = node.value
            break

    if args_node is None:
        return None

    strings = [
        element.value
        for element in args_node.elts
        if isinstance(element, ast.Constant) and isinstance(element.value, str)
    ]
    hidden: List[str] = []
    for index, value in enumerate(strings[:-1]):
        if value == "--hidden-import":
            hidden.append(strings[index + 1])
    return hidden


def discover_project_modules() -> Dict[str, Path]:
    """
    枚举 src/ 下的全部模块（包 -> 包名，模块 -> 点分模块名）

    Returns:
        Dict[str, Path]: 模块名到文件路径的映射
    """
    modules: Dict[str, Path] = {}
    for path in sorted(SRC_DIR.rglob("*.py")):
        parts = list(path.relative_to(ROOT).with_suffix("").parts)
        if parts[-1] == "__init__":
            parts.pop()
        modules[".".join(parts)] = path
    return modules


def main() -> int:
    """检查入口，返回进程退出码"""
    _force_utf8_console()
    configure_language("auto")

    hidden = extract_hidden_imports()
    if hidden is None:
        print(
            t(
                "❌ build.py 中未找到 PYINSTALLER_ARGS 列表",
                "❌ PYINSTALLER_ARGS list not found in build.py",
            )
        )
        return 1

    modules = discover_project_modules()
    # src 包本身由导入关系自动收集，不需要显式列在 --hidden-import 中；
    # EXCLUDED_PREFIXES 内的模块由 --exclude-module 排除，同样不要求列出
    missing = sorted(
        name for name in modules
        if name != "src"
        and not name.startswith(EXCLUDED_PREFIXES)
        and name not in hidden
    )
    stale = sorted(
        name for name in hidden if name.startswith("src.") and name not in modules
    )

    if not missing and not stale:
        print(
            t(
                f"✅ PyInstaller 隐藏导入与 src/ 同步（{len(modules)} 个模块）",
                f"✅ PyInstaller hidden imports are in sync with src/ ({len(modules)} modules)",
            )
        )
        return 0

    if missing:
        print(
            t(
                "❌ build.py 的 --hidden-import 缺少以下 src/ 模块：",
                "❌ build.py is missing --hidden-import entries for these src/ modules:",
            )
        )
        for name in missing:
            print(f"  - {name}")

    if stale:
        print(
            t(
                "❌ --hidden-import 指向不存在的 src/ 模块：",
                "❌ --hidden-import points to src/ modules that no longer exist:",
            )
        )
        for name in stale:
            print(f"  - {name}")

    print(
        t(
            "提示：在 build.py 的 PYINSTALLER_ARGS 中同步增删对应条目。",
            "Hint: add or remove the matching entries in PYINSTALLER_ARGS in build.py.",
        )
    )
    return 1


if __name__ == "__main__":
    sys.exit(main())
