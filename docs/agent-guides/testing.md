# Testing Guide

## Commands

```bash
pytest tests -q                                            # full suite
pytest tests -q -k "ping or arp"                           # focused
pytest tests/test_scanner.py::TestPingScanner::test_ping_success -v
python -m ruff check --isolated --select E9,F63,F7,F82 .   # same rules as CI
python tools/check_pyinstaller_hidden_imports.py           # packaging consistency
```

Run the full suite and ruff after code changes. Tests use `unittest.mock.patch`; prefer mocking subprocess/sockets over touching the network.

## Layout

| File | Covers |
|------|--------|
| `tests/conftest.py` | Adds project root to `sys.path`, pins UI language to `zh` |
| `test_scanner.py` | Ping / port / ARP units |
| `test_multi_scan.py` | Port / subnet expression parsing, CLI multi-value flags, port-window scheduling |
| `test_scanner_pipeline.py` | Orchestration, ARP reuse, large-network force/shrink |
| `test_cancellation.py` | `cancel_event` propagation, 0.5s stop bound, hostname timeout bound, port-scan breaker, `exclude_ips` |
| `test_security.py` | Export escaping, CSV injection, path traversal, input validation |
| `test_tui.py` | Headless Textual smoke tests (auto-skip without `textual`) |
| `test_tui_cancel.py` | Stop button / `x` key, `rich.text.Text` markup safety, init-error fallback, export dir guard, filter debounce |
| `test_tui_logging.py` | Console log must never reach the terminal during TUI |
| `test_diff_ui.py` | Diff HTML/Markdown export, TUI status column, `d` "changes only" |
| `test_history_alert.py` | SQLite history, diff identity (MAC-first), webhook https/redaction, CLI JSON contract, config surface |
| `test_utils_gaps.py` | `to_json`, config sanitize/merge, `paths` Windows branch, `_decode_output` GBK fallback, ARP fallback chain |
| `test_i18n.py` | Language resolution, `t()`, `localize_value()` |
| `test_packaging.py` | Hidden-import sync, version formatting, icon assets |
| `test_platform.py` | Cross-platform ping/arp/ifconfig parsing, packaging helpers, user dirs |

## Conventions

- Import as `src.xxx` from the project root (relative imports inside `src/` forbid top-level `scanner`/`utils`).
- Use `set_language()` / `reset_language()` for i18n cases; never depend on the host locale. `conftest.py` sets `LAN_SCANNER_LANG=zh`, which **outranks** `set_language()` — `monkeypatch.delenv(i18n.LANGUAGE_ENV)` first when a case needs `en`.
- For platform branches, patch `os.name` / `sys.platform` **before** code that constructs `Path` objects, or use the injectable helpers (`paths._is_windows`, `network.which_tool`).
- Keep tests deterministic: no real ping, DNS, ARP or file-system side effects outside `tmp_path`.
- **Isolate the history database.** The TUI records scan history, so TUI tests must point `config['database']['sqlite_path']` at a unique named in-memory URI (`file:name_<uuid>?mode=memory&cache=shared`) — a bare `:memory:` is process-wide shared and leaks rows between cases.
- New user-facing strings need an i18n test update only if behaviour is observable; always add both `t()` halves.

## Static analysis (`ruff` + `mypy`)

```bash
python -m ruff check --isolated --select E9,F63,F7,F82,F,I --ignore F401 src tui.py
python -m ruff check --isolated --select E9,F63,F7,F82 .     # whole repo (CI gate)
python tools/check_types.py                                   # mypy, staged strictness
python tools/check_all.py                                     # ruff + mypy + hidden imports + tests
```

`tools/check_types.py` wraps mypy with the staged configuration in `mypy.ini`: `src/utils`, `src/database/history.py` and `src/alert` are the first strictly-checked areas, and `--strict-new` tightens the rest incrementally. Keep `mypy.ini` `exclude` in sync when adding modules that are not yet typed.

## Packaging tests

`tests/test_packaging.py` and `tests/test_platform.py` must stay green when adding `src/` modules, changing build scripts, icons, or platform parsing.
