#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
MAC 地址规范化与 OUI 工具

集中处理 MAC 地址的大小写、分隔符、长度差异，避免各处重复实现导致
匹配结果不一致（例如 Windows 的 aa-bb-cc-dd-ee-ff、Cisco 的 aabb.ccdd.eeff、
纯十六进制 aabbccddeeff 等格式）。
"""

import re
from typing import Optional

# 只保留十六进制字符，用于兼容各种分隔符
_NON_HEX_RE = re.compile(r'[^0-9a-f]')
_HEX12_RE = re.compile(r'^[0-9a-f]{12}$')

# 常见的 MAC 分隔符写法：aa:bb:cc:dd:ee:ff / aa-bb-... / aabb.ccdd.eeff / aabbccddeeff
_SEPARATORS = (':', '-', '.', ' ')


def normalize_mac(mac: Optional[str]) -> Optional[str]:
    """
    将任意常见格式的 MAC 地址规范化为 aa:bb:cc:dd:ee:ff（小写、冒号分隔）

    Args:
        mac: 原始 MAC 地址字符串

    Returns:
        Optional[str]: 规范化后的 MAC；格式非法时返回 None
    """
    if not isinstance(mac, str):
        return None

    candidate = mac.strip().lower()
    if not candidate:
        return None

    # 纯十进制/带非法字符的输入需要先拦截，避免 a-z 之外的字符被静默丢弃
    if any(ch not in '0123456789abcdef:-. ' for ch in candidate):
        return None

    hex_digits = _NON_HEX_RE.sub('', candidate)

    # 仅接受 48 位 MAC；EUI-64（16 位十六进制）等格式视为非法
    if len(hex_digits) != 12 or not _HEX12_RE.match(hex_digits):
        return None

    # 全零地址不是有效设备地址
    if hex_digits == '0' * 12:
        return None

    return ':'.join(hex_digits[i:i + 2] for i in range(0, 12, 2))


def extract_oui(mac: Optional[str]) -> Optional[str]:
    """
    提取 OUI 前缀（aa:bb:cc 形式）

    Args:
        mac: MAC 地址

    Returns:
        Optional[str]: 3 字节 OUI 前缀；非法地址返回 None
    """
    normalized = normalize_mac(mac)
    return normalized[:8] if normalized else None


def oui_key(mac: Optional[str]) -> Optional[str]:
    """
    提取用于 OUI 数据库查询的 6 位十六进制键（无分隔符、大写）

    IEEE 的 oui.csv 使用 AABBCC 形式，统一成该形式便于比对。

    Args:
        mac: MAC 地址或 OUI 前缀

    Returns:
        Optional[str]: 6 位十六进制键；非法输入返回 None
    """
    if not isinstance(mac, str):
        return None

    candidate = mac.strip().lower()
    if any(ch not in '0123456789abcdef:-. ' for ch in candidate):
        return None

    hex_digits = _NON_HEX_RE.sub('', candidate)
    if len(hex_digits) == 12:
        return hex_digits[:6].upper()
    if len(hex_digits) == 6:
        return hex_digits.upper()
    return None


def first_octet(mac: Optional[str]) -> Optional[int]:
    """
    获取 MAC 第一个字节的整数值

    Args:
        mac: MAC 地址

    Returns:
        Optional[int]: 0-255；非法地址返回 None
    """
    normalized = normalize_mac(mac)
    return int(normalized[:2], 16) if normalized else None


def is_multicast(mac: Optional[str]) -> bool:
    """判断是否为多播地址（第一个字节最低位为 1）"""
    octet = first_octet(mac)
    return bool(octet & 0x01) if octet is not None else False


def is_broadcast(mac: Optional[str]) -> bool:
    """判断是否为广播地址 ff:ff:ff:ff:ff:ff"""
    normalized = normalize_mac(mac)
    return normalized == 'ff:ff:ff:ff:ff:ff'


def is_locally_administered(mac: Optional[str]) -> bool:
    """
    判断是否为本地管理地址（第一个字节次低位为 1）

    手机/平板的“随机 MAC（私有 Wi-Fi 地址）”会置位该标志，这类地址
    不具备厂商含义，直接查 OUI 会产生误匹配。
    """
    octet = first_octet(mac)
    return bool(octet & 0x02) if octet is not None else False


def format_mac(mac: Optional[str], separator: str = ':') -> str:
    """
    以指定分隔符输出 MAC 地址

    Args:
        mac: MAC 地址
        separator: 分隔符，默认冒号

    Returns:
        str: 格式化后的地址；非法输入返回“未知”
    """
    normalized = normalize_mac(mac)
    if not normalized:
        return '未知'
    return normalized.replace(':', separator)


def is_valid_mac(mac: Optional[str]) -> bool:
    """判断 MAC 地址是否合法"""
    return normalize_mac(mac) is not None
