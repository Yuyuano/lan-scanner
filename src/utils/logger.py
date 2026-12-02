#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""日志工具

所有命名 logger 的控制台 handler 共用同一个「可静音控制台流」：
- CLI / run.py：控制台流直接写出到 sys.stdout，行为与以往一致；
- TUI：进入 Textual 全屏界面前调用 :func:`set_console_enabled` 关闭闸门，
  控制台输出立即停止。因为 handler 共用同一个流对象，**之后新创建的
  logger 也会自动静音**，不会出现「TUI 运行期间新导入模块又把日志打回
  终端、覆盖界面」的问题。
"""

import logging
import sys
from pathlib import Path
from typing import Optional

from .i18n import t

# 全局控制台日志开关：False 时所有 setup_logger 创建的控制台 handler 全部哑火
_console_enabled = True


class ConsoleStream:
    """可全局开关的控制台流代理（线程安全由 logging 自身保证）

    该对象被所有 :func:`setup_logger` 创建的 ``StreamHandler`` 共享，
    因此切换 :func:`set_console_enabled` 对所有已存在和之后新建的
    控制台 handler 同时生效。
    """

    encoding = 'utf-8'
    errors = 'replace'

    def __init__(self, stream=None):
        """
        初始化控制台流代理

        Args:
            stream: 真实输出流；None 时使用当前 sys.stdout
        """
        self._stream = stream if stream is not None else sys.stdout

    def write(self, text: str) -> None:
        """仅在闸门开启时写出文本"""
        if not _console_enabled or self._stream is None:
            return
        try:
            self._stream.write(text)
        except (OSError, ValueError):
            # 终端已关闭 / pytest 捕获流已释放时静默忽略
            pass

    def flush(self) -> None:
        """仅在闸门开启时刷新"""
        if not _console_enabled or self._stream is None:
            return
        try:
            self._stream.flush()
        except (OSError, ValueError):
            pass

    def isatty(self) -> bool:
        """是否为终端（部分库会据此判断是否需要着色）"""
        try:
            return bool(self._stream is not None and self._stream.isatty())
        except (OSError, ValueError):
            return False


_console_stream: Optional[ConsoleStream] = None


def get_console_stream() -> ConsoleStream:
    """
    获取共享控制台流（懒加载，首次使用时捕获当前 sys.stdout）

    Returns:
        ConsoleStream: 全局唯一的控制台流代理
    """
    global _console_stream
    if _console_stream is None:
        _console_stream = ConsoleStream(sys.stdout)
    return _console_stream


def set_console_enabled(enabled: bool) -> bool:
    """
    开启 / 关闭控制台日志输出

    Args:
        enabled: True 允许输出（CLI 默认）；False 完全静音（TUI 模式）

    Returns:
        bool: 切换前的状态，便于调用方恢复
    """
    global _console_enabled
    previous = _console_enabled
    _console_enabled = bool(enabled)
    return previous


def is_console_enabled() -> bool:
    """
    查询控制台日志当前是否开启

    Returns:
        bool: True 表示会写出到终端
    """
    return _console_enabled


def setup_logger(
    name: str,
    level: int = logging.INFO,
    log_file: Optional[str] = None
) -> logging.Logger:
    """
    设置日志记录器

    Args:
        name: 记录器名称
        level: 日志级别
        log_file: 日志文件路径

    Returns:
        logging.Logger: 日志记录器
    """
    logger = logging.getLogger(name)
    logger.setLevel(level)

    # 不向 root logger 传播，避免同一行日志被输出两次
    logger.propagate = False

    formatter = logging.Formatter(
        '%(asctime)s - %(name)s - %(levelname)s - %(message)s',
        datefmt='%Y-%m-%d %H:%M:%S'
    )

    # 控制台处理器（共享可静音流；避免重复添加）
    if not any(isinstance(h, logging.StreamHandler) and not isinstance(h, logging.FileHandler)
               for h in logger.handlers):
        console_handler = logging.StreamHandler(get_console_stream())
        console_handler.setLevel(level)
        console_handler.setFormatter(formatter)
        logger.addHandler(console_handler)

    # 文件处理器（仅在显式指定且尚未添加时创建）
    if log_file and not any(isinstance(h, logging.FileHandler) for h in logger.handlers):
        try:
            log_path = Path(log_file)
            log_path.parent.mkdir(parents=True, exist_ok=True)

            file_handler = logging.FileHandler(log_file, encoding='utf-8')
            file_handler.setLevel(level)
            file_handler.setFormatter(formatter)
            logger.addHandler(file_handler)
        except OSError:
            logger.warning(
                t("日志文件创建失败: %s", "Failed to create log file: %s"), log_file
            )

    return logger
