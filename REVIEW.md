# LAN Scanner 代码审查与改进计划

> 项目：`D:\局域网扫描`（LAN Scanner v1.2.0，Python 3.12 / Textual TUI + argparse CLI / PyInstaller）
> 审查日期：2026-12-29
> 审查方式：5 路并行子代理（安全、并发性能、TUI/i18n、打包 CI、测试与功能缺口）+ 主代理逐行复核 + 本地实测验证
> 状态：**计划阶段（Plan 模式）**，尚未修改任何代码

---

## 0. 审查方法与可信度说明

每条结论都对应**具体文件行号**，且标注了验证方式：

- `[实测]` = 本机实际运行代码/依赖库验证过
- `[grep]` = 全库检索确认（如"零引用"）
- `[阅读]` = 逐行阅读代码得出

未标注者为静态阅读 + 逻辑推断，实施时需二次确认。

### 本机基线（审查时状态）

| 项 | 结果 |
|---|---|
| `pytest tests -q`（默认 GBK 控制台） | **1 failed**, 242 passed |
| `pytest tests -q`（`PYTHONUTF8=1`） | 243 passed |
| 用例数 / 断言数 | 166 / 325 |
| `.venv` 实际版本 | textual 8.2.8、PyInstaller 6.22.3、pytest 9.0.3 |
| 仓库体积 | `build/` 43M、`dist/` 140M（均已 gitignore） |

---

## 1. 审查结论总览

项目**整体工程质量偏高**：日志隔离（`ConsoleStream` + `log_bridge`）、i18n 成对文案、子进程参数校验、HTML 导出转义、合并式扫描管线（ping→arp→端口→hostname→analyze 共享池）都是认真设计过的。安全面**未发现可直接利用的高危漏洞**。

主要问题集中在四类：

1. **无法中止的长任务**（线程池 `wait=True` + 无取消令牌）→ 大网段扫描时"关不掉"
2. **依赖与打包面失真**（20 个依赖只用 2 个；死代码 `src.database` 被打进产物；零签名；CI 近乎只查语法）
3. **配置面"调了没反应"**（`config.yaml` 十几个键无任何消费点）
4. **测试覆盖假象**（Windows 主力 ICMP 路径零覆盖；多条用例根本没走到被测代码）

---

## 2. 详细发现清单

### 2.1 正确性 / 稳定性

| # | 位置 | 问题 | 依据 |
|---|---|---|---|
| S1 | `src/tui/app.py:666` + `ping_scanner.py:223` + `port_scanner.py:227` | **扫描无法取消**。`with ThreadPoolExecutor(...)` 退出时是 `shutdown(wait=True)`；线程池线程非守护，解释器 atexit 会 join → `q` 退出或 Ctrl+C 后 /16 扫描仍需跑完整轮。界面也无"停止"按钮 | [阅读] |
| S2 | `src/utils/export.py:40` | `Exporter()` 的 `mkdir` 无异常处理。不可写 CWD 下直接抛 `PermissionError: [WinError 5]`；`run.py:387` 默认 `./output` 会崩 | [实测] |
| S3 | `src/tui/app.py:221`（底层 `_data_table.py:221`） | **主机名被富文本标记吞字**。`Text.from_markup('PC-[red]evil')` → `'PC-evil'`，`[link=...]` 变可点击链接。`Label`（`app.py:298`）、`Static.update`（`app.py:465`）`markup=True` 同理 | [实测] |
| S4 | `src/tui/app.py:410` | `RichLog(wrap=True)` 未设 `max_lines`（默认 `None`）→ 长时间扫描日志只增不减，内存持续增长 | [实测]（签名确认） |
| S5 | `src/tui/app.py:444-447` | `call_from_thread` 内部 `future.result()` 同步等 UI 渲染；ping 进度日志密集时把扫描线程串行化 | [阅读] |
| S6 | `ping_scanner.py:244-247`、`port_scanner.py:254-257` | `progress(...)` 无异常保护；App 已卸载时 `call_from_thread` 抛 `RuntimeError` → 跳出循环 → 触发 S1 的长时间阻塞 | [阅读] |
| S7 | `src/utils/network.py:1019-1025` | `resolve_hostnames` 整体超时后直接 return，worker 守护线程仍在跑 `gethostbyaddr`；连续扫描累积 32×N 线程 | [阅读] |
| S8 | `src/tui/app.py:459`（`@work(exit_on_error=False)`，无 try） | `collect_environment()` 抛异常时界面永久停在"初始化中…" | [阅读] |
| S9 | `worker.py:192`、`app.py:683`、`log_bridge.py:74-76` | 异常只传 `str(e)`；`TUILogHandler.emit` 一律 `except: pass` → TUI 出错既无 traceback 也无日志文件 | [阅读] |
| S10 | `ping_scanner.py:289` | `range(start, end)` 使 `end` 不包含在内，与文档"结束IP"不符 | [阅读] |
| S11 | `network.py:809-832` | `_networks_cache` 无锁，TUI 初始化线程与手动刷新可能各跑一次 `ipconfig` | [阅读] |
| S12 | `tui/app.py:762-765` | 过滤每敲一键即 `table.clear()` + 全量 `add_row`，上千主机时卡顿并重置滚动/光标 | [阅读] |
| S13 | `network_scanner.py:482-485, 417` | `_merge_hosts` 用字符串集合 + 两次 `split('.')`/`int` 排序，26 万地址时有明显开销 | [阅读] |

### 2.2 安全

**已验证安全**：子进程全部列表参数、无 `shell=True`、IP 先过 `validate_ipv4()`（抗 CWE-88 参数注入）；HTML 全量 `html.escape` + 严格 CSP；YAML `safe_load`；全库无 `eval/exec/pickle/os.system`。

| # | 位置 | 问题 | 等级 |
|---|---|---|---|
| A1 | `network.py:163,266,885,1107`、`arp_scanner.py:121` | Windows 分支用**裸命令名** `ping`/`netstat`/`arp`/`tracert`/`netsh`。`CreateProcess` 搜索顺序含**当前工作目录** → 从下载目录/便携版目录启动时，同目录恶意 `ping.exe` 被执行（CWE-426）。非 Windows 分支已用 `which_tool()` 固定绝对路径，Windows 反而没有 | 中 |
| A2 | `export.py:26,424` | CSV 公式注入只做一半：`' =cmd'`（前导空格）绕过；`'\n'`、`'\|'` 不在前缀表 | 中 [实测] |
| A3 | `tui/app.py:793-799` | TUI 导出目录**完全未校验**：`config.export.directory` 写绝对路径即可任意建目录/写文件；CLI 的 `-o` 却有 `relative_to(project_root)` 限制，两套逻辑不一致 | 中 |
| A4 | `run.py:36-79` | 缺 `_safe_text`，攻击者控制的主机名可写入 ANSI 转义（`network_scanner.py:595` 已有清洗，run.py 未复用，CWE-117） | 低 |
| A5 | `arp_scanner.py:121-132` | `netsh ... delete arpcache` / `ip neigh flush all` 属系统级破坏性操作，目前无调用点，建议加显式开关 | 低 |
| A6 | `config.py:126` | 配置文件无大小上限，PyYAML 锚点/别名可致内存膨胀 | 低 |
| A7 | `logger.py:149-157` | 日志无轮转（`config` 的 `max_size`/`backup_count` **完全未使用**）；未设 `0o600` | 低 |
| A8 | `network.py:693` | `get_local_ip()` 靠连 `8.8.8.8` 选路，受限网络不可靠 | 信息 |
| A9 | `port_scanner.py:315-341` | `banner_grab()` 不做 IP/端口校验且当前无调用者 | 信息 |

### 2.3 性能

| # | 位置 | 问题 | 收益 |
|---|---|---|---|
| P1 | `ping_scanner.py:224-227` | `ping_batch` 一次 submit 全部 IP；`MAX_TOTAL_HOSTS_PER_SCAN=262144` 时峰值 26 万 Future + 同尺寸 dict（数百 MB）。端口侧已有窗口化 `_fill()`，ping 侧未复用 | **最高** |
| P2 | `port_scanner.py:88-106` | 每 (ip, port) 一个 socket + 0.5s 超时；对丢包/防火墙主机每个端口耗满超时 | 高 |
| P3 | `network_scanner.py:404-407` | 主机名阶段 `on_progress('hostname',0,n)` 后不再更新 → 进度条卡死；workers 固定 32 | 中 |
| P4 | `ping_scanner.py:102-112` | Windows ICMP 每 IP 建/关句柄 + 两次 `create_string_buffer` | 中 |
| P5 | `ping_scanner.py:181` | 非 Windows 回退 subprocess ping，/16 = 65534 次 fork/exec | 中 |

### 2.4 i18n 与界面

| # | 位置 | 问题 |
|---|---|---|
| I1 | `i18n.py:181-187` | Windows 分支直接 `return`，**跳过** `_detect_locale_environment()`。实测 `LC_ALL=en_US.UTF-8` 下仍判为 `zh`，与 `docs/agent-guides/i18n.md:16-17` 承诺不符 [实测] |
| I2 | `main.py:321` | 显式 `--lang auto` 与"未传"同等对待，会被 `config.yaml` 的 `language: zh` 覆盖 |
| I3 | `tui/app.py:470` | `get_gateway()` 失败返回 `None` → `localize_value(None)` 返回 `''`，界面显示"网关: "空白（应走 `t('未知','Unknown')`）[实测] |
| I4 | `worker.py:60-63` | 把 f-string 当 `t()` 的中文参数插值后再翻译，译文对不稳定且无法被审计工具提取 |
| I5 | `port_scanner.py:283` | `get_service_name` 在数据层调 `localize_value`，违反"只在展示/导出边界本地化" |
| I6 | `i18n.py:52-99` + 外部 OUI | `_VALUE_TRANSLATIONS` 对当前所有中文返回值**无漏网**（已逐条核对）；但外部 `config/mac_vendor.db` 的自定义中文厂商名在 en 模式下原样漏出，且未命中时无任何日志 |
| I7 | `i18n.py:266-268` | 占位符不匹配时静默返回未格式化文案，用户会直接看到 `{count}` |
| I8 | `run.py:243-245, 271-277` | 部分字符串未包 `t()`；`run.py:371` 不读 `config.yaml` 的 `language` |

### 2.5 工程化 / 打包 / CI

| # | 对象 | 问题 | 依据 |
|---|---|---|---|
| E1 | `requirements.txt` | 20 个包，**实际只用到 2 个**（`pyyaml`、`textual`）。`nmap/scapy/netifaces/psutil/alembic/redis/pandas/matplotlib/plotly/click/rich/loguru/pydantic/dotenv` 零引用 | [grep] |
| E2 | `sqlalchemy` + `src.database` | 全库无任何文件 import `src.database`；但 `build.py:89-91` 把 `sqlalchemy` + 三个 `src.database.*` 硬塞 hidden-import，每平台白背约 30MB | [grep] |
| E3 | 依赖管理 | 全部 `>=`、无 lock/constraints、无 `pyproject.toml`；`build.py:126-132` 缺 PyInstaller 时直接 `pip install`（不锁版本） | [阅读] |
| E4 | `build_linux.py:293` | `urlretrieve` 下载 appimagetool **不校验哈希**（供应链） | [阅读] |
| E5 | 签名 | `.iss` 无 `SignTool`；macOS 仅 ad-hoc `codesign --deep`（已废弃参数）→ Windows 必触发 SmartScreen、macOS 必被 Gatekeeper 拦 | [阅读] |
| E6 | `.github/workflows/ci.yml:36` | ruff 只有 `--select E9,F63,F7,F82 --isolated`（等于只查语法）；装了 `pytest-cov` 却无 `--cov` | [阅读] |
| E7 | CI package jobs | **产物零冒烟测试**：打完不跑一次 `--help`/`--version`，hidden-import 漏一个只能在用户机崩 | [阅读] |
| E8 | `tui.py` 为唯一 entry | `--hidden-import src.main` 在冻结产物里**没有入口**；README 的 `python -m src.main` 只对源码运行有效 | [阅读] |
| E9 | `installer/lan-scanner.iss:78` | 给 `{app}\output` 授 `users-modify`，即在 `Program Files` 下开全用户可写目录 | [阅读] |
| E10 | `build*.py` | `_force_utf8_console` 4 份；`write_checksums` 3 份且实现不一致（linux/macos 一次读整个 AppImage）；`ensure_payload`/`detect_arch` 各 2 份 | [阅读] |

### 2.6 死代码与"骗人的配置面"

- **`config.yaml` 无消费点的键**（逐个 grep 确认）：`network.exclude_ips`、`network.auto_discover`、`network.scan_bridges`、`scanner.scan_interval`、`export.auto_export`、`advanced.use_snmp/snmp_community/os_detection/fingerprinting/mac_vendor_db/use_arp`、`logging.max_size/backup_count`，以及整段 `database`、`alert`。
- **未接入的现成能力**：`OSDetector` 整类无人调用；`DeviceAnalyzer.get_device_info/_identify_services/_guess_os/get_statistics` 未用；`PortScanner.banner_grab` 未用；`ARPScanner.refresh_cache/get_arp_stats` 未用；`network.get_network_interfaces` 未用。
- **`run.py`（440 行）是第三份重复实现**：`print_results`/`describe_network`/`is_large_network` 在 `network_scanner.py`、`main.py`、`tui/worker.py` 已有；不读 `config.yaml`、不支持 `--lang`、缺 Markdown 导出。
- **仓库残留**：`undefined/`（内含 `.pi`）、未跟踪的 `.acl-recovery/`。

### 2.7 测试

| # | 问题 |
|---|---|
| T1 | **默认 GBK 控制台下 1 项失败**：`test_platform.py:271,273` 的 `read_text()` 未指定 `encoding` → `UnicodeDecodeError`。CI 靠 `PYTHONUTF8=1` 掩盖 |
| T2 | **Windows 原生 ICMP 主力路径零覆盖**：tests 的 autouse fixture 把 `_ICMP_API` 恒置 `None` |
| T3 | **假测试**：`test_ping_success` 传 `192.168.1.999`，在 `validate_ipv4` 就返回；`test_ping_timeout` 抛 `TimeoutError` 而非 `subprocess.TimeoutExpired`；`test_arp_table` mock 返回 `str` 而真实链路是 `bytes`→`_decode_output` |
| T4 | **整块空白**：`export.to_json`、`config.py`（容错/夹取/合并）、`paths` Windows 分支、`_decode_output` 的 GBK 回退、`get_arp_table` 回退链、`resolve_hostnames` 超时上界、CLI 端到端退出码、TUI 导出弹窗 |
| T5 | TUI 测试靠 `for _ in range(100): await pilot.pause()` 轮询，加取消机制后大概率 flaky |
| T6 | 无属性测试、无并发/超时压力、无覆盖率门槛 |

---

## 3. 实施计划

### 3.0 顺序与依赖约束

```
P0 小修(半天)  →  P1 并发/稳定性(2-3天)  →  P3-1 CLI --json + 冻结产物分发(1天)
                ↘                                          ↓
                  P2-1 配置面清理(1天，依赖 P3-1 定下 CLI 契约)  ← P3-2 历史/diff(2-3天)
                                                             ↓
                                                    P3-3 告警(2天) → P2-2 收尾摘依赖
```

| 约束 | 原因 |
|---|---|
| **SQLAlchemy 现在不删** | P3-2 接线后它变真依赖。P0 只删其余 14 个；`sqlalchemy` 留到 P3-2 之后评估 |
| **`src.database` hidden-import 最后摘** | `tools/check_pyinstaller_hidden_imports.py` 策略是"src/ 下模块必须列全"，直接摘会让 CI 红灯。须先让 checker 支持排除清单 |
| **P3-1 必须先于"产物冒烟测试"** | 冻结产物现在无 CLI 出口，冒烟测试做不了；P3-1 改 argv 分发后才可 |
| **`config.alert` / `database` 段先不删** | P3-2 / P3-3 要吃这两段 |

---

### P0：1-2 天可验收的一揽子小修（低风险高收益，建议首先执行）

| # | 文件:行 | 改动 |
|---|---|---|
| 1 | `tests/test_platform.py:271,273` | `read_text()` 补 `encoding='utf-8'`（`build_macos.py:242` 写 ascii，`:230` 写 launcher 用 utf-8）。修掉 GBK 环境失败，不再依赖 `PYTHONUTF8=1` |
| 2 | `src/utils/export.py:40` | `mkdir` 包 `try/except OSError`；不可写时回退 `paths.user_data_dir()/output`，再失败才抛 |
| 3 | `src/tui/app.py:410` | `RichLog(wrap=True, max_lines=2000, id='log')` |
| 4 | `app.py:298`、`:465`、`:745-753` | 动态内容统一传 `rich.text.Text(...)`：`Label(Text(...))`、`Static.update(Text(...))`、`table.add_row(*(Text(c) for c in row))` |
| 5 | `src/utils/export.py:26,424` | `_csv_safe` → `value.lstrip()[:1] in ('=','+','-','@','\t','\r','\n','|')` |
| 6 | `requirements.txt` | 只留 `pyyaml`、`textual`、`sqlalchemy`（临时）；删 14 个零引用包 |
| 7 | 新增 `constraints.txt` | 3.12 环境 `pip freeze` 生成；workflows 改 `pip install -r requirements-dev.txt -c constraints.txt`；`cache-dependency-path` 加两个文件 |
| 8 | `.github/workflows/ci.yml:36` | ruff 扩到 `--select E,F,W,I`；**先只对 `src/` 生效**，避免一次炸出上百条 |
| 9 | `.github/workflows/ci.yml` test job | 加 `--cov=src --cov-report=term-missing`。先跑一次取基线，再把 `--cov-fail-under` 设在基线下 2 个百分点 |
| 10 | `src/utils/logger.py:154` | `FileHandler` → `RotatingFileHandler(maxBytes, backupCount)`，读 `config['logging']`；建完 `os.chmod(path, 0o600)`（非 Windows）。顺手让 `logging` 段真正生效 |
| 11 | `src/utils/i18n.py:181-187` | Windows 分支也先查 `LC_ALL/LC_MESSAGES/LANG/LANGUAGE`，再退回 `GetUserDefaultUILanguage()` |
| 12 | `src/main.py:321` | 区分"未传 `--lang`"与"传了 `auto`"：`None` → 读 config；`auto` → 强制跟随系统 |

**P0 验收**
```bash
pytest tests -q                                    # GBK 与 UTF-8 两种控制台编码下都全绿
python -m ruff check --isolated --select E,F,W,I src
pytest tests -q --cov=src --cov-report=term-missing   # 得出基线
python -m src.main --network 127.0.0.0/30 --no-ports
```

---

### P1：并发与稳定性硬问题

| # | 文件:行 | 改动 |
|---|---|---|
| 1 | `ping_scanner.py:223-249`、`port_scanner.py:227-258` | **取消令牌**：`scan_hosts/scan_many/_run_tasks/ping_batch` 加 `cancel_event: threading.Event`。`with ThreadPoolExecutor(...)` 换成显式 `try/finally: executor.shutdown(wait=False, cancel_futures=True)` —— `with` 退出是 `wait=True`，这是"关不掉"的根因 |
| 2 | 同上 | `progress(...)` 包 `try/except Exception`；TUI 侧 `_make_progress_cb` 改 `post_message` 或先判 `is_mounted` |
| 3 | `app.py:666`、`:507`、`:623`、`:779` | 加"⏹ 停止扫描"按钮与快捷键；`q` 在 `self.scanning` 时先弹确认 |
| 4 | `ping_scanner.py:224-227` | `ping_batch` 复用 `port_scanner._run_tasks` 的 `deque + _fill()` 窗口化写法（P1 最大单项收益） |
| 5 | `network_scanner.py:404-407` | 主机名阶段传 `workers=min(64, len(alive))`；`resolve_hostnames` 加 `progress` 回调 |
| 6 | `network.py:994-1025` | `resolve_hostnames` worker 检查 `cancel_event`；整体超时后 set 事件让 worker 尽快退出 |
| 7 | `network.py:163,266,885,1107`、`arp_scanner.py:121` | Windows 命令走 `which_tool('ping', os.path.join(os.environ['SystemRoot'],'System32','ping.exe'))`，消除 CWD 劫持（CWE-426） |
| 8 | `tui/app.py:793-799` + `export.py:476-490` | 抽 `safe_output_path()` 统一校验：相对路径一律挂 `output_dir`，`resolve()` 后 `relative_to(output_dir)` 兜底；config 绝对路径拒绝并回退用户数据目录 |
| 9 | `tui/app.py:459`、`worker.py:192`、`app.py:683` | 加 `try/except Exception: logger.exception(...)`；失败要在 `#phase` 显示可读错误而非永久"初始化中…" |
| 10 | `network.py:809-832` | `_networks_cache` 加 `threading.Lock` |
| 11 | `ping_scanner.py:289` | `range(start, end)` → `range(start, end + 1)`，默认调用点一起对齐 |
| 12 | `tui/app.py:762-765` | 过滤输入 150ms 防抖 |
| 13 | `network_scanner.py:482-485, 417` | `_merge_hosts` 直接产出 `IPv4Address` 排序 |
| 14 | `port_scanner.py:88-106` | "连续 N 个超时则放弃该主机剩余端口"熔断（十几行，对丢包主机收益最大） |

**P1 验收**：新增 3 个回归测试 —— `cancel_event` 置位后 0.5s 内返回；`scan_many` 取消后不泄漏线程；`resolve_hostnames` 超时上界。TUI 手动验收"扫描中按 q → 立即退出"。

---

### P3-1：CLI 契约 + 冻结产物分发（提前于 P2 清理）

| # | 文件 | 改动 |
|---|---|---|
| 1 | `tui.py:main()` | argv 分发：出现 `--help/--version/--json/--network/-p/...` → `src.main.main()`；否则 TUI。让 `--hidden-import src.main` 真正有出口 |
| 2 | `src/main.py` | 加 `--json`（结构化到 stdout）、`--ndjson`、`--version`；退出码语义化：`0` 有设备 / `1` 无设备 / `2` 参数错误 / `3` 运行错误 |
| 3 | `src/main.py` | `-v/--verbose` 时 logging 提到 DEBUG 并写文件（现在 CLI/TUI 都无持久日志） |
| 4 | `.github/workflows/ci.yml` | 三个 package job 各加 `dist/.../lan-scanner --version` 冒烟 |

**P3-1 验收**：`lan-scanner --json --network 127.0.0.0/30 | jq .total_devices`；CI 产物冒烟通过。

---

### P3-2：扫描历史 + diff

| # | 文件 | 改动 |
|---|---|---|
| 1 | `src/database/db_manager.py`、`models.py` | 审计现有 `Device`/`ScanHistory` 表结构；补 `scan_run(scan_id, started_at)` 与 `device_observation(run_id, ip, mac, ports_json)`。**SQLite 路径必须走 `paths.writable_base_dir()`** —— 现在是 `./data/...`，AppImage/.app 里只读 |
| 2 | `network_scanner.py:672` | 扫描结束落库并返回 `scan_id`；`--no-history` 可关 |
| 3 | `src/main.py` | `--diff [上次/scan_id]`：输出新增/消失/端口变化；`--json` 下带 `diff` 字段 |
| 4 | `src/utils/export.py` | 新增 `to_diff_html` / `to_diff_markdown`（新增绿、消失红、端口变更高亮） |
| 5 | `src/tui/app.py` | 结果表加"状态"列（🆕 新设备 / ⬇ 已下线）；`d` 键切"只看变化" |
| 6 | `requirements-dev.txt` | `sqlalchemy` 此时转正，固定 `==` 并进 constraints |

**P3-2 验收**：连扫两次同网段，第二次 `--diff` 为空；拔掉一台设备再扫，`--diff` 标出"已下线"；`--json` 的 `diff` 结构有单测。

---

### P3-3：告警（吃现成的 `config.alert` 段）

| # | 文件 | 改动 |
|---|---|---|
| 1 | 新增 `src/alert/__init__.py`、`notifier.py` | 读 `config['alert']`，实现 `webhook`（POST JSON + 超时 + 失败重试 1 次）与 `email`（`smtplib` + `SMTP_SSL`） |
| 2 | `src/main.py` | `--watch <间隔>` 循环扫描 + diff，命中 `new_device`/`device_offline` 才发通知；`--once` 单次 |
| 3 | `src/alert/notifier.py` | webhook URL 必须 `https` 或显式 `--allow-http`；证书校验不可关；日志脱敏（不打完整 URL/token） |
| 4 | `config/config.yaml` | `alert` 段改成带说明的可用示例，并补 `alert.enabled` 的真实消费点 |

**P3-3 验收**：本地起 `httpbin` 作 webhook，`--watch 10 --network 127.0.0.0/30` 30 秒内收到新设备通知；URL 非法时明确报错不静默。

---

### P2-1：配置面清理（依赖 P3-1 定下 CLI 契约）

| # | 对象 | 处理 |
|---|---|---|
| 1 | `config/config.yaml` 十几个无效键 | 二选一，**不许留"调了没反应"**：`network.exclude_ips` 实现（跳过指定 IP）；`network.auto_discover`/`scan_bridges`/`scanner.scan_interval`/`export.auto_export`/`advanced.*` 删除并在 CHANGELOG 注明；`logging.max_size/backup_count` 由 P0-10 实现 |

---

### P2-2：死代码与收尾（最后执行）

| # | 对象 | 处理 |
|---|---|---|
| 1 | `run.py`（440 行） | 标 deprecated：启动打一行"已弃用，请用 `python -m src.main`"；同步改 `README.md:117,162,521,563` 与 `docs/development.md:44`；下个版本删 |
| 2 | 新增 `tools/buildlib.py` | 收拢 `_force_utf8_console`（4 份）、`read_version`、`write_checksums`（统一分块读，修 linux/macos 一次读整个 AppImage）、`ensure_payload`、`detect_arch` |
| 3 | `tools/check_pyinstaller_hidden_imports.py:112` | 支持模块排除清单（`EXCLUDED_PREFIXES`），再决定 `src.database.*` hidden-import 去留（与 P3-2 联动） |
| 4 | `build.py:126-132` | 缺 PyInstaller 时不再 `pip install`，直接报错退出 |
| 5 | `build.py` 的 6 条 `--exclude-module` | 依赖删干净后已无意义，去掉 |
| 6 | 未接入的现成能力 | **要么接进主流程，要么删**：`banner_grab` 接入 `_build_device`（低成本高价值）；`OSDetector` 接入结果做 `os_guess` 列；其余（`get_device_info`/`get_statistics`/`refresh_cache`/`get_arp_stats`/`get_network_interfaces`）删除 |
| 7 | `port_scanner.py:283` | `get_service_name` 里的 `localize_value` 移出数据层 |
| 8 | `worker.py:60-63` | f-string 当 `t()` 参数 → 改回成对字面量 |
| 9 | `undefined/`、`.acl-recovery/` | 确认残留后删除或加 `.gitignore` |
| 10 | `installer/lan-scanner.iss:78` | `{app}\output` 的 `users-modify` 改到 `%LOCALAPPDATA%`（`paths.py` 已具备能力） |
| 11 | 版本与文档 | `src/__init__.py` → `1.3.0`；`CHANGELOG.md` 补一节；`IMPROVEMENTS.md` 合并进 CHANGELOG 后删除 |
| 12 | `AGENTS.md` | 若本文档落地到仓库，需在 `Context Routing` 增加条目；`AGENTS.md` 保持 ≤200 行 |

---

## 4. 每批必跑的验证

```bash
pytest tests -q
pytest tests -q --cov=src --cov-report=term-missing        # P0 之后
python -m ruff check --isolated --select E,F,W,I src
python tools/check_pyinstaller_hidden_imports.py
python -m src.main --network 127.0.0.0/30 --no-ports --json
```

打包相关（在对应 OS 上）：
```bash
python build.py && dist/lan-scanner/lan-scanner.exe --version    # Windows
python build_linux.py --skip-build                              # Linux
python build_macos.py --skip-build                              # macOS
```

---

## 5. 风险提示

1. **TUI 测试现状 flaky**：`test_tui.py` 靠 `for _ in range(100): await pilot.pause()` 轮询。P1 加取消机制后大概率误报，建议同期改为 `pilot.pause(until=...)` 或显式等待条件。
2. **`--select E,F,W` 一次性放开**会在老代码炸出上百条。先只对 `src/` 开，`tools/`、`build_*.py` 延后。
3. **P3-2 的 SQLite 路径最易漏**：打包后 `./data/lan_scanner.db` 落在只读的 AppImage 挂载点或 `.app` 内，会静默写失败。必须走 `writable_base_dir()`。
4. **`shutdown(wait=False, cancel_futures=True)` 的能力边界**：只取消"未开始"的任务；已在跑的 socket/子进程仍会走完当前这一个（0.5~1s），这是可接受上限，不是瞬时中断。
5. **`run.py` 处理方式**：建议标 deprecated 一个版本周期再删，因为它与 `main.py` 的行为差异（不读 config、不支持 `--lang`）可能仍有人依赖。

---

## 6. 新功能候选（本次不实施，供后续排期）

| 优先级 | 功能 | 痛点 | 难度 | 改动点 |
|---|---|---|---|---|
| 高 | 扫描历史 SQLite + 上次 diff（= P3-2） | 巡检工具核心价值；`src/database/` 已写好只差接线 | 中 | `network_scanner.py`、`db_manager.py`、TUI、导出 |
| 高 | 定时守护 + 新设备告警（= P3-3） | `config.alert` 已预留未实现 | 中高 | 新增 `src/alert/`、`worker.py`、database |
| 高 | CLI `--json` 到 stdout + 语义化退出码（= P3-1） | 无法被脚本/CI 消费 | 低 | `main.py`、`export.py` |
| 中 | Banner/服务识别接入主流程 | `banner_grab()` 已存在未调用 | 低 | `port_scanner.py`、`_build_device` |
| 中 | Windows 原生 ICMP + fping 优先 | /16 从分钟级到秒级 | 中 | `ping_scanner.py` |
| 中 | Wake-on-LAN | 运维高频 | 低 | `utils/network.py` + TUI 动作 |
| 低 | mDNS/SNMP/UPnP 发现 | ARP 看不见的跨路由设备 | 高 | 新增 `src/scanner/discovery/` |
| 低 | IPv6（NDP） | `parse_network` 显式拒 v6 | 高 | `utils/network.py`、`ping_scanner.py` |
| 低 | 端口扫描 profile（top100/top1000） | 现在只能手工敲范围 | 低 | `port_scanner.py`、config |
