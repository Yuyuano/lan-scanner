# CHANGELOG

## v1.2.0 — 2026-12-23 — 多端口与多网段同时扫描

### 新增

- **同时扫描多个指定端口**：`-p/--ports`、TUI 端口输入框与 `NetworkScanner(ports=...)`
  均支持逗号 / 分号 / 空白分隔的多个端口与范围（如 `22,80,443`、`8000-8100`、
  `22 80 8000-8100`），可自由混用。所有 (IP, 端口) 任务进入同一个线程池，
  端口之间是并行扫描的；解析集中在新函数 `parse_port_spec()`（严格，面向用户输入）与
  `sanitize_ports()`（宽松，供扫描器内部复用）。
- **多网段同时扫描**：新入口 `NetworkScanner.scan_networks()` 把多个网段（列表或
  `"192.168.1.0/24,10.0.0.0/24"` 字符串）合并为**一轮**扫描——地址去重后共享同一个
  Ping 批次、同一次 ARP 表读取、同一个端口线程池与一批主机名解析，不再逐段串行等待；
  `scan_all_networks()` 与 `scan_network()` 也改走同一条合并管线。结果新增 `network`
  字段（CLI/表格在多网段时显示「网段」列，TUI 结果表与详情同步展示）。
- **安全上限**：多网段扫描在发任何探测包前检查段数（`MAX_NETWORKS_PER_SCAN=256`）
  与合并地址总量（`MAX_TOTAL_HOSTS_PER_SCAN=262144`，相当于 4 个 /16）；端口任务
  改为生成器按窗口提交，大端口区间（如 1-65535 × 254 台）不会物化上千万任务对象。
- **TUI**：网段列表回车改为「勾选」（可累加多个，☑/☐ 标记），`s` 把勾选的网段合并
  一轮同时扫描；`a` 打开多网段选择器（每段可勾选扫描、大网段可单独强制全扫描）；
  新增端口输入框（留空 = 配置的常见端口）。
- **run.py**：指定网段模式支持逗号分隔多网段与「同时扫描全部网段」选项，新增端口选择步骤。

### 变更

- CLI `--network` 与 `--ports` 接受多个值（`-n a b`、`-n a -n b,c` 均可）。
- `PortScanner.scan_many()` 的进度回调按 (主机数 × 端口数) 上报总任务量。
- `NetworkScanner._build_device()` 产物新增 `network` 键；导出与 TUI 自动带上该列。

### 兼容性

- `scan_network()`、`scan_all_networks()`、`scan_many()`、`parse_ports()` 等旧接口
  行为保持兼容；`tests/test_scanner_pipeline.py` 中原先断言「逐段扫描」的用例已更新为
  「合并一轮」的新语义。

## v1.1.2 — 2026-12-07 — Linux / macOS 适配与安装包

### 新增：Linux 安装包（AppImage + tar.gz）

- 新增 `build_linux.py`：
  - 生成 `dist/LAN-Scanner-<version>-linux-<arch>.AppImage`：AppDir 内含
    `AppRun`、`lan-scanner.desktop`（`Terminal=true`）与 PNG 图标；直接双击
    AppImage（无 TTY）时 `AppRun` 会自动探测终端模拟器；
  - 生成 `dist/LAN-Scanner-<version>-linux-<arch>.tar.gz`：onedir 载荷 +
    README / LICENSE / `RUNNING.txt`；
  - `appimagetool` 自动下载到 `build/tools/`，支持 `--appimagetool` /
    `APPIMAGETOOL` 指定本地文件，并通过 `--appimage-extract-and-run` 在无 FUSE
    环境（CI）中运行；
  - 输出 `SHA256SUMS-linux-<arch>.txt`；架构标识自动归一化为 `x86_64` / `aarch64`。
- 新增 `assets/lan-scanner.png`（AppImage / 桌面入口图标）。

### 新增：macOS `.app`

- 新增 `build_macos.py`：
  - 把 PyInstaller onedir 载荷组装为 `dist/LAN Scanner.app`
    （`Contents/MacOS` 启动器 + `Contents/Resources/lan-scanner/` + `Info.plist`）；
  - TUI 需要终端：Finder 双击时启动器通过 `open -a Terminal` 打开
    `launch.command`，从终端直接执行时复用当前终端；
  - 默认 ad-hoc 签名（`codesign --force --deep --sign -`），可用 `--no-sign` 关闭；
  - 使用 `ditto` 生成 `LAN-Scanner-<version>-macOS-<arch>.zip`，输出
    `SHA256SUMS-macos-<arch>.txt`。
- 新增 `assets/lan-scanner.icns` 与 `tools/make_icons.py`（从 `.ico` 生成 PNG / ICNS）。

### 修复：Linux / macOS 平台能力

- `src/utils/network.py`：
  - 新增 `build_ping_command()` 统一跨平台 ping 参数：Windows `-n/-w`（毫秒）、
    Linux `-W`（秒）、macOS / BSD `-W`（毫秒），并统一加 `-n` 避免 DNS 拖慢扫描；
  - 新增 `which_tool()` 优先使用 `/sbin/ping`、`/usr/sbin/arp`、`/usr/sbin/route`
    等固定路径，适配 AppImage / `.app` 从桌面启动时的精简 `PATH`；
  - `get_gateway()` 支持 macOS `route -n get default`，Linux 在 `ip route` 缺失时
    回退 `route -n` / `netstat -rn`；
  - `get_networks()` / `get_network_interfaces()` 支持 macOS 与 Linux 的
    `ifconfig` 输出（十六进制或点分十进制 netmask），Linux 在无 `ip` 命令时回退
    `ifconfig`；
  - `get_arp_table()` 在 macOS 使用 `arp -an`，Linux 优先 `ip neigh show` 并回退
    `arp -an`。
- `src/scanner/arp_scanner.py`：`refresh_cache()` 按平台选择
  `netsh` / `arp -d -a` / `ip neigh flush all`，并逐个回退。
- 新增 `src/utils/paths.py`：提供 `user_data_dir()`、`user_config_dir()` 与
  `writable_base_dir()`。Linux AppImage 与 macOS `.app` 的安装目录只读，TUI
  相对导出目录改为写入用户数据目录（Linux `~/.local/share/lan-scanner/output`，
  macOS `~/Library/Application Support/LAN Scanner/output`）；Linux/macOS 还会优先
  读取用户配置（`~/.config/lan-scanner/config.yaml` /
  `~/Library/Application Support/LAN Scanner/config.yaml`）。
- `build.py`：改为跨平台脚本（图标仅 Windows、`os.pathsep` 数据分隔符、
  非 Windows 产物名 `lan-scanner`），并补充 `src.utils.paths` 隐藏导入。

### 新增：三平台 CI / Release

- `ci.yml`：测试矩阵扩展为 Windows / Linux / macOS；非 PR 事件分别构建
  Windows 安装包、Linux AppImage/tar.gz、macOS `.app`（arm64 + x86_64）。
- `release.yml`：拆分为 `verify` + 三平台并行构建 + `publish`，Release 附带
  Windows / Linux / macOS 全部产物与按平台拆分的校验和文件。
- 新增 `tests/test_platform.py`：覆盖跨平台 ping 参数、ifconfig / netstat / ARP
  解析、Linux / macOS 打包脚本的纯函数与 `.app` 目录结构。
- `tests/test_packaging.py`：新增三平台图标资源存在性检查。
- 文档：README、`docs/development.md`、`AGENTS.md` 同步更新安装、构建、CI 与
  平台约定（中英双语）。

## v1.1.1 — 2026-12-06 — CI、Windows 安装包与发布流水线

### 新增：GitHub Actions CI

- 新增 `.github/workflows/ci.yml`，push / PR 到 `main` 及手动触发时运行：
  - `lint`：ruff 定向检查（`E9,F63,F7,F82`，拦截语法错误与未定义名称）+
    PyInstaller 隐藏导入一致性检查；
  - `test`：`python -m pytest tests -q`；
  - `package`：非 PR 事件下构建 exe + 安装包，并上传 Actions artifact。
- 新增 `tools/check_pyinstaller_hidden_imports.py`：用 AST 读取 `build.py` 的
  `--hidden-import`，与 `src/` 下全部模块双向核对（缺漏 / 失效都会失败）。
- 新增 `tests/test_packaging.py`：覆盖隐藏导入一致性与安装包四段版本号转换。
- 新增 `requirements-dev.txt`：CI 只安装运行 / 测试 / 打包所需的精简依赖，避免在
  CI 上源码编译 `netifaces` 等非必需包，同时缩短构建时间。

### 新增：Windows 安装包（Inno Setup）

- 新增 `build_installer.py`：
  - 自动定位 `ISCC.exe`（`--iscc` → `INNO_SETUP_DIR` → `PATH` → 注册表 →
    Program Files），本机可直接使用 `D:\Inno Setup 7`；
  - 版本号读取自 `src/__init__.py`，转换为 Windows 版本资源所需的四段数字；
  - 一次生成安装包、便携版 zip 与 `SHA256SUMS.txt`（zip 内含 README 与 LICENSE）；
  - 支持 `--skip-build` / `--rebuild` / `--no-zip` / `--no-checksums` / `--version`。
- 新增 `installer/lan-scanner.iss`：
  - 简体中文 + English 双语安装向导（系统缺少中文语言文件时自动回退英文）；
  - 默认当前用户安装（无需管理员），安装时可选择所有用户；
  - 开始菜单快捷方式、可选桌面图标、卸载入口；
  - 安装目录附带 `README.md` 与 `LICENSE.txt`，并在向导中显示 MIT 许可证；
  - `output\` 目录授予 Users:Modify，所有用户安装后普通用户也能导出报告。
- 新增 `assets/lan-scanner.ico` 雷达风格图标，同时用于 exe、安装程序、快捷方式与
  卸载入口；`build.py` 通过 `--icon` 接入。
- `build.py` 的 `--hidden-import` 补充 `src.main`。

### 新增：Release 流水线

- 新增 `.github/workflows/release.yml`：推送 `v*` 标签时自动：
  1. 校验标签与 `src/__init__.py` 的 `__version__` 一致（不一致直接失败）；
  2. 运行打包一致性与测试；
  3. 构建 exe 与 Inno Setup 安装包；
  4. 创建 GitHub Release，附带安装包、便携版 zip 与 `SHA256SUMS.txt`；
     标签含 `-` 时自动标记为 prerelease。
- 新增 `.github/actions/setup-inno-setup/` 复合 Action，在 CI 上下载并静默安装
  最新版 Inno Setup，导出 `INNO_SETUP_DIR`。

### 修复

- 修复 `src/tui/log_bridge.py` 的静音恢复缺陷：同一个 handler 挂在多个
  `src.*` logger 上时（pytest 9.2 的 `LogCaptureHandler` 即如此），旧实现会
  把哑流当成原始流写回，导致测试读取捕获内容时报 `AttributeError`。现在按
  handler 去重，只记录一次原始流；新增对应回归用例。
- `src/main.py` / `run.py` 的启动横幅改为读取 `src/__init__.py` 的
  `__version__`，发版时不再需要手工同步横幅里的版本号。

### 文档

- `README.md`：新增 CI 徽章与 Releases 链接；安装方式拆分为 Windows 安装包 /
  便携版 / 源码运行；新增「构建 Windows 安装包」「CI 与发布」章节；更新目录结构、
  测试与贡献说明（中英双语同步）。
- `docs/development.md`：扩充打包章节（安装包构建、ISCC 定位顺序、参数、产物、
  静默安装验证、排障表）；新增 CI 与发布流程章节。
- `docs/architecture.md`：更新打包设计，补充 Inno Setup 安装包、CI 与公开测试说明。
- `AGENTS.md`：更新构建命令、架构树、关键文件表与打包/发布约定。
- `CHANGELOG.md`：新增本小节。

### 兼容性

- 运行行为无变化；源码运行、CLI 与 TUI 不受影响。
- 安装包仅支持 64 位 Windows 10 / 11（由 Inno Setup `ArchitecturesAllowed` 限定）。
- 发版前需先修改 `src/__init__.py` 的 `__version__`，再打同名 `v*` 标签。

## v1.1.0 — 2026-12-02 — 中英双语（i18n）+ 项目更名 LAN Scanner

### 新增：中英双语界面（i18n）

- 新增 `src/utils/i18n.py`，集中管理语言状态：
  - 启动时自动识别系统界面语言：Windows 读取 `GetUserDefaultUILanguage`；
    Linux / macOS 读取 `LANGUAGE` / `LC_ALL` / `LC_MESSAGES` / `LANG`；
    均无法识别时默认英文。
  - 用户可见文案统一使用成对写法 `t(zh, en, **kwargs)`。
  - 数据层保持稳定中文值（设备类型 / 厂商 / `未知` / `无`），展示与导出时
    经 `localize_value()` 转换。
- 手动切换语言：
  - 环境变量：`LAN_SCANNER_LANG=zh` / `LAN_SCANNER_LANG=en`；
  - 配置文件：`config/config.yaml` 顶层 `language: auto | zh | en`；
  - 命令行：`python -m src.main --lang en`。
- 优先级：环境变量 > 配置 / `--lang` > 系统界面语言。
- 接入点：TUI 标签/表头/弹窗与阶段文案、CLI 参数帮助与输出、导出报告标题与表头。
- 新增 `tests/test_i18n.py`；`tests/conftest.py` 将测试默认语言固定为 `zh`，
  保证既有断言稳定。

### 更名：产品名统一为 LAN Scanner

- 去掉旧产品名的 “Pro” 后缀，统一为 **LAN Scanner**，覆盖 TUI 标题、CLI 描述、
  控制台输出、导出报告页脚、打包脚本提示与全部文档。
- 仓库地址：<https://github.com/Yuyuano/lan-scanner>。

### 新增：MIT LICENSE

- 新增标准 MIT 许可证全文，`Copyright (c) 2026 Yuyuan (Yuyuano)`。
- README 增加 MIT 徽章与 License 章节。

### 文档

- `README.md` 重写为中英双语：英文在前、简体中文在后，顶部提供语言跳转；
  新增国际化章节，更新功能表、运行方式、快捷键、目录结构、测试、打包、
  TUI 日志隔离、OUI 更新、输出示例与后续计划。
- `AGENTS.md`：改名；新增 `src/utils/i18n.py` 架构条目与 i18n 编码约定
  （`t()` 成对文案、`localize_value()` 边界、禁止模块内自建语言判断）；
  测试章节加入 `pytest tests/test_i18n.py -v`，并补充 `--lang` 说明。
- `docs/architecture.md`：新增第 7 节「国际化（i18n）」设计（语言解析优先级、
  文案层、数据层边界、TUI/CLI/导出三处接入），原打包/测试章节顺延。
- `docs/development.md`：新增「界面语言（i18n）：切换、测试与排障」章节，
  含乱码与语言未切换的排查表。
- `IMPROVEMENTS.md`：仅更新产品名，内容不变。

### 兼容性

- `config/config.yaml` 新增顶层 `language`（默认 `auto`，跟随系统）。
- CLI 新增 `--lang {auto,zh,en}`；未指定时行为与 1.0.0 一致（中文系统仍显示中文）。
- 数据层字段取值不变，导出字段名不变；英文模式下仅展示文本被翻译。

## 2026-12-02 — TUI 后台日志隔离修复 + 项目整理

### 修复：TUI 扫描时后台日志突破界面

**现象**：在 TUI（`python tui.py` / `dist/lan-scanner/lan-scanner.exe`）中扫描局域网时，
控制台原始日志仍会写到终端，覆盖 Textual 全屏界面；启动阶段也会先漏出
「配置文件加载成功」等日志行。

**根因**：旧实现只在 `LanScannerApp.on_mount` 里枚举**当时已存在**的 logger，
摘掉其 `StreamHandler`。该方案存在多个缺口：

1. `LanScannerApp.__init__` 加载配置发生在 mount 之前，日志直接写到终端；
2. TUI 运行期间才首次导入的模块会通过 `setup_logger` 新建控制台 handler，
   再次绕过静音；
3. 静音后无 handler 的第三方 logger 会走 `logging.lastResort` 写 stderr。

**修复**（控制台日志闸门）：

- `src/utils/logger.py`：所有 `setup_logger` 创建的 handler 共用同一个
  `ConsoleStream`；新增 `set_console_enabled()` / `is_console_enabled()`。
  闸门关闭后，**已存在与之后新建**的控制台 handler 全部静音。
- `tui.py`：在导入/构造 App 之前关闭闸门，退出后恢复 —— 覆盖配置加载和
  模块导入阶段。
- `src/tui/app.py`：
  - `__init__` 中先静音再加载配置；
  - 日志桥接改为线程感知（UI 线程直接写 RichLog，扫描线程走
    `call_from_thread`），导出等 UI 线程日志不再丢失；
  - 每次扫描前 `ensure_tui_log_handler()`，覆盖运行期新出现的 logger。
- `src/tui/log_bridge.py`：
  - 静音改为引用计数 + 共享闸门 + 交换哑流，保留 handler（不再摘除）；
  - `logging.lastResort` 临时替换为 `NullHandler`，避免 stderr 原始输出；
  - 桥接 handler 动态挂到所有 `src.*` logger。

### 修复：`build.py` 在中文 Windows 控制台崩溃

`print` 输出 emoji 时 GBK 编码报 `UnicodeEncodeError`，导致打包直接失败。
现在启动时强制 stdout/stderr 使用 UTF-8（`errors='replace'`）。

### 新增测试

- `tests/test_tui_logging.py`：闸门对新旧 logger 生效、handler 保留但无输出、
  `lastResort` 禁用、嵌套静音恢复、**真实 App 扫描期间对终端零写入**。
- 测试总数：104 → 108，全部通过。

### 文档与整理

- 新增 `docs/architecture.md`、`docs/development.md`（架构、TUI 日志隔离设计、
  开发/测试/打包/排障）。
- 重写 `README.md`：TUI 主入口、实际目录结构、依赖说明、打包方式、日志说明。
- 更新 `AGENTS.md`：日志隔离约束、动态桥接、build 编码、新增测试与文档。
- 新增 `.gitignore`、本 `CHANGELOG.md`。
- 按用户确认，清理旧草稿 / 旧发布包 / 失效元数据 / 构建缓存：
  `1.py`、`chat_export_20260616_181201.md`、`dist/lan-scanner.zip`、
  `setup.py`、`build/`、`__pycache__/`、`.pytest_cache/` 与 `output/` 下
  2026-11-24 的旧示例；`lan-scanner.spec` 保留（每次打包自动生成）。

### 验证

- `pytest tests -q` → 108 passed；
- `python -m compileall -q src tools tests` 通过；
- `python -m src.main --network 127.0.0.1/32 --no-ports --no-hostname` 正常；
- 真实 ConPTY 控制台下运行源码 TUI 与重新打包的 exe，分别执行
  `/24` 扫描与强制 `/16` 扫描：终端原始字节流中控制台格式日志为 **0 行**，
  扫描日志正常显示在 TUI 日志面板。
