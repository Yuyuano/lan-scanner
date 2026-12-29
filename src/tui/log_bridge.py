#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""logging → TUI 日志面板桥接 + 控制台日志隔离

TUI 运行在 Textual 的交替屏幕缓冲区里。``src/`` 下的 logger 均为命名
logger 且 ``propagate=False``，控制台 handler 直接写 ``sys.stdout`` 时
会绕过 Textual 的重定向，把原始日志文本覆盖到界面上。为此本模块提供
两层保护：

1. **控制台闸门**：所有 ``setup_logger`` 创建的 handler 共用
   ``src.utils.logger.ConsoleStream``。TUI 启动时关闭闸门，之后（包括
   TUI 运行期间新导入模块时）新建的控制台 handler 同样不会写终端。
2. **兜底静音**：闸门关闭时，同时把 ``src.*`` logger 上任何直接绑定真实
   终端的 ``StreamHandler`` 临时换成哑流，并禁用 ``logging.lastResort``，
   避免第三方代码或旧 handler 绕过共享流。

日志本身通过 :class:`TUILogHandler` 投递到界面日志面板，因此静音控制台
不会丢失扫描日志。
"""

import logging
import threading

from ..utils import logger as logger_module


# 哑流：把 handler 的 stream 临时指向它，确保任何写入都被丢弃
class _NullStream:
    """不写出任何内容的流对象"""

    encoding = 'utf-8'

    def write(self, text: str) -> None:
        """丢弃文本"""
        return None

    def flush(self) -> None:
        """无需刷新"""
        return None

    def isatty(self) -> bool:
        """不是终端"""
        return False


_NULL_STREAM = _NullStream()

_mute_lock = threading.Lock()
_mute_depth = 0
_mute_state = None


class TUILogHandler(logging.Handler):
    """把日志记录转发给回调（回调负责跨线程投递到 UI）"""

    def __init__(self, callback):
        """
        初始化桥接 handler

        Args:
            callback: 回调函数 callback(line: str)，将收到格式化后的日志行
        """
        super().__init__()
        self._callback = callback
        self.setFormatter(
            logging.Formatter(
                '%(asctime)s [%(levelname)s] %(name)s: %(message)s', '%H:%M:%S'
            )
        )

    def emit(self, record):
        """格式化并转发日志记录；任何异常都吞掉以免影响扫描线程"""
        try:
            self._callback(self.format(record))
        except Exception:
            # 日志回调失败（如界面正在关闭）不应影响扫描线程
            pass


def iter_src_loggers():
    """
    迭代当前已存在的 ``src.*`` logger（含占位符转正后的对象）

    Yields:
        logging.Logger: src 包内的命名 logger
    """
    for name in list(logging.root.manager.loggerDict):
        if name == 'src' or name.startswith('src.'):
            yield logging.getLogger(name)


def ensure_tui_log_handler(handler: logging.Handler) -> int:
    """
    保证桥接 handler 挂到所有 ``src.*`` logger 上

    TUI 启动后仍可能有模块被延迟导入并创建新 logger，因此在每次扫描开始
    前再调用一次，可保证这些新 logger 的日志同样进入界面日志面板。

    Args:
        handler: 需要挂载的 handler

    Returns:
        int: 本次新挂载的 logger 数量
    """
    attached = 0
    for target in iter_src_loggers():
        if handler not in target.handlers:
            target.addHandler(handler)
            attached += 1
    return attached


def attach_tui_log_handler(callback) -> TUILogHandler:
    """
    创建并挂载桥接 handler

    Args:
        callback: 日志行回调

    Returns:
        TUILogHandler: 已挂载的 handler（用于退出时 detach）
    """
    handler = TUILogHandler(callback)
    ensure_tui_log_handler(handler)
    return handler


def detach_tui_log_handler(handler) -> None:
    """
    从所有 ``src.*`` logger 上移除桥接 handler

    Args:
        handler: attach_tui_log_handler 返回的 handler
    """
    if handler is None:
        return
    for target in iter_src_loggers():
        if handler in target.handlers:
            target.removeHandler(handler)


def mute_console_logging() -> dict:
    """
    静音 ``src.*`` 的控制台日志输出（重复调用安全，按引用计数恢复）

    与旧实现（直接摘掉 handler）不同，这里保留 handler 只切换输出流：

    - 关闭共享控制台闸门，覆盖已存在与之后新建的所有控制台 handler；
    - 把绕过共享流的 ``StreamHandler`` 临时指向哑流；
    - 禁用 ``logging.lastResort``，避免没有 handler 的第三方 logger
      把 WARNING/ERROR 直接写到 stderr、覆盖 TUI 界面。

    Args:
        无

    Returns:
        dict: 恢复令牌，需原样传给 :func:`restore_console_logging`
    """
    global _mute_depth, _mute_state

    with _mute_lock:
        _mute_depth += 1
        if _mute_depth > 1:
            return {'depth': _mute_depth, 'nested': True}

        # 先关闸门，再交换 handler 的流；setStream 内部会 flush 旧流，
        # 此时闸门已关闭，不会把缓冲内容写到终端
        previous_enabled = logger_module.set_console_enabled(False)

        muted_handlers = []
        seen_handlers = set()
        for target in iter_src_loggers():
            for handler in list(target.handlers):
                # 同一个 handler 可能挂在多个 logger 上（如 pytest 的
                # LogCaptureHandler）；只记录一次原始流，否则恢复时会把哑流
                # 当成原始流写回，导致后续读取捕获内容失败
                if id(handler) in seen_handlers:
                    continue
                seen_handlers.add(id(handler))
                # 保留文件输出与 TUI 桥接 handler
                if isinstance(handler, (TUILogHandler, logging.FileHandler)):
                    continue
                if isinstance(handler, logging.StreamHandler):
                    muted_handlers.append((handler, handler.stream))
                    handler.setStream(_NULL_STREAM)

        previous_last_resort = logging.lastResort
        # 用 NullHandler 而不是 None：None 会触发 logging 向 stderr 打印
        # “No handlers could be found ...” 警告，同样会污染 TUI 界面
        logging.lastResort = logging.NullHandler()

        _mute_state = {
            'depth': _mute_depth,
            'nested': False,
            'handlers': muted_handlers,
            'console_enabled': previous_enabled,
            'last_resort': previous_last_resort,
        }
        return _mute_state


def restore_console_logging(token=None) -> None:
    """
    恢复 :func:`mute_console_logging` 静音的控制台输出

    Args:
        token: mute_console_logging 返回的令牌（可省略，按引用计数恢复）
    """
    global _mute_depth, _mute_state

    with _mute_lock:
        if _mute_depth == 0:
            return
        _mute_depth -= 1
        if _mute_depth > 0:
            return

        state = _mute_state
        _mute_state = None
        if not state or state.get('nested'):
            # 理论上不会发生；保守地恢复闸门并避免向 stderr 输出
            logger_module.set_console_enabled(True)
            logging.lastResort = logging.NullHandler()
            return

        for handler, stream in state['handlers']:
            try:
                handler.setStream(stream)
            except (AttributeError, ValueError):
                pass
        logging.lastResort = state['last_resort']
        logger_module.set_console_enabled(state['console_enabled'])
