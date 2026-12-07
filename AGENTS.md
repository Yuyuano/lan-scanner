# AGENTS.md — LAN Scanner

## Build / Test / Lint

```bash
# Install dependencies (full, includes historical optional packages)
pip install -r requirements.txt

# Minimal dev / test / packaging dependencies (used by CI)
pip install -r requirements-dev.txt

# Run TUI (graphical terminal interface)
python tui.py

# Run interactively (scanner with prompts)
python run.py

# Run with CLI args
python -m src.main --network 192.168.1.0/24
python -m src.main --network 192.168.1.0/24 --output result.csv --format csv
python -m src.main --network 10.3.0.0/16 --force   # force-scan a large /16 subnet
python -m src.main --network 192.168.1.0/24 --lang en   # override UI language (zh|en)

# Run tests
pytest tests -q

# Single test
pytest tests/test_scanner.py::TestPingScanner::test_ping_success -v

# i18n regression (system detection, env/config/--lang priority, t()/localize_value)
pytest tests/test_i18n.py -v

# TUI logging-isolation regression (console log must never hit the terminal)
pytest tests/test_tui_logging.py -v

# Platform parsing + cross-platform packaging regression
pytest tests/test_platform.py -v

# Lint (same narrow rule set as CI: syntax errors / undefined names only)
python -m ruff check --isolated --select E9,F63,F7,F82 .

# Packaging consistency (build.py --hidden-import must cover every src/ module)
python tools/check_pyinstaller_hidden_imports.py
pytest tests/test_packaging.py -v

# Build shared PyInstaller payload (onedir folder, TUI entry)
python build.py
# → dist/lan-scanner/lan-scanner.exe          (Windows)
# → dist/lan-scanner/lan-scanner              (Linux / macOS)

# Build Linux packages (must run on Linux; appimagetool auto-downloaded)
python build_linux.py
# → dist/LAN-Scanner-<version>-linux-<arch>.AppImage
# → dist/LAN-Scanner-<version>-linux-<arch>.tar.gz
# → dist/SHA256SUMS-linux-<arch>.txt

# Build macOS .app + zip (must run on macOS; ad-hoc signed by default)
python build_macos.py
# → dist/LAN Scanner.app
# → dist/LAN-Scanner-<version>-macOS-<arch>.zip
# → dist/SHA256SUMS-macos-<arch>.txt

# Build Windows installer + portable zip + checksums (needs Inno Setup 6.5+/7)
python build_installer.py --skip-build
# → dist/installer/LAN-Scanner-<version>-Setup.exe
# → dist/LAN-Scanner-<version>-portable.zip
# → dist/SHA256SUMS.txt
# Inno Setup is auto-detected; pass --iscc "D:\Inno Setup 7" or set INNO_SETUP_DIR if needed.

# Regenerate Linux PNG / macOS ICNS from assets/lan-scanner.ico (needs Pillow)
python tools/make_icons.py
```

## Architecture

```
tui.py                     # TUI entry (Textual app; PyInstaller build target)
run.py                     # legacy interactive prompts entry (source-run fallback)
build.py                   # PyInstaller onedir payload (cross-platform; icon only on Windows)
build_installer.py         # Windows: Inno Setup installer + portable zip + SHA256SUMS
build_linux.py             # Linux: AppImage + portable tar.gz + SHA256SUMS
build_macos.py             # macOS: .app bundle (Terminal launcher) + zip + SHA256SUMS
installer/lan-scanner.iss  # Inno Setup script (zh/en wizard, per-user/all-users)
assets/lan-scanner.ico     # Windows app / installer icon
assets/lan-scanner.png     # Linux AppImage / desktop-entry icon
assets/lan-scanner.icns    # macOS .app icon
.github/workflows/ci.yml   # CI: ruff, hidden-import check, 3-OS tests, per-platform packages
.github/workflows/release.yml  # tag v*: verify version, test, build all platforms, publish Release
.github/actions/setup-inno-setup/  # composite action: install Inno Setup on CI
src/main.py                # argparse CLI entry
src/tui/app.py             # Textual App: screens, CSS, key bindings, modals
src/tui/worker.py          # TUI background orchestration: env collection, scan threads, phase labels
src/tui/log_bridge.py      # RichLog bridge + terminal-console log isolation (gate/null stream/lastResort)
src/scanner/network_scanner.py  # orchestrator: ping sweep → ARP table (once) → batch ports → hostnames → analysis
src/scanner/ping_scanner.py     # native ICMP via iphlpapi on Windows (subprocess ping fallback); optional progress callback
src/scanner/port_scanner.py     # TCP connect_ex scan; scan_many() uses one flat thread pool
src/scanner/arp_scanner.py      # ARP table parsing via OS arp/ip neigh command
src/analyzer/mac_analyzer.py    # MAC→vendor lookup: normalize → virtual/random check → OUI index
src/analyzer/vendor_db.py       # embedded OUI data (ordered tuple, duplicates preserved)
src/analyzer/oui_corrections.py # generated IEEE-verified corrections for wrong embedded entries
src/analyzer/device_analyzer.py # vendor/IP/MAC → device type classification
src/analyzer/os_detector.py     # OS detection via TTL + ports + MAC vendor
src/utils/mac.py           # MAC normalization / OUI helpers (single source of truth)
src/utils/export.py        # Exporter: to_csv / to_json / to_html / to_markdown
src/utils/config.py        # YAML config loader with deep-merge defaults + validation
src/utils/i18n.py          # bilingual i18n: system-language detection, t(zh, en) pairs, localize_value()
src/utils/logger.py        # named logger helper + globally switchable console stream
src/utils/network.py       # IP validation, subnet parsing, cross-platform ping/ARP/gateway/ifconfig parsing, hostname resolution
src/utils/paths.py         # per-user data/config dirs (Linux/macOS read-only bundle support)
src/database/db_manager.py # SQLAlchemy ORM (Device, ScanHistory, AlertRule, etc.)
src/database/models.py     # SQLAlchemy model definitions
tools/audit_oui.py         # audit embedded OUI data against IEEE oui.csv
tools/build_oui_corrections.py  # regenerate src/analyzer/oui_corrections.py
tools/make_icons.py        # generate assets/lan-scanner.png + .icns from the .ico
tools/check_pyinstaller_hidden_imports.py  # CI: build.py hidden imports ↔ src/ module sync
docs/architecture.md       # architecture + TUI log isolation design
docs/development.md        # setup / tests / build / packaging / CI / release / troubleshooting
```

**Data flow:** `NetworkScanner.scan_network(on_progress)` → `PingScanner.scan_hosts()` (batch, native ICMP on Windows) → **one** `get_arp_table()` call → `PortScanner.scan_many()` (single pool) → `resolve_hostnames()` (bounded) → `MacAnalyzer.get_vendor()` → `DeviceAnalyzer.get_type()` → list of dicts → optional `Exporter.to_*()`. The optional `on_progress(phase, done, total)` callback feeds TUI/CLI progress display; phase ∈ ping/arp/ports/hostname/analyze.

**Large networks (/16):** `parse_network` rejects >4096 hosts by default; `allow_large=True` lifts the cap up to `MAX_FORCE_HOSTS` (/16). Force entry points: CLI `--force`, `scan_network(force=True)`, `scan_all_networks(force_networks=[...])`, TUI confirmation modal, run.py interactive prompt.

## Key Files & Directories

| Path | Role |
|------|------|
| `config/config.yaml` | Scanner settings (threads, timeouts, ports) and the top-level `language` key (`auto`/`zh`/`en`) |
| `config/mac_vendor.db` | Optional OUI database (IEEE `oui.csv` or `AABBCC<TAB>vendor`); overrides embedded data when present |
| `src/utils/i18n.py` | Bilingual support: system-language detection, `t(zh, en, **kwargs)`, `localize_value()`, `set_language()` / `reset_language()` |
| `requirements.txt` | Full dependency list; runtime actually needs `pyyaml` + `textual` (+ `sqlalchemy` for the reserved `database/` layer) |
| `requirements-dev.txt` | Minimal dev / test / packaging dependencies; CI installs this instead of the full list (no netifaces source build) |
| `build.py` | Shared PyInstaller packager (hidden imports, cross-platform data separator; `.ico` only on Windows) |
| `build_installer.py` | Windows: Inno Setup installer, portable zip and `SHA256SUMS.txt`; reads the version from `src/__init__.py` |
| `build_linux.py` | Linux: AppDir + `appimagetool` AppImage, portable `tar.gz`, `SHA256SUMS-linux-<arch>.txt` |
| `build_macos.py` | macOS: `LAN Scanner.app` (Info.plist, Terminal launcher, ad-hoc codesign), zip, `SHA256SUMS-macos-<arch>.txt` |
| `installer/lan-scanner.iss` | Inno Setup script: zh/en wizard, per-user/all-users install, shortcuts, uninstall entry |
| `assets/lan-scanner.ico` | Windows app / installer icon |
| `assets/lan-scanner.png` | Linux AppImage / desktop-entry icon (generated by `tools/make_icons.py`) |
| `assets/lan-scanner.icns` | macOS `.app` icon (generated by `tools/make_icons.py`) |
| `.github/workflows/ci.yml` | CI: ruff, hidden-import sync, pytest on Windows/Linux/macOS; builds all platform packages on non-PR runs |
| `.github/workflows/release.yml` | Tag `v*` release: verify tag == `__version__`, test, build, publish Release assets |
| `.github/actions/setup-inno-setup/action.yml` | Composite action that downloads/installs Inno Setup on CI runners |
| `tools/audit_oui.py` | Compare embedded OUI data with IEEE registry |
| `tools/build_oui_corrections.py` | Regenerate the IEEE correction table |
| `tools/check_pyinstaller_hidden_imports.py` | CI guard: `build.py --hidden-import` must cover every `src/` module and contain no stale entries |
| `lan-scanner.spec` | Auto-generated by PyInstaller on each `build.py` run (not read back) |
| `docs/` | `architecture.md` (design) and `development.md` (setup/test/build/packaging/CI/release/troubleshooting) |
| `tests/test_i18n.py` | Regression: language detection, env/config/`--lang` priority, `t()` and `localize_value()` |
| `tests/test_tui_logging.py` | Regression: no console log may reach the terminal while TUI runs |
| `tests/test_packaging.py` | Regression: hidden imports stay in sync; installer version strings are four-part numeric; all icon assets exist |
| `tests/test_platform.py` | Regression: cross-platform ping args, ifconfig/netstat/ARP parsing, Linux/macOS packaging helpers |
| `src/utils/paths.py` | `user_data_dir()` / `user_config_dir()` / `writable_base_dir()` for read-only Linux AppImage and macOS `.app` installs |
| `output/` | Default export directory (auto-created) |
| `dist/` | PyInstaller build output |
| `build/` | PyInstaller temp files (removed during cleanup; regenerated by `build.py`) |

## Coding Conventions

- **Imports:** Within `src/`, all modules use **relative imports** (`from ..utils.logger import ...`). Entry scripts and tests add the project root to `sys.path` and import as `src.xxx` — the package is **not** importable as top-level `scanner`/`utils` because of the relative imports.
- **Logging:** Always use `from ..utils.logger import setup_logger; logger = setup_logger(__name__)`. No `print()` for diagnostics — use `logger.info/debug/error`. **Never create your own `logging.StreamHandler(sys.stdout)`**: TUI console muting relies on the shared `ConsoleStream` from `src/utils/logger.py`; a hand-rolled handler bypasses the gate and can paint raw logs over the Textual UI. TUI log lines are delivered through `TUILogHandler` to the RichLog pane.
- **Error handling:** Catch specific exceptions where possible (`OSError`, `subprocess.SubprocessError`, `ValueError`); bare `except:` is forbidden because it swallows `KeyboardInterrupt`.
- **Sockets:** Always use `with socket.socket(...) as sock:` — never bare `sock =` + manual `close()`.
- **Subprocess:** Always pass `timeout=` to `subprocess.run()`; pass IPs through `utils.network.validate_ipv4()` to prevent option injection; use `os.name == 'nt'` / `sys.platform == 'darwin'` to branch Windows / macOS / Linux commands. Resolve external tools with `utils.network.which_tool()` (absolute paths first), because bundled Linux/macOS apps may start with a minimal `PATH`; build `ping` args only via `utils.network.build_ping_command()` (`-W` is seconds on Linux but milliseconds on macOS).
- **i18n (user-facing text):** Every user-visible string — `print()`, logger messages, argparse help, raised `ValueError` text, TUI labels, export titles — must go through `from ..utils.i18n import t` and be written as a **paired** `t('中文', 'English', **kwargs)` call. Never leave a hard-coded single-language string in new code.
- **i18n (data values):** The data layer keeps stable Chinese values (device type, vendor, `未知`, `无`); convert them only at the display/export boundary with `localize_value()`. Do not translate inside analyzers/scanners, as comparisons and existing tests depend on the Chinese values.
- **i18n (language resolution):** Never build ad-hoc language detection or hard-coded `if sys.platform` language logic in a module. Resolution is centralized in `src/utils/i18n.py`: `LAN_SCANNER_LANG` env var > config `language` / CLI `--lang` > system UI language > `en`.
- **Testing:** `pytest` with `unittest.mock.patch`. `tests/conftest.py` puts the project root on `sys.path` and pins the default language to `zh`; import as `from src.scanner.xxx import ...`. New i18n tests live in `tests/test_i18n.py` and use `set_language()` / `reset_language()`.
- **Docstrings:** Chinese docstrings with Google-style `Args:` / `Returns:` sections.
- **Platform paths:** Windows may write next to the executable (installer grants `output\` write access). Linux AppImage and macOS `.app` install dirs are read-only: resolve relative export paths with `src/utils/paths.py:writable_base_dir()` and read user config from `user_config_dir()`. Do not hard-code `~/.config` or `%APPDATA%` in modules.

## Tips for AI Agents

- **Import style is unified:** everything (entry scripts, tests, tools) imports as `src.xxx` from the project root. Top-level `from scanner import ...` will fail with "attempted relative import beyond top-level package".
- **i18n wiring:** `parse_args` adds `--lang {auto,zh,en}`; `load_config()` exposes the top-level `language` key; both funnel into `configure_language()` before any scanner/TUI output (`LanScannerApp` configures it right after loading config). When adding a new user-facing string, add both languages in the same call — a missing English half is a bug.
- **OUI data:** `vendor_db.py` is an ordered tuple so duplicate prefixes stay visible; `mac_analyzer` builds the index with first-declaration-wins, applies IEEE corrections, then explicit overrides. `config/mac_vendor.db` takes precedence at runtime. Regenerate corrections with `python tools/build_oui_corrections.py --oui-csv oui.csv`; audit with `tools/audit_oui.py`.
- **Do not reintroduce per-host `arp` lookups:** `scan_network` reads the ARP table once and shares the map; `get_mac_address(ip)` is only for single-host callers.
- **database/ module** exists but is **not used by the CLI path**. It was the persistence layer for the deleted REST API. It may be revived for future history features, so don't delete it.
- **PyInstaller hidden imports** in `build.py` must be kept in sync with any new `src/` submodules. If you add a new module under `src/`, add it to the `--hidden-import` list. Textual is bundled with `--collect-all textual`. CI enforces this via `tools/check_pyinstaller_hidden_imports.py` (also covered by `tests/test_packaging.py`); run it locally after adding/removing modules.
- **Packaging & releases:** `build.py` produces the shared onedir payload. `build_installer.py` produces the Windows installer/portable zip; `build_linux.py` produces the AppImage/tar.gz; `build_macos.py` wraps the payload into `LAN Scanner.app`. The single version source is `src/__init__.py` — the tag (`vX.Y.Z`) must equal it, otherwise `release.yml` fails. Never hand-edit the version in `installer/lan-scanner.iss`; it is passed via `/DAppVersion` by `build_installer.py`. Inno Setup is auto-detected (`--iscc` / `INNO_SETUP_DIR` / registry / Program Files), so the same command works on this dev machine (`D:\Inno Setup 7`) and on CI. Keep `.github/actions/setup-inno-setup/` and the `build_installer.py` detection order in sync when changing how Inno Setup is installed. PyInstaller cannot cross-compile — CI builds Linux on `ubuntu-22.04` and macOS on `macos-15-intel` + `macos-latest`.
- **`tui.py`** is the PyInstaller entry point (Textual TUI; packaged onedir into `dist/lan-scanner/`). `run.py` has legacy interactive prompts (scan mode + export format) and stays as the source-run fallback. `src/main.py` is for scripted/automated use with argparse — no prompts.
- **TUI threading:** all scan work runs in Textual thread workers; every UI update from scan threads must go through `app.call_from_thread`. Scanner-level logs reach the TUI log pane via `src/tui/log_bridge.py` handlers (the named loggers have `propagate=False`, so the handler must be attached per-logger; `ensure_tui_log_handler()` re-attaches before each scan to cover late-imported modules).
- **TUI console isolation (do not regress):** `tui.py` closes the global console gate before importing/constructing the app, and `LanScannerApp.__init__` mutes before loading config. `mute_console_logging()` (ref-counted) swaps streams to a null stream and replaces `logging.lastResort` with `NullHandler`, so warnings from handler-less loggers cannot hit stderr either. Keep `tests/test_tui_logging.py` green; it asserts zero writes to the shared console stream during a scripted scan.
- **Build encoding:** `build.py` forces UTF-8 stdout/stderr at startup so emoji/Chinese progress lines do not crash on a GBK console.
- **Platform:** Windows is the primary development target, but Linux and macOS are first-class supported: ping/ARP/gateway/interface discovery have native branches (Linux `ip`/ifconfig, macOS `route`/ifconfig), and all three platforms have packaging + CI. When touching network code, keep the Darwin and Linux branches working and add parsing tests in `tests/test_platform.py`.
- **The project was refactored** to remove FastAPI/web/WebSocket modules. Those directories (`src/api/`, `src/web/`) may still exist as empty stubs or may have been deleted — do not import from them.
