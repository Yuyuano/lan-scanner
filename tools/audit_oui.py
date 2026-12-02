#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
OUI 数据审计工具

对比内置 OUI 表与 IEEE MA-L 注册表（oui.csv），输出：
1. 同一前缀被多个厂商重复声明（内置表已按规则解析，但仍应清理数据）；
2. 注册表中不存在的 OUI（可能为虚构/过期数据）；
3. 注册表归属与内置厂商明显不符的条目（区分代工厂与疑似错录）。

用法:
    python tools/audit_oui.py --oui-csv config/oui.csv
    python tools/audit_oui.py --oui-csv oui.csv --only-conflicts
"""

import argparse
import csv
import sys
from pathlib import Path
from typing import Dict, List, Tuple

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.analyzer.mac_analyzer import MacAnalyzer  # noqa: E402
from src.analyzer.vendor_db import OUI_ENTRIES  # noqa: E402

# 厂商名 -> IEEE 注册组织名中的关键词
VENDOR_KEYWORDS: Dict[str, Tuple[str, ...]] = {
    "华为": ("huawei",),
    "小米": ("xiaomi",),
    "Apple": ("apple",),
    "联想": ("lenovo",),
    "戴尔": ("dell",),
    "惠普": ("hewlett packard", "hp inc"),
    "三星": ("samsung",),
    "TP-Link": ("tp-link", "tplink"),
    "华硕": ("asustek",),
    "网件": ("netgear",),
    "海康威视": ("hikvision",),
    "树莓派": ("raspberry pi",),
    "爱普生": ("seiko epson", "epson"),
    "索尼PlayStation": ("sony interactive", "sony computer entertainment"),
    "微软Xbox": ("microsoft",),
    "任天堂": ("nintendo",),
    "VMware": ("vmware",),
    "VirtualBox": ("pcs systemtechnik", "oracle"),
    "QEMU/KVM": ("qemu", "red hat"),
    "Xen": ("xen", "citrix"),
    "Parallels": ("parallels",),
    "Microsoft Hyper-V": ("microsoft",),
}

# 代工厂（ODM）常见名称：品牌机使用其 OUI 属于正常的“品牌归属”映射
ODM_KEYWORDS = (
    "wistron", "compal", "pegatron", "hon hai", "foxconn", "lcfc",
    "quantenna", "liteon", "azurewave", "murata", "quanta", "inventec",
)


def load_ieee_registry(path: Path) -> Dict[str, str]:
    """读取 IEEE oui.csv，返回 OUI(6位十六进制) -> 组织名"""
    registry: Dict[str, str] = {}
    with open(path, encoding="utf-8-sig", newline="") as f:
        for row in csv.DictReader(f):
            assignment = (row.get("Assignment") or "").strip().upper()
            if len(assignment) == 6:
                registry[assignment] = (row.get("Organization Name") or "").strip()
    return registry


def find_duplicates(entries) -> Dict[str, List[str]]:
    """找出重复声明的 OUI"""
    seen: Dict[str, List[str]] = {}
    for oui, vendor in entries:
        key = oui.replace(":", "").upper()
        seen.setdefault(key, [])
        if vendor not in seen[key]:
            seen[key].append(vendor)
    return {k: v for k, v in seen.items() if len(v) > 1}


def main() -> int:
    parser = argparse.ArgumentParser(description="审计内置 OUI 表")
    parser.add_argument("--oui-csv", required=True, help="IEEE MA-L 导出的 oui.csv")
    parser.add_argument("--only-conflicts", action="store_true", help="只输出冲突条目")
    args = parser.parse_args()

    csv_path = Path(args.oui_csv)
    if not csv_path.exists():
        print(f"文件不存在: {csv_path}")
        return 2

    registry = load_ieee_registry(csv_path)
    duplicates = find_duplicates(OUI_ENTRIES)
    effective = MacAnalyzer.VENDOR_DB

    missing: List[Tuple[str, str]] = []
    conflicts: List[Tuple[str, str, str, bool]] = []

    for oui, vendor in effective.items():
        key = oui.replace(":", "").upper()
        org = registry.get(key)

        if org is None:
            missing.append((oui, vendor))
            continue

        keywords = VENDOR_KEYWORDS.get(vendor)
        if keywords and not any(k in org.lower() for k in keywords):
            is_odm = any(k in org.lower() for k in ODM_KEYWORDS)
            conflicts.append((oui, vendor, org, is_odm))

    print("=" * 78)
    print(f"内置条目: {len(OUI_ENTRIES)}    生效条目: {len(effective)}    "
          f"唯一 OUI: {len({o.upper() for o, _ in OUI_ENTRIES})}")
    print(f"IEEE 注册表: {len(registry)}")
    print("=" * 78)

    print(f"\n[重复声明] {len(duplicates)} 个前缀")
    for key, vendors in sorted(duplicates.items()):
        print(f"  {key}: {' / '.join(vendors)}")

    if not args.only_conflicts:
        print(f"\n[注册表中不存在] {len(missing)} 条")
        for oui, vendor in missing:
            print(f"  {oui} -> {vendor}")

    suspicious = [c for c in conflicts if not c[3]]
    odm = [c for c in conflicts if c[3]]

    print(f"\n[疑似错录] {len(suspicious)} 条（IEEE 归属与厂商不符，且非代工厂）")
    for oui, vendor, org, _ in suspicious:
        print(f"  {oui}  内置={vendor:<16} IEEE={org}")

    print(f"\n[代工厂归属] {len(odm)} 条（品牌整机由 ODM 注册，可保留）")

    print("\n结论: 重复前缀需清理；疑似错录建议通过 config/mac_vendor.db 覆盖或修正内置表。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
