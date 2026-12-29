#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""扫描历史与差异（diff）

设计要点：

- **只用标准库 ``sqlite3``**：扫描历史是"写入一次、读取少量"的简单结构，
  没必要为此引入 ORM。``src/database/``（SQLAlchemy）作为预留层保留，但
  主流程不依赖它，打包体积也不会因此变大。
- **路径必须可写**：打包后的 Linux AppImage / macOS ``.app`` 安装目录只读，
  因此默认库文件落在 :func:`src.utils.paths.user_data_dir` 下，而不是
  ``./data/lan_scanner.db``（旧 ``db_manager`` 的默认值在只读安装目录里会静默失败）。
- **一次扫描 = 一个 run**：``scan_run`` 记录元信息，``device_observation``
  记录该轮每台设备快照，diff 直接在两个 run 之间做集合比较。

表结构::

    scan_run(id INTEGER PK, started_at TEXT, finished_at TEXT,
             networks TEXT, total_devices INTEGER, version TEXT)
    device_observation(id INTEGER PK, run_id INTEGER, ip TEXT,
                       mac TEXT, hostname TEXT, vendor TEXT,
                       device_type TEXT, os_guess TEXT, ports TEXT)
"""

import json
import sqlite3
import threading
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple

from ..utils.i18n import t
from ..utils.logger import setup_logger
from ..utils.paths import user_data_dir

logger = setup_logger(__name__)

NULL_MAC = '未知'

# 设备快照：{ip, mac, hostname, vendor, device_type, open_ports, ...}
Snapshot = Dict[str, Any]
DiffResult = Dict[str, List[Snapshot]]

# 进程内共享的内存库（测试 / --dry-run 用）：URI 共享缓存 + 常驻连接，
# 保证多次打开看到同一份数据，且库不会在连接全部关闭时被销毁。
_MEMORY_URI = 'file:lan_scanner_history?mode=memory&cache=shared'
_memory_keeper: Optional[sqlite3.Connection] = None
_named_keepers: Dict[str, sqlite3.Connection] = {}
_memory_keeper_lock = threading.Lock()


def _ensure_memory_keeper() -> None:
    """确保共享内存库有一条常驻连接（首次使用时创建）"""
    global _memory_keeper
    with _memory_keeper_lock:
        if _memory_keeper is None:
            _memory_keeper = sqlite3.connect(
                _MEMORY_URI, uri=True, check_same_thread=False,
            )


def _ensure_named_keeper(uri: str) -> None:
    """
    为指定名字的内存库保留一条常驻连接

    Args:
        uri: ``file:name?mode=memory&cache=shared`` 形式的连接串
    """
    with _memory_keeper_lock:
        if uri not in _named_keepers:
            _named_keepers[uri] = sqlite3.connect(
                uri, uri=True, check_same_thread=False,
            )

_SCHEMA = """
CREATE TABLE IF NOT EXISTS scan_run (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    started_at    TEXT NOT NULL,
    finished_at   TEXT,
    networks      TEXT NOT NULL DEFAULT '',
    total_devices INTEGER NOT NULL DEFAULT 0,
    version       TEXT
);

CREATE TABLE IF NOT EXISTS device_observation (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id      INTEGER NOT NULL REFERENCES scan_run(id) ON DELETE CASCADE,
    ip          TEXT NOT NULL,
    mac         TEXT,
    hostname    TEXT,
    vendor      TEXT,
    device_type TEXT,
    os_guess    TEXT,
    ports       TEXT
);

CREATE INDEX IF NOT EXISTS idx_obs_run ON device_observation(run_id);
CREATE INDEX IF NOT EXISTS idx_obs_mac ON device_observation(mac);
"""


def default_db_path(explicit: Optional[str] = None) -> Path:
    """
    解析历史数据库路径

    显式给出绝对路径时直接使用；相对路径与空值一律挂到用户数据目录，避免
    写入只读的安装目录。

    Args:
        explicit: 配置项 ``database.sqlite_path``

    Returns:
        Path: 数据库文件路径（父目录不保证存在）
    """
    candidate = Path(explicit).expanduser() if explicit else None
    # sqlite 的内存库与 URI 写法必须原样透传，不能当成相对路径拼到用户目录
    if explicit and (str(explicit) == ':memory:' or str(explicit).startswith('file:')):
        return Path(str(explicit))
    if candidate is not None and candidate.is_absolute():
        return candidate
    if candidate is not None and str(candidate) not in ('', '.'):
        return user_data_dir() / candidate
    return user_data_dir() / 'lan_scanner.db'


class ScanHistoryStore:
    """扫描历史存储（SQLite，线程安全）"""

    def __init__(self, db_path: Optional[str] = None):
        """
        初始化历史存储并建表

        Args:
            db_path: 数据库路径；None / 相对路径落到用户数据目录

        Raises:
            sqlite3.Error: 目录不可写或库文件损坏
        """
        self.path = default_db_path(db_path)
        self._lock = threading.Lock()
        # sqlite3 的 ':memory:' 每建立一条连接就是一个全新的空库，跨轮 diff
        # 会永远看不到"上一轮"。这里支持两种内存库写法：
        #   - ':memory:'            → 进程内共享库（测试与交互式演示用）
        #   - 'file:name?...' URI   → 指定名字的独立内存库（用例间互不干扰）
        if str(self.path) == ':memory:':
            self._conn = sqlite3.connect(
                _MEMORY_URI, uri=True, check_same_thread=False,
            )
            _ensure_memory_keeper()
        elif str(self.path).startswith('file:'):
            self._conn = sqlite3.connect(str(self.path), uri=True,
                                         check_same_thread=False)
            # 独立命名的内存库同样需要常驻连接，否则最后一个连接关闭即销毁
            _ensure_named_keeper(str(self.path))
        else:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self._conn = sqlite3.connect(str(self.path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        with self._lock:
            self._conn.executescript(_SCHEMA)
            self._conn.commit()
        logger.debug(t("扫描历史库已就绪: %s", "Scan history store ready: %s"), self.path)

    # ---------- 写入 ----------

    def record_run(
        self,
        networks: Iterable[str],
        devices: List[Snapshot],
        started_at: Optional[datetime] = None,
        version: str = '',
    ) -> int:
        """
        记录一轮扫描及其设备快照

        Args:
            networks: 本轮扫描的网段
            devices: 设备列表（``NetworkScanner._build_device`` 的产物）
            started_at: 扫描开始时间；None 表示当前时间
            version: 程序版本

        Returns:
            int: 新增的 scan_run id
        """
        started = (started_at or datetime.now()).isoformat(timespec='seconds')
        finished = datetime.now().isoformat(timespec='seconds')
        network_text = ', '.join(str(net) for net in networks)

        with self._lock:
            cursor = self._conn.execute(
                "INSERT INTO scan_run (started_at, finished_at, networks,"
                " total_devices, version) VALUES (?, ?, ?, ?, ?)",
                (started, finished, network_text, len(devices), version),
            )
            run_id = int(cursor.lastrowid or 0)
            rows = [
                (
                    run_id,
                    str(device.get('ip', '')),
                    device.get('mac') or NULL_MAC,
                    device.get('hostname') or NULL_MAC,
                    device.get('vendor') or NULL_MAC,
                    device.get('device_type') or NULL_MAC,
                    device.get('os_guess') or NULL_MAC,
                    json.dumps(list(device.get('open_ports') or []), ensure_ascii=False),
                )
                for device in devices
            ]
            self._conn.executemany(
                "INSERT INTO device_observation (run_id, ip, mac, hostname, vendor,"
                " device_type, os_guess, ports) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                rows,
            )
            self._conn.commit()

        logger.info(
            t("扫描历史已保存: run=%d（%d 台设备）",
              "Scan history saved: run=%d (%d devices)"),
            run_id, len(devices),
        )
        return run_id

    # ---------- 读取 ----------

    def has_runs(self) -> bool:
        """
        是否存在任何历史记录

        Returns:
            bool: True 表示至少有一轮扫描
        """
        with self._lock:
            row = self._conn.execute("SELECT COUNT(*) AS n FROM scan_run").fetchone()
        return bool(row['n'])

    def latest_run_id(self, exclude_id: Optional[int] = None) -> Optional[int]:
        """
        最近一轮扫描的 id

        Args:
            exclude_id: 需要排除的 run id（保存完当前轮后再查上一轮时使用）

        Returns:
            Optional[int]: run id；没有记录返回 None
        """
        with self._lock:
            if exclude_id is None:
                row = self._conn.execute(
                    "SELECT id FROM scan_run ORDER BY id DESC LIMIT 1"
                ).fetchone()
            else:
                row = self._conn.execute(
                    "SELECT id FROM scan_run WHERE id < ? ORDER BY id DESC LIMIT 1",
                    (exclude_id,),
                ).fetchone()
        return int(row['id']) if row else None

    def get_run(self, run_id: int) -> Optional[Snapshot]:
        """
        读取一轮扫描的元信息

        Args:
            run_id: run id

        Returns:
            Optional[Dict]: 元信息；不存在返回 None
        """
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM scan_run WHERE id = ?", (run_id,)
            ).fetchone()
        return dict(row) if row else None

    def get_observations(self, run_id: int) -> Dict[str, Snapshot]:
        """
        读取一轮扫描的设备快照

        Args:
            run_id: run id

        Returns:
            Dict[str, Dict]: IP -> 快照（含 open_ports 列表）
        """
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM device_observation WHERE run_id = ?", (run_id,)
            ).fetchall()

        observations: Dict[str, Snapshot] = {}
        for row in rows:
            record = dict(row)
            record['open_ports'] = _safe_ports(record.get('ports'))
            observations[record['ip']] = record
        return observations

    def history(self, limit: int = 20) -> List[Snapshot]:
        """
        列出最近的扫描轮次

        Args:
            limit: 返回条数上限

        Returns:
            List[Dict]: 按时间倒序的元信息
        """
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM scan_run ORDER BY id DESC LIMIT ?", (int(limit),)
            ).fetchall()
        return [dict(row) for row in rows]

    def close(self) -> None:
        """关闭数据库连接"""
        with self._lock:
            try:
                self._conn.close()
            except sqlite3.Error:
                pass

    def __enter__(self) -> "ScanHistoryStore":
        return self

    def __exit__(
        self,
        exc_type: Optional[type],
        exc: Optional[BaseException],
        tb: Optional[Any],
    ) -> None:
        self.close()


def _safe_ports(raw: Optional[str]) -> List[int]:
    """
    解析数据库里存下的端口 JSON

    Args:
        raw: JSON 文本（可能是 None 或坏数据）

    Returns:
        List[int]: 端口列表；解析失败返回空列表
    """
    if not raw:
        return []
    try:
        value = json.loads(raw)
    except (TypeError, ValueError):
        return []
    if not isinstance(value, list):
        return []
    ports: List[int] = []
    for item in value:
        try:
            ports.append(int(item))
        except (TypeError, ValueError):
            continue
    return ports


def diff_snapshots(
    previous: Dict[str, Snapshot],
    current: Dict[str, Snapshot],
) -> DiffResult:
    """
    比较两轮扫描的设备快照

    设备身份以 MAC 优先、IP 兜底：同一台设备换了 IP（DHCP 重租）不应被
    误判为"下线 + 新上线"。

    Args:
        previous: 上一轮 IP -> 快照
        current: 本 轮 IP -> 快照

    Returns:
        Dict[str, List[Dict]]: ``new`` / ``offline`` / ``changed`` 三个列表
    """
    def _identity(record: Snapshot) -> str:
        mac = (record.get('mac') or '').strip().lower()
        if mac and mac != NULL_MAC.lower():
            return mac
        return f"ip:{record.get('ip', '')}"

    prev_map: Dict[str, Snapshot] = {}
    for record in previous.values():
        prev_map[_identity(record)] = record

    curr_map: Dict[str, Snapshot] = {}
    for record in current.values():
        curr_map[_identity(record)] = record

    new_devices: List[Snapshot] = []
    changed: List[Snapshot] = []

    for identity, record in curr_map.items():
        old = prev_map.get(identity)
        if old is None:
            new_devices.append(_snapshot_view(record))
            continue
        old_ports = sorted(old.get('open_ports') or [])
        new_ports = sorted(record.get('open_ports') or [])
        if old_ports != new_ports:
            view = _snapshot_view(record)
            view['previous_ports'] = old_ports
            view['added_ports'] = sorted(set(new_ports) - set(old_ports))
            view['removed_ports'] = sorted(set(old_ports) - set(new_ports))
            changed.append(view)

    offline = [
        _snapshot_view(record)
        for identity, record in prev_map.items()
        if identity not in curr_map
    ]

    return {
        'new': sorted(new_devices, key=_ip_sort_key),
        'offline': sorted(offline, key=_ip_sort_key),
        'changed': sorted(changed, key=_ip_sort_key),
    }


def _snapshot_view(record: Snapshot) -> Snapshot:
    """
    把快照裁剪成 diff 输出用的精简结构

    Args:
        record: 数据库记录

    Returns:
        Dict: 只保留有意义字段
    """
    return {
        'ip': record.get('ip', ''),
        'mac': record.get('mac') or NULL_MAC,
        'hostname': record.get('hostname') or NULL_MAC,
        'vendor': record.get('vendor') or NULL_MAC,
        'device_type': record.get('device_type') or NULL_MAC,
        'open_ports': sorted(record.get('open_ports') or []),
    }


def _ip_sort_key(record: Snapshot) -> Tuple[int, ...]:
    """diff 结果按 IP 数值排序的键函数"""
    ip = str(record.get('ip', ''))
    try:
        return tuple(int(part) for part in ip.split('.'))
    except ValueError:
        return (999, 999, 999, 999)


def devices_to_snapshots(devices: Iterable[Snapshot]) -> Dict[str, Snapshot]:
    """
    把设备列表转成 diff 需要的快照字典

    Args:
        devices: 设备列表

    Returns:
        Dict[str, Dict]: IP -> 快照
    """
    return {
        str(device.get('ip', '')): {
            'ip': str(device.get('ip', '')),
            'mac': device.get('mac') or NULL_MAC,
            'hostname': device.get('hostname') or NULL_MAC,
            'vendor': device.get('vendor') or NULL_MAC,
            'device_type': device.get('device_type') or NULL_MAC,
            'open_ports': sorted(int(p) for p in (device.get('open_ports') or [])),
        }
        for device in devices
    }


def is_empty_diff(diff: DiffResult) -> bool:
    """
    判断 diff 是否为空

    Args:
        diff: :func:`diff_snapshots` 的返回值

    Returns:
        bool: True 表示没有任何新增/下线/端口变化
    """
    return not (diff.get('new') or diff.get('offline') or diff.get('changed'))
