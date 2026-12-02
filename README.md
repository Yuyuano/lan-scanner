# 🔍 LAN Scanner Pro

局域网设备探测工具 — 提供 **Textual 全屏 TUI** 与命令行两种形态，支持设备类型识别、MAC 厂商识别、端口扫描、跨网段扫描与多格式导出。

## 📋 功能特性

| 功能 | 状态 | 说明 |
|------|------|------|
| TUI 界面 | ✅ | Textual 全屏界面：网段列表、进度、日志面板、结果表、导出弹窗 |
| 基础扫描 | ✅ | IP、MAC 地址、主机名 |
| MAC 厂商识别 | ✅ | 内置 980+ OUI；支持 IEEE 全量数据覆盖、随机 MAC 识别 |
| 设备类型识别 | ✅ | 自动分类（虚拟机、路由器、手机等） |
| 端口扫描 | ✅ | 检测 40+ 常见端口，单一共享线程池批量并发 |
| 跨网段扫描 | ✅ | 自动发现所有本地网段；大网段确认后强制全扫描 |
| 报告生成 | ✅ | CSV/JSON/HTML/Markdown，已做转义防注入 |
| 一键打包 | ✅ | `python build.py` → `dist/lan-scanner/lan-scanner.exe`（onedir） |

## 🖥️ 运行

```bash
# 1) 安装依赖（TUI/CLI 实际只需 pyyaml、textual；database 预留模块需要 sqlalchemy）
pip install -r requirements.txt

# 2) 主入口：全屏 TUI
python tui.py

# 3) 命令行（无交互，适合脚本/自动化）
python -m src.main --network 192.168.1.0/24
python -m src.main --network 10.3.0.0/16 --force
python -m src.main --network 192.168.1.0/24 --output result.csv --format csv

# 4) 旧版提示符交互（源码运行兜底）
python run.py
```

TUI 快捷键：`s` 扫描选中网段、`a` 扫描全部网段、`e` 导出、`f` 过滤、`q` 退出。
选择超过默认上限的大网段（如 `/16`）时会弹窗确认强制全扫描。

## 📁 项目结构

```
lan_scanner/
├── tui.py                      # TUI 入口 / PyInstaller 打包入口
├── run.py                      # 旧版交互式入口（备用）
├── build.py                    # 一键打包（PyInstaller onedir）
├── requirements.txt            # 依赖清单
├── AGENTS.md                   # 架构、约定与开发指引（权威）
├── README.md                   # 项目说明
├── CHANGELOG.md                # 变更记录（2026-12-02 TUI 日志隔离修复）
├── IMPROVEMENTS.md             # 历史改进说明（性能/安全/MAC 匹配）
├── config/
│   └── config.yaml             # 扫描、网络、日志、导出配置
├── src/
│   ├── main.py                 # CLI 入口
│   ├── tui/
│   │   ├── app.py              # Textual App：布局、弹窗、快捷键
│   │   ├── worker.py           # 后台扫描编排 + 阶段文案
│   │   └── log_bridge.py       # 日志面板桥接 + 控制台日志隔离
│   ├── scanner/                # ping / ARP / 端口 / 总编排
│   ├── analyzer/               # MAC 厂商、设备类型、OS 检测、OUI 数据
│   ├── utils/                  # logger / 网络 / MAC / 配置 / 导出
│   └── database/               # 预留 SQLAlchemy 持久化层（暂未接入）
├── tools/
│   ├── audit_oui.py            # 对照 IEEE 注册表审计内置 OUI
│   ├── build_oui_corrections.py# 生成 OUI 修正表
│   └── benchmark.py            # 性能基准
├── tests/                      # pytest（含 TUI 无头测试与日志隔离回归）
├── docs/
│   ├── architecture.md         # 架构说明
│   └── development.md          # 开发 / 测试 / 打包 / 排障
└── output/                     # 默认导出目录
```

## 🧪 测试

```bash
pytest tests -q
```

未安装 `textual` 时 TUI 测试会自动跳过。日志隔离相关回归见
`tests/test_tui_logging.py`。

## 📦 打包为 exe

```bash
pip install pyinstaller
python build.py
# 产物: dist/lan-scanner/lan-scanner.exe
```

> `lan-scanner.spec` 由 PyInstaller 在 `build.py` 打包时按参数自动生成
> （打包流程不反向读取它）；旧的 `setup.py` 已移除。唯一打包路径是
> `build.py`。

## 🔧 TUI 日志说明

Textual 使用终端交替屏幕缓冲区，任何直接写 `sys.stdout` 的日志都会覆盖界面。
本项目在 `tui.py` 入口与 `LanScannerApp` 构造阶段关闭**全局控制台日志闸门**，
并用共享控制台流 + `NullHandler` 兜底，保证：

- 配置加载、模块导入、扫描线程、运行期新导入模块的日志都不会写到终端；
- 日志仍会进入 TUI 的「📋 扫描日志」面板；
- `python -m src.main` / `run.py` 的控制台日志行为保持不变。

细节见 [docs/architecture.md](docs/architecture.md) 第 5 节。

## 🧬 更新 MAC 厂商库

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

## 📊 输出示例

```
======================================================================
📍 本机 IP: 192.168.1.100
🚪 默认网关: 192.168.1.1
📡 扫描网段: 192.168.1.0/24

✅ 发现 4 个活跃设备

序号 IP地址           MAC地址            厂商         设备类型        开放端口
----------------------------------------------------------------------
1    192.168.1.1     aa:bb:cc:dd:ee:ff  TP-Link      路由器         80,443
2    192.168.1.100   11:22:33:44:55:66  本机         计算机         22,80
3    192.168.1.101   77:88:99:aa:bb:cc  Apple        iPhone         -
4    192.168.1.102   dd:ee:ff:00:11:22  QEMU/KVM     虚拟机         22
======================================================================
```

## 🛠️ 后续计划

- [ ] 设备指纹 / 操作系统识别增强
- [ ] 历史记录（接入预留的 `src/database/`）
- [ ] 端口扫描异步化（asyncio）
- [ ] IPv6 扫描
- [ ] 流量监控与告警

## 📄 License

MIT License

## 👥 贡献

欢迎提交 Issue 和 Pull Request！

## 📧 联系

- 作者：小特
- 日期：2026-06-16（2026-12-02 更新 TUI 日志隔离与项目整理）
