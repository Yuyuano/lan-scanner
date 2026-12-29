#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""中英双语国际化（i18n）支持

本模块提供三件事：

1. **语言识别**：启动时按「环境变量 → 配置项 → 操作系统界面语言」的顺序
   自动决定界面语言；中文系统用中文，其余系统用英文。
2. **文案翻译**：:func:`t` 接受「中文 / 英文」成对文案，按当前语言返回，
   支持 ``{name}`` 形式的格式化参数。
3. **数据值本地化**：设备类型、厂商名、``未知`` 等中文数据值在展示/导出
   前经 :func:`localize_value` 转成当前语言；数据层本身保持稳定的中文值，
   以免影响比较逻辑与既有测试。

语言解析优先级（从高到低）：

1. 环境变量 ``LAN_SCANNER_LANG``（``zh`` / ``en``）；
2. 调用方显式传入的配置值（``config.yaml`` 的 ``language``；``auto`` 表示跟随系统）；
3. 操作系统界面语言：
   - Windows：``GetUserDefaultUILanguage`` 返回的主语言 ID；
   - macOS / Linux：``LANGUAGE`` / ``LC_ALL`` / ``LC_MESSAGES`` / ``LANG``
     或 :func:`locale.getlocale`；
4. 兜底为英文。

用法示例::

    from .i18n import t, localize_value

    print(t('发现 {n} 个设备', '{n} device(s) found', n=len(devices)))
    print(localize_value(device['device_type']))
"""

import ctypes
import locale
import os
from typing import Any, Optional

# 当前支持的语言；新增语言时需要同时补充文案与数据值映射
SUPPORTED_LANGUAGES = ('zh', 'en')

# 无法识别系统语言时的默认语言（英文面向更广泛的用户）
DEFAULT_LANGUAGE = 'en'

# 显式指定语言的环境变量（优先级最高，便于测试与脚本固定界面语言）
LANGUAGE_ENV = 'LAN_SCANNER_LANG'

# 当前生效语言；None 表示尚未解析
_current_language: Optional[str] = None

# 中文数据值 -> 英文显示值。
# 仅用于展示与导出，不改变数据层取值（设备类型、厂商、未知占位符等）。
_VALUE_TRANSLATIONS = {
    # 通用占位符
    '未知': 'Unknown',
    '无': 'None',
    # 端口服务名（PortScanner.COMMON_PORTS / DeviceAnalyzer 服务表）
    'Web管理': 'Web admin',
    # 设备类型（DeviceAnalyzer / MacAnalyzer）
    '未知设备': 'Unknown device',
    '虚拟机/容器': 'Virtual machine / container',
    '网络设备/路由器': 'Network device / router',
    '网络设备': 'Network device',
    '华为设备': 'Huawei device',
    '小米设备': 'Xiaomi device',
    'Apple设备': 'Apple device',
    '三星设备': 'Samsung device',
    '游戏主机': 'Game console',
    '摄像头': 'IP camera',
    '打印机': 'Printer',
    '开发板/嵌入式': 'Dev board / embedded',
    '开发板': 'Dev board',
    '随机MAC设备': 'Random MAC device',
    '本机': 'This host',
    '网关/路由器': 'Gateway / router',
    '手机/平板': 'Phone / tablet',
    '电脑': 'Computer',
    '广播': 'Broadcast',
    '多播': 'Multicast',
    '广播地址': 'Broadcast address',
    '多播地址': 'Multicast address',
    '本地管理(随机MAC)': 'Locally administered (random MAC)',
    # 内置 OUI 表中的中文厂商名（英文厂商名保持原样）
    '爱普生': 'Epson',
    '戴尔': 'Dell',
    '海康威视': 'Hikvision',
    '华硕': 'ASUS',
    '华为': 'Huawei',
    '惠普': 'HP',
    '联想': 'Lenovo',
    '任天堂': 'Nintendo',
    '三星': 'Samsung',
    '树莓派': 'Raspberry Pi',
    '索尼PlayStation': 'Sony PlayStation',
    '网件': 'NETGEAR',
    '微软Xbox': 'Microsoft Xbox',
    '微软': 'Microsoft',
    '索尼': 'Sony',
    '小米': 'Xiaomi',
}


def _normalize_language(value: object) -> Optional[str]:
    """
    把语言标识归一化为受支持的语言代码

    支持 ``zh`` / ``zh-CN`` / ``zh_CN.UTF-8`` / ``en_US`` 等常见写法；
    非中文一律归为英文（当前只提供中英两种文案）。

    Args:
        value: 原始语言标识（环境变量、配置值或 locale 文本）

    Returns:
        Optional[str]: ``'zh'`` / ``'en'``；空值返回 None
    """
    if value is None:
        return None

    text = str(value).strip().lower()
    if not text:
        return None

    # 去掉编码、修饰符，只保留语言主标签：zh_CN.UTF-8 -> zh
    primary = text.replace('-', '_').split('.')[0].split('_')[0].split(':')[0]
    # locale.getlocale() 在 Windows 上返回 "Chinese (Simplified)_China" 这类文本
    token = primary.split('(')[0].strip()
    if token in ('zh', 'chinese', 'zho', 'chi'):
        return 'zh'
    if token in ('en', 'english', 'eng'):
        return 'en'
    return 'en'


def _detect_windows_language() -> Optional[str]:
    """
    读取 Windows 系统界面语言的主语言 ID

    Returns:
        Optional[str]: ``'zh'`` / ``'en'``；接口不可用时返回 None
    """
    try:
        langid = ctypes.windll.kernel32.GetUserDefaultUILanguage()
    except (AttributeError, OSError):
        return None

    # LANGID 低 10 位为主语言 ID，0x04 表示中文（简繁均为 0x04）
    primary = langid & 0x3FF
    return 'zh' if primary == 0x04 else 'en'


def _detect_locale_environment() -> Optional[str]:
    """
    按 POSIX 环境变量与 locale 模块推断系统语言

    Returns:
        Optional[str]: ``'zh'`` / ``'en'``；无法判断时返回 None
    """
    for name in ('LANGUAGE', 'LC_ALL', 'LC_MESSAGES', 'LANG'):
        raw = os.environ.get(name)
        if not raw:
            continue
        # LANGUAGE 可能是 "zh_CN:en" 这样的候选列表，取第一个
        language = _normalize_language(raw.split(':')[0])
        if language:
            return language

    try:
        locale_name = locale.getlocale()[0] or ''
    except (ValueError, TypeError):
        locale_name = ''

    return _normalize_language(locale_name) if locale_name else None


def detect_system_language() -> str:
    """
    检测操作系统界面语言

    优先级：环境变量（``LC_ALL`` / ``LC_MESSAGES`` / ``LANG`` / ``LANGUAGE``）
    > Windows ``GetUserDefaultUILanguage`` > POSIX ``locale`` 模块 > 英文。

    Windows 也必须先看环境变量：用户显式设置 ``LC_ALL=en_US.UTF-8`` 时应当
    跟随环境变量而不是系统 UI 语言（旧实现在 Windows 上直接 return，跳过了
    这一层，导致环境变量被静默忽略）。

    Returns:
        str: ``'zh'`` 或 ``'en'``（无法识别时返回 :data:`DEFAULT_LANGUAGE`）
    """
    detected = _detect_locale_environment()
    if detected:
        return detected

    if os.name == 'nt':
        detected = _detect_windows_language()
        if detected:
            return detected

    return DEFAULT_LANGUAGE


def configure_language(value: Optional[str] = None) -> str:
    """
    解析并设置当前语言

    优先级：``LAN_SCANNER_LANG`` > 显式传入的配置值 > 系统语言。
    ``value`` 为 ``auto`` / 空值时表示跟随系统。

    Args:
        value: 配置项 ``language`` 的取值（``auto`` / ``zh`` / ``en``）

    Returns:
        str: 生效后的语言代码
    """
    global _current_language

    for candidate in (os.environ.get(LANGUAGE_ENV), value):
        if candidate is None:
            continue
        text = str(candidate).strip().lower()
        if not text or text == 'auto':
            continue
        _current_language = _normalize_language(text) or DEFAULT_LANGUAGE
        return _current_language

    _current_language = detect_system_language()
    return _current_language


def get_language() -> str:
    """
    获取当前界面语言（首次调用时自动解析）

    Returns:
        str: ``'zh'`` 或 ``'en'``
    """
    if _current_language is None:
        configure_language(None)
    return _current_language or DEFAULT_LANGUAGE


def set_language(value: Optional[str]) -> str:
    """
    显式切换界面语言（供测试与脚本使用）

    Args:
        value: ``zh`` / ``en`` / ``auto``

    Returns:
        str: 切换后的语言代码
    """
    return configure_language(value)


def reset_language() -> None:
    """清除语言缓存，下次 :func:`get_language` 重新按环境/系统识别（测试用）"""
    global _current_language
    _current_language = None


def _warn_bad_placeholder(pattern: str, error: Exception) -> None:
    """
    记录文案占位符不匹配的警告

    本模块被 ``logger`` 依赖，不能反向在模块顶层导入它，因此这里惰性导入，
    避免循环导入。只在出错时导入一次，开销可忽略。

    Args:
        pattern: 未能格式化的文案
        error: 捕获到的格式化异常
    """
    from .logger import setup_logger  # 惰性导入：logger 模块本身依赖 i18n

    setup_logger(__name__).warning(
        "Message placeholder mismatch (%s): %s", error, pattern
    )


def t(zh: str, en: str, **kwargs: object) -> str:
    """
    按当前语言返回文案

    Args:
        zh: 中文文案（可含 ``{name}`` 占位符）
        en: 英文文案（占位符需与中文一致）
        **kwargs: 格式化参数

    Returns:
        str: 当前语言的文案
    """
    pattern = zh if get_language() == 'zh' else en
    if not kwargs:
        return pattern
    try:
        return pattern.format(**kwargs)
    except (KeyError, IndexError, ValueError) as e:
        # 占位符不匹配时退回未格式化文案，避免因文案问题让程序崩溃；
        # 但同时记录一条警告，否则用户会直接在界面上看到裸的 {count}。
        _warn_bad_placeholder(pattern, e)
        return pattern


def localize_value(value: object) -> str:
    """
    把中文数据值转换为当前语言的展示值

    非中文值（英文厂商名、IP、MAC 等）原样返回；中文模式下同样原样返回。

    Args:
        value: 原始数据值

    Returns:
        str: 适合展示/导出的文本
    """
    if value is None:
        return ''
    text = str(value)
    if get_language() == 'zh':
        return text
    return _VALUE_TRANSLATIONS.get(text, text)
