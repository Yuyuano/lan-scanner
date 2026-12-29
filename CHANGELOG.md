# CHANGELOG

## Unreleased — 仓库卫生清理与架构梳理

本批不引入新功能，只做仓库卫生、文档订正与死代码移除。**版本号尚未变更**；
发布前需按 AGENTS.md 的约定同步 `src/__init__.py` 的 `__version__` 与 `vX.Y.Z` 标签。

### 移除

- **删除 `run.py`（468 行）**：v1.3.0 已标记弃用并承诺"下个版本移除"，本次兑现。
  它是第三份重复实现（`print_results` / `describe_network` / `is_large_network`），
  不读 `config.yaml`、不支持 `--lang`、缺 Markdown 导出，还越界访问了
  `NetworkScanner._display_width` 这一私有成员。入口收敛为 `tui.py` 与 `src/main.py`。
- **删除预留的 SQLAlchemy ORM 层**：`src/database/db_manager.py` + `models.py`（664 行）。
  它从未接入主流程，`sqlalchemy` 也早已不在 `requirements*.txt` 里——干净环境下
  这两个模块根本无法 import。`src/database/` 现在只剩 `history.py`（标准库 `sqlite3`）。
- **删除 `ARPScanner.get_arp_stats()`**（零调用；v1.3.0 的条目已宣称删除）。

### 变更

- `src/main.py` 改用相对导入（`from .database.history import ...`）——此前 6 处绝对导入
  违反 AGENTS.md "src/ 内用相对导入" 的约定。
- `build.py` 去掉 `src.database.db_manager` / `src.database.models` 两条
  `--exclude-module`；`sqlalchemy` / `alembic` 保留为防呆排除。
- `tools/check_pyinstaller_hidden_imports.py` 移除 `EXCLUDED_PREFIXES` 排除清单
  （已无需要排除的 `src.*` 模块）。

### 文档

- **`REVIEW.md` → `docs/review-2026-12-29.md`**：该审计计划已由 v1.3.0 全部落地，
  归档为历史记录并补上落地对照表；代码、测试、CI 中的 14 处引用同步更新。
- **`docs/architecture.md` 订正**：补上此前遗漏的 `src/alert/`、`src/utils/paths.py`、
  `src/database/history.py`；修正"database 是未使用的 SQLAlchemy 预留层"这一错误描述；
  补齐历史 / diff / 告警三条支线的数据流与覆盖率门槛。
- **新增 `docs/architecture-review.md`**：分层、依赖关系、耦合热点与分级问题清单。
- `README.md`（中英双语）、`docs/development.md`、`AGENTS.md`、`src/database/Agent.md`、
  `src/scanner/Agent.md`、`src/utils/logger.py` 注释同步订正。

### 修复：macOS 上的 CLI 契约测试误报

`tests/test_history_alert.py` 的 `test_ndjson_one_object_per_line` 与
`test_json_stdout_is_pure_json` 此前用 `127.0.0.0/30` 做冒烟网段，在 macOS 上
必定失败（v1.3.0 起 CI 一直红）。

根因是**平台差异，不是产品缺陷**，已在 `macos-15` runner 上实测确认：

- macOS 的 `/sbin/ping` **没有 setuid**，但 `ping 127.0.0.1` 正常返回（rc=0），
  因此与权限无关；
- macOS 的 `lo0` **只应答 `127.0.0.1`**，`127.0.0.2` 返回
  `100.0% packet loss`（rc=2）；Linux / Windows 应答整个 `127.0.0.0/8`；
- `127.0.0.0/30` 的主机是 `127.0.0.1` 与 `127.0.0.2`，而默认配置把
  `127.0.0.1` 列入 `network.exclude_ips`，于是 macOS 上只剩不可达的
  `127.0.0.2` → 扫出 0 台设备 → 断言失败。

修复：两个用例改用 `127.0.0.1/32`，并传入一份 `network.exclude_ips` 为空的
临时配置，使冒烟结果与平台无关。README（中英双语）与
`docs/development.md` 排障表已记录该平台差异。

### 工作区清理

- 删除 `build/`（43M）、`dist/`（140M，含 v1.1.1 旧产物）、各处 `__pycache__`、
  `.mypy_cache/` / `.pytest_cache/` / `.ruff_cache/`、`.coverage`、`output/` 旧导出，
  约释放 183M。以上均未被 Git 跟踪：当前版本产物可由 `python build.py` 重建；
  被删的 v1.1.1 便携版与安装包在 GitHub Release `v1.1.1` 上仍有备份，
  也可从 `git tag v1.1.1` 还原源码重新打包。
- **新增 `.gitattributes`**：显式锁定行尾约定（`* text=auto`，二进制资源标 `binary`）。
  此前工作区行尾混杂（58 个 CRLF / 31 个 LF），现已统一为 CRLF 检出约定；
  Git 侧仍以 LF 存储，不产生任何 diff 噪音。

## v1.3.0 — 2026-12-29 — 可取消扫描、CLI 契约、扫描历史与告警

本版按 `docs/review-2026-12-29.md` 的 P0 → P1 → P3-1 → P2-1 → P3-2 → P3-3 → P2-2 顺序落地。

### 新增

- **CLI 结构化输出与语义化退出码**：`--json`（stdout 纯 JSON，可直接 `| jq`）、
  `--ndjson`（每台设备一行）、`--version`。退出码约定：`0` 有设备 / `1` 无设备 /
  `2` 参数错误 / `3` 运行期错误。日志改走 stderr，不再污染 JSON。
- **`tui.py` argv 分发**：同一个可执行文件按参数进入 TUI 或 CLI，
  冻结产物首次具备 CLI 出口（此前 `--hidden-import src.main` 打进包也无入口）。
- **扫描历史（SQLite）+ `--diff`**：新增 `src/database/history.py`（仅用标准库
  `sqlite3`）。`scan_run` / `device_observation` 两张表；`--diff [last|scan_id]`
  输出新增 / 下线 / 端口变化，`--json` 下带 `diff` 字段。设备身份以 MAC 优先、
  IP 兜底，DHCP 换 IP 不会被误判为"下线 + 新上线"。`--no-history` 可关闭落库。
- **告警通知（`--watch` 定时守护）**：新增 `src/alert/`，支持 webhook（POST JSON，
  超时 + 失败重试 1 次）与 email（`SMTP` / `SMTP_SSL`）。webhook **强制 https**
  （仅 `--allow-http` 可放行本地调试），证书校验不可关闭，日志对 URL 做脱敏。
  `--watch N` 循环扫描并只对变化发通知，`--once` 单轮退出。
- **`--exclude_ips` 生效**：`network.exclude_ips` 支持单 IP 与 CIDR，真正跳过目标。
- **`advanced.os_detection`**：接入现成的 `OSDetector`，结果新增 `os_guess` 字段。
- **`advanced.use_arp`**：可关闭 ARP 表读取。
- **TUI 停止按钮**：`⏹ 停止` 按钮与 `x` 快捷键；`q` 在扫描中会先请求停止。
- **`constraints.txt`**：把验证过的依赖版本钉死，CI 统一 `-c constraints.txt`。

### 变更（稳定性和安全）

- **扫描可取消**：`ping_batch` / `scan_many` / `scan_hosts` / `scan_networks` 新增
  `cancel_event`。线程池由 `with`（等价 `shutdown(wait=True)`）改为
  `shutdown(wait=False, cancel_futures=True)` —— 这是"关不掉"的根因。
- **Ping 批量改为窗口化提交**：/16 强制扫描不再一次性创建 6.5 万个 Future。
- **进度回调异常不再中断扫描**：`progress(...)` 全部包上保护；TUI 进度改
  `post_message` 异步投递，不再用 `call_from_thread` 同步阻塞扫描线程。
- **主机名解析**：整体超时后置位内部停止事件，worker 立即退出，不再累积僵尸线程；
  并发由固定 32 改为 `min(64, 存活数)`，且阶段进度实时更新。
- **端口扫描熔断**：同一主机连续 6 个端口静默超时即放弃其余端口。
- **Windows 命令改用绝对路径**：`ping` / `arp` / `netstat` / `ipconfig` / `tracert` /
  `netsh` 统一从 `%SystemRoot%\System32` 解析，消除 CWD 劫持（CWE-426）。
- **CSV 公式注入**：判断前先 `lstrip()`（`' =cmd'` 不再绕过），并补上 `|` / `\n`。
- **TUI 导出目录校验**：绝对路径必须落在可写基准目录或用户数据目录内，越界回退。
  CLI 的 `-o` 同步放宽为"项目目录或用户数据目录"，与 TUI 一致。
- **TUI 富文本注入**：主机名等动态内容统一走 `rich.text.Text`，
  `PC-[red]evil` 不再被吞字，`[link=...]` 不再变成可点击链接。
- **TUI 初始化异常**：`collect_environment()` 失败时显示可读错误，不再永久停在
  "初始化中…"；网关为空时显示「未知」。
- **日志轮转**：`FileHandler` → `RotatingFileHandler`，`logging.max_size` /
  `backup_count` 真正生效；非 Windows 下日志文件权限收紧为 `0o600`。
- **配置安全**：配置文件读入上限 1MB（YAML 锚点膨胀兜底）；`logging` 与
  `network.exclude_ips` 做类型/范围校验。
- **语言识别**：Windows 也先读 `LC_ALL` / `LC_MESSAGES` / `LANG` / `LANGUAGE`；
  `--lang auto` 显式跟随系统，不再被 `config.yaml` 覆盖。
- **过滤输入防抖 150ms**：上千主机时不再每敲一键重建整张表。
- **`scan_network(end=...)` 含端点**：修正 `range(start, end)` 漏掉最后一个地址。
- **`get_networks` 加锁**：初始化线程与手动刷新不再各跑一次 `ipconfig`。
- **`_merge_hosts`**：直接产出 `IPv4Address` 排序，省掉大量中间字符串。
- **`get_service_name` 不再本地化**：本地化只发生在展示/导出边界。

### 移除 / 弃用

- **删除 8 处零调用死代码**（"要么接进主流程，要么删"）：
  `DeviceAnalyzer.get_device_info` / `_identify_services` / `_guess_os` /
  `classify_devices` / `get_statistics`、`ARPScanner.get_arp_stats`、
  `network.get_network_interfaces` 及其两个私有解析器。`OSDetector` 则相反——
  接进 `_build_device` 产出 `os_guess`。
- **`IMPROVEMENTS.md` 合并进 CHANGELOG 后删除**（README 与 development.md 的引用一并清理）。
- **`ARPScanner.refresh_cache()` 默认不再清空系统邻居表**：`netsh ... delete
  arpcache` / `ip neigh flush all` / `arp -d -a` 是系统级破坏性操作，改为必须
  显式 `allow_system_flush=True` 才执行（当前无任何自动调用点）。
- **`config.yaml` 十个无消费点的键已删除**（不留"调了没反应"）：
  `scanner.scan_interval`、`network.auto_discover`、`network.scan_bridges`、
  `export.auto_export`、`advanced.use_snmp`、`advanced.snmp_community`、
  `advanced.fingerprinting`。`logging.max_size` / `backup_count` 由本轮实现接管。
- **`requirements.txt` 从 20 个包收敛到 2 个**（`pyyaml`、`textual`）：其余 18 个
  （nmap / scapy / pandas / matplotlib / plotly / redis / alembic / click / rich /
  loguru / pydantic / dotenv 等）全库零引用。
- **打包不再内联 SQLAlchemy**：`src.database.db_manager` / `models` 改为
  `--exclude-module`，每平台少背约 30MB。`src/database/` 目录本身保留。
  `tools/check_pyinstaller_hidden_imports.py` 增加 `EXCLUDED_PREFIXES` 排除清单。
- **`build.py` 缺 PyInstaller 时不再自动 `pip install`**：直接报错并提示用
  `-c constraints.txt` 安装固定版本（旧行为不锁版本，产物不可复现）。
- **安装包不再给 `{app}\output` 授 `users-modify`**：Program Files 下的全用户可写
  目录等于允许任意本地用户投放可执行文件；导出改落 `%APPDATA%\LAN Scanner\output`。
- **`run.py` 标记弃用**：启动打印迁移提示，下个版本移除。补齐 `_safe_text`
  （CWE-117，与 CLI/TUI 表格一致）。
- **新增 `tools/buildlib.py`**：收拢 4 份 `_force_utf8_console`、3 份
  `write_checksums`（统一分块读取，修掉 Linux/macOS 一次读整个 AppImage 的问题）、
  `read_version` / `ensure_payload` / `detect_arch`。
- **appimagetool 下载改为校验后执行**（供应链）：先落临时文件，校验通过才改名 +
  加执行位；`APPIMAGETOOL_SHA256` 设置时强校验，不匹配直接删除并拒绝执行；
  未设置时打印实际哈希供 CI 固定。
- **Windows 安装包支持 Authenticode 签名**：`build_installer.py` 新增
  `--sign <pfx>` / `--sign-password` / `--timestamp-url`（或 `SIGN_PFX` /
  `SIGN_PFX_PASSWORD` / `SIGNTOOL` 环境变量），同时签名主程序 exe 与安装包，
  并在生成 SHA256SUMS **之前**完成——只签安装包的话装完后运行的 exe 仍会被拦。
- **macOS 签名改用 hardened runtime**：`MACOS_SIGN_IDENTITY` 存在时用
  `--options runtime` 逐层签名（内层 → 启动器 → bundle），可直接
  `notarytool submit` 公证；去掉已被 Apple 废弃的 `--deep`。
- **`banner_grab()` 接入主流程**（`advanced.banner_grab`，默认关闭）：只对 HTTP
  类端口发探测，IP 过 `validate_ipv4()`、限制端口白名单，响应取 `Server:` 头
  并清控制字符 + 截断 60 字符。结果新增 `banner` 字段。

### 测试与 CI

- 新增 `tests/test_cancellation.py`、`tests/test_tui_cancel.py`、
  `tests/test_diff_ui.py`、`tests/test_history_alert.py`、`tests/test_utils_gaps.py`、
  `tests/test_banner_os.py`、`tests/test_ping_native.py`、`tests/test_signing.py`；
  用例数 166 → 422。
- 修掉 GBK 控制台下的 `UnicodeDecodeError`（`test_platform.py` 显式指定编码），
  不再依赖 `PYTHONUTF8=1` 掩盖。
- CI：ruff 在 `src/` 与 `tui.py` 上扩展为 `E9,F63,F7,F82,F,I`；
  新增 mypy 类型检查步骤；新增覆盖率门槛 `--cov-fail-under=58`（基线 61%）；
  三个 package job 均新增产物冒烟（`--version` + `--json` 解析）。
- 补齐 REVIEW 列出的测试空白：`export.to_json`、`config` 的容错/夹取/合并、
  `paths` 的 Windows 分支、`_decode_output` 的 GBK 回退、`get_arp_table` 回退链。

### 工程化：静态审查工具

- **新增 `mypy.ini` + `tools/check_types.py`**：渐进式类型检查。只对已完成注解的
  核心模块开 `strict`（`utils/mac.py`、`utils/paths.py`、`utils/i18n.py`、
  `database/history.py`、`alert/notifier.py`），当前 **0 错误**；其余模块
  通过 `follow_imports = silent` 暂不纳入，可逐个迁移。
  注：`mypy.ini` 必须保持 **纯 ASCII**，mypy 用平台默认编码解析它（GBK 控制台下
  中文注释会直接崩溃）。
- **新增 `tools/check_all.py`**：一键跑 ruff → ruff-strict → mypy → hidden-import
  同步 → 测试，结尾打印汇总；支持 `--skip-tests` / `--only <ruff|mypy|imports|tests>`。
- ruff 分级：全库仍只查致命错误；`src/` 与入口脚本额外查 pyflakes 全量 + import
  排序（`E9,F63,F7,F82,F,I`）。`E501` 行宽与 `W29x` 空白仍不纳入——一次性放开会
  炸出约 260 条历史噪声。
- `requirements-dev.txt` / `constraints.txt` 增加 `mypy`（钉死 `2.5.0`）。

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
