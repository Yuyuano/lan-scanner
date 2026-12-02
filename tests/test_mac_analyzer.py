#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""MAC 规范化与厂商匹配测试"""

import pytest

from src.analyzer.device_analyzer import DeviceAnalyzer
from src.analyzer.mac_analyzer import MacAnalyzer, OUI_CONFLICTS
from src.analyzer.os_detector import OSDetector
from src.utils.mac import (
    extract_oui,
    is_locally_administered,
    is_multicast,
    normalize_mac,
    oui_key,
)


class TestMacNormalization:
    """MAC 格式化兼容性"""

    @pytest.mark.parametrize("raw", [
        "AA:BB:CC:DD:EE:FF",
        "aa-bb-cc-dd-ee-ff",
        "aabb.ccdd.eeff",
        "aabbccddeeff",
        " AA:BB:CC:DD:EE:FF ",
        "aa bb cc dd ee ff",
    ])
    def test_normalize_formats(self, raw):
        assert normalize_mac(raw) == "aa:bb:cc:dd:ee:ff"

    @pytest.mark.parametrize("raw", [
        None,
        "",
        "   ",
        "zz:bb:cc:dd:ee:ff",
        "aa:bb:cc:dd:ee",
        "aa:bb:cc:dd:ee:ff:00:11",  # EUI-64
        "00:00:00:00:00:00",
        "192.168.1.1",
    ])
    def test_reject_invalid(self, raw):
        assert normalize_mac(raw) is None

    def test_extract_oui_and_key(self):
        assert extract_oui("A4-5E-60-11-22-33") == "a4:5e:60"
        assert oui_key("A4-5E-60-11-22-33") == "A45E60"
        assert oui_key("A4:5E:60") == "A45E60"
        assert oui_key("A45E60") == "A45E60"
        assert oui_key("A45E6011") is None

    def test_flag_bits(self):
        assert is_multicast("01:00:5e:00:00:01") is True
        assert is_locally_administered("da:a1:19:00:00:01") is True
        assert is_locally_administered("00:50:56:00:00:01") is False


class TestVendorMatching:
    """厂商匹配（含历史数据冲突）"""

    def setup_method(self):
        self.analyzer = MacAnalyzer()

    @pytest.mark.parametrize("mac,expected", [
        ("AA-BB-CC-DD-EE-F1", None),           # 本地管理地址，无厂商
        ("00:50:56:12:34:56", "VMware"),
        ("00-0c-29-12-34-56", "VMware"),
        ("5254.0012.3456", "QEMU/KVM"),
        ("a4-5e-60-11-22-33", "Apple"),
        ("A4:5E:60:11:22:33", "Apple"),
    ])
    def test_format_and_virtual(self, mac, expected):
        vendor = self.analyzer.get_vendor(mac)
        if expected is None:
            assert vendor == "本地管理(随机MAC)"
        else:
            assert vendor == expected

    @pytest.mark.parametrize("mac,expected", [
        ("e0:24:7f:00:00:01", "华为"),
        ("00:10:18:00:00:01", "Broadcom"),
        ("a4:08:ea:00:00:01", "Murata"),
        ("b0:7f:b9:00:00:01", "网件"),
        ("a8:86:dd:00:00:01", "Apple"),
        ("a4:5e:60:00:00:01", "Apple"),
        ("b8:8a:60:00:00:01", "Intel"),
        ("f0:99:b6:00:00:01", "Apple"),
        ("f8:db:88:00:00:01", "戴尔"),
    ])
    def test_duplicate_oui_resolution(self, mac, expected):
        """内置表中的重复 OUI 必须按 IEEE 核验结果/首个声明解析，而非静默覆盖"""
        assert self.analyzer.get_vendor(mac) == expected

    def test_conflicts_detected(self):
        assert len(OUI_CONFLICTS) == 10
        assert OUI_CONFLICTS["e0:24:7f"] == ("华为", "Apple")

    def test_ieee_corrections_applied(self):
        """内置表中与 IEEE 注册表矛盾的记录应被修正（原值多为 Apple/任天堂）"""
        assert self.analyzer.get_vendor("88:53:d4:00:00:01") == "华为"
        assert self.analyzer.get_vendor("7c:49:eb:00:00:01") == "小米"
        assert self.analyzer.get_vendor("84:6f:ce:00:00:01") == "OPPO"
        assert self.analyzer.get_vendor("64:d4:da:00:00:01") == "Intel"
        assert len(MacAnalyzer.OUI_CORRECTIONS) >= 150

    def test_special_addresses(self):
        assert self.analyzer.get_vendor("ff:ff:ff:ff:ff:ff") == "广播地址"
        assert self.analyzer.get_vendor("01:00:5e:00:00:01") == "多播地址"
        assert self.analyzer.get_vendor("00:11:22:33:44:55") == "未知"
        assert self.analyzer.get_vendor(None) == "未知"

    def test_random_mac(self):
        assert self.analyzer.is_random_mac("da:a1:19:00:00:01") is True
        assert self.analyzer.get_vendor("da:a1:19:00:00:01") == "本地管理(随机MAC)"
        assert self.analyzer.is_random_mac("a4:5e:60:00:00:01") is False
        assert self.analyzer.is_random_mac("ff:ff:ff:ff:ff:ff") is False

    def test_lookup_is_cached(self):
        from unittest.mock import patch
        with patch.object(self.analyzer, '_resolve_vendor', wraps=self.analyzer._resolve_vendor) as spy:
            self.analyzer.get_vendor("a4:5e:60:00:00:01")
            self.analyzer.get_vendor("A4-5E-60-00-00-01")
            assert spy.call_count == 1

    def test_get_vendor_info(self):
        info = self.analyzer.get_vendor_info("A4-5E-60-11-22-33")
        assert info["vendor"] == "Apple"
        assert info["oui"] == "a4:5e:60"
        assert info["mac"] == "a4:5e:60:11:22:33"
        assert info["is_random"] is False


class TestExternalOuiDatabase:
    """外部 OUI 库加载（修复缺失 Path 导入 + 只读一次）"""

    def test_load_ieee_csv(self, tmp_path):
        oui_file = tmp_path / "oui.csv"
        oui_file.write_text(
            "Registry,Assignment,Organization Name,Organization Address\n"
            'MA-L,001122,"Acme Networks, Inc.","Somewhere"\n'
            'MA-L,AABBCC,"Huawei Technologies Co., Ltd","Shenzhen"\n',
            encoding="utf-8",
        )

        analyzer = MacAnalyzer(oui_path=str(oui_file))
        assert analyzer.get_vendor("00:11:22:33:44:55") == "Acme Networks, Inc."
        assert analyzer.get_vendor("aa:bb:cc:00:00:01") == "华为"

    def test_load_text_format(self, tmp_path):
        oui_file = tmp_path / "mac_vendor.db"
        oui_file.write_text("001122\tAcme Networks\n# comment\nAABBCC\tHuawei\n", encoding="utf-8")

        analyzer = MacAnalyzer(oui_path=str(oui_file))
        assert analyzer.get_vendor("00:11:22:33:44:55") == "Acme Networks"
        assert analyzer.get_vendor("aa:bb:cc:00:00:01") == "华为"

    def test_missing_file_is_safe(self, tmp_path):
        analyzer = MacAnalyzer(oui_path=str(tmp_path / "missing.db"))
        assert analyzer.get_vendor("a4:5e:60:00:00:01") == "Apple"


class TestDeviceAndOsAnalysis:
    """设备/系统分类回归"""

    def test_unknown_vendor_falls_back_to_ip(self):
        analyzer = DeviceAnalyzer()
        # 旧实现 vendor 未知时直接返回“未知设备”，导致网关无法识别
        assert analyzer.get_type("未知", None, "192.168.1.1") == "网关/路由器"

    def test_random_mac_type(self):
        analyzer = DeviceAnalyzer()
        assert analyzer.get_type("本地管理(随机MAC)", "da:a1:19:00:00:01", "192.168.1.5") == "随机MAC设备"

    def test_mac_type_without_vendor(self):
        analyzer = DeviceAnalyzer()
        assert analyzer.get_type("未知", "00:50:56:00:00:01", "192.168.1.5") == "虚拟机/容器"

    def test_os_detection_by_mac_uses_shared_oui_db(self):
        detector = OSDetector()
        assert detector._detect_by_mac("a4:5e:60:00:00:01") == "macOS/iOS"
        assert detector._detect_by_mac("00:50:56:00:00:01") == "VMware Guest"
