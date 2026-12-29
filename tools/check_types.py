#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""mypy 类型检查入口（带分级汇总）

为什么不直接 ``python -m mypy``：仓库采用**渐进式**类型化，只对已经真正
完成注解的核心模块开 strict。本脚本把"检查范围"固定在一处，避免各人本地
命令不一致，并在结尾打印人类可读的汇总。

检查范围（与 ``mypy.ini`` 的 strict 段一一对应）：

- ``src/utils/mac.py``      MAC 归一化 / 位运算判断
- ``src/utils/paths.py``    跨平台用户目录
- ``src/utils/i18n.py``     语言解析与文案
- ``src/database/history.py`` 扫描历史 + diff
- ``src/alert/notifier.py``   webhook / email 告警

用法::

    python tools/check_types.py            # 检查
    python tools/check_types.py --list     # 只列出检查范围

退出码：0 = 全部通过，1 = 有类型错误，2 = mypy 未安装。
"""

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools"))

import buildlib  # noqa: E402

MYPY_CONFIG = ROOT / "mypy.ini"

# 严格检查的核心模块（新增模块时同步 mypy.ini 的 [mypy-...] 段）
STRICT_TARGETS = (
    "src/utils/mac.py",
    "src/utils/paths.py",
    "src/utils/i18n.py",
    "src/database/history.py",
    "src/alert/notifier.py",
)


def main(argv=None) -> int:
    """
    运行 mypy 并汇总结果

    Args:
        argv: 命令行参数（默认 sys.argv[1:]）

    Returns:
        int: 进程退出码
    """
    buildlib.force_utf8_console()
    args = list(sys.argv[1:] if argv is None else argv)

    if "--list" in args:
        print("严格类型检查范围 / strict mypy targets:")
        for target in STRICT_TARGETS:
            print(f"  - {target}")
        print(f"配置文件 / config: {MYPY_CONFIG}")
        return 0

    missing = [t for t in STRICT_TARGETS if not (ROOT / t).is_file()]
    if missing:
        print("❌ 检查清单中的文件不存在，请同步 STRICT_TARGETS：")
        for name in missing:
            print(f"  - {name}")
        return 1

    command = [
        sys.executable, "-m", "mypy",
        "--config-file", str(MYPY_CONFIG),
        *STRICT_TARGETS,
    ]
    print("🔍 mypy:", " ".join(STRICT_TARGETS))
    result = subprocess.run(command, cwd=str(ROOT))

    if result.returncode == 2:
        print("\n❌ 无法运行 mypy，请先安装：")
        print("   python -m pip install -r requirements-dev.txt -c constraints.txt")
        return 2

    if result.returncode == 0:
        print(f"\n✅ 类型检查通过（{len(STRICT_TARGETS)} 个核心模块，strict）")
        return 0

    print("\n❌ 类型检查未通过。")
    print("   修复建议：给 Dict/List/tuple 补类型参数；用 Optional[X] 表达可空；")
    print("   不要为了通过检查而把模块从 mypy.ini 的 strict 段中摘掉。")
    return 1


if __name__ == "__main__":
    sys.exit(main())
