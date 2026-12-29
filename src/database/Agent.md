# Database Module

One module, one job: scan history + diff on top of the standard-library `sqlite3`.
Read this before touching anything here.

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

## What was removed

The package used to carry a reserved SQLAlchemy ORM layer (`db_manager.py` +
`models.py`, 664 lines). It never reached the CLI or TUI path, and
`sqlalchemy` was no longer a project dependency — the modules could not even
be imported in a clean install. Both files are **deleted**; `sqlalchemy` is
gone from `requirements*.txt`, and `build.py` only keeps `--exclude-module
sqlalchemy` as a belt-and-braces guard for build machines that happen to
have it installed.

**Do not reintroduce an ORM here.** Extend `history.py` instead: the store is
write-once / read-a-few, and an ORM would add ~30MB to every packaged build
for nothing.

## Related

- `src/database/history.py` — store, `diff_snapshots()`, `devices_to_snapshots()`.
- `src/main.py` — `maybe_record_history()`, `run_watch()`, `export_diff()`.
- `src/utils/export.py` — `to_diff_html()` / `to_diff_markdown()`.
- `tests/test_history_alert.py`, `tests/test_diff_ui.py`.
