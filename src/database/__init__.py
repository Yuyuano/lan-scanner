"""
数据库模块

- :mod:`~src.database.history`：扫描历史与 diff（**标准库 sqlite3**，主流程使用）。

历史版本曾在这里预留一套 SQLAlchemy ORM 层（``db_manager`` / ``models``）。它从未接入
主流程，SQLAlchemy 也早已不是项目依赖，因此整套 ORM 层已随仓库清理一并移除。
扫描历史一律走标准库 ``sqlite3``：写入一次、读取少量，引入 ORM 只会让每个
打包产物白白多背约 30MB 依赖。

新增持久化能力时，请直接扩展 :mod:`~src.database.history`，不要另起一套 ORM。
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
]
