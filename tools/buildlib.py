#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""打包脚本共用工具

四个 build*.py 与工具脚本此前各自复制了 ``_force_utf8_console``（4 份）、
``write_checksums``（3 份且实现不一致）、``read_version``（3 份）、
``ensure_payload`` / ``detect_arch``（各 2 份）。实现漂移的直接后果是：
Linux/macOS 的 checksum 一次性把整个 AppImage 读进内存（docs/review-2026-12-29.md E10）。

本模块把这些函数收拢到一处，保持行为一致：

- :func:`force_utf8_console`：Windows GBK 控制台下也能输出 emoji；
- :func:`read_version`：唯一版本来源是 ``src/__init__.py:__version__``；
- :func:`ensure_payload`：检查 PyInstaller onedir 载荷是否存在；
- :func:`detect_arch`：归一化架构标识（x86_64 / aarch64 / arm64）；
- :func:`write_checksums`：**分块**计算 SHA256，大文件不再整块读入内存。

用法::

    import buildlib

    buildlib.force_utf8_console()
    version = buildlib.read_version()
"""

import hashlib
import platform
import sys
from pathlib import Path
from typing import Iterable, List, Optional

ROOT = Path(__file__).resolve().parent.parent

# checksum 计算的分块大小（1MB）：既能跑满 IO，又不会把 GB 级文件读进内存
_HASH_CHUNK = 1024 * 1024


def force_utf8_console() -> None:
    """让 Windows 中文控制台（GBK）也能输出 emoji 与中文提示"""
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding='utf-8', errors='replace')
        except (AttributeError, ValueError):
            pass


def read_version(init_file: Optional[Path] = None) -> str:
    """
    读取程序版本号

    版本唯一来源是 ``src/__init__.py`` 的 ``__version__``（AGENTS.md 约定），
    这里用正则解析而不是 import，避免打包脚本拉起整条 import 链。

    Args:
        init_file: ``src/__init__.py`` 路径；None 表示使用仓库默认位置

    Returns:
        str: 版本号；解析失败返回 ``'0.0.0'``
    """
    path = init_file or (ROOT / 'src' / '__init__.py')
    try:
        text = path.read_text(encoding='utf-8')
    except OSError:
        return '0.0.0'

    for line in text.splitlines():
        stripped = line.strip()
        if stripped.startswith('__version__'):
            _, _, value = stripped.partition('=')
            return value.strip().strip('"').strip("'") or '0.0.0'
    return '0.0.0'


def ensure_payload(dist_dir: Path, exe_name: str, skip_build: bool = False) -> Path:
    """
    确认 PyInstaller 载荷存在

    Args:
        dist_dir: onedir 产物目录（如 ``dist/lan-scanner``）
        exe_name: 可执行文件名
        skip_build: 为 True 时缺产物直接报错（调用方应先跑 build.py）

    Returns:
        Path: 可执行文件路径

    Raises:
        SystemExit: 产物缺失
    """
    executable = Path(dist_dir) / exe_name
    if executable.is_file():
        return executable

    hint = (
        "先运行 python build.py" if skip_build
        else "PyInstaller 载荷缺失，请先运行 python build.py"
    )
    print(f"❌ 未找到打包产物: {executable}\n   提示: {hint}")
    sys.exit(1)


def detect_arch() -> str:
    """
    归一化当前机器的架构标识

    Returns:
        str: ``x86_64`` / ``aarch64`` / 其他 machine 原值
    """
    machine = (platform.machine() or '').lower()
    mapping = {
        'amd64': 'x86_64',
        'x86_64': 'x86_64',
        'i386': 'x86_64',
        'i686': 'x86_64',
        'arm64': 'aarch64',
        'aarch64': 'aarch64',
    }
    return mapping.get(machine, machine or 'unknown')


def file_sha256(path: Path, chunk_size: int = _HASH_CHUNK) -> str:
    """
    分块计算文件 SHA256

    旧实现（build_linux.py / build_macos.py）用 ``path.read_bytes()`` 一次读入
    整个 AppImage，几百 MB 的产物会把内存瞬间顶到峰值。分块读取解决这一点。

    Args:
        path: 文件路径
        chunk_size: 每次读取的字节数

    Returns:
        str: 十六进制摘要
    """
    digest = hashlib.sha256()
    with open(path, 'rb') as handle:
        while True:
            chunk = handle.read(chunk_size)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


def write_checksums(
    paths: Iterable[Path],
    output: Path,
    arcname: bool = False,
) -> Path:
    """
    生成 ``SHA256SUMS`` 风格文件

    Args:
        paths: 需要计算校验和的文件
        output: 输出文件路径
        arcname: 为 True 时只写文件名（便于用户 ``sha256sum -c``）

    Returns:
        Path: 输出文件路径
    """
    lines: List[str] = []
    for path in paths:
        target = Path(path)
        if not target.is_file():
            continue
        name = target.name if arcname else str(target)
        lines.append(f'{file_sha256(target)}  {name}')

    out = Path(output)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text('\n'.join(lines) + ('\n' if lines else ''), encoding='utf-8')
    return out
