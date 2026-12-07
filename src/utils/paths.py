#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
跨平台用户目录定位

打包后的安装目录可能是只读的（AppImage 挂载点、macOS ``.app`` 包内），
不能把配置、日志与导出结果写回那里。本模块集中提供各平台可写的用户目录：

- Windows: ``%APPDATA%\\LAN Scanner``
- macOS:   ``~/Library/Application Support/LAN Scanner``
- Linux:   ``$XDG_DATA_HOME/lan-scanner``（默认 ``~/.local/share/lan-scanner``）

配置目录在 Linux 上遵循 XDG（``$XDG_CONFIG_HOME/lan-scanner``），
macOS 与数据目录相同（``Application Support``）。
"""

import os
import sys
from pathlib import Path

# 安装目录 / 应用束显示名（Windows 与 macOS 使用带空格的名称）
APP_DIR_NAME = 'LAN Scanner'
# Linux 使用小写连字符名称，便于符合 XDG 目录习惯
APP_SLUG = 'lan-scanner'


def _is_windows() -> bool:
    """是否运行在 Windows（独立函数便于测试注入）"""
    return os.name == 'nt'


def _windows_appdata() -> Path:
    """返回 Windows 的 APPDATA 目录（缺失时回退到用户目录）"""
    base = os.environ.get('APPDATA')
    return Path(base) if base else Path.home() / 'AppData' / 'Roaming'


def user_data_dir() -> Path:
    """
    返回用户可写的数据目录（导出结果、日志、本地数据库）

    Returns:
        Path: 平台对应的数据目录（不保证已存在）
    """
    if _is_windows():
        return _windows_appdata() / APP_DIR_NAME
    if sys.platform == 'darwin':
        return Path.home() / 'Library' / 'Application Support' / APP_DIR_NAME

    base = os.environ.get('XDG_DATA_HOME')
    return (Path(base) if base else Path.home() / '.local' / 'share') / APP_SLUG


def user_config_dir() -> Path:
    """
    返回用户可写的配置目录

    Returns:
        Path: 平台对应的配置目录（不保证已存在）
    """
    if _is_windows():
        return _windows_appdata() / APP_DIR_NAME
    if sys.platform == 'darwin':
        return Path.home() / 'Library' / 'Application Support' / APP_DIR_NAME

    base = os.environ.get('XDG_CONFIG_HOME')
    return (Path(base) if base else Path.home() / '.config') / APP_SLUG


def writable_base_dir(packaged_base: Path) -> Path:
    """
    返回相对路径（导出目录等）的解析基准

    Windows 便携版 / 安装版沿用安装目录（安装包已给 output 目录授权）；
    源码运行时项目根目录可写，也沿用源码目录。只有打包后的 Linux AppImage
    与 macOS ``.app`` 安装目录只读，改用用户数据目录。

    Args:
        packaged_base: 打包产物所在目录（``sys.executable`` 的父目录）或源码根目录

    Returns:
        Path: 可写基准目录
    """
    if _is_windows() or not getattr(sys, 'frozen', False):
        return Path(packaged_base)
    return user_data_dir()
