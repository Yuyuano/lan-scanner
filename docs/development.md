# 开发与验证指南

## 1. 环境准备

- Python 3.12（打包产物中的 `python312.dll` 对应 3.12）
- 建议使用项目内 `.venv`：

```bash
python -m venv .venv
.venv\Scripts\activate          # Windows
pip install -r requirements.txt
```

> `requirements.txt` 保留了历史可选的网络/数据库/可视化依赖；CLI 与 TUI
> 实际只用 `pyyaml`、`textual`（以及预留 `database/` 模块所需的
> `sqlalchemy`）。只做扫描/打包时安装这三项即可。
>
> 若移动过 Python 安装位置导致 `.venv\Scripts\python.exe` 报
> “No Python at ...”，修改 `.venv\pyvenv.cfg` 中的 `home` / `base-prefix`
> 指向当前 Python，或直接重建虚拟环境。

## 2. 运行

```bash
# 主入口：Textual TUI
python tui.py

# 命令行（无交互）
python -m src.main --network 192.168.1.0/24
python -m src.main --network 10.3.0.0/16 --force
python -m src.main --network 192.168.1.0/24 --output result.csv --format csv

# 旧版交互提示
python run.py
```

TUI 快捷键：`s` 扫描选中网段、`a` 扫描全部网段、`e` 导出、`f` 过滤、
`q` 退出。

## 3. 界面语言（i18n）：切换、测试与排障

### 3.1 切换语言

支持简体中文与英文，三种方式（优先级从高到低）：

```bash
# 1) 环境变量（最高优先级，会覆盖配置文件与 --lang）
$env:LAN_SCANNER_LANG = 'en'        # PowerShell
set LAN_SCANNER_LANG=en             # cmd
LAN_SCANNER_LANG=zh python tui.py   # bash
python tui.py

# 2) 配置文件：config/config.yaml 顶层
#    language: auto   # 跟随系统（默认）
#    language: zh
#    language: en
python -m src.main --network 192.168.1.0/24

# 3) CLI 参数（只影响本次 CLI 运行）
python -m src.main --network 192.168.1.0/24 --lang en
```

`auto`（或省略 `language`）时自动识别系统界面语言：Windows 读取
`GetUserDefaultUILanguage`，Linux / macOS 读取 `LANGUAGE` / `LC_ALL` /
`LC_MESSAGES` / `LANG`，识别不出时默认英文。

### 3.2 测试方式

```bash
pytest tests/test_i18n.py -v     # 语言解析优先级、系统识别、t()/localize_value
pytest tests -q                  # 全量（conftest 已把默认语言固定为 zh）
```

`tests/conftest.py` 会把测试默认语言固定为 `zh`，以免开发机系统语言不同导致
断言漂移；需要验证英文时在用例内显式切换并在结束后复位：

```python
from src.utils.i18n import localize_value, reset_language, set_language

def test_english_value():
    set_language('en')
    try:
        assert localize_value('未知') == 'Unknown'
    finally:
        reset_language()
```

### 3.3 排障：乱码 / 语言没切

| 现象 | 排查与处理 |
|------|------------|
| 中文显示成 `????` 或方框 | Windows 控制台代码页不是 UTF-8：先执行 `chcp 65001`，或设置 `PYTHONUTF8=1` 后重跑；`build.py` 打包的 exe 已在启动时强制 stdout/stderr 为 UTF-8，源码运行时才需要手动处理 |
| emoji / 中文让程序崩溃（`UnicodeEncodeError`） | 老的 GBK 控制台无法编码 emoji；用 `chcp 65001` 或改用 Windows Terminal，打包产物已内置 UTF-8 处理 |
| 设置了 `language: en` 但界面仍是中文 | 检查是否存在 `LAN_SCANNER_LANG`（优先级更高）；该变量在 TUI 启动时读取，修改后需**重启**程序；确认改的是项目根目录下的 `config/config.yaml` |
| `--lang en` 不生效 | 环境变量优先；确认参数位于 `python -m src.main` 之后；`run.py` / TUI 不解析 `--lang`，用环境变量或配置项切换 |
| 数据值仍是中文（设备类型 / 厂商） | 这是有意设计：数据层保持稳定中文值，展示与导出经 `localize_value()` 转换；若某值未翻译，在 `src/utils/i18n.py` 的 `_VALUE_TRANSLATIONS` 中补充映射 |
| 测试断言中英混杂 | 用例未固定语言；参考 3.2 使用 `set_language()` / `reset_language()`，或依赖 `conftest.py` 的 zh 默认值 |

## 4. 测试

```bash
pytest tests -q
pytest tests/test_scanner.py -v
pytest tests/test_i18n.py -v            # 中英双语回归
pytest tests/test_tui_logging.py -v     # TUI 日志隔离回归
```

改动 TUI / 日志相关代码后，除单元测试外建议在**真实控制台**里跑一次
`python tui.py`，确认扫描时终端不会被普通日志文本覆盖。

## 5. 打包

```bash
pip install -r requirements.txt pyinstaller
python build.py
# 产物：dist/lan-scanner/lan-scanner.exe
```

`build.py` 会先强制 stdout/stderr 使用 UTF-8，避免中文 Windows 控制台
（GBK）无法输出 emoji 而崩溃。新增 `src/` 子模块时要同步
`--hidden-import`（参见 `AGENTS.md`）。

## 6. 日志约定

- 一律使用 `from ..utils.logger import setup_logger`，
  `logger = setup_logger(__name__)`，禁止 `print()` 输出诊断信息。
- **不要**自行创建 `logging.StreamHandler(sys.stdout)`：TUI 的静音依赖
  `src/utils/logger.py` 的共享控制台流。自行创建的 handler 会绕过闸门，
  可能在 Textual 界面上打出原始日志。
- 需要让某行日志进入 TUI 面板，只需使用命名 logger；桥接 handler 会自动
  挂到所有 `src.*` logger 上。

## 7. TUI 日志隔离排查

如果再次出现“扫描时后台日志突破 TUI”：

1. 确认运行的是 `python tui.py` 或新构建的 exe，而不是旧产物；
2. 检查是否有新代码直接 `print()` 或自建 `StreamHandler`；
3. 检查是否新增了 `src.` 之外的顶层包（其 logger 不受 `src.*` 闸门管理，
   且 TUI 不会桥接）。必要时在 `src/tui/log_bridge.py` 的
   `iter_src_loggers()` 与静音逻辑中扩展匹配范围；
4. 用 `python -m pytest tests/test_tui_logging.py -v` 验证闸门、
   lastResort 与扫描期间零终端写入这三条回归。

## 8. OUI 数据维护

```bash
python tools/audit_oui.py --oui-csv config/mac_vendor.db
python tools/build_oui_corrections.py --oui-csv oui.csv
```

运行时 `config/mac_vendor.db` 优先于内置 OUI 表；`oui_corrections.py`
由工具生成，不要手工修改。

## 9. 仓库文件整理说明

2026-12-02 已按确认清理以下旧文件 / 目录（合计释放约 60 MB）：

| 已删除 | 原因 |
|--------|------|
| `1.py` | 未完成的口令哈希草稿（引用未定义的 `common_passwords`，无法运行） |
| `chat_export_20260616_181201.md` | 旧工作区的会话导出，非项目文档 |
| `dist/lan-scanner.zip` | 2026-06 的旧发布包（不含 TUI，已被 `dist/lan-scanner/` 取代） |
| `setup.py` | 旧打包元数据，`packages` 映射与入口点均已失效 |
| `build/` | PyInstaller 临时目录，可随时由 `python build.py` 重建 |
| `__pycache__/`、`.pytest_cache/` | Python / pytest 缓存，导入或测试时自动重建 |
| `output/scan_result_20261124_*` | 2026-11-24 的旧示例导出文件 |

仍然保留：

| 文件 / 目录 | 说明 |
|-------------|------|
| `IMPROVEMENTS.md` | 2026-10 的性能 / 安全 / MAC 改进历史 |
| `lan-scanner.spec` | PyInstaller 每次 `build.py` 打包时自动生成，打包流程不读取它 |
| `.idea/`、`.zcode/`、`.workbuddy/` | 本地 IDE / 会话元数据，已被 `.gitignore` 忽略 |
| `.venv/` | 开发虚拟环境 |
| `dist/lan-scanner/` | 当前可执行产物，不要删除 |

> `.gitignore` 覆盖虚拟环境、构建产物、缓存、日志与本地草稿；
> 版本库中只应保留源码、配置、测试与文档。
