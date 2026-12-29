#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""一键项目审查：Ruff + Mypy + 打包隐藏导入 + 测试

把 AGENTS.md 里要求"每次改完都要跑"的四条命令收拢成一个入口，避免漏跑
其中某一条。各步骤都可以单独跳过，便于本地快速迭代：

    python tools/check_all.py              # 全跑（提交前 / 发版前）
    python tools/check_all.py --skip-tests # 只跑静态检查
    python tools/check_all.py --only ruff  # 只跑某一项（ruff|mypy|imports|tests）

退出码：0 = 全部通过，1 = 有失败项，2 = 环境缺依赖。

设计说明：
- 每一步都用 ``subprocess`` 调**同一个解释器**（``sys.executable``），
  保证与 CI 一致，也避免 PATH 里混入别的版本；
- 汇总表在最后统一打印，失败项会给出可复制的单条命令。
"""

import subprocess
import sys
from pathlib import Path
from typing import List, Optional, Sequence, Tuple

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools"))

import buildlib  # noqa: E402

# (名称, 命令, 说明)
CHECKS: Tuple[Tuple[str, List[str], str], ...] = (
    (
        "ruff",
        [sys.executable, "-m", "ruff", "check", "--isolated",
         "--select", "E9,F63,F7,F82", "--output-format=concise", "."],
        "全库致命错误（语法 / 未定义名）",
    ),
    (
        "ruff-strict",
        [sys.executable, "-m", "ruff", "check", "--isolated",
         "--select", "E9,F63,F7,F82,F,I", "--ignore", "F401",
         "--output-format=concise", "src", "tui.py"],
        "src/ 与入口的 pyflakes 全量 + import 排序",
    ),
    (
        "mypy",
        [sys.executable, str(ROOT / "tools" / "check_types.py")],
        "核心模块严格类型检查（mypy strict）",
    ),
    (
        "imports",
        [sys.executable, str(ROOT / "tools" / "check_pyinstaller_hidden_imports.py")],
        "PyInstaller 隐藏导入与 src/ 同步",
    ),
    (
        "tests",
        [sys.executable, "-m", "pytest", "tests", "-q"],
        "全量测试",
    ),
)

NAME_ALIASES = {
    "ruff": ("ruff", "ruff-strict"),
    "mypy": ("mypy",),
    "imports": ("imports",),
    "tests": ("tests",),
}


def _run(command: Sequence[str]) -> int:
    """
    执行一条命令并返回退出码

    Args:
        command: 命令与参数

    Returns:
        int: 子进程退出码
    """
    try:
        return subprocess.run(list(command), cwd=str(ROOT)).returncode
    except FileNotFoundError:
        return 2


def main(argv: Optional[Sequence[str]] = None) -> int:
    """
    依次执行各项检查并打印汇总

    Args:
        argv: 命令行参数（默认 sys.argv[1:]）

    Returns:
        int: 进程退出码
    """
    buildlib.force_utf8_console()
    args = list(sys.argv[1:] if argv is None else argv)

    if "--help" in args or "-h" in args:
        print(__doc__)
        return 0

    skip_tests = "--skip-tests" in args
    only: Optional[str] = None
    if "--only" in args:
        index = args.index("--only")
        if index + 1 < len(args):
            only = args[index + 1].lower()

    selected = []
    for name, command, description in CHECKS:
        if only and name not in NAME_ALIASES.get(only, (only,)):
            continue
        if skip_tests and name == "tests":
            continue
        selected.append((name, command, description))

    if not selected:
        print(f"❌ 没有匹配的检查项: {only}")
        print("   可用: ruff / mypy / imports / tests")
        return 1

    results: List[Tuple[str, str, int]] = []
    for name, command, description in selected:
        print("\n" + "=" * 66)
        print(f"▶ {name}: {description}")
        print("=" * 66)
        sys.stdout.flush()
        code = _run(command)
        results.append((name, " ".join(Path(c).name if i == 0 else c
                                       for i, c in enumerate(command)), code))

    print("\n" + "=" * 66)
    print("审查汇总 / summary")
    print("=" * 66)
    failed = []
    for name, _, code in results:
        status = "✅ PASS" if code == 0 else "❌ FAIL"
        print(f"  {status}  {name}")
        if code != 0:
            failed.append(name)

    if not failed:
        print("\n✅ 全部通过")
        return 0

    print(f"\n❌ 失败项: {', '.join(failed)}")
    print("   对应命令：")
    for name, command, _ in selected:
        if name in failed:
            print(f"     {command}")
    return 1


if __name__ == "__main__":
    sys.exit(main())
