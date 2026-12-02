#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""国际化（i18n）回归测试

覆盖：语言标识归一化、环境变量/配置/系统语言优先级、t() 双语与格式化、
localize_value() 数据值本地化。
"""

import pytest

from src.utils import i18n


@pytest.fixture(autouse=True)
def clean_language(monkeypatch):
    """每个用例前后清理语言状态，避免相互污染"""
    monkeypatch.delenv(i18n.LANGUAGE_ENV, raising=False)
    i18n.reset_language()
    yield
    i18n.reset_language()


class TestLanguageNormalization:
    """语言标识归一化"""

    @pytest.mark.parametrize('raw,expected', [
        ('zh', 'zh'),
        ('ZH', 'zh'),
        ('zh-CN', 'zh'),
        ('zh_CN.UTF-8', 'zh'),
        ('Chinese (Simplified)_China', 'zh'),
        ('en', 'en'),
        ('en-US', 'en'),
        ('English_United States', 'en'),
        ('fr-FR', 'en'),
        ('', None),
        (None, None),
    ])
    def test_normalize(self, raw, expected):
        assert i18n._normalize_language(raw) == expected


class TestLanguagePriority:
    """语言解析优先级：环境变量 > 配置 > 系统"""

    def test_env_overrides_config(self, monkeypatch):
        monkeypatch.setenv(i18n.LANGUAGE_ENV, 'en')
        i18n.reset_language()
        assert i18n.configure_language('zh') == 'en'
        assert i18n.get_language() == 'en'

    def test_config_value_used_without_env(self):
        assert i18n.configure_language('en') == 'en'
        assert i18n.get_language() == 'en'

    def test_auto_follows_detected_system(self, monkeypatch):
        monkeypatch.setattr(i18n, 'detect_system_language', lambda: 'en')
        assert i18n.configure_language('auto') == 'en'
        assert i18n.configure_language(None) == 'en'

    def test_get_language_lazy(self):
        i18n.reset_language()
        assert i18n.get_language() in i18n.SUPPORTED_LANGUAGES

    def test_set_and_reset(self):
        i18n.set_language('en')
        assert i18n.get_language() == 'en'
        i18n.reset_language()
        assert i18n.get_language() in i18n.SUPPORTED_LANGUAGES


class TestTranslation:
    """t() 双语文案"""

    def test_zh(self):
        i18n.set_language('zh')
        assert i18n.t('扫描日志', 'Scan log') == '扫描日志'

    def test_en(self):
        i18n.set_language('en')
        assert i18n.t('扫描日志', 'Scan log') == 'Scan log'

    def test_formatting(self):
        i18n.set_language('zh')
        assert i18n.t('发现 {n} 个设备', '{n} device(s) found', n=3) == '发现 3 个设备'
        i18n.set_language('en')
        assert i18n.t('发现 {n} 个设备', '{n} device(s) found', n=3) == '3 device(s) found'

    def test_bad_placeholder_falls_back_to_pattern(self):
        i18n.set_language('en')
        assert i18n.t('发现 {n} 个设备', '{n} device(s) found', wrong=1) == '{n} device(s) found'


class TestLocalizeValue:
    """数据值本地化"""

    def test_zh_keeps_original(self):
        i18n.set_language('zh')
        assert i18n.localize_value('未知设备') == '未知设备'
        assert i18n.localize_value('华为') == '华为'

    def test_en_translates_known_values(self):
        i18n.set_language('en')
        assert i18n.localize_value('未知设备') == 'Unknown device'
        assert i18n.localize_value('华为') == 'Huawei'
        assert i18n.localize_value('未知') == 'Unknown'
        assert i18n.localize_value('无') == 'None'
        assert i18n.localize_value('本地管理(随机MAC)') == 'Locally administered (random MAC)'

    def test_en_keeps_unknown_values(self):
        i18n.set_language('en')
        assert i18n.localize_value('TP-Link') == 'TP-Link'
        assert i18n.localize_value('192.168.1.1') == '192.168.1.1'
        assert i18n.localize_value(None) == ''

    def test_numeric_and_list_values(self):
        i18n.set_language('en')
        assert i18n.localize_value(80) == '80'
