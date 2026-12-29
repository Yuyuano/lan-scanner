# 🔍 LAN Scanner

[English](#english) | [简体中文](#简体中文)

![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)
![Python](https://img.shields.io/badge/python-3.12-blue.svg)
![Platform](https://img.shields.io/badge/platform-Windows%20%7C%20Linux%20%7C%20macOS-lightgrey)
[![CI](https://github.com/Yuyuano/lan-scanner/actions/workflows/ci.yml/badge.svg)](https://github.com/Yuyuano/lan-scanner/actions/workflows/ci.yml)

**v1.3.0** · [GitHub](https://github.com/Yuyuano/lan-scanner) · [Releases](https://github.com/Yuyuano/lan-scanner/releases) · [CHANGELOG](CHANGELOG.md) · [MIT License](LICENSE)

---

## English

LAN Scanner is a LAN device discovery tool that ships both as a **Textual full-screen TUI** and a scriptable **CLI**. It finds live hosts, identifies device types and MAC vendors, scans common ports, discovers and scans multiple local subnets, and exports reports to CSV / JSON / HTML / Markdown. Since **v1.1.0** the UI is bilingual (English / Simplified Chinese) and the product is simply called *LAN Scanner*.

### 📋 Features

| Feature | Status | Notes |
|---------|--------|-------|
| TUI | ✅ | Textual full-screen UI: subnet list, progress, log pane, result table, export modal |
| Basic scan | ✅ | IP address, MAC address, hostname |
| MAC vendor lookup | ✅ | 980+ built-in OUI entries; IEEE data override; random / private MAC detection |
| Device type detection | ✅ | Automatic classification (virtual machine, router, phone, ...) |
| Port scan | ✅ | Any number of specified ports at once (`22,80,8000-8100`), all (IP, port) pairs in one shared pool |
| Multi-subnet scan | ✅ | Scan several subnets **simultaneously** (one merged sweep); auto-discovers all local subnets; large subnets need confirmation before a forced full scan |
| Reports | ✅ | CSV / JSON / HTML / Markdown, escaped against injection |
| Internationalization | ✅ | Auto-detects the system UI language; override via env / config / CLI |
| Windows installer | ✅ | Inno Setup 7 wizard (Chinese / English), per-user or all-users install, Start-menu shortcut, optional desktop icon, uninstall entry |
| Linux packages | ✅ | AppImage (desktop entry opens a terminal) and portable `tar.gz` |
| macOS app | ✅ | `LAN Scanner.app` for Apple Silicon and Intel; double-click opens Terminal |
| CI / releases | ✅ | GitHub Actions: lint, packaging consistency, tests on Windows / Linux / macOS; tagged releases attach every platform build and checksums |
| One-command build | ✅ | `python build.py` → onedir payload; `build_installer.py` / `build_linux.py` / `build_macos.py` → platform packages |

### 🖥️ Install & Run

#### Option A — Windows installer (recommended)

1. Download `LAN-Scanner-<version>-Setup.exe` from the
   [latest release](https://github.com/Yuyuano/lan-scanner/releases/latest).
2. Run it. The wizard defaults to a **per-user** installation (no administrator rights needed) and
   lets you switch to all users; it adds a Start-menu shortcut and an optional desktop icon.
3. Launch **LAN Scanner** from the Start menu. Uninstall it via *Settings → Apps*.

> The installer is built with Inno Setup (see
> [Build platform packages](#-build-platform-packages)). Scan reports are written to
> `output\` inside the installation directory.

#### Option B — portable zip

Download `LAN-Scanner-<version>-portable.zip`, extract it anywhere and run
`lan-scanner\lan-scanner.exe`.

#### Option C — Linux (AppImage or tar.gz)

```bash
# AppImage: make it executable and run it (a terminal is required for the TUI)
# Use the x86_64 or aarch64 asset that matches your machine.
chmod +x LAN-Scanner-<version>-linux-x86_64.AppImage
./LAN-Scanner-<version>-linux-x86_64.AppImage

# tar.gz: extract and run the bundled binary
tar -xzf LAN-Scanner-<version>-linux-x86_64.tar.gz
./lan-scanner/lan-scanner

# Optional: add the AppImage / extracted folder to your application menu
```

> Some distributions do not ship FUSE 2 by default. If the AppImage reports
> `error loading libfuse.so.2`, install `libfuse2` (Ubuntu 22.04) / `libfuse2t64`
> (Ubuntu 24.04+), or run it with `./LAN-Scanner-*.AppImage --appimage-extract-and-run`.

The desktop entry embedded in the AppImage uses `Terminal=true`, so launching it from a file
manager opens a terminal window; if the AppImage itself is double-clicked (no TTY), `AppRun`
also auto-detects a terminal emulator. Reports are written to
`~/.local/share/lan-scanner/output/`; a user config can be placed at
`~/.config/lan-scanner/config.yaml`.

#### Option D — macOS (`LAN Scanner.app`)

1. Download `LAN-Scanner-<version>-macOS-arm64.zip` (Apple Silicon) or
   `LAN-Scanner-<version>-macOS-x86_64.zip` (Intel) and extract it.
2. Drag `LAN Scanner.app` into **Applications**.
3. Double-click it: because the TUI needs a terminal, the app opens Terminal for you.
   If Gatekeeper blocks the unsigned build, right-click → **Open**, or run
   `xattr -dr com.apple.quarantine "/Applications/LAN Scanner.app"`.

Reports are written to `~/Library/Application Support/LAN Scanner/output/`; a user config can be
placed at `~/Library/Application Support/LAN Scanner/config.yaml`.

#### Option E — run from source

```bash
# 1) Clone the repository
git clone https://github.com/Yuyuano/lan-scanner.git
cd lan-scanner

# 2) Install dependencies
#    TUI/CLI need only pyyaml + textual — that is the entire runtime dependency set
pip install -r requirements.txt

# 3) Main entry: full-screen TUI
python tui.py

# 4) Scriptable CLI (no prompts)
python -m src.main --network 192.168.1.0/24
python -m src.main --network 192.168.1.0/24 10.0.0.0/24 172.16.0.0/24   # several subnets at once
python -m src.main -n 192.168.1.0/24,10.0.0.0/24                        # comma-separated works too
python -m src.main -p 22,80,443,3389                                    # several ports at once
python -m src.main -p 1-1024,8080-8100                                  # port ranges
python -m src.main --network 10.3.0.0/16 --force
python -m src.main --network 192.168.1.0/24 --output result.csv --format csv
python -m src.main --network 192.168.1.0/24 --lang en

```

TUI shortcuts: `Enter` ticks a subnet (additive, ☑/☐), `s` scans every ticked subnet in one merged
sweep, `a` opens the subnet picker, `e` export, `f` filter, `q` quit.
Type several subnets into the subnet box separated by commas to scan them together; the port box
accepts the same grammar plus ranges (`22,80,8000-8100`) — leave it empty for the configured
common ports. A subnet larger than the default host cap (e.g. `/16`) opens a confirmation modal
before the forced full scan.

### ⌨️ TUI shortcuts

| Key | Action |
|-----|--------|
| `Enter` | Tick / untick the highlighted subnet (additive multi-select) |
| `s` | Scan all ticked subnets simultaneously |
| `a` | Open the subnet picker (tick subnets, force-scan large ones) |
| `e` | Export the current result table |
| `f` | Filter the result table |
| `q` | Quit |

### 🌐 Internationalization (i18n)

LAN Scanner supports **Simplified Chinese** and **English**.

- **Automatic detection on startup**
  - Windows: reads the system UI language via `GetUserDefaultUILanguage`.
  - Linux / macOS: reads `LANGUAGE`, `LC_ALL`, `LC_MESSAGES`, `LANG` (falling back to `locale`).
- **Manual selection**
  - Environment variable: `LAN_SCANNER_LANG=zh` or `LAN_SCANNER_LANG=en`.
  - Config file: `language: auto | zh | en` in `config/config.yaml` (`auto` follows the system).
  - CLI flag: `python -m src.main --lang en`.
- **Priority**: environment variable > config / `--lang` > system UI language.

Implementation notes: user-facing text is written as paired `t('中文', 'English', **kwargs)` calls;
the data layer keeps stable Chinese values (device type, vendor, `未知`, `无`) and `localize_value()`
translates them only when displaying or exporting. The logic lives in `src/utils/i18n.py`. The
language is resolved once at startup, so restart the app (or re-run the command) after changing
the environment variable or config value.

### 📁 Project structure

```
lan-scanner/
├── tui.py                      # TUI entry / PyInstaller build target
├── build.py                    # shared PyInstaller onedir payload (all platforms)
├── build_installer.py          # Windows installer + portable zip + checksums (Inno Setup)
├── build_linux.py              # Linux AppImage + tar.gz + checksums
├── build_macos.py              # macOS .app + zip + checksums
├── installer/
│   └── lan-scanner.iss         # Inno Setup script (Chinese / English wizard)
├── assets/
│   ├── lan-scanner.ico         # Windows app / installer icon
│   ├── lan-scanner.png         # Linux AppImage / desktop-entry icon
│   └── lan-scanner.icns        # macOS .app icon
├── requirements.txt            # dependency list
├── AGENTS.md                   # agent entry: commands, guardrails, context routing
├── README.md                   # this document (bilingual)
├── CHANGELOG.md                # change history
├── LICENSE                     # MIT
├── config/
│   └── config.yaml             # scanner, network, logging, export and language settings
├── src/
│   ├── main.py                 # CLI entry (argparse, --lang)
│   ├── tui/                    # Textual UI (+ Agent.md: threading/log isolation)
│   │   ├── app.py              # Textual App: layout, modals, key bindings
│   │   ├── worker.py           # background scan orchestration + phase labels
│   │   └── log_bridge.py       # RichLog bridge + console log isolation
│   ├── scanner/                # ping / ARP / port scanners + orchestration (+ Agent.md)
│   ├── analyzer/               # MAC vendor, device type, OS detection, OUI data (+ Agent.md)
│   ├── utils/                  # logger / network / mac / config / export / i18n / paths (+ Agent.md)
│   │   ├── i18n.py             # bilingual strings + system-language detection
│   │   └── paths.py            # per-user data/config dirs for read-only bundles
│   ├── alert/                  # watch-mode change alerts: webhook / email (+ Agent.md)
│   └── database/               # scan history + diff (stdlib sqlite3, + Agent.md)
├── tools/
│   ├── audit_oui.py            # audit built-in OUI data against the IEEE registry
│   ├── build_oui_corrections.py# regenerate the OUI correction table
│   ├── benchmark.py            # performance benchmark
│   ├── make_icons.py           # generate PNG / ICNS from the .ico
│   └── check_pyinstaller_hidden_imports.py  # CI: hidden-import sync check
├── tests/                      # pytest (headless TUI, log isolation, i18n, packaging, platform)
├── docs/
│   ├── architecture.md         # architecture & design notes
│   ├── development.md          # dev / test / build / troubleshooting
│   └── agent-guides/           # i18n.md / packaging.md / testing.md / ci-release.md
├── .github/
│   ├── actions/setup-inno-setup/  # composite action: install Inno Setup on CI
│   └── workflows/              # ci.yml (checks + packaging) and release.yml
└── output/                     # default export directory
```

### 🧪 Tests

```bash
python -m pytest tests -q
python -m pytest tests/test_i18n.py -v         # i18n regression
python -m pytest tests/test_tui_logging.py -v  # TUI log isolation regression
python tools/check_pyinstaller_hidden_imports.py  # packaging consistency
```

TUI tests auto-skip when `textual` is not installed. `tests/conftest.py` pins the test language
to `zh` so assertions stay deterministic; use `set_language()` / `reset_language()` in i18n tests
to exercise both languages. The same checks run in GitHub Actions (`.github/workflows/ci.yml`).

### 📦 Build platform packages

All platforms share one PyInstaller payload: `python build.py` produces
`dist/lan-scanner/` (onedir). The platform scripts wrap that payload.

```bash
# Shared payload (run on the target OS; PyInstaller cannot cross-compile)
python build.py
# Windows → dist/lan-scanner/lan-scanner.exe
# Linux / macOS → dist/lan-scanner/lan-scanner
```

#### Windows installer

Prerequisites: Python 3.12, `pip install -r requirements-dev.txt` (includes PyInstaller), and
[Inno Setup](https://jrsoftware.org/isinfo.php) 6.5+ / 7. `build_installer.py` locates `ISCC.exe`
through `--iscc`, the `INNO_SETUP_DIR` environment variable, `PATH`, the uninstall registry, or
the default Program Files location.

```bash
# installer + portable zip + checksums (reuses dist/ when present)
python build_installer.py --skip-build

# or: build the exe only if it is missing, then package everything
python build_installer.py

# force a fresh exe build before packaging
python build_installer.py --rebuild

# custom Inno Setup location (e.g. this repo's dev machine)
python build_installer.py --skip-build --iscc "D:\Inno Setup 7"
```

| Output | Description |
|--------|-------------|
| `dist/installer/LAN-Scanner-<version>-Setup.exe` | Windows installer (Chinese / English wizard) |
| `dist/LAN-Scanner-<version>-portable.zip` | Portable build |
| `dist/SHA256SUMS.txt` | SHA-256 checksums for the two files above |

The version comes from `src/__init__.py`; the installer script lives in
`installer/lan-scanner.iss`. The wizard defaults to a per-user install (no UAC), can switch to
all users, and creates Start-menu / optional desktop shortcuts.

#### Linux (AppImage + tar.gz)

```bash
# runs on Linux; builds dist/lan-scanner first when it is missing
python build_linux.py

# reuse the existing payload / skip one format
python build_linux.py --skip-build
python build_linux.py --skip-build --no-appimage   # tar.gz only
python build_linux.py --skip-build --no-tarball    # AppImage only

# use a locally downloaded appimagetool instead of auto-downloading
python build_linux.py --skip-build --appimagetool ./appimagetool-x86_64.AppImage
```

| Output | Description |
|--------|-------------|
| `dist/LAN-Scanner-<version>-linux-<arch>.AppImage` | Self-contained AppImage with desktop entry (`Terminal=true`) and icon |
| `dist/LAN-Scanner-<version>-linux-<arch>.tar.gz` | Portable folder (`lan-scanner/` + README + LICENSE + `RUNNING.txt`) |
| `dist/SHA256SUMS-linux-<arch>.txt` | SHA-256 checksums |

`appimagetool` is downloaded to `build/tools/` on first use. The script works without FUSE by
running it with `--appimage-extract-and-run`, so it also works on CI runners.

#### macOS (`.app`)

```bash
# runs on macOS; builds dist/lan-scanner first when it is missing
python build_macos.py

# reuse the payload / skip the zip / skip ad-hoc signing
python build_macos.py --skip-build
python build_macos.py --skip-build --no-zip
python build_macos.py --skip-build --no-sign
```

| Output | Description |
|--------|-------------|
| `dist/LAN Scanner.app` | Application bundle; Finder launch opens Terminal for the TUI |
| `dist/LAN-Scanner-<version>-macOS-<arch>.zip` | Zipped `.app` (arm64 / x86_64) |
| `dist/SHA256SUMS-macos-<arch>.txt` | SHA-256 checksums |

The bundle is ad-hoc signed (`codesign -s -`) so the structure is valid without a developer
certificate; for distribution outside GitHub Releases, notarize it with your Apple Developer ID.
The app icon comes from `assets/lan-scanner.icns` (regenerate both PNG/ICNS with
`python tools/make_icons.py` after changing the `.ico`).

> `lan-scanner.spec` is generated automatically by PyInstaller on every `build.py` run
> (the build never reads it back); the old `setup.py` was removed. `build.py` is the only
> supported PyInstaller packaging path.

### 🤖 CI and releases

- **`ci.yml`** runs on every push / pull request: ruff syntax check, PyInstaller hidden-import
  consistency, and the full pytest suite on Windows, Linux and macOS. Pushes to `main`
  additionally build the Windows installer, Linux AppImage/tar.gz and macOS `.app` (arm64 +
  x86_64), and upload them as Actions artifacts.
- **`release.yml`** runs when a `v*` tag is pushed: it verifies the tag matches
  `src/__init__.py`, runs the tests, builds every platform package in parallel, and publishes a
  GitHub Release with the Windows installer/portable zip, Linux AppImage/tar.gz, macOS `.app`
  zips and per-platform checksum files.

Publish a release:

```bash
# 1) bump __version__ in src/__init__.py and update README / CHANGELOG
# 2) commit, tag and push
git tag v1.3.0
git push origin v1.3.0
```

### 🛡️ TUI log isolation

Textual uses the terminal's alternate screen buffer, so any log written directly to `sys.stdout`
would paint over the UI. LAN Scanner closes a **global console log gate** in `tui.py` and inside
`LanScannerApp.__init__`, backed by a shared console stream plus a `NullHandler` fallback, which
guarantees:

- logs from config loading, module imports, scan threads and modules imported at runtime never
  reach the terminal;
- logs still show up in the TUI "📋 扫描日志 / Scan log" pane;
- console logging for `python -m src.main` is unchanged.

See section 5 of [docs/architecture.md](docs/architecture.md).

### ⚠️ Known platform difference: loopback scanning on macOS

**`127.0.0.0/8` behaves differently on macOS.** Its `lo0` interface answers only
`127.0.0.1`; any other address in the range (e.g. `127.0.0.2`) returns
**100% packet loss**. Linux and Windows answer the whole `127.0.0.0/8` range.

Verified on a `macos-15` GitHub runner:

```
/sbin/ping -n -c 1 -W 1000 127.0.0.1   # 1 packets received, 0.0% packet loss  (rc=0)
/sbin/ping -n -c 1 -W 1000 127.0.0.2   # 1 packets transmitted, 0 packets received, 100.0% packet loss  (rc=2)
```

Consequences worth knowing:

- This is a **platform behaviour, not a bug** in LAN Scanner — no privileges are
  involved (`/sbin/ping` is not setuid on macOS, yet `127.0.0.1` still works).
- The shipped `config/config.yaml` excludes `127.0.0.1` by default
  (`network.exclude_ips`). So scanning `127.0.0.0/30` on macOS legitimately finds
  **0 devices** — `127.0.0.1` is excluded and `127.0.0.2` is unreachable.
- To smoke-test on macOS, use `--network 127.0.0.1/32` together with a config
  whose `network.exclude_ips` is empty. The CLI contract tests in
  `tests/test_history_alert.py` do exactly this.
- Real LAN scanning (e.g. `192.168.1.0/24`) is unaffected.

### 🧬 Updating the MAC vendor database (OUI)

The built-in OUI table may lag behind the IEEE registry; override it with the official data:

```bash
# 1) Download the IEEE MA-L registry (oui.csv)
#    https://standards-oui.ieee.org/oui/oui.csv
# 2) Put it at config/mac_vendor.db (or audit any path with --oui-csv)
python tools/audit_oui.py --oui-csv config/mac_vendor.db

# Regenerate the built-in correction table when needed
python tools/build_oui_corrections.py --oui-csv oui.csv
```

At runtime, `config/mac_vendor.db` takes precedence over the embedded table.

### 📊 Sample output

```
====================================================================================
🌐 LAN Scanner v1.3.0
   LAN device discovery tool
   Supports: device type detection | MAC vendor lookup | port scan | cross-subnet scan
====================================================================================

📍 Local IP: 192.168.1.100
🚪 Default gateway: 192.168.1.1
📡 Scanning network: 192.168.1.0/24

✅ Found 4 active device(s)

==================================================================================
No.   IP Address     MAC Address         Vendor      Device Type   Hostname   Open Ports
----------------------------------------------------------------------------------
1     192.168.1.1    aa:bb:cc:dd:ee:ff   TP-Link     Router        router     80, 443
2     192.168.1.100  11:22:33:44:55:66   This host   Computer      desktop    22, 80
3     192.168.1.101  77:88:99:aa:bb:cc   Apple       Apple device  iphone     None
4     192.168.1.102  dd:ee:ff:00:11:22   QEMU/KVM    Virtual machine / container  vm  22
==================================================================================
```

With `--lang zh` the same run prints Chinese labels and Chinese device types.

### 🛠️ Roadmap

- [x] OS detection guess (TTL + open ports + vendor → `os_guess`)
- [x] Scan history + diff (SQLite, `--diff`)
- [x] Watch-mode change alerts (webhook / email, `--watch`)
- [ ] Device fingerprinting
- [ ] Async port scanning (`asyncio`)
- [ ] IPv6 scanning

### 📄 License

Released under the [MIT License](LICENSE) — Copyright (c) 2026 Yuyuan (Yuyuano).

### 👥 Contributing

Issues and pull requests are welcome. Before opening a PR, run `python -m pytest tests -q` and
`python tools/check_pyinstaller_hidden_imports.py`, and keep the TUI log-isolation regression
green. CI enforces the same checks.

### 📧 Contact

- Author: Yuyuan (Yuyuano)
- Repository: https://github.com/Yuyuano/lan-scanner
- First release: 2026-06-16 · v1.1.0: 2026-12-02 · v1.1.1: 2026-12-06 · v1.1.2: 2026-12-07 · v1.2.0: 2026-12-23 · v1.3.0: 2026-12-29

---

## 简体中文

LAN Scanner 是一款局域网设备探测工具，同时提供 **Textual 全屏 TUI** 与可脚本化的 **CLI**
两种形态：发现存活主机、识别设备类型与 MAC 厂商、扫描常见端口、自动发现并扫描多个本地网段，
并支持 CSV / JSON / HTML / Markdown 多格式报告导出。自 **v1.1.0** 起界面支持中英双语
（简体中文 / English），产品名统一为 *LAN Scanner*。

### 📋 功能特性

| 功能 | 状态 | 说明 |
|------|------|------|
| TUI 界面 | ✅ | Textual 全屏界面：网段列表、进度、日志面板、结果表、导出弹窗 |
| 基础扫描 | ✅ | IP 地址、MAC 地址、主机名 |
| MAC 厂商识别 | ✅ | 内置 980+ OUI；支持 IEEE 全量数据覆盖、随机 MAC 识别 |
| 设备类型识别 | ✅ | 自动分类（虚拟机、路由器、手机等） |
| 端口扫描 | ✅ | 可同时扫描任意多个指定端口（如 `22,80,8000-8100`），所有 (IP, 端口) 任务共用单一线程池 |
| 跨网段扫描 | ✅ | 多个网段**同时**扫描（合并为一轮并发扫描）；自动发现所有本地网段；大网段确认后强制全扫描 |
| 报告生成 | ✅ | CSV / JSON / HTML / Markdown，已做转义防注入 |
| 国际化（i18n） | ✅ | 自动识别系统界面语言，支持环境变量 / 配置 / CLI 切换 |
| Windows 安装包 | ✅ | Inno Setup 7 向导（中 / 英），支持当前用户或所有用户安装、开始菜单快捷方式、可选桌面图标、卸载入口 |
| Linux 安装包 | ✅ | AppImage（桌面入口自动打开终端）与免安装 tar.gz |
| macOS 应用 | ✅ | `LAN Scanner.app`，覆盖 Apple Silicon 与 Intel；双击自动打开 Terminal |
| CI / 发布 | ✅ | GitHub Actions：Windows / Linux / macOS 三平台代码检查与测试；打标签发版时自动附带全平台产物与校验和 |
| 一键打包 | ✅ | `python build.py` → onedir 产物；`build_installer.py` / `build_linux.py` / `build_macos.py` → 各平台安装包 |

### 🖥️ 安装与运行

#### 方式 A — Windows 安装包（推荐）

1. 从 [最新 Release](https://github.com/Yuyuano/lan-scanner/releases/latest) 下载
   `LAN-Scanner-<版本>-Setup.exe`；
2. 运行安装包：默认**仅当前用户**安装（无需管理员），也可在向导中改为所有用户；
   安装向导会创建开始菜单快捷方式，并可勾选桌面图标；
3. 从开始菜单启动 **LAN Scanner**；在「设置 → 应用」中卸载。

> 安装包由 Inno Setup 构建（见 [构建各平台安装包](#-构建各平台安装包)）。扫描结果导出到
> 安装目录下的 `output\`。

#### 方式 B — 便携版 zip

下载 `LAN-Scanner-<版本>-portable.zip`，解压到任意目录后运行
`lan-scanner\lan-scanner.exe`。

#### 方式 C — Linux（AppImage 或 tar.gz）

```bash
# AppImage：添加执行权限后直接运行（TUI 需要终端）
# 根据机器架构选择 x86_64 或 aarch64 产物
chmod +x LAN-Scanner-<版本>-linux-x86_64.AppImage
./LAN-Scanner-<版本>-linux-x86_64.AppImage

# tar.gz：解压后运行目录内的可执行文件
tar -xzf LAN-Scanner-<版本>-linux-x86_64.tar.gz
./lan-scanner/lan-scanner
```

> 部分发行版默认没有 FUSE 2。若 AppImage 报 `error loading libfuse.so.2`，安装
> `libfuse2`（Ubuntu 22.04）或 `libfuse2t64`（Ubuntu 24.04+），也可用
> `./LAN-Scanner-*.AppImage --appimage-extract-and-run` 直接解包运行。

AppImage 内置的桌面入口使用 `Terminal=true`，从文件管理器启动时会自动打开终端窗口；
直接双击 AppImage（无 TTY）时，`AppRun` 也会自动探测并打开可用的终端模拟器。
扫描结果默认写入 `~/.local/share/lan-scanner/output/`；用户配置可放在
`~/.config/lan-scanner/config.yaml`。

#### 方式 D — macOS（`LAN Scanner.app`）

1. 下载 `LAN-Scanner-<版本>-macOS-arm64.zip`（Apple Silicon）或
   `LAN-Scanner-<版本>-macOS-x86_64.zip`（Intel）并解压；
2. 将 `LAN Scanner.app` 拖入「应用程序」；
3. 双击启动：TUI 需要终端，应用会自动打开 Terminal。若被 Gatekeeper 拦截，
   右键选择「打开」，或执行
   `xattr -dr com.apple.quarantine "/Applications/LAN Scanner.app"`。

扫描结果默认写入 `~/Library/Application Support/LAN Scanner/output/`；用户配置可放在
`~/Library/Application Support/LAN Scanner/config.yaml`。

#### 方式 E — 源码运行

```bash
# 1) 克隆仓库
git clone https://github.com/Yuyuano/lan-scanner.git
cd lan-scanner

# 2) 安装依赖（TUI/CLI 实际只需 pyyaml、textual，这就是全部运行时依赖）
pip install -r requirements.txt

# 3) 主入口：全屏 TUI
python tui.py

# 4) 命令行（无交互，适合脚本 / 自动化）
python -m src.main --network 192.168.1.0/24
python -m src.main --network 192.168.1.0/24 10.0.0.0/24 172.16.0.0/24   # 多个网段同时扫描
python -m src.main -n 192.168.1.0/24,10.0.0.0/24                        # 逗号分隔同样支持
python -m src.main -p 22,80,443,3389                                    # 同时扫描多个端口
python -m src.main -p 1-1024,8080-8100                                  # 端口范围
python -m src.main --network 10.3.0.0/16 --force
python -m src.main --network 192.168.1.0/24 --output result.csv --format csv
python -m src.main --network 192.168.1.0/24 --lang zh

```

TUI 快捷键：`回车` 勾选网段（可累加多个，☑/☐ 标记）、`s` 把勾选的所有网段合并为
一轮同时扫描、`a` 打开多网段选择器、`e` 导出、`f` 过滤、`q` 退出。
网段输入框支持逗号分隔的多个网段；端口输入框支持多个端口与范围
（如 `22,80,8000-8100`），留空则使用配置的常见端口。
选择超过默认上限的大网段（如 `/16`）时会弹窗确认强制全扫描。

### ⌨️ TUI 快捷键

| 按键 | 作用 |
|------|------|
| `回车` | 勾选 / 取消勾选当前网段（可累加多个） |
| `s` | 同时扫描所有勾选的网段 |
| `a` | 打开多网段选择器（勾选网段，大网段可强制全扫描） |
| `e` | 导出当前结果表 |
| `f` | 过滤结果表 |
| `q` | 退出程序 |

### 🌐 国际化（i18n）

支持**简体中文**与 **English** 两种界面语言。

- **启动时自动识别系统界面语言**
  - Windows：读取 `GetUserDefaultUILanguage` 返回的界面语言；
  - Linux / macOS：依次读取 `LANGUAGE`、`LC_ALL`、`LC_MESSAGES`、`LANG`（兜底使用 `locale`）。
- **手动指定**
  - 环境变量：`LAN_SCANNER_LANG=zh` 或 `LAN_SCANNER_LANG=en`；
  - 配置文件：`config/config.yaml` 中的 `language: auto | zh | en`（`auto` 表示跟随系统）；
  - 命令行参数：`python -m src.main --lang en`。
- **优先级**：环境变量 > 配置 / `--lang` > 系统语言。

实现约定：实现位于 `src/utils/i18n.py`；用户可见文案统一使用成对的
`t('中文', 'English', **kwargs)` 写法；数据层保持稳定的中文值（设备类型、厂商、`未知`、`无` 等），
仅在展示与导出时通过 `localize_value()` 转换，避免影响比较逻辑与既有测试。

### 📁 项目结构

```
lan-scanner/
├── tui.py                      # TUI 入口 / PyInstaller 打包入口
├── build.py                    # 一键打包（PyInstaller onedir，跨平台共用）
├── build_installer.py          # Windows 安装包 + 便携版 zip + 校验和（Inno Setup）
├── build_linux.py              # Linux AppImage + tar.gz + 校验和
├── build_macos.py              # macOS .app + zip + 校验和
├── installer/
│   └── lan-scanner.iss         # Inno Setup 脚本（中 / 英安装向导）
├── assets/
│   ├── lan-scanner.ico         # Windows 应用 / 安装包图标
│   ├── lan-scanner.png         # Linux AppImage / 桌面入口图标
│   └── lan-scanner.icns        # macOS .app 图标
├── requirements.txt            # 依赖清单
├── AGENTS.md                   # Agent 入口：命令、约束与上下文路由
├── README.md                   # 项目说明（中英双语）
├── CHANGELOG.md                # 变更记录
├── LICENSE                     # MIT 许可证
├── config/
│   └── config.yaml             # 扫描、网络、日志、导出与语言配置
├── src/
│   ├── main.py                 # CLI 入口（argparse，含 --lang）
│   ├── tui/                    # Textual 界面（+ Agent.md：线程 / 日志隔离）
│   │   ├── app.py              # Textual App：布局、弹窗、快捷键
│   │   ├── worker.py           # 后台扫描编排 + 阶段文案
│   │   └── log_bridge.py       # 日志面板桥接 + 控制台日志隔离
│   ├── scanner/                # ping / ARP / 端口扫描与总编排（+ Agent.md）
│   ├── analyzer/               # MAC 厂商、设备类型、OS 检测、OUI 数据（+ Agent.md）
│   ├── utils/                  # logger / 网络 / MAC / 配置 / 导出 / i18n / 用户目录（+ Agent.md）
│   │   ├── i18n.py             # 双语文案与系统语言识别
│   │   └── paths.py            # 跨平台用户数据 / 配置目录（只读安装目录适配）
│   ├── alert/                  # 守护模式告警：webhook / email（+ Agent.md）
│   └── database/               # 扫描历史与 diff（标准库 sqlite3，+ Agent.md）
├── tools/
│   ├── audit_oui.py            # 对照 IEEE 注册表审计内置 OUI
│   ├── build_oui_corrections.py# 生成 OUI 修正表
│   ├── benchmark.py            # 性能基准
│   ├── make_icons.py           # 从 .ico 生成 .png / .icns
│   └── check_pyinstaller_hidden_imports.py  # CI：隐藏导入同步检查
├── tests/                      # pytest（TUI 无头测试、日志隔离、i18n、打包与平台解析回归）
├── docs/
│   ├── architecture.md         # 架构说明
│   ├── development.md          # 开发 / 测试 / 打包 / 排障
│   └── agent-guides/           # i18n.md / packaging.md / testing.md / ci-release.md
├── .github/
│   ├── actions/setup-inno-setup/  # CI 中用来自动安装 Inno Setup 的复合 Action
│   └── workflows/              # ci.yml（检查 + 打包）与 release.yml
└── output/                     # 默认导出目录
```

### 🧪 测试

```bash
python -m pytest tests -q
python -m pytest tests/test_i18n.py -v         # i18n 回归
python -m pytest tests/test_tui_logging.py -v  # TUI 日志隔离回归
python tools/check_pyinstaller_hidden_imports.py  # 打包一致性
```

未安装 `textual` 时 TUI 测试会自动跳过。`tests/conftest.py` 将测试默认语言固定为 `zh`，
保证断言稳定；i18n 测试可用 `set_language()` / `reset_language()` 覆盖中英两种语言。
同样的检查也会在 GitHub Actions（`.github/workflows/ci.yml`）中执行。

### 📦 构建各平台安装包

所有平台共用一份 PyInstaller 产物：`python build.py` 生成 `dist/lan-scanner/`（onedir），
再由各平台脚本封装。**PyInstaller 不支持交叉编译，必须在目标系统上构建。**

```bash
# 公共载荷（在目标系统上运行）
python build.py
# Windows → dist/lan-scanner/lan-scanner.exe
# Linux / macOS → dist/lan-scanner/lan-scanner
```

#### Windows 安装包

前置条件：Python 3.12、`pip install -r requirements-dev.txt`（含 PyInstaller），以及
[Inno Setup](https://jrsoftware.org/isinfo.php) 6.5+ / 7。`build_installer.py` 会依次通过
`--iscc` 参数、`INNO_SETUP_DIR` 环境变量、`PATH`、卸载注册表和默认 Program Files 目录
定位 `ISCC.exe`。

```bash
# 生成安装包 + 便携版 zip + 校验和（已有 dist/ 时直接复用）
python build_installer.py --skip-build

# 也可以：exe 不存在时才自动打包，然后生成全部产物
python build_installer.py

# 强制重新打包 exe 后再生成安装包
python build_installer.py --rebuild

# 指定 Inno Setup 位置（例如本仓库开发机上的 D:\Inno Setup 7）
python build_installer.py --skip-build --iscc "D:\Inno Setup 7"
```

| 产物 | 说明 |
|------|------|
| `dist/installer/LAN-Scanner-<版本>-Setup.exe` | Windows 安装包（中 / 英向导） |
| `dist/LAN-Scanner-<版本>-portable.zip` | 免安装便携版 |
| `dist/SHA256SUMS.txt` | 上面两个文件的 SHA-256 校验和 |

版本号读取自 `src/__init__.py`，安装脚本位于 `installer/lan-scanner.iss`。安装向导默认
按当前用户安装（不弹 UAC），可切换为所有用户，并创建开始菜单 / 可选桌面快捷方式。

#### Linux（AppImage + tar.gz）

```bash
# 在 Linux 上运行；缺少 dist/lan-scanner 时自动先执行 build.py
python build_linux.py

# 复用已有产物 / 只生成其中一种格式
python build_linux.py --skip-build
python build_linux.py --skip-build --no-appimage   # 只生成 tar.gz
python build_linux.py --skip-build --no-tarball    # 只生成 AppImage

# 使用本地下载的 appimagetool（默认自动下载到 build/tools/）
python build_linux.py --skip-build --appimagetool ./appimagetool-x86_64.AppImage
```

| 产物 | 说明 |
|------|------|
| `dist/LAN-Scanner-<版本>-linux-<arch>.AppImage` | 自带桌面入口（`Terminal=true`）与图标的 AppImage |
| `dist/LAN-Scanner-<版本>-linux-<arch>.tar.gz` | 免安装目录（`lan-scanner/` + README + LICENSE + `RUNNING.txt`） |
| `dist/SHA256SUMS-linux-<arch>.txt` | SHA-256 校验和 |

首次构建会自动下载 `appimagetool` 到 `build/tools/`；脚本通过
`--appimage-extract-and-run` 运行，无需 FUSE，CI 环境也能直接打包。

#### macOS（`.app`）

```bash
# 在 macOS 上运行；缺少 dist/lan-scanner 时自动先执行 build.py
python build_macos.py

# 复用产物 / 不压缩 / 跳过 ad-hoc 签名
python build_macos.py --skip-build
python build_macos.py --skip-build --no-zip
python build_macos.py --skip-build --no-sign
```

| 产物 | 说明 |
|------|------|
| `dist/LAN Scanner.app` | 应用束；Finder 双击时自动打开 Terminal 运行 TUI |
| `dist/LAN-Scanner-<版本>-macOS-<arch>.zip` | 压缩后的 `.app`（arm64 / x86_64） |
| `dist/SHA256SUMS-macos-<arch>.txt` | SHA-256 校验和 |

应用默认做 ad-hoc 签名（`codesign -s -`），无需开发者证书即可通过结构校验；
若要对外分发，建议使用 Apple Developer ID 签名并公证。图标来自
`assets/lan-scanner.icns`；修改 `.ico` 后可用 `python tools/make_icons.py`
重新生成 PNG / ICNS。

> `lan-scanner.spec` 由 PyInstaller 在 `build.py` 打包时按参数自动生成
> （打包流程不反向读取它）；旧的 `setup.py` 已移除。唯一的 PyInstaller 打包入口是
> `build.py`。

### 🤖 CI 与发布

- **`ci.yml`**：每次 push / PR 运行 ruff 语法检查、PyInstaller 隐藏导入一致性检查，并在
  Windows、Linux、macOS 三个平台运行完整 pytest；push 到 `main` 时额外构建 Windows 安装包、
  Linux AppImage/tar.gz 与 macOS `.app`（arm64 + x86_64），并作为 Actions artifact 上传。
- **`release.yml`**：推送 `v*` 标签时运行，先校验标签与 `src/__init__.py` 版本一致，再跑测试、
  并行构建全平台产物，最后创建 GitHub Release，附带 Windows 安装包 / 便携版、Linux
  AppImage / tar.gz、macOS `.app` zip 以及各平台校验和文件。

发布新版本：

```bash
# 1) 修改 src/__init__.py 的 __version__，同步 README / CHANGELOG
# 2) 提交后打标签并推送
git tag v1.3.0
git push origin v1.3.0
```

### 🛡️ TUI 日志隔离

Textual 使用终端交替屏幕缓冲区，任何直接写 `sys.stdout` 的日志都会覆盖界面。
本项目在 `tui.py` 入口与 `LanScannerApp` 构造阶段关闭**全局控制台日志闸门**，
并用共享控制台流 + `NullHandler` 兜底，保证：

- 配置加载、模块导入、扫描线程、运行期新导入模块的日志都不会写到终端；
- 日志仍会进入 TUI 的「📋 扫描日志」面板；
- `python -m src.main` 的控制台日志行为保持不变。

细节见 [docs/architecture.md](docs/architecture.md) 第 5 节。

### ⚠️ 已知平台差异：macOS 上的回环网段扫描

**`127.0.0.0/8` 在 macOS 上的行为与其他平台不同。** macOS 的 `lo0` 只应答
`127.0.0.1`，该网段内其他地址（例如 `127.0.0.2`）一律返回
**100% packet loss**；Linux 与 Windows 则应答整个 `127.0.0.0/8`。

已在 `macos-15` GitHub runner 上实测确认：

```
/sbin/ping -n -c 1 -W 1000 127.0.0.1   # 1 packets received, 0.0% packet loss  (rc=0)
/sbin/ping -n -c 1 -W 1000 127.0.0.2   # 1 packets transmitted, 0 packets received, 100.0% packet loss  (rc=2)
```

由此带来几点需要注意的事：

- 这是**平台行为，不是 LAN Scanner 的缺陷**，也与权限无关（macOS 的 `/sbin/ping`
  并没有 setuid，`127.0.0.1` 依然可用）。
- 仓库自带的 `config/config.yaml` 默认把 `127.0.0.1` 列入
  `network.exclude_ips`。因此在 macOS 上扫描 `127.0.0.0/30` 得到
  **0 台设备**是正确结果——`127.0.0.1` 被排除，`127.0.0.2` 不可达。
- 在 macOS 上做冒烟测试请用 `--network 127.0.0.1/32`，并配一份
  `network.exclude_ips` 为空的配置。`tests/test_history_alert.py` 的 CLI 契约
  用例就是这么做的。
- 真实局域网扫描（如 `192.168.1.0/24`）不受影响。

### 🧬 更新 MAC 厂商库

内置 OUI 表可能滞后，可直接使用 IEEE 官方数据覆盖：

```bash
# 1) 下载 IEEE MA-L 注册表（oui.csv）
#    https://standards-oui.ieee.org/oui/oui.csv
# 2) 放到 config/mac_vendor.db（或任意路径并用 --oui-csv 审计）
python tools/audit_oui.py --oui-csv config/mac_vendor.db

# 需要更新内置修正表时
python tools/build_oui_corrections.py --oui-csv oui.csv
```

运行时若存在 `config/mac_vendor.db`，其内容优先于内置表。

### 📊 输出示例

```
====================================================================================
🌐 LAN Scanner v1.3.0
   局域网设备探测工具
   支持：设备类型识别 | MAC厂商识别 | 端口扫描 | 跨网段扫描
====================================================================================

📍 本机 IP: 192.168.1.100
🚪 默认网关: 192.168.1.1
📡 扫描网段: 192.168.1.0/24

✅ 发现 4 个活跃设备

==================================================================================
序号   IP地址         MAC地址             厂商       设备类型   主机名    开放端口
----------------------------------------------------------------------------------
1      192.168.1.1    aa:bb:cc:dd:ee:ff   TP-Link    路由器     router    80, 443
2      192.168.1.100  11:22:33:44:55:66   本机       计算机     desktop   22, 80
3      192.168.1.101  77:88:99:aa:bb:cc   Apple      Apple设备  iphone    无
4      192.168.1.102  dd:ee:ff:00:11:22   QEMU/KVM   虚拟机/容器  vm       22
==================================================================================
```

使用 `--lang en` 时，同一轮扫描会输出英文标签与英文设备类型。

### 🛠️ 后续计划

- [x] 操作系统猜测（TTL + 开放端口 + 厂商 → `os_guess`）
- [x] 扫描历史 + diff（SQLite，`--diff`）
- [x] 守护模式变化告警（webhook / email，`--watch`）
- [ ] 设备指纹识别
- [ ] 端口扫描异步化（asyncio）
- [ ] IPv6 扫描

### 📄 许可证

本项目基于 [MIT License](LICENSE) 发布 — Copyright (c) 2026 Yuyuan (Yuyuano)。

### 👥 贡献

欢迎提交 Issue 和 Pull Request！提交 PR 前请先运行 `python -m pytest tests -q` 与
`python tools/check_pyinstaller_hidden_imports.py`，并保持 TUI 日志隔离回归测试为绿；
CI 会执行同样的检查。

### 📧 联系

- 作者：Yuyuan（Yuyuano）
- 仓库：https://github.com/Yuyuano/lan-scanner
- 首次发布：2026-06-16 · v1.1.0：2026-12-02 · v1.1.1：2026-12-06 · v1.1.2：2026-12-07 · v1.2.0：2026-12-23 · v1.3.0：2026-12-29
