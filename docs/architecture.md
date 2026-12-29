# 架构说明

本文描述 LAN Scanner 当前的实际结构。约定入口见 `AGENTS.md`，各模块细则见对应的
`Agent.md` 与 `docs/agent-guides/`；分层评估、耦合热点与后续建议见
[`docs/architecture-review.md`](architecture-review.md)。

## 1. 入口

| 入口 | 用途 |
|------|------|
| `tui.py` | 统一入口：按 argv 分发到 TUI（Textual 全屏）或 CLI（`src.main`）；同时是 PyInstaller 打包入口 |
| `src/main.py` | 纯命令行入口：argparse，无交互提示；被 `tui.py` 与 `python -m src.main` 复用 |

两个入口共享 `src/` 下的扫描、分析、导出、历史与告警模块，不做逻辑复制。
历史版本的 `run.py` 交互式提示入口（第三份重复实现）已在仓库清理中移除。

`src/main.py` 的退出码语义：`0` 扫描完成且发现设备 / `1` 扫描完成但无设备 /
`2` 参数错误 / `3` 运行期错误。

CLI 参数一览：`--network/-n`、`--ports/-p`、`--workers/-w`、`--timeout/-t`、
`--output/-o`、`--format/-f`、`--json`、`--ndjson`、`--version`、`--verbose/-v`、
`--config/-c`、`--lang`、`--force`、`--no-ports`、`--no-hostname`、`--no-history`、
`--diff [last|scan_id]`、`--watch <秒>`、`--once`、`--allow-http`。

## 2. 模块划分

```
src/
├── main.py                 # CLI 参数解析、流程编排、结果输出、历史与 diff
├── tui/
│   ├── app.py              # Textual App：布局、弹窗、快捷键、结果表、导出
│   ├── worker.py           # 后台线程编排：环境信息、扫描、阶段文案
│   └── log_bridge.py       # logging → RichLog 桥接 + 控制台日志隔离
├── scanner/
│   ├── network_scanner.py  # 五阶段扫描编排（ping → ARP → 端口 → 主机名 → 分析），支持多网段合并扫描
│   ├── ping_scanner.py     # 原生 ICMP（Windows iphlpapi），失败回退 ping 子进程
│   ├── port_scanner.py     # TCP connect_ex；scan_many 单一共享线程池 + 窗口化提交
│   └── arp_scanner.py      # 整表读取 ARP + 子网过滤
├── analyzer/
│   ├── mac_analyzer.py     # MAC → 厂商：规范化 → 虚拟/随机判断 → OUI 索引
│   ├── vendor_db.py        # 内置 OUI 数据（有序元组，保留重复声明）
│   ├── oui_corrections.py  # IEEE 核验后的修正表（自动生成，勿手改）
│   ├── device_analyzer.py  # 厂商 / IP / MAC → 设备类型
│   └── os_detector.py      # TTL + 端口 + 厂商推断操作系统
├── alert/
│   └── notifier.py         # 守护模式告警：webhook（urllib）+ email（smtplib）
├── utils/
│   ├── logger.py           # 命名 logger + 可全局静音的控制台流 + 轮转文件日志
│   ├── network.py          # IP 校验、网段/端口解析、ARP、主机名解析、子进程封装
│   ├── mac.py              # MAC 规范化 / OUI 工具（唯一实现）
│   ├── config.py           # YAML 配置：深合并默认值 + 范围校验
│   ├── i18n.py             # 中英双语：系统语言识别、t(zh, en) 成对文案、数据值本地化
│   ├── export.py           # CSV / JSON / HTML / Markdown 导出（含注入防护）+ diff 导出
│   └── paths.py            # 只读安装目录下的用户数据 / 配置目录
└── database/
    └── history.py          # 扫描历史与 diff（标准库 sqlite3；主流程使用）
```

依赖方向单一，无环、无反向引用：

```
tui.py ─► src.main ─► src.scanner ─► src.analyzer ─► src.utils
   │           │            │              │
   │           ├──► src.database.history     └► src.utils.export
   │           └──► src.alert.notifier
   └──► src.tui.app ─► src.tui.worker ─► src.scanner
                └──► src.tui.log_bridge ─► src.utils.logger
```

`utils` 不依赖 `scanner` / `tui`；`analyzer` 不做 IO；`database` 与 `alert` 只被
`main` / `tui` 调用，不反向依赖任何上层。

## 3. 扫描数据流

```
NetworkScanner.scan_networks([网段...], on_progress)   # scan_network() 是其单段特例
  → _plan_networks()                    解析/去重/上限校验（段数、地址总量）
  → _merge_hosts()                      多个网段的地址合并为一个任务集合
  → PingScanner.scan_hosts()            批量存活检测（大网段自动提高并发）
  → get_arp_table()                     整张 ARP 表只读一次
  → PortScanner.scan_many()             所有 (IP, 端口) 进入同一个线程池（多端口并行）
  → resolve_hostnames()                 固定线程数 + 整体超时预算
  → MacAnalyzer.get_vendor()            OUI / 虚拟化 / 随机 MAC 判定
  → DeviceAnalyzer.get_type()           设备类型
  → List[dict]                          可选 Exporter.to_*()
```

`on_progress(phase, done, total)` 的可选回调驱动 TUI 进度条；`phase ∈ ping / arp / ports / hostname / analyze`。

**多网段**：多个网段不是逐段串行扫描，而是合并成**一轮**扫描：地址去重后共享同一个 Ping 批次、
同一次 ARP 表读取与同一个端口线程池，因此段数增加不会重复付出固定开销。结果中每台设备带
`network` 字段标注来源网段。总量约束：`MAX_NETWORKS_PER_SCAN`（段数）与
`MAX_TOTAL_HOSTS_PER_SCAN`（合并后的地址数）。

**端口**：`-p/--ports` 与 TUI 端口框支持逗号 / 分号 / 空白分隔的多个端口及范围
（`22,80,8000-8100`）；所有 (IP, 端口) 组合进入同一线程池，任务按窗口产出（生成器），
因此「同时扫描大量端口」不会物化上千万任务对象。

**大网段**：默认单网段上限 4096 主机；显式强制扫描可放宽到 `/16`（`MAX_FORCE_HOSTS`）。入口：CLI `--force`、`scan_network(force=True)`、`scan_networks(force_networks=[...])`、TUI 多网段选择器（每段独立「强制」开关）。

**取消**：所有批量入口接受可选 `cancel_event: threading.Event`；线程池不使用
`with ThreadPoolExecutor(...)`（其退出等价 `shutdown(wait=True)`），改为显式
`try/finally: shutdown(wait=False, cancel_futures=True)`。取消返回**部分结果**而非空列表。

### 3.1 扫描历史与 diff

一次扫描 = 一个 run：`scan_run` 记录元信息，`device_observation` 记录该轮每台设备快照；
diff 直接在两个 run 之间做集合比较。落库由 `main.maybe_record_history()` 与
`tui.app._record_history()` 触发，**任何数据库错误都只记日志**，不影响扫描结果呈现。

- CLI：`--diff [last|scan_id]` 输出新增 / 下线 / 端口变化，`--json` 下带 `diff` 字段；
  `--no-history` 关闭落库。
- TUI：结果表多一列「状态」，`d` 键切换「只看变化」。
- 设备身份**以 MAC 优先、IP 兜底**：DHCP 换 IP 不会被误判成「下线 + 新上线」。
- 库文件默认落在 `paths.user_data_dir()/lan_scanner.db`——AppImage 挂载点与 macOS `.app`
  安装目录只读，不能写 `./data/...`。

### 3.2 守护模式与告警

`--watch <间隔>` 循环扫描：每轮与上一轮历史做 diff，把 diff 的 `new` / `offline` /
`changed` 映射为 `new_device` / `device_offline` / `device_online` 事件，交给
`src/alert/notifier.py` 发 webhook 或邮件；`--once` 只跑一轮（cron / 冒烟测试）。

- webhook **强制 https**（仅 `--allow-http` 放行本地调试），TLS 校验不可关闭，
  日志对 URL 做脱敏（query 与 userinfo 常常带 token）。
- 告警配置非法在构造期直接报错（退出码 `2`），不静默跳过。

## 4. TUI 线程模型

- 扫描与环境收集全部在 Textual thread worker 中执行，不阻塞 UI。
- 扫描线程更新界面的唯一通道是 `App.call_from_thread`；进度投递改用 `post_message`，
  避免 UI 渲染把扫描线程串行化。
- 日志通过 `src/tui/log_bridge.py` 的 `TUILogHandler` 投递到 RichLog；
  `src.*` logger 的 `propagate=False`，因此桥接 handler 必须挂到这些 logger 上，
  且每次扫描开始前会 `ensure_tui_log_handler()` 补齐运行期新出现的 logger。

TUI 快捷键：`s` 扫描勾选网段 / `a` 多网段选择器 / `e` 导出 / `f` 过滤 /
`d` 只看变化 / `x` 停止扫描 / `q` 退出。

## 5. TUI 控制台日志隔离（重点）

Textual 使用终端交替屏幕缓冲区。任何直接写 `sys.stdout` 的内容都会覆盖界面，
因此 TUI 进程对**所有**日志做了三层隔离：

1. **入口静音**：`tui.py` 在导入/构造 App 之前调用
   `set_console_enabled(False)`，配置加载、模块导入期间的日志也一并静音。
2. **共享闸门**：`src/utils/logger.py` 中所有 `setup_logger` 创建的
   `StreamHandler` 共用同一个 `ConsoleStream`。闸门关闭后，**之后新建的
   logger/handler** 同样不会写终端，不再依赖「在 on_mount 枚举现有 logger」。
3. **兜底**：`mute_console_logging()` 会把绕过共享流的 `StreamHandler`
   临时指向哑流，并把 `logging.lastResort` 换成 `NullHandler`，避免第三方
   logger 的 WARNING/ERROR 写 stderr 污染界面；退出时按引用计数恢复。

日志本身仍会进入 TUI 的「📋 扫描日志」面板，不会因静音而丢失。
文件日志走 `RotatingFileHandler`，由 `logging.max_size` / `backup_count` 控制。

## 6. 配置

`config/config.yaml` → `load_config()` 深合并内置默认值 → `_sanitize_config()`
校验线程数 / 超时 / 日志级别 / 导出目录。TUI 直接用该配置构造 `NetworkScanner`
（界面开关可覆盖端口扫描与主机名解析）。顶层 `language`（`auto` / `zh` / `en`）
在启动时交给 `configure_language()` 解析，见第 7 节。

`database` 段（SQLite 路径）与 `alert` 段（webhook / email）分别供 3.1 与 3.2 使用。
**每个键都必须有真实消费点**——「调了没反应」是 bug，不是可选项。

## 7. 国际化（i18n）

`src/utils/i18n.py` 是唯一的语言状态来源，其余模块不得自建语言判断。

### 7.1 语言解析优先级

从高到低：

1. 环境变量 `LAN_SCANNER_LANG`（`zh` / `en`，便于测试与脚本固定语言）；
2. 显式传入的配置值：`config/config.yaml` 顶层 `language`（`auto` 表示跟随系统），
   或 CLI `python -m src.main --lang en`；
3. 操作系统界面语言：
   - Windows：先读 `LC_ALL` / `LC_MESSAGES` / `LANG` / `LANGUAGE`，
     再退回 `ctypes.windll.kernel32.GetUserDefaultUILanguage()`（主语言 ID
     `0x04` 判为中文，其余为英文）；
   - Linux / macOS：依次读取 `LANGUAGE`、`LC_ALL`、`LC_MESSAGES`、`LANG`，
     再兜底 `locale.getlocale()`；
4. 无法识别时默认英文（`DEFAULT_LANGUAGE`）。

归一化函数 `_normalize_language()` 接受 `zh-CN`、`zh_CN.UTF-8`、`en_US` 等写法，
统一取语言主标签；当前只提供中英两种文案。

### 7.2 文案层：`t(zh, en, **kwargs)`

用户可见文案一律写成中英**成对**参数，由 `t()` 在调用时按当前语言取一条：

```python
from ..utils.i18n import t

logger.info(t('发现 {n} 个设备', '{n} device(s) found', n=len(devices)))
```

- 占位符必须两侧一致；格式化失败时退回未格式化文案，避免文案问题导致崩溃。
- 覆盖范围：`print()`、日志、argparse `help`、`ValueError` 文案、TUI 标签/弹窗、
  导出报告的标题与表头。
- 禁止在模块内写 `if sys.platform ...` 式语言分支，也不要直接读环境变量。

### 7.3 数据层：稳定中文值 + `localize_value()`

设备类型、厂商名、`未知`、`无` 等**数据层取值保持中文不变**，原因：

- 扫描/分析逻辑中有基于这些取值的比较、集合与映射；
- 既有测试与导出字段依赖稳定值，翻译进数据层会波及业务逻辑。

展示与导出边界统一调用 `localize_value()`：

```python
from ..utils.i18n import localize_value

row = {'vendor': localize_value(device['vendor']),
       'device_type': localize_value(device['device_type'])}
```

中文模式下原样返回；英文模式下按 `_VALUE_TRANSLATIONS` 映射，未登记的值
（英文厂商名、IP、MAC 等）原样返回。

### 7.4 三处接入点

| 接入点 | 方式 |
|--------|------|
| TUI | `src/tui/app.py` 的标签、表头、弹窗、状态文案均用 `t()`；`worker.py` 的阶段文案同样成对书写 |
| CLI | `src/main.py` 的 argparse 描述/帮助、结果输出、进度与错误信息用 `t()`；`--lang` 在 argparse 解析前先预读一次，加载配置后再按「`--lang` > 配置 `language`」解析一次，环境变量始终最高 |
| 导出 | `src/utils/export.py` 的标题、表头、页脚使用 `t()`；单元格数据值经 `localize_value()` |

测试：`tests/conftest.py` 将默认语言固定为 `zh`，保证既有断言稳定；
`tests/test_i18n.py` 通过 `set_language()` / `reset_language()` 覆盖两种语言、
环境变量优先级、系统语言识别与 `localize_value()` 映射。

## 8. 打包

打包分两段：先由 `build.py` 生成跨平台共用的 PyInstaller `--onedir` 载荷，再由各平台
脚本封装；版本号唯一来源是 `src/__init__.py` 的 `__version__`。

1. `python build.py`：生成 `dist/lan-scanner/`（Windows 为 `lan-scanner.exe`，Linux /
   macOS 为 `lan-scanner`）。Windows 图标来自 `assets/lan-scanner.ico`；Linux 图标由
   AppImage 携带 `assets/lan-scanner.png`，macOS 图标由 `.app` 使用
   `assets/lan-scanner.icns`。`lan-scanner.spec` 由 PyInstaller 在每次打包时自动生成
   （流程不反向读取），旧式 `setup.py` 已移除。
2. 平台封装（PyInstaller 不支持交叉编译，需在对应系统执行）：
   - `python build_installer.py`（Windows）：调用 Inno Setup 编译
     `installer/lan-scanner.iss`，输出 `dist/installer/LAN-Scanner-<version>-Setup.exe`，
     并生成便携版 zip 与 `SHA256SUMS.txt`。安装脚本默认当前用户安装（可选所有用户），
     中英双语向导，安装目录含 README / LICENSE。导出目录落在用户数据目录，
     不再给安装目录下的 `output\` 授全用户写权限。
   - `python build_linux.py`：生成 AppDir（`AppRun` + `.desktop`（`Terminal=true`）+
     PNG 图标），调用 `appimagetool --appimage-extract-and-run` 输出 AppImage；同时生成
     `dist/LAN-Scanner-<version>-linux-<arch>.tar.gz` 与
     `SHA256SUMS-linux-<arch>.txt`。
   - `python build_macos.py`：把 onedir 载荷放入 `LAN Scanner.app/Contents/Resources/`，
     写入 `Info.plist`、`Contents/MacOS` 启动器（Finder 双击时打开 Terminal）与
     `launch.command`，按 `MACOS_SIGN_IDENTITY` 做 hardened runtime 签名（未设置则 ad-hoc），
     并用 `ditto` 生成 zip 与 `SHA256SUMS-macos-<arch>.txt`。

Linux AppImage 与 macOS `.app` 的安装目录只读：`src/utils/paths.py` 提供
`user_data_dir()` / `user_config_dir()` / `writable_base_dir()`，TUI 的默认导出目录与
用户配置因此落到 `~/.local/share/lan-scanner/`、`~/.config/lan-scanner/` 或
`~/Library/Application Support/LAN Scanner/`。

新增 `src/` 子模块时需同步 `build.py` 的 `--hidden-import` 列表；CI 通过
`tools/check_pyinstaller_hidden_imports.py` 强制检查（`src/` 下的模块必须列全）。
`.github/workflows/ci.yml` 在 Windows / Linux / macOS 三平台跑测试与非 PR 打包，
`release.yml` 在 `v*` 标签时校验版本、并行构建全平台产物并创建 GitHub Release。

## 9. 测试

`pytest tests -q`。`tests/conftest.py` 将项目根加入 `sys.path`，全部按
`src.xxx` 导入。TUI 测试使用 Textual `run_test()` 无头驱动；未安装
`textual` 时相关测试自动跳过。CI 额外跑覆盖率，门槛 `--cov-fail-under=58`
（基线 61%）。
