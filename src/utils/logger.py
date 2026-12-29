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
import logging.handlers
import os
import sys
from pathlib import Path
from typing import Any, Dict, Optional

from .i18n import t

# 全局控制台日志开关：False 时所有 setup_logger 创建的控制台 handler 全部哑火
_console_enabled = True

# 日志文件默认轮转参数（可被 config.yaml 的 logging.max_size / backup_count 覆盖）
DEFAULT_MAX_BYTES = 10 * 1024 * 1024
DEFAULT_BACKUP_COUNT = 5

# 已配置文件日志的路径，避免每次 setup_logger 重复挂载同一个文件
_configured_file: Optional[str] = None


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
    log_file: Optional[str] = None,
    max_bytes: Optional[int] = None,
    backup_count: Optional[int] = None,
) -> logging.Logger:
    """
    设置日志记录器

    Args:
        name: 记录器名称
        level: 日志级别
        log_file: 日志文件路径（使用 ``RotatingFileHandler`` 自动轮转）
        max_bytes: 单个日志文件的最大字节数（默认 :data:`DEFAULT_MAX_BYTES`）
        backup_count: 保留的历史文件数量（默认 :data:`DEFAULT_BACKUP_COUNT`）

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
        handler = _create_file_handler(
            log_file,
            formatter,
            level,
            max_bytes if max_bytes is not None else DEFAULT_MAX_BYTES,
            backup_count if backup_count is not None else DEFAULT_BACKUP_COUNT,
        )
        if handler is not None:
            logger.addHandler(handler)

    return logger


def _create_file_handler(
    log_file: str,
    formatter: logging.Formatter,
    level: int,
    max_bytes: int,
    backup_count: int,
) -> Optional[logging.Handler]:
    """
    创建带轮转的文件日志 handler

    ``config.yaml`` 的 ``logging.max_size`` / ``backup_count`` 此前完全没有
    消费点，日志会无限增长。这里改用 :class:`RotatingFileHandler`，并在
    非 Windows 上把文件权限收紧为 ``0o600``（其他用户不该读到扫描结果）。

    Args:
        log_file: 日志文件路径
        formatter: 日志格式化器
        level: 日志级别
        max_bytes: 单文件最大字节数
        backup_count: 保留的历史文件数量

    Returns:
        Optional[logging.Handler]: 创建成功的 handler；失败时返回 None
    """
    global _configured_file

    try:
        log_path = Path(log_file).expanduser()
        log_path.parent.mkdir(parents=True, exist_ok=True)

        handler = logging.handlers.RotatingFileHandler(
            str(log_path),
            maxBytes=max(0, int(max_bytes)),
            backupCount=max(0, int(backup_count)),
            encoding='utf-8',
        )
        handler.setLevel(level)
        handler.setFormatter(formatter)

        if os.name != 'nt':
            try:
                os.chmod(log_path, 0o600)
            except OSError:
                # 某些文件系统（如 FAT 挂载）不支持 chmod，不该因此丢掉日志
                pass

        _configured_file = str(log_path)
        return handler
    except (OSError, ValueError):
        # 这里不能用模块级 logger：setup_logger 自身正在处理日志配置，
        # 会形成递归；直接写 stderr 并保持返回值语义
        try:
            sys.stderr.write(
                t("日志文件创建失败: %s\n", "Failed to create log file: %s\n") % log_file
            )
        except (OSError, ValueError):
            pass
        return None


def configure_file_logging(
    log_file: Optional[str] = None,
    max_size_mb: Any = None,
    backup_count: Any = None,
    level: Any = None,
) -> Optional[str]:
    """
    按配置项为所有 ``src.*`` logger 挂载轮转文件日志

    这一函数让 ``config.yaml`` 的 ``logging`` 段真正生效：``file`` 决定路径，
    ``max_size``（MB）与 ``backup_count`` 决定轮转，``level`` 决定级别。
    重复调用是幂等的（同一个路径只挂一次 handler）。

    Args:
        log_file: 日志文件路径；None 表示不启用文件日志
        max_size_mb: 单个文件的最大大小（MB）
        backup_count: 保留的历史文件数量
        level: 日志级别名称或数值

    Returns:
        Optional[str]: 实际生效的日志文件路径；未启用返回 None
    """
    if not log_file:
        return None

    try:
        max_bytes = int(float(max_size_mb) * 1024 * 1024) if max_size_mb is not None \
            else DEFAULT_MAX_BYTES
    except (TypeError, ValueError):
        max_bytes = DEFAULT_MAX_BYTES

    try:
        backups = int(backup_count) if backup_count is not None else DEFAULT_BACKUP_COUNT
    except (TypeError, ValueError):
        backups = DEFAULT_BACKUP_COUNT

    resolved_level = _resolve_level(level)
    formatter = logging.Formatter(
        '%(asctime)s - %(name)s - %(levelname)s - %(message)s',
        datefmt='%Y-%m-%d %H:%M:%S',
    )

    targets = [logging.getLogger('src')]
    for name in list(logging.root.manager.loggerDict):
        if name == 'src' or name.startswith('src.'):
            targets.append(logging.getLogger(name))

    configured_path: Optional[str] = None
    for target in targets:
        if any(isinstance(h, logging.FileHandler) for h in target.handlers):
            continue
        handler = _create_file_handler(
            log_file, formatter, resolved_level, max_bytes, max(1, backups)
        )
        if handler is None:
            return None
        if configured_path is None:
            configured_path = _configured_file
        target.addHandler(handler)

    return configured_path


def _resolve_level(value: Any) -> int:
    """
    把配置里的日志级别解析为 logging 常量

    Args:
        value: 级别名称（``DEBUG`` / ``INFO`` …）、数值或 None

    Returns:
        int: logging 级别常量（无法识别时为 INFO）
    """
    if isinstance(value, int):
        return value
    text = str(value or '').strip().upper()
    return getattr(logging, text, logging.INFO) if text else logging.INFO
