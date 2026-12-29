"""
数据库模块

- :mod:`~src.database.history`：扫描历史与 diff（**标准库 sqlite3**，主流程使用）；
- :mod:`~src.database.db_manager` / :mod:`~src.database.models`：预留的
  SQLAlchemy ORM 层，CLI 与 TUI 主流程**不**依赖它们。

ORM 层按需惰性导入：``import src.database`` 不应把 SQLAlchemy 拉进进程
（否则每个只用扫描历史的调用方都要背上这份重依赖，打包体积也会变大）。
"""

from .history import (
    ScanHistoryStore,
    default_db_path,
    devices_to_snapshots,
    diff_snapshots,
    is_empty_diff,
)

__all__ = [
    "ScanHistoryStore",
    "default_db_path",
    "diff_snapshots",
    "devices_to_snapshots",
    "is_empty_diff",
    "DatabaseManager",
    "Device",
    "ScanResult",
    "ScanHistory",
]


def __getattr__(name: str):
    """
    惰性暴露预留的 ORM 层符号

    只有真正访问 ``src.database.DatabaseManager`` 等名字时才导入 SQLAlchemy，
    保持 ``import src.database`` 的轻量语义。

    Args:
        name: 被访问的属性名

    Returns:
        object: 对应的 ORM 符号

    Raises:
        AttributeError: 名字不属于本模块
    """
    if name == 'DatabaseManager':
        from .db_manager import DatabaseManager

        return DatabaseManager
    if name in ('Device', 'ScanResult', 'ScanHistory'):
        from . import models

        return getattr(models, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
