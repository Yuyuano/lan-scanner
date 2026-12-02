# CHANGELOG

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
