# Project Overview

LAN Scanner is a Python 3.12 LAN discovery tool (Textual TUI + argparse CLI) that discovers hosts, resolves MAC vendors/device types, scans common TCP ports and exports CSV/JSON/HTML/Markdown. Stack: Python 3.12, Textual, PyYAML, standard-library `sqlite3` (scan history) — no ORM, packaged with PyInstaller for Windows (Inno Setup), Linux (AppImage/tar.gz) and macOS (`.app`). Entry points: `tui.py` (packaged TUI + CLI dispatcher) and `src/main.py` (CLI); version source: `src/__init__.py`.

## Essential Commands

```bash
# Dependencies
pip install -r requirements.txt       # runtime: only pyyaml + textual
pip install -r requirements-dev.txt -c constraints.txt   # dev/test/lint/package (CI uses this)

# Run
python tui.py                         # TUI
python tui.py --network 192.168.1.0/24 --json   # CLI via the packaged entry
python -m src.main --network 192.168.1.0/24
python -m src.main --network 10.3.0.0/16 --force
python -m src.main --network 192.168.1.0/24 --lang en
python -m src.main --network 192.168.1.0/24 --diff last   # compare with the previous scan
python -m src.main --network 192.168.1.0/24 --watch 300   # watch mode + alerts

# Verify (run after any code change) — one command for all four gates
python tools/check_all.py             # ruff + ruff-strict + mypy + hidden imports + tests
python tools/check_all.py --skip-tests    # static analysis only
python tools/check_all.py --only mypy     # single gate: ruff | mypy | imports | tests

# ...or the individual gates
pytest tests -q
python -m ruff check --isolated --select E9,F63,F7,F82 .
python -m ruff check --isolated --select E9,F63,F7,F82,F,I --ignore F401 src tui.py
python tools/check_types.py           # mypy, strict core modules (mypy.ini)
python tools/check_pyinstaller_hidden_imports.py

# Build (run on the target OS; PyInstaller cannot cross-compile)
python build.py                          # shared onedir payload
python build_installer.py --skip-build   # Windows only (Inno Setup)
python build_linux.py --skip-build       # Linux only
python build_macos.py --skip-build       # macOS only
```

Targeted regressions: `pytest tests/test_i18n.py tests/test_tui_logging.py tests/test_packaging.py tests/test_platform.py -q`.
Newer suites: `tests/test_cancellation.py`, `tests/test_tui_cancel.py`, `tests/test_diff_ui.py`, `tests/test_history_alert.py`, `tests/test_utils_gaps.py`.

## Global Guardrails

- **Imports:** inside `src/` use relative imports (`from ..utils.logger import ...`). Entry scripts, tests and tools import `src.xxx` from the project root; top-level `scanner`/`utils` imports fail.
- **Logging:** use `setup_logger(__name__)`; no `print()` diagnostics; never create your own stdout `StreamHandler`. TUI muting relies on the shared `ConsoleStream` in `src/utils/logger.py`.
- **i18n:** every user-visible string is a paired `t('中文', 'English', **kwargs)`. Data-layer values stay Chinese until `localize_value()` at the display/export boundary.
- **Subprocess/sockets:** validate IPs with `validate_ipv4()`; always pass `timeout=`; use `with socket.socket(...)`; catch specific exceptions, never bare `except:`.
- **Platform:** branch with `os.name` / `sys.platform`; resolve tools via `which_tool()` and ping args via `build_ping_command()`; keep Linux/macOS parsing in `src/utils/network.py`.
- **Read-only bundles:** Linux AppImage and macOS `.app` cannot write next to the binary; use `src/utils/paths.py` for data/config/export dirs.
- **Tests:** `pytest tests -q` and ruff must pass; add regression tests for behaviour changes (i18n, platform parsing, packaging).
- **Packaging/version:** `src/__init__.py:__version__` is the only version source; the `vX.Y.Z` tag must match it; keep `build.py` hidden imports in sync; never hand-edit the version in the Inno Setup script.
- **Generated files:** do not hand-edit `src/analyzer/oui_corrections.py`, `lan-scanner.spec`, or the generated PNG/ICNS icons; regenerate them with `tools/build_oui_corrections.py`, `build.py`, and `tools/make_icons.py`.
- **Doc routing:** `AGENTS.md` is the agent entry point and must stay **≤200 lines**. Put module details in the nearest `src/*/Agent.md` and cross-cutting guides in `docs/agent-guides/`; update `Context Routing` whenever docs are added or moved. Do not duplicate long explanations here.
- **Do not delete** `src/database/history.py` (scan history + diff, stdlib `sqlite3`), and do not reintroduce an ORM there; do not import removed `src/api/` or `src/web/` modules.

## Context Routing

- Scanner pipeline, ping/ARP/ports, large networks, cancellation → `src/scanner/Agent.md`
- Vendors, OUI data, device/OS classification → `src/analyzer/Agent.md`
- TUI screens, threading, log pane, diff status column → `src/tui/Agent.md`
- Network/config/export/logger/paths utilities → `src/utils/Agent.md`
- Database: scan history + diff (stdlib sqlite3) → `src/database/Agent.md`
- Device alerts (webhook / email, `--watch`) → `src/alert/Agent.md`
- i18n rules and language resolution → `docs/agent-guides/i18n.md`
- Packaging scripts, icons, versioning → `docs/agent-guides/packaging.md`
- Test layout and conventions → `docs/agent-guides/testing.md`
- Lint / type-check gates, CI and release workflow → `docs/agent-guides/ci-release.md`
- Architecture design → `docs/architecture.md`
- Architecture review, layering, coupling hotspots → `docs/architecture-review.md`
- Historical audit (2026-12-29) → `docs/review-2026-12-29.md`
- Setup, build details, troubleshooting → `docs/development.md`
