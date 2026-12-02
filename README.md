# 🔍 LAN Scanner

[English](#english) | [简体中文](#简体中文)

![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)
![Python](https://img.shields.io/badge/python-3.12-blue.svg)
![Platform](https://img.shields.io/badge/platform-Windows%20%7C%20Linux%20%7C%20macOS-lightgrey)

**v1.1.0** · [GitHub](https://github.com/Yuyuano/lan-scanner) · [CHANGELOG](CHANGELOG.md) · [MIT License](LICENSE)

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
| Port scan | ✅ | 40+ common ports, batched through one shared thread pool (`scan_many`) |
| Multi-subnet scan | ✅ | Auto-discovers all local subnets; large subnets require confirmation before a forced full scan |
| Reports | ✅ | CSV / JSON / HTML / Markdown, escaped against injection |
| Internationalization | ✅ | Auto-detects the system UI language; override via env / config / CLI |
| One-command build | ✅ | `python build.py` → `dist/lan-scanner/lan-scanner.exe` (onedir) |

### 🖥️ Install & Run

```bash
# 1) Clone the repository
git clone https://github.com/Yuyuano/lan-scanner.git
cd lan-scanner

# 2) Install dependencies
#    TUI/CLI really need pyyaml + textual; sqlalchemy is only for the reserved database/ layer
pip install -r requirements.txt

# 3) Main entry: full-screen TUI
python tui.py

# 4) Scriptable CLI (no prompts)
python -m src.main --network 192.168.1.0/24
python -m src.main --network 10.3.0.0/16 --force
python -m src.main --network 192.168.1.0/24 --output result.csv --format csv
python -m src.main --network 192.168.1.0/24 --lang en

# 5) Legacy prompt-driven entry (source-run fallback)
python run.py
```

TUI shortcuts: `s` scan the selected subnet, `a` scan all subnets, `e` export, `f` filter, `q` quit.
Selecting a subnet larger than the default host cap (e.g. `/16`) opens a confirmation modal
before the forced full scan.

### ⌨️ TUI shortcuts

| Key | Action |
|-----|--------|
| `s` | Scan the selected subnet |
| `a` | Scan all discovered subnets |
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
├── run.py                      # legacy interactive entry (source-run fallback)
├── build.py                    # one-command packaging (PyInstaller onedir)
├── requirements.txt            # dependency list
├── AGENTS.md                   # architecture, conventions, dev guide (authoritative)
├── README.md                   # this document (bilingual)
├── CHANGELOG.md                # change history
├── IMPROVEMENTS.md             # historical performance / security / MAC improvements
├── LICENSE                     # MIT
├── config/
│   └── config.yaml             # scanner, network, logging, export and language settings
├── src/
│   ├── main.py                 # CLI entry (argparse, --lang)
│   ├── tui/
│   │   ├── app.py              # Textual App: layout, modals, key bindings
│   │   ├── worker.py           # background scan orchestration + phase labels
│   │   └── log_bridge.py       # RichLog bridge + console log isolation
│   ├── scanner/                # ping / ARP / port scanners + orchestration
│   ├── analyzer/               # MAC vendor, device type, OS detection, OUI data
│   ├── utils/                  # logger / network / mac / config / export / i18n
│   │   └── i18n.py             # bilingual strings + system-language detection
│   └── database/               # reserved SQLAlchemy persistence layer (not wired yet)
├── tools/
│   ├── audit_oui.py            # audit built-in OUI data against the IEEE registry
│   ├── build_oui_corrections.py# regenerate the OUI correction table
│   └── benchmark.py            # performance benchmark
├── tests/                      # pytest (headless TUI, log isolation, i18n)
├── docs/
│   ├── architecture.md         # architecture & design notes
│   └── development.md          # dev / test / build / troubleshooting
└── output/                     # default export directory
```

### 🧪 Tests

```bash
pytest tests -q
pytest tests/test_i18n.py -v         # i18n regression
pytest tests/test_tui_logging.py -v  # TUI log isolation regression
```

TUI tests auto-skip when `textual` is not installed. `tests/conftest.py` pins the test language
to `zh` so assertions stay deterministic; use `set_language()` / `reset_language()` in i18n tests
to exercise both languages.

### 📦 Build a standalone exe

```bash
pip install pyinstaller
python build.py
# → dist/lan-scanner/lan-scanner.exe
```

> `lan-scanner.spec` is generated automatically by PyInstaller on every `build.py` run
> (the build never reads it back); the old `setup.py` was removed. `build.py` is the only
> supported packaging path.

### 🛡️ TUI log isolation

Textual uses the terminal's alternate screen buffer, so any log written directly to `sys.stdout`
would paint over the UI. LAN Scanner closes a **global console log gate** in `tui.py` and inside
`LanScannerApp.__init__`, backed by a shared console stream plus a `NullHandler` fallback, which
guarantees:

- logs from config loading, module imports, scan threads and modules imported at runtime never
  reach the terminal;
- logs still show up in the TUI "📋 扫描日志 / Scan log" pane;
- console logging for `python -m src.main` and `run.py` is unchanged.

See section 5 of [docs/architecture.md](docs/architecture.md).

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
🌐 LAN Scanner v1.1.0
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

- [ ] Device fingerprinting / improved OS detection
- [ ] Scan history (wire up the reserved `src/database/`)
- [ ] Async port scanning (`asyncio`)
- [ ] IPv6 scanning
- [ ] Traffic monitoring & alerts

### 📄 License

Released under the [MIT License](LICENSE) — Copyright (c) 2026 Yuyuan (Yuyuano).

### 👥 Contributing

Issues and pull requests are welcome. Please run `pytest tests -q` before opening a PR and keep
the TUI log-isolation regression green.

### 📧 Contact

- Author: 小特 (Yuyuan / Yuyuano)
- Repository: https://github.com/Yuyuano/lan-scanner
- First release: 2026-06-16 · v1.1.0: 2026-12-02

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
| 端口扫描 | ✅ | 检测 40+ 常见端口，单一共享线程池批量并发（`scan_many`） |
| 跨网段扫描 | ✅ | 自动发现所有本地网段；大网段确认后强制全扫描 |
| 报告生成 | ✅ | CSV / JSON / HTML / Markdown，已做转义防注入 |
| 国际化（i18n） | ✅ | 自动识别系统界面语言，支持环境变量 / 配置 / CLI 切换 |
| 一键打包 | ✅ | `python build.py` → `dist/lan-scanner/lan-scanner.exe`（onedir） |

### 🖥️ 安装与运行

```bash
# 1) 克隆仓库
git clone https://github.com/Yuyuano/lan-scanner.git
cd lan-scanner

# 2) 安装依赖（TUI/CLI 实际只需 pyyaml、textual；database 预留模块需要 sqlalchemy）
pip install -r requirements.txt

# 3) 主入口：全屏 TUI
python tui.py

# 4) 命令行（无交互，适合脚本 / 自动化）
python -m src.main --network 192.168.1.0/24
python -m src.main --network 10.3.0.0/16 --force
python -m src.main --network 192.168.1.0/24 --output result.csv --format csv
python -m src.main --network 192.168.1.0/24 --lang zh

# 5) 旧版提示符交互（源码运行兜底）
python run.py
```

TUI 快捷键：`s` 扫描选中网段、`a` 扫描全部网段、`e` 导出、`f` 过滤、`q` 退出。
选择超过默认上限的大网段（如 `/16`）时会弹窗确认强制全扫描。

### ⌨️ TUI 快捷键

| 按键 | 作用 |
|------|------|
| `s` | 扫描当前选中的网段 |
| `a` | 扫描全部已发现的网段 |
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
├── run.py                      # 旧版交互式入口（源码运行兜底）
├── build.py                    # 一键打包（PyInstaller onedir）
├── requirements.txt            # 依赖清单
├── AGENTS.md                   # 架构、约定与开发指引（权威）
├── README.md                   # 项目说明（中英双语）
├── CHANGELOG.md                # 变更记录
├── IMPROVEMENTS.md             # 历史改进说明（性能 / 安全 / MAC 匹配）
├── LICENSE                     # MIT 许可证
├── config/
│   └── config.yaml             # 扫描、网络、日志、导出与语言配置
├── src/
│   ├── main.py                 # CLI 入口（argparse，含 --lang）
│   ├── tui/
│   │   ├── app.py              # Textual App：布局、弹窗、快捷键
│   │   ├── worker.py           # 后台扫描编排 + 阶段文案
│   │   └── log_bridge.py       # 日志面板桥接 + 控制台日志隔离
│   ├── scanner/                # ping / ARP / 端口扫描与总编排
│   ├── analyzer/               # MAC 厂商、设备类型、OS 检测、OUI 数据
│   ├── utils/                  # logger / 网络 / MAC / 配置 / 导出 / i18n
│   │   └── i18n.py             # 双语文案与系统语言识别
│   └── database/               # 预留 SQLAlchemy 持久化层（暂未接入）
├── tools/
│   ├── audit_oui.py            # 对照 IEEE 注册表审计内置 OUI
│   ├── build_oui_corrections.py# 生成 OUI 修正表
│   └── benchmark.py            # 性能基准
├── tests/                      # pytest（TUI 无头测试、日志隔离、i18n 回归）
├── docs/
│   ├── architecture.md         # 架构说明
│   └── development.md          # 开发 / 测试 / 打包 / 排障
└── output/                     # 默认导出目录
```

### 🧪 测试

```bash
pytest tests -q
pytest tests/test_i18n.py -v         # i18n 回归
pytest tests/test_tui_logging.py -v  # TUI 日志隔离回归
```

未安装 `textual` 时 TUI 测试会自动跳过。`tests/conftest.py` 将测试默认语言固定为 `zh`，
保证断言稳定；i18n 测试可用 `set_language()` / `reset_language()` 覆盖中英两种语言。

### 📦 打包为 exe

```bash
pip install pyinstaller
python build.py
# 产物: dist/lan-scanner/lan-scanner.exe
```

> `lan-scanner.spec` 由 PyInstaller 在 `build.py` 打包时按参数自动生成
> （打包流程不反向读取它）；旧的 `setup.py` 已移除。唯一打包路径是 `build.py`。

### 🛡️ TUI 日志隔离

Textual 使用终端交替屏幕缓冲区，任何直接写 `sys.stdout` 的日志都会覆盖界面。
本项目在 `tui.py` 入口与 `LanScannerApp` 构造阶段关闭**全局控制台日志闸门**，
并用共享控制台流 + `NullHandler` 兜底，保证：

- 配置加载、模块导入、扫描线程、运行期新导入模块的日志都不会写到终端；
- 日志仍会进入 TUI 的「📋 扫描日志」面板；
- `python -m src.main` / `run.py` 的控制台日志行为保持不变。

细节见 [docs/architecture.md](docs/architecture.md) 第 5 节。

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
🌐 LAN Scanner v1.1.0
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

- [ ] 设备指纹 / 操作系统识别增强
- [ ] 历史记录（接入预留的 `src/database/`）
- [ ] 端口扫描异步化（asyncio）
- [ ] IPv6 扫描
- [ ] 流量监控与告警

### 📄 许可证

本项目基于 [MIT License](LICENSE) 发布 — Copyright (c) 2026 Yuyuan (Yuyuano)。

### 👥 贡献

欢迎提交 Issue 和 Pull Request！提交 PR 前请先运行 `pytest tests -q`，
并保持 TUI 日志隔离回归测试为绿。

### 📧 联系

- 作者：小特（Yuyuan / Yuyuano）
- 仓库：https://github.com/Yuyuano/lan-scanner
- 首次发布：2026-06-16 · v1.1.0：2026-12-02
