#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
MAC地址分析器 - 厂商识别

匹配流程（修复前直接对 ``mac[:8]`` 做字典查找，存在格式/长度/重复声明等问题）：

1. 规范化：统一大小写与分隔符（支持 aa:bb、aa-bb、aabb.ccdd.eeff、aabbccddeeff）；
2. 特殊地址：广播/多播地址不做厂商匹配；
3. 虚拟化前缀：VMware、QEMU 等固定前缀优先返回；
4. OUI 查询：外部 OUI 库（config/mac_vendor.db）> 内置 OUI 表 > 未知；
5. 随机 MAC：本地管理位置位且未命中任何 OUI 时，标记为随机 MAC，避免误报厂商。
"""

import csv
import re
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from ..utils.i18n import t
from ..utils.logger import setup_logger
from ..utils.mac import extract_oui, is_broadcast, is_multicast, normalize_mac, oui_key
from .oui_corrections import OUI_CORRECTIONS
from .vendor_db import OUI_ENTRIES

logger = setup_logger(__name__)

# 默认外部 OUI 库路径（项目根目录/config/mac_vendor.db）
DEFAULT_OUI_PATH = Path(__file__).resolve().parents[2] / "config" / "mac_vendor.db"

# 虚拟化平台固定前缀：这些地址不具备真实厂商含义，优先识别
VIRTUAL_PREFIXES: Dict[str, str] = {
    "00:50:56": "VMware",
    "00:0c:29": "VMware",
    "00:1c:42": "Parallels",
    "08:00:27": "VirtualBox",
    "52:54:00": "QEMU/KVM",
    "00:16:3e": "Xen",
    "00:03:ff": "Microsoft Hyper-V",
}

# 内置表中被多个厂商重复声明的 OUI，按 IEEE MA-L 注册表核验后的修正值。
# 未列出的重复项按“首个声明”处理（见 _build_vendor_index）。
OUI_OVERRIDES: Dict[str, str] = {
    "00:10:18": "Broadcom",      # 原表同时声明为 惠普 / 三星，IEEE 为 Broadcom
    "a4:08:ea": "Murata",        # 原表同时声明为 小米 / 网件，IEEE 为 Murata
    "b0:7f:b9": "网件",           # 原表同时声明为 Apple / 网件，IEEE 为 NETGEAR
    "b8:8a:60": "Intel",         # 原表同时声明为 微软Xbox / 任天堂，IEEE 为 Intel
}

# 外部 OUI 库中的英文厂商名归一化，保持与内置表一致的中文命名
_ORG_ALIASES: Tuple[Tuple[str, str], ...] = (
    ("huawei", "华为"),
    ("xiaomi", "小米"),
    ("apple", "Apple"),
    ("lenovo", "联想"),
    ("dell", "戴尔"),
    ("hewlett packard", "惠普"),
    ("hp inc", "惠普"),
    ("samsung", "三星"),
    ("tp-link", "TP-Link"),
    ("asustek", "华硕"),
    ("netgear", "网件"),
    ("hikvision", "海康威视"),
    ("raspberry pi", "树莓派"),
    ("seiko epson", "爱普生"),
    ("sony interactive", "索尼PlayStation"),
    ("sony computer entertainment", "索尼PlayStation"),
    ("nintendo", "任天堂"),
    ("microsoft", "微软"),
    ("vmware", "VMware"),
    ("parallels", "Parallels"),
    ("pcs systemtechnik", "VirtualBox"),
    ("qemu", "QEMU/KVM"),
    ("red hat", "QEMU/KVM"),
    ("citrix", "Xen"),
    ("xen", "Xen"),
    # 常见芯片/网络/终端厂商，避免修正后显示冗长的注册名
    ("intel corporate", "Intel"),
    ("intel corporation", "Intel"),
    ("broadcom", "Broadcom"),
    ("cisco", "Cisco"),
    ("qualcomm", "Qualcomm"),
    ("mediatek", "MediaTek"),
    ("realtek", "Realtek"),
    ("espressif", "Espressif"),
    ("oppo", "OPPO"),
    ("vivo mobile", "vivo"),
    ("oneplus", "OnePlus"),
    ("motorola", "Motorola"),
    ("nokia", "Nokia"),
    ("zte", "ZTE"),
    ("lg electronics", "LG"),
    ("sony", "索尼"),
    ("amazon", "Amazon"),
    ("google", "Google"),
    ("roku", "Roku"),
    ("sonos", "Sonos"),
    ("ubiquiti", "Ubiquiti"),
    ("d-link", "D-Link"),
    ("tenda", "Tenda"),
    ("aruba", "Aruba"),
    ("hewlett packard enterprise", "HPE"),
)


def _build_vendor_index(
    entries: Tuple[Tuple[str, str], ...]
) -> Tuple[Dict[str, str], Dict[str, Tuple[str, ...]]]:
    """
    构建 OUI 索引，并记录同一前缀被多个厂商声明的冲突

    Args:
        entries: (OUI, 厂商) 有序条目

    Returns:
        Tuple[Dict[str, str], Dict[str, Tuple[str, ...]]]: (索引, 冲突表)
    """
    index: Dict[str, str] = {}
    conflicts: Dict[str, List[str]] = {}

    for prefix, vendor in entries:
        key = prefix.lower()
        if key in index:
            if index[key] != vendor:
                conflicts.setdefault(key, [index[key]]).append(vendor)
            continue
        index[key] = vendor

    return index, {k: tuple(v) for k, v in conflicts.items()}


_VENDOR_INDEX, OUI_CONFLICTS = _build_vendor_index(OUI_ENTRIES)

# 应用 IEEE 注册表核验后的数据修正（修正明显错录，不覆盖代工厂映射）
for _prefix, _vendor in OUI_CORRECTIONS.items():
    _VENDOR_INDEX[_prefix.lower()] = _vendor

# 应用重复声明的最终裁决值（优先级最高）
for _prefix, _vendor in OUI_OVERRIDES.items():
    _VENDOR_INDEX[_prefix.lower()] = _vendor

if OUI_CONFLICTS:
    logger.debug(
        t(
            "内置 OUI 表存在 %d 个重复前缀，已按首个声明/修正表解析: %s",
            "Embedded OUI table has %d duplicate prefixes, resolved by "
            "first declaration / correction table: %s",
        ),
        len(OUI_CONFLICTS),
        ", ".join(sorted(OUI_CONFLICTS)),
    )


class MacAnalyzer:
    """MAC地址分析器"""

    # 兼容旧接口：VENDOR_DB 仍可直接查询（键为 aa:bb:cc 小写，值为厂商）
    VENDOR_DB: Dict[str, str] = _VENDOR_INDEX
    OUI_CONFLICTS: Dict[str, Tuple[str, ...]] = OUI_CONFLICTS
    OUI_OVERRIDES: Dict[str, str] = OUI_OVERRIDES
    OUI_CORRECTIONS: Dict[str, str] = OUI_CORRECTIONS

    def __init__(self, oui_path: Optional[str] = None):
        """
        初始化 MAC 分析器

        Args:
            oui_path: 外部 OUI 库路径，默认 config/mac_vendor.db
        """
        self._oui_path = Path(oui_path) if oui_path else DEFAULT_OUI_PATH
        self._external_index: Optional[Dict[str, str]] = None
        self._cache: Dict[str, str] = {}
        self._cache_limit = 8192

    # ==================== 对外接口 ====================

    def get_vendor(self, mac: Optional[str]) -> str:
        """
        根据MAC地址获取厂商

        Args:
            mac: MAC地址（支持多种分隔符/大小写）

        Returns:
            str: 厂商名称；无法识别时返回“未知”
        """
        normalized = normalize_mac(mac)
        if normalized is None:
            return "未知"

        cached = self._cache.get(normalized)
        if cached is not None:
            return cached

        vendor = self._resolve_vendor(normalized)

        if len(self._cache) >= self._cache_limit:
            self._cache.clear()
        self._cache[normalized] = vendor
        return vendor

    def get_vendor_info(self, mac: Optional[str]) -> Dict[str, object]:
        """
        获取厂商识别的完整信息（便于排查匹配问题）

        Args:
            mac: MAC地址

        Returns:
            Dict: 包含规范化地址、OUI、厂商、是否随机地址等字段
        """
        normalized = normalize_mac(mac)
        return {
            'mac': normalized or '',
            'oui': extract_oui(normalized) or '',
            'vendor': self.get_vendor(normalized),
            'is_virtual': self.is_virtual(normalized),
            'is_random': self.is_random_mac(normalized),
            'is_multicast': is_multicast(normalized),
            'is_broadcast': is_broadcast(normalized),
        }

    def is_virtual(self, mac: Optional[str]) -> bool:
        """判断是否是虚拟机MAC地址"""
        prefix = extract_oui(mac)
        return prefix in VIRTUAL_PREFIXES if prefix else False

    def is_random_mac(self, mac: Optional[str]) -> bool:
        """
        判断是否为随机（本地管理）MAC 地址

        手机/平板的私有 Wi-Fi 地址会置位本地管理位，这类地址无法通过
        OUI 判断厂商，需与“未知厂商”区分开。
        """
        normalized = normalize_mac(mac)
        if not normalized:
            return False

        first = int(normalized[:2], 16)

        # 广播/多播地址不是“随机 MAC”
        if first & 0x01 or not first & 0x02:
            return False

        prefix = normalized[:8]
        # 命中已知 OUI（含 52:54:00 等虚拟化前缀）时不视为随机地址
        return prefix not in VIRTUAL_PREFIXES and self._lookup_oui(prefix) is None

    def get_device_category(self, vendor: str) -> str:
        """
        根据厂商获取设备类别

        Args:
            vendor: 厂商名称

        Returns:
            str: 设备类别
        """
        categories = {
            "虚拟机/容器": ["VMware", "VirtualBox", "QEMU/KVM", "Xen", "Parallels", "Microsoft Hyper-V"],
            "网络设备": ["TP-Link", "华硕", "网件", "小米", "华为", "D-Link", "Tenda"],
            "电脑": ["联想", "戴尔", "惠普", "华硕", "Apple", "微软"],
            "手机/平板": ["Apple", "小米", "华为", "三星"],
            "游戏主机": ["索尼PlayStation", "微软Xbox", "任天堂"],
            "摄像头": ["海康威视"],
            "打印机": ["爱普生", "惠普"],
            "开发板": ["树莓派"],
        }

        for category, vendors in categories.items():
            if vendor in vendors:
                return category

        return "未知"

    # ==================== 内部实现 ====================

    def _resolve_vendor(self, normalized: str) -> str:
        """按优先级解析厂商（normalized 已规范化，避免重复解析）"""
        first = int(normalized[:2], 16)

        if first & 0x01:
            return "广播地址" if normalized == 'ff:ff:ff:ff:ff:ff' else "多播地址"

        prefix = normalized[:8]

        virtual_vendor = VIRTUAL_PREFIXES.get(prefix)
        if virtual_vendor:
            return virtual_vendor

        vendor = self._lookup_oui(prefix)
        if vendor:
            return vendor

        # 未命中任何 OUI 且为本地管理地址：随机 MAC，不应误判为某厂商
        if first & 0x02:
            return "本地管理(随机MAC)"

        return "未知"

    def _lookup_oui(self, prefix: Optional[str]) -> Optional[str]:
        """
        查询 OUI：外部库优先，其次内置表

        外部库（``config/mac_vendor.db``）是用户自定义数据，可能包含内置表里
        没有的中文厂商名。英文模式下这类名字无法被 ``localize_value`` 翻译，
        会原样漏出，因此在首次出现时记录一条调试日志，方便排查"英文界面里
        混入中文"的反馈（docs/review-2026-12-29.md I6）。

        Args:
            prefix: aa:bb:cc 形式前缀

        Returns:
            Optional[str]: 厂商名称
        """
        if not prefix:
            return None

        external = self._get_external_index()
        if external:
            key = prefix.replace(':', '').upper()
            if key in external:
                vendor = external[key]
                self._note_untranslatable_vendor(vendor)
                return vendor

        return _VENDOR_INDEX.get(prefix.lower())

    @staticmethod
    def _note_untranslatable_vendor(vendor: Optional[str]) -> None:
        """
        记录"外部库中文厂商名无法本地化"的提示（每台设备只提示一次足够）

        Args:
            vendor: 外部库返回的厂商名
        """
        if not vendor or not any('\u4e00' <= ch <= '\u9fff' for ch in vendor):
            return
        from ..utils.i18n import get_language

        if get_language() != 'en':
            return
        logger.debug(
            t("外部 OUI 库的中文厂商名在英文界面将原样显示: %s",
              "External OUI vendor name is shown untranslated in English mode: %s"),
            vendor,
        )

    def _get_external_index(self) -> Optional[Dict[str, str]]:
        """
        惰性加载外部 OUI 库（只读取一次并缓存）

        Returns:
            Optional[Dict[str, str]]: OUI(6位十六进制) -> 厂商；文件不存在时为 None
        """
        if self._external_index is not None:
            return self._external_index or None

        self._external_index = {}
        path = self._oui_path

        if not path or not path.exists():
            return None

        try:
            self._external_index = self._load_oui_file(path)
            logger.info(
                t(
                    "已加载外部 OUI 库: %s (%d 条)",
                    "Loaded external OUI database: %s (%d entries)",
                ),
                path,
                len(self._external_index),
            )
        except Exception as e:
            logger.warning(
                t(
                    "外部 OUI 库加载失败 %s: %s",
                    "Failed to load external OUI database %s: %s",
                ),
                path,
                e,
            )
            self._external_index = {}

        return self._external_index or None

    @staticmethod
    def _load_oui_file(path: Path) -> Dict[str, str]:
        """
        解析 OUI 文件，兼容 IEEE oui.csv 与 ``AABBCC<TAB>厂商`` 文本格式

        Args:
            path: 文件路径

        Returns:
            Dict[str, str]: OUI(6位十六进制) -> 厂商
        """
        index: Dict[str, str] = {}

        with open(path, 'r', encoding='utf-8-sig', errors='replace') as f:
            sample = f.readline()
            f.seek(0)

            is_csv = ('assignment' in sample.lower()
                      and 'organization' in sample.lower()
                      and ',' in sample)

            if is_csv:
                reader = csv.reader(f)
                header = next(reader, [])
                lower_header = [h.strip().lower() for h in header]
                try:
                    oui_col = lower_header.index('assignment')
                except ValueError:
                    oui_col = 1
                org_col = next(
                    (i for i, h in enumerate(lower_header) if 'organization' in h),
                    oui_col + 1,
                )

                for row in reader:
                    if len(row) <= max(oui_col, org_col):
                        continue
                    key = row[oui_col].strip().upper()
                    if len(key) != 6 or not re.fullmatch(r'[0-9A-F]{6}', key):
                        continue
                    index[key] = normalize_org_name(row[org_col])
            else:
                for line in f:
                    line = line.strip()
                    if not line or line.startswith('#'):
                        continue

                    parts = re.split(r'[\t,;|]+', line, maxsplit=1)
                    if len(parts) < 2:
                        parts = line.split(None, 1)
                    if len(parts) < 2:
                        continue

                    key = oui_key(parts[0].strip())
                    vendor = parts[1].strip()
                    if key and vendor:
                        index[key] = normalize_org_name(vendor)

        return index


def normalize_org_name(org: str) -> str:
    """
    将 IEEE 注册的英文厂商名映射为程序内统一使用的厂商名

    Args:
        org: 原始厂商名

    Returns:
        str: 归一化后的厂商名
    """
    cleaned = org.strip().strip('"')
    lowered = cleaned.lower()

    for keyword, alias in _ORG_ALIASES:
        if keyword in lowered:
            return alias

    return cleaned
