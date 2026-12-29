# Database Module

Two layers with very different status. Read this before touching anything here.

## `history.py` — scan history + diff (ACTIVE)

Used by the CLI (`--diff`, `--watch`) and the TUI (status column, `d` key).

- **Standard library `sqlite3` only.** No SQLAlchemy, no ORM, no migrations.
  Scan history is write-once / read-a-few; an ORM would add ~30MB to every
  packaged build for nothing.
- **Path must be writable.** `default_db_path()` resolves relative paths (and
  empty values) to `paths.user_data_dir()/lan_scanner.db`. Never write
  `./data/...` — AppImage mount points and macOS `.app` bundles are read-only.
- **Schema:** `scan_run(id, started_at, finished_at, networks, total_devices,
  version)` and `device_observation(id, run_id, ip, mac, hostname, vendor,
  device_type, os_guess, ports)` where `ports` is JSON text.
- **Device identity in `diff_snapshots()` is MAC-first, IP as fallback.** A
  DHCP re-lease must not look like "offline + new device". Keep that property
  when changing the comparison.
- **Failure is never fatal.** `main.maybe_record_history()` and
  `tui.app._record_history()` swallow (and log) any database error: diff is an
  enhancement, not a precondition for showing scan results.
- **In-memory URIs.** `:memory:` is shared process-wide via a keeper
  connection; tests should instead use a unique named URI
  (`file:name_<uuid>?mode=memory&cache=shared`) so cases cannot see each
  other's rows.

## `db_manager.py` / `models.py` — SQLAlchemy ORM (RESERVED, unused)

- **Not used by the CLI or TUI path.** Nothing imports them at runtime;
  `import src.database` only exposes them lazily via `__getattr__`.
- Do **not** delete the files — `AGENTS.md` forbids it and the ORM layer stays
  as a migration target.
- The packaged build **excludes** them (`--exclude-module sqlalchemy`,
  `src.database.db_manager`, `src.database.models`), and
  `tools/check_pyinstaller_hidden_imports.py` lists them in
  `EXCLUDED_PREFIXES`. Adding one back means removing both entries.
- If persistence is revived: fix the implicit-`Optional` parameters mypy
  flags, point the SQLite URL at `paths.user_data_dir()`, and keep the CLI
  path optional and failure-tolerant.

## Related

- `src/database/history.py` — store, `diff_snapshots()`, `devices_to_snapshots()`.
- `src/main.py` — `maybe_record_history()`, `run_watch()`, `export_diff()`.
- `src/utils/export.py` — `to_diff_html()` / `to_diff_markdown()`.
- `tests/test_history_alert.py`, `tests/test_diff_ui.py`.
