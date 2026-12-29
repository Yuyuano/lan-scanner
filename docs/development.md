# 开发与验证指南

## 1. 环境准备

- Python 3.12（打包产物中的 `python312.dll` 对应 3.12）
- 构建 Windows 安装包还需要 Inno Setup 6.5+ / 7（本地开发机安装在 `D:\Inno Setup 7`）
- 构建 Linux AppImage 需要 `appimagetool`（`build_linux.py` 会自动下载到
  `build/tools/`，也可用 `--appimagetool` 指定本地文件；无需 FUSE）
- 构建 macOS `.app` 需要 macOS（`codesign`、`ditto` 系统自带）；跨平台产物无法交叉编译
- 建议使用项目内 `.venv`：

```bash
python -m venv .venv
.venv\Scripts\activate          # Windows
source .venv/bin/activate      # Linux / macOS
pip install -r requirements.txt          # 运行时依赖（pyyaml + textual）
# 或只装开发 / 测试 / 打包所需
pip install -r requirements-dev.txt
```

> 运行时依赖只有 `pyyaml`（配置解析）与 `textual`（TUI）两个：扫描历史走标准库
> `sqlite3`，告警走标准库 `urllib` / `smtplib`，**不再有任何 ORM**。只做扫描/
> 打包时安装 `requirements-dev.txt` 即可，CI 用的也是这份依赖。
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
python -m src.main --network 192.168.1.0/24 10.0.0.0/24   # 多个网段同时扫描
python -m src.main -n 192.168.1.0/24,10.0.0.0/24 -p 22,80,443   # 指定多个端口
python -m src.main --network 10.3.0.0/16 --force
python -m src.main --network 192.168.1.0/24 --output result.csv --format csv

# 旧版交互提示
python tui.py          # TUI
python -m src.main     # CLI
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
| `--lang en` 不生效 | 环境变量优先；确认参数位于 `python -m src.main` 之后；TUI 不解析 `--lang`，用环境变量或配置项切换 |
| 数据值仍是中文（设备类型 / 厂商） | 这是有意设计：数据层保持稳定中文值，展示与导出经 `localize_value()` 转换；若某值未翻译，在 `src/utils/i18n.py` 的 `_VALUE_TRANSLATIONS` 中补充映射 |
| 测试断言中英混杂 | 用例未固定语言；参考 3.2 使用 `set_language()` / `reset_language()`，或依赖 `conftest.py` 的 zh 默认值 |
| macOS 上扫 `127.0.0.0/30` 得到 0 台设备 | 平台差异，非缺陷：macOS 的 `lo0` 只应答 `127.0.0.1`，`127.0.0.2` 100% 丢包；而默认配置又排除了 `127.0.0.1`。冒烟测试改用 `--network 127.0.0.1/32` + 空 `network.exclude_ips` 配置 |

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

### 5.1 打包 PyInstaller 产物（各平台共用）

```bash
pip install -r requirements-dev.txt
python build.py
# Windows 产物：dist/lan-scanner/lan-scanner.exe（onedir，含 _internal/）
# Linux / macOS 产物：dist/lan-scanner/lan-scanner
```

`build.py` 在 Windows 上会先强制 stdout/stderr 使用 UTF-8，避免中文控制台
（GBK）无法输出 emoji 而崩溃；`--icon` 只在 Windows 传入
`assets/lan-scanner.ico`（Linux 图标由 AppImage 脚本携带，macOS 图标写入 `.app`
的 Info.plist）。新增 `src/` 子模块时要同步 `--hidden-import`（打包细则见
`docs/agent-guides/packaging.md`），可用 `python tools/check_pyinstaller_hidden_imports.py`
检查是否漏加。

> PyInstaller 不支持交叉编译：Linux 包必须在 Linux 上构建，macOS `.app` 必须在
> macOS 上构建。CI 已按平台拆分 job（见第 10 节）。

### 5.2 构建 Windows 安装包

前置条件：已安装 Inno Setup 6.5+ / 7。`build_installer.py` 按以下顺序定位
`ISCC.exe`：

1. `--iscc PATH` 参数；
2. 环境变量 `INNO_SETUP_DIR`（可指向安装目录）或 `INNO_SETUP_ISCC` / `ISCC`（指向 exe）；
3. `PATH` 中的 `ISCC`；
4. 卸载注册表项（Inno Setup 安装时写入的 `InstallLocation`）；
5. `Program Files` / `Program Files (x86)` 下的 `Inno Setup*` 目录。

```bash
# 复用现有 dist/lan-scanner/，只生成安装包
python build_installer.py --skip-build

# exe 不存在时先自动执行 build.py，再生成全部产物
python build_installer.py

# 强制重新打包 exe
python build_installer.py --rebuild

# 本地 Inno Setup 装在非默认目录时
python build_installer.py --skip-build --iscc "D:\Inno Setup 7"
# 或（当前会话）
$env:INNO_SETUP_DIR = 'D:\Inno Setup 7'
```

产物：

| 路径 | 说明 |
|------|------|
| `dist/installer/LAN-Scanner-<版本>-Setup.exe` | 安装包（中 / 英向导，默认当前用户安装） |
| `dist/LAN-Scanner-<版本>-portable.zip` | 便携版（zip 内为 `lan-scanner/` 目录，含 README 与 LICENSE） |
| `dist/SHA256SUMS.txt` | 上述文件的 SHA-256 校验和 |

其他参数：`--no-zip`（不生成便携版）、`--no-checksums`（不生成校验和）、
`--version X.Y.Z`（覆盖版本号，默认读取 `src/__init__.py`）。

安装脚本 `installer/lan-scanner.iss` 的要点：

- `AppId` 固定为发布时生成的 GUID，**不要修改**，否则升级安装会变成另一个程序；
- 默认 `PrivilegesRequired=lowest`（当前用户、无需管理员），
  `PrivilegesRequiredOverridesAllowed=dialog commandline` 允许安装时切换为所有用户
  或使用 `/ALLUSERS`；
- `[Dirs]` 给 `{app}\output` 授予 `users-modify`，因此“所有用户”安装到
  Program Files 后，普通用户仍可导出扫描结果；
- 安装目录附带 `README.md` 与 `LICENSE.txt`，并在许可协议页显示 LICENSE；
- 卸载时仅删除空的 `output\`，用户导出的报告会保留。

手动调试脚本（不推荐，版本号需自己传）：

```powershell
& "D:\Inno Setup 7\ISCC.exe" /DAppVersion=1.3.0 /DAppVersionNumeric=1.3.0.0 `
  installer\lan-scanner.iss
```

验证安装包（静默安装到临时目录，检查文件 / 快捷方式 / 卸载入口，再静默卸载）：

```powershell
$setup = 'dist\installer\LAN-Scanner-1.3.0-Setup.exe'
$target = 'D:\__lan_scanner_install_test'
Start-Process $setup -ArgumentList '/VERYSILENT','/SUPPRESSMSGBOXES',
  '/NORESTART','/CURRENTUSER',"/DIR=$target" -Wait
Test-Path "$target\lan-scanner.exe"                     # True
Test-Path "$env:APPDATA\Microsoft\Windows\Start Menu\Programs\LAN Scanner"
Start-Process "$target\unins000.exe" -ArgumentList '/VERYSILENT','/SUPPRESSMSGBOXES','/NORESTART' -Wait
Test-Path $target                                        # False
```

### 5.3 构建 Linux AppImage 与 tar.gz

```bash
# 在 Linux 上执行；缺少 dist/lan-scanner 时会自动先运行 build.py
python build_linux.py

# 复用现有产物
python build_linux.py --skip-build

# 只生成 tar.gz / 只生成 AppImage
python build_linux.py --skip-build --no-appimage
python build_linux.py --skip-build --no-tarball

# 手动指定 appimagetool（默认下载到 build/tools/，可用 APPIMAGETOOL 环境变量）
python build_linux.py --skip-build --appimagetool ./appimagetool-x86_64.AppImage
```

产物：

| 路径 | 说明 |
|------|------|
| `dist/LAN-Scanner-<版本>-linux-<arch>.AppImage` | AppDir 内含 `AppRun`、`lan-scanner.desktop`（`Terminal=true`）与 PNG 图标 |
| `dist/LAN-Scanner-<版本>-linux-<arch>.tar.gz` | `lan-scanner/` 目录 + README + LICENSE + `RUNNING.txt` |
| `dist/SHA256SUMS-linux-<arch>.txt` | 上述文件的 SHA-256 校验和 |

要点：

- `AppRun` 通过 `readlink -f "$0"` 定位挂载点，再把参数透传给
  `usr/bin/lan-scanner/lan-scanner`；
- 由于 TUI 需要终端，`.desktop` 必须设置 `Terminal=true`；
- 脚本用 `appimagetool --appimage-extract-and-run` 运行，CI 无 FUSE 也能打包；
- 架构标识由 `platform.machine()` 归一化为 `x86_64` / `aarch64`。

### 5.4 构建 macOS `.app`

```bash
# 在 macOS 上执行；缺少 dist/lan-scanner 时会自动先运行 build.py
python build_macos.py

# 复用产物 / 不压缩 / 跳过 ad-hoc 签名
python build_macos.py --skip-build
python build_macos.py --skip-build --no-zip
python build_macos.py --skip-build --no-sign
```

产物：

| 路径 | 说明 |
|------|------|
| `dist/LAN Scanner.app` | 应用束（`Contents/MacOS/lan-scanner` 启动器 + `Contents/Resources/lan-scanner/` 载荷） |
| `dist/LAN-Scanner-<版本>-macOS-<arch>.zip` | 使用 `ditto -c -k --keepParent` 压缩，保留符号链接与执行权限 |
| `dist/SHA256SUMS-macos-<arch>.txt` | 上述文件的 SHA-256 校验和 |

要点：

- TUI 需要 TTY：`Contents/MacOS/lan-scanner` 在终端中直接执行时 `exec` 载荷；
  Finder 双击（无 TTY）时通过 `open -a Terminal Contents/Resources/launch.command` 打开终端；
- `Info.plist` 的 `CFBundleIconFile` 指向 `lan-scanner.icns`（`tools/make_icons.py` 生成）；
- 默认执行 `codesign --force --deep --sign -`（ad-hoc）；正式分发应换用 Developer ID
  并公证（notarize）；
- 安装目录只读：TUI 的相对导出目录会落到
  `~/Library/Application Support/LAN Scanner/output/`（见 `src/utils/paths.py`）。

### 5.5 打包相关排障

| 现象 | 处理 |
|------|------|
| `未找到 Inno Setup 编译器 ISCC.exe` | 安装 Inno Setup，或 `--iscc "D:\Inno Setup 7"`，或设置 `INNO_SETUP_DIR` |
| 安装包版本号仍是旧值 | 修改 `src/__init__.py` 的 `__version__` 后重新运行（不要只改 ISS） |
| `--skip-build` 报找不到产物 | 先运行 `python build.py`，或去掉 `--skip-build` |
| 中文安装界面缺失 | 确认 Inno Setup 的 `Languages\ChineseSimplified.isl` 存在；脚本会自动检测，缺失时回退英文 |
| 打包后运行报 `ModuleNotFoundError` | 运行 `python tools/check_pyinstaller_hidden_imports.py`，把缺失模块补进 `build.py` 的 `--hidden-import` |
| 安装后导出失败（所有用户安装） | 确认安装器创建的 `output\` 目录带有 Users:Modify 权限；或改用当前用户安装 |
| `build_linux.py` 下载 appimagetool 失败 | 手动下载 `appimagetool-<arch>.AppImage`，用 `--appimagetool` 或 `APPIMAGETOOL` 指定；或加 `--no-appimage` 只构建 tar.gz |
| AppImage 启动后立刻退出 | 确认是从终端启动（TUI 需要 TTY）；桌面启动时 `.desktop` 的 `Terminal=true` 是否生效；`AppRun` 会自动尝试 `x-terminal-emulator` 等终端 |
| AppImage 报 `error loading libfuse.so.2` | 安装 FUSE 2（Ubuntu 22.04 `libfuse2`，24.04+ `libfuse2t64`），或用 `--appimage-extract-and-run` 运行 |
| macOS 提示“无法打开，因为无法验证开发者” | 右键 → 打开；或 `xattr -dr com.apple.quarantine "/Applications/LAN Scanner.app"`；正式分发请签名并公证 |
| macOS 双击 `.app` 没有界面 | 检查 `Contents/Resources/lan-scanner/lan-scanner` 是否存在且可执行；启动器会通过 Terminal 运行它 |
| Linux / macOS 上导出失败 | 安装目录只读，相对输出目录会落到用户数据目录（`~/.local/share/lan-scanner/output` 或 `~/Library/Application Support/LAN Scanner/output`） |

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
| `lan-scanner.spec` | PyInstaller 每次 `build.py` 打包时自动生成，打包流程不读取它 |
| `.idea/`、`.zcode/`、`.workbuddy/` | 本地 IDE / 会话元数据，已被 `.gitignore` 忽略 |
| `.venv/` | 开发虚拟环境 |
| `dist/lan-scanner/` | 当前可执行产物，不要删除 |

> `.gitignore` 覆盖虚拟环境、构建产物、缓存、日志与本地草稿；
> 版本库中只应保留源码、配置、测试与文档。

## 10. CI（GitHub Actions）

工作流位于 `.github/workflows/`：

| 文件 | 触发条件 | 内容 |
|------|----------|------|
| `ci.yml` | push / PR 到 `main`、手动触发 | `lint`：ruff 定向检查（E9/F63/F7/F82）+ PyInstaller 隐藏导入一致性；`test`：Windows / Linux / macOS 矩阵运行 `pytest tests -q`；非 PR 事件另跑 `package-windows`（exe + 安装包）、`package-linux`（AppImage + tar.gz）、`package-macos`（arm64 + x86_64 `.app`）并上传 artifact |
| `release.yml` | 推送 `v*` 标签 | `verify`：校验标签与 `src/__init__.py` 版本一致 → 跑检查/测试；随后并行构建 Windows / Linux / macOS 产物，最后由 `publish` 汇总创建 GitHub Release |

Windows 打包 job 通过复合 Action `.github/actions/setup-inno-setup/` 下载并静默
安装固定版本 Inno Setup 7.1.1（官方 GitHub Release 资产 `innosetup-7.1.1-x64.exe`），
安装完成后把 `INNO_SETUP_DIR` 写入环境变量，供 `build_installer.py` 自动定位
`ISCC.exe`；升级 Inno Setup 时同步更新 Action 里的下载 URL。

Linux job 在 `ubuntu-22.04` / `ubuntu-22.04-arm` 上分别构建 x86_64 与 aarch64（较旧的
glibc，兼容更多发行版），并安装 `desktop-file-utils` 供 appimagetool 校验桌面入口；
macOS job 使用 `macos-15-intel`（x86_64）与 `macos-latest`（arm64）两个 runner。
平台产物无法交叉编译，因此各平台/架构都用原生 runner。

CI 使用 `requirements-dev.txt` 而不是 `requirements.txt`：后者包含 scapy、pandas、
matplotlib、netifaces 等历史可选项，其中 `netifaces` 没有 cp312 预编译 wheel，在
CI 上会触发源码编译且并非运行/测试所需。精简依赖可显著缩短 CI 时间并避免这类失败。

CI 与本地等价命令：

```bash
# ruff（与 CI 完全一致，--isolated 避免受本机配置影响）
python -m ruff check --isolated --select E9,F63,F7,F82 .

# 隐藏导入一致性
python tools/check_pyinstaller_hidden_imports.py

# 测试
python -m pytest tests -q
```

`lint` 的 ruff 规则是有意收窄的：项目历史代码没有统一格式化，全量规则会产生大量
无关告警；这里只拦截语法错误、未定义名称等会让 CI/打包直接失败的问题。

## 11. 发布流程

1. **确定版本号**：修改 `src/__init__.py` 的 `__version__`（例如 `1.2.0`），同步更新
   `README.md` 顶部版本行与 `CHANGELOG.md`（新增对应小节）。
2. **本地验证**（可选但推荐）：

   ```bash
   python -m pytest tests -q
   python tools/check_pyinstaller_hidden_imports.py
   python build_installer.py --rebuild      # Windows
   python build_linux.py --skip-build       # Linux
   python build_macos.py --skip-build       # macOS
   ```

3. **提交并打标签**：

   ```bash
   git add -A
   git commit -m "release: v1.2.0"
   git tag v1.2.0
   git push origin main
   git push origin v1.2.0
   ```

4. **等待 Release 工作流**：在 Actions 中确认 `Release` 成功；若标签与
   `__version__` 不一致，工作流会直接失败并提示先改版本号。
5. **检查 Release 资产**：应包含
   `LAN-Scanner-<版本>-Setup.exe`、`LAN-Scanner-<版本>-portable.zip`、
   `LAN-Scanner-<版本>-linux-<arch>.AppImage`、`LAN-Scanner-<版本>-linux-<arch>.tar.gz`、
   `LAN-Scanner-<版本>-macOS-arm64.zip`、`LAN-Scanner-<版本>-macOS-x86_64.zip`，
   以及各平台 `SHA256SUMS*.txt`。标签名包含 `-`（如 `v1.2.0-rc1`）时会自动标记为
   prerelease。
6. **失败重试**：修复问题后删除并重新推送标签（`git tag -d` + 远端删除），
   或直接用 Actions 的 “Re-run jobs”。

> 版本号必须与标签一致：安装包名称、Windows 版本资源与 Release 标题都取自
> `src/__init__.py`；不要手工改 `installer/lan-scanner.iss` 里的版本。
