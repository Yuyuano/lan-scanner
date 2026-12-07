# TUI Module

## Responsibility

Textual full-screen interface: environment sidebar, subnet list, progress, log pane, result table and export/detail modals.

## Files

| File | Role |
|------|------|
| `app.py` | `LanScannerApp`: screens, CSS, key bindings, modals, table/export actions |
| `worker.py` | Environment collection, scanner construction, per-subnet scan loop, phase labels |
| `log_bridge.py` | `TUILogHandler` → RichLog; console muting/unmuting helpers |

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
- Keep tests headless: `tests/test_tui.py` uses Textual `run_test()`.
