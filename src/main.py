#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
LAN Scanner - 主程序入口（纯命令行模式）
"""

import argparse
import copy
import json
import sys
import time
from datetime import datetime
from pathlib import Path
from typing import Dict, List, Optional

# 添加项目根目录到路径
project_root = Path(__file__).parent.parent
sys.path.insert(0, str(project_root))

from src import __version__
from src.database.history import (
    ScanHistoryStore,
    devices_to_snapshots,
    diff_snapshots,
)
from src.scanner import NetworkScanner
from src.utils import load_config, setup_logger
from src.utils.i18n import configure_language, localize_value, t
from src.utils.network import parse_networks, parse_port_spec
from src.utils.paths import user_data_dir

logger = setup_logger(__name__)

# 退出码语义（供脚本 / CI 判断结果）
EXIT_OK = 0          # 扫描完成且发现设备
EXIT_NO_DEVICE = 1   # 扫描完成但没有发现任何设备
EXIT_BAD_ARGS = 2    # 参数错误
EXIT_RUNTIME = 3     # 运行期错误（网络不可用、导出失败等）


def parse_ports(value: str) -> list:
    """
    解析端口参数，支持同时指定多个端口与范围

    兼容 ``22,80,8000-8100``、``22 80``、``22;80`` 等写法。解析逻辑集中在
    :func:`src.utils.network.parse_port_spec`，与 TUI / 扫描器共用一套语法。

    Args:
        value: 端口表达式（字符串或命令行传入的列表）

    Returns:
        list: 端口列表（升序、去重）

    Raises:
        ValueError: 表达式非法
    """
    return parse_port_spec(value)


def _summarize_ports(ports: list, limit: int = 12) -> str:
    """
    把端口列表压缩成便于阅读的区间文本

    Args:
        ports: 升序端口列表
        limit: 最多展示的条目数，超出部分折叠为 “… (+n)”

    Returns:
        str: 形如 ``22, 80, 8000-8100`` 的文本
    """
    if not ports:
        return t("无", "none")

    spans: List[List[int]] = []
    for port in ports:
        if spans and port == spans[-1][1] + 1:
            spans[-1][1] = port
        else:
            spans.append([port, port])

    parts = [str(a) if a == b else f"{a}-{b}" for a, b in spans[:limit]]
    if len(spans) > limit:
        parts.append(
            t("… (+{n} 段)", "… (+{n} more)", n=len(spans) - limit)
        )
    return ', '.join(parts)


def _configure_language_from_argv() -> None:
    """
    在构建 argparse 解析器前先用命令行 --lang 确定界面语言

    argparse 的 description/help/epilog 在构造解析器时求值，
    因此需要先扫描一遍 ``sys.argv``，帮助信息才会是用户指定的语言。
    """
    for index, arg in enumerate(sys.argv[1:]):
        if arg == '--lang':
            if index + 2 < len(sys.argv):
                configure_language(sys.argv[index + 2])
            return
        if arg.startswith('--lang='):
            configure_language(arg.split('=', 1)[1])
            return


def resolve_language(arg_value: Optional[str], config_value: Optional[str]) -> str:
    """
    决定本次运行的界面语言

    三态语义（旧实现把 ``auto`` 与"未传"混为一谈，导致显式 `--lang auto`
    反而被 ``config.yaml`` 的 ``language: zh`` 覆盖）：

    - ``None``（未传 ``--lang``）→ 使用配置文件的值；
    - ``'auto'``（显式传入）→ 强制跟随系统语言，忽略配置；
    - ``'zh'`` / ``'en'`` → 直接使用。

    Args:
        arg_value: 命令行 ``--lang`` 的取值
        config_value: 配置文件里的 ``language``

    Returns:
        str: 传给 :func:`configure_language` 的语言值
    """
    if arg_value is None:
        return config_value or 'auto'
    return arg_value


def parse_args():
    """解析命令行参数"""
    _configure_language_from_argv()

    parser = argparse.ArgumentParser(
        description=t("LAN Scanner - 局域网设备探测工具", "LAN Scanner - LAN device discovery tool"),
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=t(
            """
示例:
  lan-scanner                          # 自动扫描所有网段
  lan-scanner --network 192.168.1.0/24 # 指定网段扫描
  lan-scanner --network 192.168.1.0/24 10.0.0.0/24   # 多个网段同时扫描
  lan-scanner -p 22,80,443,3389          # 同时扫描多个指定端口
  lan-scanner -p 1-1024,8080-8100        # 端口范围
  lan-scanner --network 10.3.0.0/16 --force  # 强制扫描 /16 大网段
        """,
            """
Examples:
  lan-scanner                          # scan all detected networks
  lan-scanner --network 192.168.1.0/24 # scan a specific network
  lan-scanner --network 192.168.1.0/24 10.0.0.0/24   # scan several subnets at once
  lan-scanner -p 22,80,443,3389          # scan several ports at once
  lan-scanner -p 1-1024,8080-8100        # port ranges
  lan-scanner --network 10.3.0.0/16 --force  # force-scan a large /16 network
        """,
        ),
    )

    parser.add_argument(
        "-n", "--network",
        help=t(
            "指定扫描网段，可同时给出多个 (例如: 192.168.1.0/24 10.0.0.0/24，"
            "或 192.168.1.0/24,10.0.0.0/24)",
            "Network(s) to scan at once (e.g. 192.168.1.0/24 10.0.0.0/24, "
            "or a comma-separated list)",
        ),
        type=str,
        nargs='+',
        action='extend',
        default=None
    )

    parser.add_argument(
        "-p", "--ports",
        help=t(
            "指定扫描端口，可同时给出多个 (例如: -p 22,80,443 或 -p 8000-8100 3389)",
            "Port(s) to scan at once (e.g. -p 22,80,443 or -p 8000-8100 3389)",
        ),
        type=str,
        nargs='+',
        action='extend',
        default=None
    )

    parser.add_argument(
        "-w", "--workers",
        help=t("并发线程数 (默认读取配置文件，缺省 100)", "Worker threads (from config, 100 if unset)"),
        type=int,
        default=None
    )

    parser.add_argument(
        "-t", "--timeout",
        help=t("Ping超时时间/秒 (默认读取配置文件，缺省 1)", "Ping timeout in seconds (from config, 1 if unset)"),
        type=float,
        default=None
    )

    parser.add_argument(
        "-o", "--output",
        help=t("输出文件路径（必须在项目目录内）", "Output file path (must be inside the project directory)"),
        type=str,
        default=None
    )

    parser.add_argument(
        "-f", "--format",
        help=t("输出格式 (csv, json, html, markdown)", "Output format (csv, json, html, markdown)"),
        choices=["csv", "json", "html", "markdown"],
        default="csv"
    )

    parser.add_argument(
        "--no-ports",
        help=t("不扫描端口", "Skip port scanning"),
        action="store_true"
    )

    parser.add_argument(
        "--force",
        help=t("强制扫描大网段（如 172.16.0.0/16，最多 65536 个地址，耗时较长）",
               "Force-scan a large network (e.g. 172.16.0.0/16, up to 65536 addresses, time-consuming)"),
        action="store_true"
    )

    parser.add_argument(
        "--no-hostname",
        help=t("不反向解析主机名（可显著加快扫描速度）", "Skip reverse hostname resolution (much faster)"),
        action="store_true"
    )

    parser.add_argument(
        "--json",
        dest="json_output",
        help=t("把结构化结果输出到 stdout（便于脚本 / CI 消费）",
               "Print structured results to stdout (for scripts / CI)"),
        action="store_true"
    )

    parser.add_argument(
        "--ndjson",
        help=t("每台设备输出一行 JSON（流式处理大网段）",
               "Print one JSON object per device (stream large networks)"),
        action="store_true"
    )

    parser.add_argument(
        "--no-history",
        help=t("不写入扫描历史数据库", "Do not write scan history to the database"),
        action="store_true"
    )

    parser.add_argument(
        "--diff",
        nargs='?',
        const='last',
        default=None,
        metavar='REF',
        help=t("与上次扫描（或指定 scan_id）比较，输出新增/下线/端口变化",
               "Diff against the last scan (or a scan_id): new / offline / port changes"),
    )

    parser.add_argument(
        "--watch",
        type=int,
        default=None,
        metavar='SECONDS',
        help=t("定时守护：每隔 N 秒重复扫描，命中变化时按 config.alert 发送告警",
               "Watch mode: rescan every N seconds and notify on changes per config.alert"),
    )

    parser.add_argument(
        "--once",
        action='store_true',
        help=t("配合 --watch：只扫描一轮后退出（便于 cron / 冒烟测试）",
               "With --watch: run a single round then exit (handy for cron / smoke tests)"),
    )

    parser.add_argument(
        "--allow-http",
        dest='allow_http',
        action='store_true',
        help=t("允许明文 http webhook（仅用于本地调试，默认强制 https）",
               "Allow a plain-http webhook (local debugging only; https is enforced by default)"),
    )

    parser.add_argument(
        "--version",
        action="version",
        version=f"LAN Scanner {__version__}",
    )

    parser.add_argument(
        "-v", "--verbose",
        help=t("详细输出（含调试日志并写入日志文件）",
               "Verbose output (debug logging, also written to a log file)"),
        action="store_true"
    )

    parser.add_argument(
        "-c", "--config",
        help=t("配置文件路径", "Config file path"),
        type=str,
        default="config/config.yaml"
    )

    parser.add_argument(
        "--lang",
        choices=["auto", "zh", "en"],
        default=None,
        help="界面语言 / UI language: auto (跟随系统 / follow system), zh, en",
    )

    return parser.parse_args()


def print_banner():
    """打印程序横幅"""
    banner = f"""
======================================================================
🌐 LAN Scanner v{__version__}
   {t('局域网设备探测工具', 'LAN device discovery tool')}
   {t('支持：设备类型识别 | MAC厂商识别 | 端口扫描 | 跨网段扫描',
      'Supports: device type detection | MAC vendor lookup | port scan | cross-subnet scan')}
======================================================================
    """
    print(banner)


def _progress_printer(args):
    """
    构造人读进度输出函数；结构化输出模式下退回空实现

    ``--json`` / ``--ndjson`` 时 stdout 必须是纯 JSON（否则 ``jq`` 无法解析），
    因此所有"本机 IP / 扫描网段"之类的人读提示都要改写信道。

    Args:
        args: 已解析的命令行参数

    Returns:
        callable: 接收单个字符串的输出函数
    """
    structured = bool(args.json_output or args.ndjson)

    def emit(text: str) -> None:
        """人读模式写 stdout；结构化模式不输出"""
        if structured:
            return
        print(text)

    return emit


def run_scan(args, config):
    """执行扫描（支持多个网段与多个端口同时扫描）"""
    scanner_config = config.get('scanner', {})
    say = _progress_printer(args)

    ports = parse_ports(args.ports) if args.ports else scanner_config.get('common_ports')

    advanced_cfg = config.get('advanced', {}) or {}

    # 初始化扫描器（命令行参数优先于配置文件）
    scanner = NetworkScanner(
        max_workers=args.workers if args.workers is not None else scanner_config.get('max_workers', 100),
        timeout=args.timeout if args.timeout is not None else scanner_config.get('ping_timeout', 1),
        scan_ports=not args.no_ports and scanner_config.get('scan_ports', True),
        ports=ports,
        resolve_hostnames=not args.no_hostname and scanner_config.get('resolve_hostnames', True),
        hostname_timeout=scanner_config.get('hostname_timeout', 3),
        port_timeout=scanner_config.get('port_timeout', 0.5),
        exclude_ips=config.get('network', {}).get('exclude_ips'),
        use_arp=advanced_cfg.get('use_arp', True),
        os_detection=advanced_cfg.get('os_detection', True),
        banner_grab=advanced_cfg.get('banner_grab', False),
    )

    # 获取网络信息
    networks = scanner.get_networks()

    say(t("\n📍 本机 IP: {ip}", "\n📍 Local IP: {ip}", ip=scanner.local_ip))
    say(t("🚪 默认网关: {gateway}", "🚪 Default gateway: {gateway}",
          gateway=localize_value(scanner.gateway)))

    effective_ports = scanner.effective_ports()
    if effective_ports:
        say(t("🔌 同时扫描 {count} 个端口: {ports}",
              "🔌 Scanning {count} port(s) at once: {ports}",
              count=len(effective_ports),
              ports=_summarize_ports(effective_ports)))

    scanned_networks: List[str] = []
    started_at = datetime.now()
    if args.network:
        targets = parse_networks(args.network, allow_large=bool(args.force))
        scanned_networks = list(targets)
        if len(targets) > 1:
            say(t("\n📡 同时扫描 {count} 个网段: {networks}",
                  "\n📡 Scanning {count} network(s) at once: {networks}",
                  count=len(targets), networks=', '.join(targets)))
        else:
            say(t("\n📡 扫描网段: {network}", "\n📡 Scanning network: {network}",
                  network=targets[0]))
        if args.force:
            say(t("⚠️  已启用强制扫描，大网段可能耗时数分钟",
                  "⚠️  Force scan enabled; a large network may take several minutes"))
        devices = scanner.scan_networks(
            targets, force_networks=targets if args.force else None
        )
    else:
        scanned_networks = list(networks)
        say(t("\n📡 发现 {count} 个网段:", "\n📡 Found {count} network(s):", count=len(networks)))
        for net in networks:
            say(f"   - {net}")
        say(t("♻️  所有网段合并为一轮并发扫描（共享 Ping / ARP / 端口线程池）",
              "♻️  All networks are swept in one concurrent pass (shared ping / ARP / port pools)"))
        devices = scanner.scan_all_networks()

    # 扫描历史 + diff（--no-history 可关闭落库）
    diff_result = maybe_record_history(args, config, scanned_networks, devices, started_at)

    # 结构化输出（--json / --ndjson）：此时不再打印人读表格
    if args.json_output or args.ndjson:
        emit_structured(devices, ndjson=args.ndjson, diff=diff_result)
        return devices

    # 显示结果
    print(t("\n✅ 发现 {count} 个活跃设备", "\n✅ Found {count} active device(s)", count=len(devices)))
    scanner.print_results(devices)
    print_diff(diff_result)

    # 保存结果（带路径验证）
    if args.output:
        output_path = resolve_output_path(args.output)
        if output_path is None:
            raise ValueError(t(
                "输出路径必须在项目目录或用户数据目录内: {path}",
                "Output path must be inside the project directory or the user data directory: {path}",
                path=args.output,
            ))

        result = scanner.export_results(devices, str(output_path), args.format)
        if result:
            print(t("\n📄 结果已保存到: {path}", "\n📄 Results saved to: {path}", path=output_path))
        else:
            logger.error(t("导出失败: %s", "Export failed: %s"), output_path)

        # --diff 时额外落一份差异报告（HTML / Markdown 用专门的配色）
        if diff_result:
            export_diff(diff_result, output_path)

    return devices


def export_diff(diff: Dict, base_path: Path) -> Optional[str]:
    """
    在扫描结果文件旁导出差异报告

    只在 HTML / Markdown 两种"能着色"的格式下另存一份 ``*_diff`` 文件，
    CSV/JSON 已把 diff 放在结构化字段里，再存一份没有意义。

    Args:
        diff: diff 结果
        base_path: 扫描结果的输出路径（用于推导差异文件名）

    Returns:
        Optional[str]: 差异文件路径；未导出返回 None
    """
    from src.utils.export import Exporter

    suffix = base_path.suffix.lower()
    if suffix not in ('.html', '.htm', '.md', '.markdown'):
        return None

    exporter = Exporter(output_dir=str(base_path.parent))
    target = base_path.with_name(f"{base_path.stem}_diff{suffix}")
    handler = exporter.to_diff_markdown if suffix in ('.md', '.markdown') else exporter.to_diff_html
    result = handler(diff, str(target))
    if result:
        print(t("\n📄 差异报告已保存到: {path}",
                "\n📄 Diff report saved to: {path}", path=result))
    return result or None


def maybe_record_history(
    args,
    config,
    networks: List[str],
    devices: List[Dict],
    started_at: datetime,
    store=None,
) -> Optional[Dict]:
    """
    落库本轮扫描并（按需）计算与上一轮的 diff

    历史落库是可选的但**不加开关就等于没有**：扫描结束后默认写入，供
    ``--diff`` 使用；``--no-history`` 可关闭（例如只做一次性探测时避免留痕）。

    Args:
        args: 已解析的命令行参数
        config: 已加载的配置
        networks: 本轮扫描的网段
        devices: 设备列表
        started_at: 扫描开始时间
        store: 复用的历史存储（测试注入用）

    Returns:
        Optional[Dict]: diff 结果；未请求或不可用时返回 None
    """
    if args.no_history and args.diff is None:
        return None

    own_store = store is None
    try:
        if own_store:
            store = ScanHistoryStore(
                (config.get('database') or {}).get('sqlite_path') or None
            )

        # diff 需要"上一轮"：先取当前最新 run，再写入本轮
        previous_id = None
        if args.diff is not None:
            if args.diff == 'last':
                previous_id = store.latest_run_id()
            else:
                try:
                    previous_id = int(args.diff)
                except (TypeError, ValueError):
                    logger.error(t("--diff 需要 'last' 或整数 scan_id: %s",
                                   "--diff expects 'last' or an integer scan_id: %s"),
                                 args.diff)
                    previous_id = None

        run_id = None
        if not args.no_history:
            run_id = store.record_run(networks, devices, started_at, _version())

        if args.diff is None:
            return None

        if previous_id is None:
            logger.info(t("没有可比较的历史扫描，--diff 跳过",
                          "No previous scan to compare; --diff skipped"))
            return None

        previous = store.get_observations(previous_id)
        current = devices_to_snapshots(devices)
        diff = diff_snapshots(previous, current)
        diff['previous_run'] = previous_id
        diff['current_run'] = run_id
        return diff
    except Exception as e:  # noqa: BLE001 - 历史功能失败不应让整轮扫描失败
        logger.exception(t("扫描历史 / diff 失败: %s", "Scan history / diff failed: %s"), e)
        return None
    finally:
        if own_store and store is not None:
            store.close()


def _version() -> str:
    """当前程序版本（延迟导入避免循环）"""
    from src import __version__

    return __version__


def print_diff(diff: Optional[Dict]) -> None:
    """
    以人读方式打印 diff 结果

    Args:
        diff: :func:`maybe_record_history` 的返回值
    """
    if not diff:
        return

    new_devices = diff.get('new') or []
    offline = diff.get('offline') or []
    changed = diff.get('changed') or []

    print(t("\n🔍 与上一轮扫描 ({prev}) 的差异:",
            "\n🔍 Changes since scan {prev}:",
            prev=diff.get('previous_run')))

    if not (new_devices or offline or changed):
        print(t("   没有变化", "   no changes"))
        return

    for label_zh, label_en, items in (
        ('🆕 新设备', '🆕 New devices', new_devices),
        ('⬇ 已下线', '⬇ Went offline', offline),
        ('🔁 端口变化', '🔁 Port changes', changed),
    ):
        if not items:
            continue
        print(f"   {t(label_zh, label_en)} ({len(items)}):")
        for item in items:
            line = f"     - {item['ip']}  {item['mac']}  {localize_value(item['device_type'])}"
            if 'added_ports' in item:
                line += t("  端口: {old} → {new}",
                          "  ports: {old} → {new}",
                          old=item.get('previous_ports'), new=item.get('open_ports'))
            print(line)


def run_watch(args, config) -> int:
    """
    定时守护：循环扫描并按 diff 发送告警

    Args:
        args: 已解析的命令行参数
        config: 已加载的配置

    Returns:
        int: 退出码（沿用 :mod:`src.main` 的语义）
    """
    from src.alert import AlertNotifier
    from src.alert.notifier import (
        EVENT_DEVICE_OFFLINE,
        EVENT_DEVICE_ONLINE,
        EVENT_NEW_DEVICE,
    )

    interval = max(5, int(args.watch))
    alert_cfg = config.get('alert') or {}

    try:
        notifier = AlertNotifier(alert_cfg, allow_http=args.allow_http)
    except ValueError as e:
        # 配置里的 webhook 不合法时必须明确报错，而不是静默不告警
        logger.error(t("告警配置无效: %s", "Invalid alert configuration: %s"), e)
        return EXIT_BAD_ARGS

    if alert_cfg.get('enabled') and not notifier.active:
        logger.warning(t(
            "alert.enabled=true 但没有可用的通知通道（webhook URL / email 未配置）",
            "alert.enabled=true but no usable channel "
            "(webhook URL / email not configured)",
        ))

    logger.info(t("进入定时守护模式，间隔 %d 秒（Ctrl+C 退出）",
                  "Watch mode every %d seconds (Ctrl+C to quit)"), interval)

    rounds = 1 if args.once else 0  # 0 表示无限循环
    completed = 0

    try:
        while rounds == 0 or completed < rounds:
            completed += 1
            # 每轮都需要"上一轮"来比较：第一轮建立基线，之后逐轮 diff
            round_args = copy.copy(args)
            round_args.diff = 'last'
            devices = run_scan(round_args, config)

            # run_scan 内已落库；这里重新取一次 diff 用于告警
            diff = _latest_diff(config)
            if diff:
                _notify_changes(
                    notifier, diff, devices,
                    EVENT_NEW_DEVICE, EVENT_DEVICE_ONLINE, EVENT_DEVICE_OFFLINE,
                )

            if rounds and completed >= rounds:
                break
            logger.info(t("第 %d 轮完成，%d 秒后继续", "Round %d done, next in %d s"),
                        completed, interval)
            time.sleep(interval)
    except KeyboardInterrupt:
        logger.info(t("定时守护已停止", "Watch mode stopped"))
        return EXIT_OK

    return EXIT_OK


def _latest_diff(config) -> Optional[Dict]:
    """
    读取最近两轮的 diff（供告警使用）

    Args:
        config: 已加载的配置

    Returns:
        Optional[Dict]: diff 结果；不足两轮时返回 None
    """
    try:
        store = ScanHistoryStore((config.get('database') or {}).get('sqlite_path') or None)
    except Exception as e:  # noqa: BLE001 - 历史不可用不应中断守护
        logger.warning(t("无法打开扫描历史: %s", "Cannot open scan history: %s"), e)
        return None

    try:
        current_id = store.latest_run_id()
        if current_id is None:
            return None
        previous_id = store.latest_run_id(exclude_id=current_id)
        if previous_id is None:
            return None
        return diff_snapshots(
            store.get_observations(previous_id),
            store.get_observations(current_id),
        )
    finally:
        store.close()


def _notify_changes(
    notifier,
    diff: Dict,
    devices: List[Dict],
    event_new: str,
    event_online: str,
    event_offline: str,
) -> None:
    """
    按 diff 结果分发告警

    Args:
        notifier: :class:`src.alert.AlertNotifier`
        diff: :func:`diff_snapshots` 的结果
        devices: 本轮设备列表（用于补全上下线设备信息）
        event_new: 新设备事件名
        event_online: 上线事件名
        event_offline: 下线事件名
    """
    if not notifier.active:
        return

    by_ip = {str(d.get('ip', '')): d for d in devices}

    new_devices = diff.get('new') or []
    if new_devices:
        # diff 里已有完整快照，直接当设备字典用即可
        notifier.notify(event_new, _networks_of(devices), new_devices)

    offline = diff.get('offline') or []
    if offline:
        notifier.notify(event_offline, _networks_of(devices), offline)

    # 端口变化说明设备重新上线/服务变化：归入 device_online
    changed = diff.get('changed') or []
    if changed:
        online = [by_ip.get(item.get('ip', ''), item) for item in changed]
        notifier.notify(event_online, _networks_of(devices), online)


def _networks_of(devices: List[Dict]) -> List[str]:
    """
    从设备列表里汇总去重后的网段

    Args:
        devices: 设备列表

    Returns:
        List[str]: 网段列表
    """
    nets: List[str] = []
    for device in devices:
        net = device.get('network')
        if net and net not in nets:
            nets.append(str(net))
    return nets


def resolve_output_path(raw: str) -> Optional[Path]:
    """
    校验并解析 ``-o/--output`` 指定的输出路径

    只允许落在项目目录或用户数据目录内（防路径穿越与任意写文件）；与 TUI
    导出共用同一套目录约束（见 :func:`src.utils.export.Exporter`）。

    Args:
        raw: 用户输入的路径

    Returns:
        Optional[Path]: 校验通过的绝对路径；越界时返回 None
    """
    try:
        candidate = Path(raw).expanduser().resolve()
    except (OSError, ValueError):
        return None

    for base in (project_root.resolve(), user_data_dir().resolve()):
        try:
            candidate.relative_to(base)
            return candidate
        except ValueError:
            continue
    return None


def emit_structured(
    devices: List[dict],
    ndjson: bool = False,
    diff: Optional[Dict] = None,
) -> None:
    """
    把扫描结果以 JSON 写到 stdout

    日志走 stderr（见 :func:`_route_logs_to_stderr`），因此这里的 stdout
    只包含 JSON 本身，可直接 ``| jq``。

    Args:
        devices: 设备列表
        ndjson: True 时每台设备输出一行 JSON（便于流式处理大网段）
        diff: 可选的 diff 结果（``--diff``），只在完整 JSON 模式下输出
    """
    from src.utils.export import Exporter

    localized = [Exporter._localize_record(dict(device)) for device in devices]

    if ndjson:
        for device in localized:
            print(json.dumps(device, ensure_ascii=False, default=str))
        return

    payload = {
        'version': __version__,
        'total_devices': len(localized),
        'devices': localized,
    }
    if diff is not None:
        payload['diff'] = diff
    print(json.dumps(payload, ensure_ascii=False, indent=2, default=str))


def _route_logs_to_stderr() -> None:
    """
    把控制台日志改写到 stderr，保证 stdout 只用于结构化结果

    共享的 :class:`~src.utils.logger.ConsoleStream` 在首次使用时才捕获
    ``sys.stdout``；因此在 logger 已被导入但尚未输出前替换其 ``_stream``
    指向 stderr，即可让 ``--json`` 的 stdout 保持纯 JSON。
    """
    from src.utils import logger as logger_module

    stream = logger_module.get_console_stream()
    stream._stream = sys.stderr


def _configure_logging(config, verbose: bool) -> None:
    """
    按配置与 ``-v`` 启用持久日志

    CLI / TUI 此前都没有持久日志（异常只有一行 ``str(e)``），排查问题只能靠
    复现。这里按 ``config.yaml`` 的 ``logging`` 段建立轮转文件日志；``-v``
    时提升到 DEBUG 并输出到相对路径的 ``logs/`` 下。

    Args:
        config: 已加载的配置
        verbose: 是否为详细模式
    """
    from src.utils.logger import configure_file_logging

    logging_cfg = config.get('logging', {}) or {}
    log_file = logging_cfg.get('file') or './logs/lan_scanner.log'

    # 相对路径落到用户数据目录，避免只读安装目录写失败
    candidate = Path(log_file).expanduser()
    if not candidate.is_absolute():
        candidate = user_data_dir() / candidate

    level = 'DEBUG' if verbose else logging_cfg.get('level', 'INFO')
    configure_file_logging(
        str(candidate),
        max_size_mb=logging_cfg.get('max_size', 10),
        backup_count=logging_cfg.get('backup_count', 5),
        level=level,
    )


def main():
    """主函数"""
    # Windows 中文控制台（GBK）下强制 UTF-8，避免 emoji/中文提示乱码
    if sys.platform == 'win32':
        try:
            sys.stdout.reconfigure(encoding='utf-8', errors='replace')
            sys.stderr.reconfigure(encoding='utf-8', errors='replace')
        except (AttributeError, ValueError):
            pass

    # 解析参数
    args = parse_args()

    # stdout 即将被 --json/--ndjson 占用：必须**在加载配置前**把控制台日志
    # 改到 stderr，否则配置加载那几行会混进 JSON，导致 jq 解析失败。
    structured = bool(args.json_output or args.ndjson)
    if structured:
        _route_logs_to_stderr()

    # 加载配置
    config = load_config(args.config)

    # 语言：未传 --lang 时用配置文件；显式 auto 时强制跟随系统
    language = resolve_language(args.lang, config.get('language'))
    configure_language(language)

    # 持久日志（-v 提到 DEBUG）。stdout 被 --json/--ndjson 占用时，
    # 日志只落文件，不影响结构化输出。
    _configure_logging(config, args.verbose)

    # banner 走 stdout：结构化输出模式下必须保持纯 JSON
    if not structured:
        print_banner()

    try:
        if args.watch is not None:
            raise SystemExit(run_watch(args, config))
        devices = run_scan(args, config)
    except KeyboardInterrupt:
        print(t("\n\n⏹️  扫描已停止", "\n\n⏹️  Scan stopped"), file=sys.stderr)
        sys.exit(EXIT_NO_DEVICE)
    except ValueError as e:
        logger.error(t("参数错误: %s", "Invalid arguments: %s"), e)
        sys.exit(EXIT_BAD_ARGS)
    except Exception as e:
        logger.exception(t("程序出错: %s", "Program error: %s"), e)
        if args.verbose:
            import traceback
            traceback.print_exc()
        sys.exit(EXIT_RUNTIME)

    if not devices:
        sys.exit(EXIT_NO_DEVICE)


if __name__ == "__main__":
    main()
