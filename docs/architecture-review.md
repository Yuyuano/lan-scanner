# 架构梳理报告

> 日期：2026-12-29　范围：`src/` 全量 10901 行 + 构建脚本 / CI / 文档
> 配套阅读：`docs/architecture.md`（现状描述）、`docs/review-2026-12-29.md`（2026-12-29 审计原文）

## 1. 总体结论

这是一个**边界清晰、依赖方向正确的小型分层系统**，不是需要重构的"面条"：

- 依赖方向单一：`utils` ← `analyzer` ← `scanner` ← `{main, tui}`，无环、无反向引用；
- `utils` 零 UI 依赖，`analyzer` 零 IO，第三方依赖只有 `pyyaml` + `textual`；
- 数据层只用标准库 `sqlite3`，告警只用标准库 `urllib` / `smtplib`；
- 配置面已收敛：`config/config.yaml` 的**每个键都有真实消费点**；
- 仓库内已无已知死代码（本次清理后）。

真正需要持续关注的是**三处结构性热点**：两个超大文件、若干"逻辑两份"的重复实现，
以及若干隐式契约（靠注释而非类型维持）。详见第 4 节。

## 2. 分层与依赖边

```
tui.py ──► src.main ──► src.scanner ──► src.analyzer ──► src.utils
   │            │            │               │
   │            ├─► src.database.history      └─► src.utils.export
   │            └─► src.alert.notifier
   └─► src.tui.app ─► src.tui.worker ─► src.scanner
                └─► src.tui.log_bridge ─► src.utils.logger
```

实测引用密度（`src/` 内部相对导入）：

| 被依赖模块 | 引用处数 | 说明 |
|---|---|---|
| `utils.logger` | 15 | 每个模块都要一个 logger，是最稳定的公共接口 |
| `utils.i18n` | 15 | 文案层统一入口 |
| `utils.network` | 9 | IP / 网段 / 端口解析与平台探测 |
| `utils.mac` | 5 | MAC 规范化与 OUI 工具 |
| `utils.paths` | 5 | 只读安装目录下的用户数据 / 配置目录 |
| `utils.config` | 3 | YAML 配置加载 |
| `utils.export` | 2 | 导出层 |
| `database.history` | 2 | `main`（CLI）与 `tui/app.py`（TUI）各一处 |
| `alert.notifier` | 1 | 只被 `main.run_watch()` 调用 |

> 统计口径：`src/` 内形如 `from …<模块> import` 的 import 语句行数，含同包相对导入。

依赖密度健康：没有模块被反向依赖，也没有"万能工具"被 20+ 处引用。

## 3. 入口与调用链

入口已收敛为两个，且**不再有第三份重复实现**（`run.py` 已删除）：

| 入口 | 触发 | 结果 |
|---|---|---|
| `tui.py` 无参或未知参数 | Textual TUI 全屏 | 扫描 → 结果表 → 导出 |
| `tui.py` 带 CLI 选项 | 转发 `src.main` | argparse + 语义化退出码 |
| `python -m src.main` | 直接 CLI | 同上 |

CLI 与 TUI 共享同一套扫描、分析、导出、历史与告警模块；`main.py` 直接调用
`scanner.print_results()`，TUI 则用自己的表格渲染，两者的**数据**同源、**排版**分属
各自呈现层——这是合理的重复，不是应该合并的重复。

## 4. 耦合热点（按建议处理顺序）

### 4.1 `src/utils/network.py` — 1221 行 ★★★

**现状**：一个文件里同时住着

- 纯解析函数：IPv4 校验、网段解析、端口表达式、ARP 文本解析；
- 有 IO 的探测函数：本机 IP、网关、网段发现、主机名解析；
- 子进程封装：ping / arp / netstat / ipconfig 的跨平台调用与编码回退。

**为什么是问题**：纯函数与 IO 函数混住，导致「IP 与网段解析」这类最该被属性测试覆盖的
逻辑无法脱离 IO 独立验证；平台分支（Windows / Linux / macOS）散落在同一个文件里，
每加一个平台特性都要在 1200 行里找位置。

**建议**：拆成 `netparse.py`（纯函数，零 IO）与 `discovery.py`（IO + 子进程）。
需要同步 `src/utils/__init__.py` 的导出、`tests/test_platform.py` 的导入路径，
以及 `src/utils/Agent.md` 的文件表。

**代价** 中 · **收益** 中-高 · **建议时机** 下一个版本。

### 4.2 `src/tui/app.py` — 1255 行 ★★

**现状**：布局 + 7 类弹窗 + 结果表 + 过滤 + 日志面板 + 导出 + 快捷键 + 扫描状态。

**为什么现在不动**：v1.3.0 刚给这个文件加过「停止扫描」「状态列」「只看变化」三组逻辑，
它是当前回归风险最高的文件；在没有第二个失败案例驱动之前拆分，容易把刚修好的
取消 / diff 语义切碎。

**建议时机**：v1.4 之后，先拆弹窗（每类一个模块），再考虑把结果表数据抽成独立的
`DataTable` 子类。

### 4.3 网段描述逻辑的两份实现 ★

`src/tui/worker.py` 有 `describe_network()` / `is_large_network()`，CLI 侧对"大网段"
的判定与提示文案另写了一份。`run.py` 删除后，重复从三份降到两份，但问题仍在：
**"超限"是业务规则，应该只有一处判定**。

**建议**：把"是否超限 / 超限后怎么办"下沉到 `utils/network.py`，返回结构化结果，
文案由各呈现层自行包装（数据与文案必须分离，这是 i18n 既有约定）。

**代价** 低 · **收益** 低-中。

### 4.4 `src/analyzer/vendor_db.py` — 1042 行 ★

内置 OUI 数据与查表逻辑混在一个文件，靠"勿手改"注释维持纪律。数据是生成物，
逻辑是手写代码，混在一起迟早出事。

**建议**：数据表单独成 `vendor_data.py`（生成物 + 明确的头部横幅），逻辑留在
`vendor_db.py`。顺带把 `tools/build_oui_corrections.py` 的输出指向一并对齐。

**代价** 低 · **收益** 中（防手改事故）。

## 5. 其它发现

| # | 级别 | 位置 | 问题 | 处理 |
|---|---|---|---|---|
| A1 | 中 | `build_installer.py` / `build_linux.py` / `build_macos.py`（594 / 530 / 433 行） | 三个平台脚本结构高度相似，公共部分（签名、校验和、载荷准备）曾有 3 份实现 | 已由 `tools/buildlib.py` 收拢大部分；剩余差异是平台特有的，**不要为对称而对称** |
| A2 | 低 | `src/scanner/arp_scanner.py` | `refresh_cache()` 零调用 | **有意保留**：系统级邻居表刷新必须显式 `allow_system_flush=True`，属 opt-in 公共能力，不是死代码。已在 `Agent.md` 注明 |
| A3 | 低 | `tests/` | 427 用例，CI 覆盖率门槛 58%（基线 61%） | 门槛可随覆盖率提升逐步加码 |
| A4 | 低 | `mypy.ini` | 严格类型只覆盖 5 个核心模块 | 渐进式策略，有意为之；扩面时逐模块加 `[mypy-<dotted.module>]` 段，不要整体降级 |
| A5 | 低 | `src/utils/__init__.py` | 一次性 re-export 了 20+ 名字 | 调用方因此不必知道 `utils` 内部文件划分；但它让 `utils` 拆分的迁移成本变高，拆分时同步更新即可 |

## 6. 明确不推荐做的事

这几条都是曾经踩过或容易被"顺手优化"引入的坑：

1. **不要引入 ORM**（`src/database/history.py` 的标准库 `sqlite3` 已够用，
   ORM 会让每个打包产物多背约 30MB）；
2. **不要为每台设备单独读 ARP**（批量扫描共享同一张 ARP 表）；
3. **不要让 `utils` 反向依赖 `scanner` / `tui`**；
4. **不要在 `src/` 内用绝对导入**（`from src.xxx import ...` 会让模块同时依赖
   "包上下文"与"工作目录"，是 `src/main.py` 此前的问题）；
5. **不要让 `config.yaml` 出现没有消费点的键**。

## 7. 建议优先级

| 优先级 | 事项 | 预估 | 风险 | 建议时机 |
|---|---|---|---|---|
| P1 | `utils/network.py` 拆分：纯解析 vs IO | 1–2 天 | 中 | v1.4 |
| P2 | 网段"超限"判定下沉到 `utils` | 0.5 天 | 低 | v1.4 |
| P3 | `vendor_db` 数据与逻辑分离 | 0.5 天 | 低 | v1.4 |
| P4 | `tui/app.py` 拆分弹窗 | 2–3 天 | 中-高 | v1.5 及以后 |
| P5 | mypy 严格类型覆盖面扩到 `scanner` / `export` | 逐模块 | 低 | 持续 |

> 本次卫生清理已完成的项见 `CHANGELOG.md` 的 Unreleased 段；
> 2026-12-29 审计的原始条目与落地对照见 `docs/review-2026-12-29.md`。
