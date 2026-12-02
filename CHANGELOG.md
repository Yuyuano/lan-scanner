# CHANGELOG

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
