#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
由 IEEE MA-L 注册表生成 OUI 修正表

内置 OUI 表是历史手工维护的，其中部分前缀与 IEEE 注册信息矛盾（例如把
Cisco/Samsung 的前缀记成 Apple）。本脚本对比两者，对“明确矛盾且非代工厂”
的条目生成修正值，写入 src/analyzer/oui_corrections.py。

用法:
    python tools/build_oui_corrections.py --oui-csv oui.csv
"""

import argparse
import csv
import sys
from pathlib import Path
from typing import Dict, List, Tuple

ROOT = Path(__file__).resolve().parents[1]
TOOLS_DIR = Path(__file__).resolve().parent
for path in (str(ROOT), str(TOOLS_DIR)):
    if path not in sys.path:
        sys.path.insert(0, path)

from audit_oui import ODM_KEYWORDS, VENDOR_KEYWORDS  # noqa: E402
from src.analyzer.mac_analyzer import normalize_org_name  # noqa: E402
from src.analyzer.vendor_db import OUI_ENTRIES  # noqa: E402

OUTPUT = ROOT / "src" / "analyzer" / "oui_corrections.py"


def load_registry(path: Path) -> Dict[str, str]:
    registry: Dict[str, str] = {}
    with open(path, encoding="utf-8-sig", newline="") as f:
        for row in csv.DictReader(f):
            assignment = (row.get("Assignment") or "").strip().upper()
            if len(assignment) == 6:
                registry[assignment] = (row.get("Organization Name") or "").strip()
    return registry


def build_corrections(registry: Dict[str, str]) -> List[Tuple[str, str]]:
    corrections: List[Tuple[str, str]] = []
    seen = set()

    for oui, vendor in OUI_ENTRIES:
        key = oui.replace(":", "").upper()
        if key in seen:
            continue

        org = registry.get(key)
        if not org:
            continue

        keywords = VENDOR_KEYWORDS.get(vendor)
        if not keywords:
            continue

        org_lower = org.lower()
        if any(k in org_lower for k in keywords):
            continue
        if any(k in org_lower for k in ODM_KEYWORDS):
            continue

        seen.add(key)
        corrections.append((oui, normalize_org_name(org)))

    return corrections


def render(corrections: List[Tuple[str, str]], source_name: str) -> str:
    lines = [
        '#!/usr/bin/env python3',
        '# -*- coding: utf-8 -*-',
        '"""',
        'OUI 修正表（自动生成，请勿手工编辑）',
        '',
        f'数据来源: IEEE MA-L 注册表 {source_name}',
        '生成命令: python tools/build_oui_corrections.py --oui-csv <oui.csv>',
        '',
        '用途: 内置 OUI 表中与 IEEE 注册信息明确矛盾（且非代工厂）的条目，',
        '      在构建索引时用本表覆盖，避免把设备归到错误厂商。',
        '"""',
        '',
        'from typing import Dict',
        '',
        'OUI_CORRECTIONS: Dict[str, str] = {',
    ]
    for oui, vendor in corrections:
        lines.append(f'    "{oui}": "{vendor}",')
    lines.append('}')
    lines.append('')
    return '\n'.join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(description="生成 OUI 修正表")
    parser.add_argument("--oui-csv", required=True, help="IEEE MA-L 导出的 oui.csv")
    args = parser.parse_args()

    csv_path = Path(args.oui_csv)
    if not csv_path.exists():
        print(f"文件不存在: {csv_path}")
        return 2

    registry = load_registry(csv_path)
    corrections = build_corrections(registry)

    OUTPUT.write_text(render(corrections, csv_path.name), encoding="utf-8")
    print(f"已生成 {len(corrections)} 条修正 -> {OUTPUT}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
