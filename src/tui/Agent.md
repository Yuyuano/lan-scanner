# TUI Module

## Responsibility

Textual full-screen interface: environment sidebar, subnet list, progress, log pane, result table and export/detail modals.

## Files

| File | Role |
|------|------|
| `app.py` | `LanScannerApp`: screens, CSS, key bindings, modals, table/export actions |
| `worker.py` | Environment collection, scanner construction (incl. port expression), one-pass multi-subnet scan, phase labels |
| `log_bridge.py` | `TUILogHandler` → RichLog; console muting/unmuting helpers |

## Multi-subnet and multi-port UX

- Enter in `#net-list` **ticks** subnets (☑/☐, additive) instead of scanning immediately; `s` starts
  one merged sweep over the ticked set, `a` opens `LargeNetworksModal` (tick scan + per-large-subnet force).
- `#net-input` accepts several subnets at once (`split_network_tokens`), `#ports-input` several ports
  / ranges (`parse_port_spec`, validated on the UI thread before the worker starts).
- `run_scan()` calls `scanner.scan_networks()` exactly once per run; never loop `scan_network()` here.
- Result table/detail include the device `network` column so multi-subnet output stays attributable.
- Read Switch/Input values **on the UI thread** and pass plain data into `@work(thread=True)` methods;
  widgets must not be queried from scan threads.

## Cancellation and progress

- `#btn-stop` / the `x` binding call `action_stop_scan()`, which sets the
  run's `threading.Event`. `q` while scanning also sets it before exiting.
- The token is created per run in `_run_scan()` and passed through
  `worker.run_scan(..., cancel_event=...)` into `scanner.scan_networks()`.
  `_cleanup_scan()` clears it, so the next run never starts pre-cancelled.
- Progress must use `post_message(ProgressUpdate(...))` (handled by
  `on_progress_update`), **not** `call_from_thread` — the latter blocks the scan
  thread on UI rendering and serializes ping progress.
- `ui_finish_scan()` reports "stopped" with the partial device count when the
  token was set, instead of claiming a completed scan.

## Diff status column

- The first result column is 状态/Status, fed by `apply_diff()`:
  🆕 new / 🔁 changed / ⬇ offline. Offline devices come from history and are
  appended after the live rows.
- `d` toggles `_only_changes`, hiding rows without a status.
- `ui_finish_scan()` records the run via `_record_history()` and then applies
  the diff. **History failure must never break the result table** — it is
  wrapped and only logged.
- `tests/test_tui.py` / `test_tui_cancel.py` / `test_diff_ui.py` must point
  `config['database']['sqlite_path']` at a unique named in-memory URI; a bare
  `:memory:` is process-wide and leaks rows across cases.

## Rendering safety

- Any value originating from the network (hostname, vendor, SSID-ish strings)
  goes through `safe_text()` before `Label` / `Static.update` /
  `DataTable.add_row`. Textual parses strings as Rich **markup**:
  `PC-[red]evil` renders as `PC-evil`, and `[link=...]` becomes clickable.
- `RichLog` is created with `max_lines=2000`; do not remove it (unbounded log
  growth in long scans).
- Filter input is debounced (`FILTER_DEBOUNCE_SECONDS`); do not rebuild the
  table on every keystroke.

## Threading rules

- All scan work runs in Textual thread workers.
- Every UI mutation from a scan thread must go through `app.call_from_thread(...)`.
- Never block the event loop with `subprocess`, `sleep` or socket calls; use workers.

## Logging

- Scanner modules use `setup_logger(__name__)` with `propagate=False`, so a handler must be attached **per logger**. `ensure_tui_log_handler()` re-attaches before every scan to cover late-imported modules.
- Log lines reach the TUI pane only through `src/tui/log_bridge.py`; do not call `RichLog.write` directly from scanner code.

## Console isolation (do not regress)

- `tui.py` closes the global console gate **before** importing/constructing the app; `LanScannerApp.__init__` mutes before loading config.
- `mute_console_logging()` is ref-counted, swaps streams to a null stream and replaces `logging.lastResort` with `NullHandler`.
- Never create your own `logging.StreamHandler(sys.stdout)`; it bypasses the gate and paints raw logs over the alternate screen.
- Keep `tests/test_tui_logging.py` green: it asserts zero writes to the shared console stream during a scripted scan.

## Startup and paths

- Parse the UI language and call `configure_language()` **before** importing `src.tui.app`, because Textual bindings/labels are built at class-definition time.
- `_resource_base()` / `find_config_file()` locate the bundled config (`_internal/config` after PyInstaller 6).
- Relative export paths go through `utils.paths.writable_base_dir()`; Linux AppImage / macOS `.app` install dirs are read-only.
- `_resolve_export_dir()` validates `export.directory`: relative paths hang off the writable base, absolute paths must sit inside the writable base or the user data dir, anything else falls back to `output/`. The CLI's `-o` applies the same rule (`main.resolve_output_path()`).
- `_init_env()` must catch `collect_environment()` failures and show a readable error — the old code left the UI on "初始化中…" forever.
- Keep tests headless: `tests/test_tui.py` uses Textual `run_test()`.
