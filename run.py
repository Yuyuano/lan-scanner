#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
LAN Scanner — 独立运行入口
"""

import os
import re
import sys
import time
from pathlib import Path

# 添加项目路径
project_root = Path(__file__).parent
sys.path.insert(0, str(project_root))

from src import __version__
from src.scanner import NetworkScanner
from src.utils.export import Exporter
from src.utils.i18n import configure_language, localize_value, t
from src.utils.logger import setup_logger
from src.utils.network import (
    parse_network,
    parse_port_spec,
    shrink_network,
    split_network_tokens,
)

logger = setup_logger(__name__)

# 终端输出前清除控制字符，防止主机名中的 ANSI 转义序列干扰终端（CWE-117）。
# TUI 与 CLI 表格此前已有这层清洗，run.py 漏掉了（REVIEW.md A4）。
_CONTROL_CHARS_RE = re.compile(r'[\x00-\x1f\x7f]')

_DEPRECATION_NOTICE = (
    '\n⚠️  run.py 已弃用，将在下个版本移除。\n'
    '   请改用：python -m src.main（命令行）或 python tui.py（图形界面）\n'
    '   new: python -m src.main / python tui.py\n'
)


def _safe_text(value) -> str:
    """
    清除控制字符，防止主机名注入终端转义序列

    Args:
        value: 任意值

    Returns:
        str: 清洗后的文本
    """
    return _CONTROL_CHARS_RE.sub('?', str(value))


def _display_width(text) -> int:
    """计算终端显示宽度（中文按 2 列计，复用 NetworkScanner 的实现）"""
    return NetworkScanner._display_width(str(text))


def _pad(text, width: int) -> str:
    """按显示宽度左对齐填充，避免中英文混排时列错位"""
    value = str(text)
    return value + ' ' * max(0, width - _display_width(value))


def print_banner():
    """打印横幅"""
    banner = f"""
======================================================================
🌐 LAN Scanner v{__version__}
   {t('局域网设备探测工具', 'LAN device discovery tool')}
   {t('支持：设备类型识别 | MAC厂商识别 | 端口扫描 | 跨网段扫描',
      'Supports: device type detection | MAC vendor lookup | port scan | cross-subnet scan')}
======================================================================
    """
    print(banner)


def print_results(devices):
    """打印扫描结果表格（列宽按当前语言的实际内容自适应）"""
    headers = [
        t('序号', 'No.'),
        t('IP地址', 'IP Address'),
        t('MAC地址', 'MAC Address'),
        t('厂商', 'Vendor'),
        t('设备类型', 'Device Type'),
        t('主机名', 'Hostname'),
    ]
    port_header = t('开放端口', 'Open Ports')

    rows = []
    port_infos = []
    for idx, device in enumerate(devices, 1):
        rows.append([
            str(idx),
            _safe_text(device['ip']),
            _safe_text(localize_value(device.get('mac', '未知'))),
            _safe_text(localize_value(device.get('vendor', '未知'))),
            _safe_text(localize_value(device.get('device_type', '未知'))),
            _safe_text(localize_value(device.get('hostname', '未知'))),
        ])
        port_info = ', '.join(str(p) for p in device.get('open_ports', [])) or '无'
        port_infos.append(_safe_text(localize_value(port_info)))

    widths = []
    for column, header in enumerate(headers):
        width = _display_width(header)
        for row in rows:
            width = max(width, _display_width(row[column]))
        widths.append(width + 2)

    header_line = ' '.join(
        _pad(header, width) for header, width in zip(headers, widths)
    )
    header_line = f"{header_line} {port_header}"
    total_width = _display_width(header_line)

    print("\n" + "=" * total_width)
    print(header_line)
    print("-" * total_width)
    for row, port_info in zip(rows, port_infos):
        line = ' '.join(_pad(value, width) for value, width in zip(row, widths))
        print(f"{line} {port_info}")
    print("=" * total_width)


def print_stats(devices, total_time):
    """打印统计信息"""
    type_count = {}
    vendor_count = {}
    for device in devices:
        dtype = device.get('device_type', '未知')
        vendor = device.get('vendor', '未知')
        type_count[dtype] = type_count.get(dtype, 0) + 1
        vendor_count[vendor] = vendor_count.get(vendor, 0) + 1

    print(t("\n📊 设备类型统计:", "\n📊 Device type breakdown:"))
    for dtype, count in sorted(type_count.items(), key=lambda x: x[1], reverse=True):
        print(t("   {dtype}: {count} 个", "   {dtype}: {count}", dtype=localize_value(dtype), count=count))
    print(t("\n🏢 厂商统计:", "\n🏢 Vendor breakdown:"))
    for vendor, count in sorted(vendor_count.items(), key=lambda x: x[1], reverse=True):
        if vendor != "未知":
            print(t("   {vendor}: {count} 个", "   {vendor}: {count}",
                    vendor=localize_value(vendor), count=count))
    print(t("\n⏱️  总扫描耗时: {seconds:.2f} 秒", "\n⏱️  Total scan time: {seconds:.2f} s",
            seconds=total_time))


def describe_network(network):
    """
    生成网段显示文本，大网段附带地址数量提示

    Args:
        network: 网段表达式

    Returns:
        str: 形如 "10.3.0.0/16（大网段，65536 个地址）" 的显示文本
    """
    try:
        parse_network(network)
        return network
    except ValueError:
        try:
            full_net = parse_network(network, allow_large=True)
            return t("{network}（大网段，{count} 个地址）",
                     "{network} (large network, {count} addresses)",
                     network=network, count=full_net.num_addresses)
        except ValueError:
            return network


def is_large_network(network):
    """
    判断是否为超过默认上限的大网段（如 /16）

    Args:
        network: 网段表达式

    Returns:
        bool: 是否为大网段（表达式非法时返回 False）
    """
    try:
        parse_network(network)
    except ValueError:
        try:
            parse_network(network, allow_large=True)
            return True
        except ValueError:
            return False
    return False


def choose_network(scanner):
    """让用户选择扫描模式（指定网段时可一次输入多个，逗号分隔）"""
    print(t("\n📡 扫描模式:", "\n📡 Scan mode:"))
    print(t("   [1] 自动扫描所有网段", "   [1] Scan all detected networks automatically"))
    print(t("   [2] 指定网段扫描（逗号分隔可同时扫描多个）",
            "   [2] Scan specified network(s); use commas to scan several at once"))

    while True:
        choice = input(t("\n请选择 (1/2): ", "\nSelect (1/2): ")).strip()
        if choice == "1":
            return None  # None 表示自动扫描所有网段
        elif choice == "2":
            networks = scanner.get_networks()
            if not networks:
                print(t("⚠️  未发现任何网段，将自动扫描", "⚠️  No network detected, falling back to automatic scan"))
                return None
            print(t("\n📡 发现以下网段:", "\n📡 Detected networks:"))
            for i, net in enumerate(networks, 1):
                print(f"   [{i}] {describe_network(net)}")
            print(t("   [m] 同时扫描以上全部网段（合并为一轮并发扫描）",
                    "   [m] Scan all of the above at once (merged into one sweep)"))
            print(t("   [0] 手动输入网段", "   [0] Enter a network manually"))
            while True:
                sub = input(t("\n请选择网段编号，或输入自定义网段: ",
                              "\nSelect a network number, or enter a custom network: ")).strip()
                if sub == "0":
                    custom = input(t("请输入网段 (例如 192.168.1.0/24，多个用逗号分隔): ",
                                     "Enter network(s), comma-separated (e.g. 192.168.1.0/24,10.0.0.0/24): ")).strip()
                    if custom:
                        return custom
                elif sub.lower() == "m":
                    return ','.join(networks)
                elif sub.isdigit():
                    idx = int(sub) - 1
                    if 0 <= idx < len(networks):
                        return networks[idx]
                print(t("⚠️  输入无效，请重试", "⚠️  Invalid input, please try again"))
        else:
            print(t("⚠️  请输入 1 或 2", "⚠️  Please enter 1 or 2"))


def choose_ports():
    """
    让用户指定要同时扫描的端口

    Returns:
        Optional[list]: 端口列表；None 表示使用配置文件的常见端口
    """
    print(t("\n🔌 端口扫描:", "\n🔌 Port scan:"))
    print(t("   [回车] 使用默认常见端口", "   [Enter] use the default common ports"))
    print(t("   [n] 不扫描端口", "   [n] skip port scanning"))
    print(t("   或直接输入多个端口，如 22,80,443 或 8000-8100",
            "   or type ports directly, e.g. 22,80,443 or 8000-8100"))

    while True:
        raw = input(t("请选择: ", "Choice: ")).strip()
        if not raw:
            return None
        if raw.lower() == 'n':
            return []
        try:
            ports = parse_port_spec(raw)
        except ValueError as e:
            print(t("⚠️  {error}，请重试", "⚠️  {error}, try again", error=e))
            continue
        print(t("✅ 将同时扫描 {count} 个端口", "✅ Will scan {count} port(s) at once",
                count=len(ports)))
        return ports


def choose_export(devices, exporter):
    """让用户选择导出格式"""
    print(t("\n📄 导出扫描结果:", "\n📄 Export scan results:"))
    print(t("   [1] 不导出", "   [1] Do not export"))
    print("   [2] CSV")
    print("   [3] JSON")
    print("   [4] HTML")
    print(t("   [5] 全部格式", "   [5] All formats"))

    while True:
        choice = input(t("\n请选择 (1/2/3/4/5): ", "\nSelect (1/2/3/4/5): ")).strip()
        if choice == "1":
            print(t("已跳过导出", "Export skipped"))
            return
        elif choice == "2":
            path = exporter.to_csv(devices)
            if path:
                print(t("✅ CSV 已保存: {path}", "✅ CSV saved: {path}", path=path))
            break
        elif choice == "3":
            path = exporter.to_json(devices)
            if path:
                print(t("✅ JSON 已保存: {path}", "✅ JSON saved: {path}", path=path))
            break
        elif choice == "4":
            path = exporter.to_html(devices)
            if path:
                print(t("✅ HTML 已保存: {path}", "✅ HTML saved: {path}", path=path))
            break
        elif choice == "5":
            paths = []
            p = exporter.to_csv(devices)
            if p: paths.append(f"CSV: {p}")
            p = exporter.to_json(devices)
            if p: paths.append(f"JSON: {p}")
            p = exporter.to_html(devices)
            if p: paths.append(f"HTML: {p}")
            if paths:
                print(t("✅ 全部格式已保存:", "✅ All formats saved:"))
                for p in paths:
                    print(f"   {p}")
            break
        else:
            print(t("⚠️  请输入 1-5", "⚠️  Please enter 1-5"))


def scan_chosen_network(scanner, network):
    """
    扫描用户指定的一个或多个网段；遇到过大网段（如 /16）时询问是否强制扫描

    多个网段合并为一轮并发扫描（共享 Ping 批次、一次 ARP 表读取、一个端口线程池），
    不再是逐段串行。

    Args:
        scanner: NetworkScanner 实例
        network: 网段表达式（可用逗号 / 分号 / 空白分隔多个网段）

    Returns:
        list: 设备列表
    """
    tokens = split_network_tokens(network)
    if not tokens:
        raise ValueError(t("无效网段: {network!r}", "Invalid network: {network!r}", network=network))

    force_networks = []
    for token in tokens:
        try:
            parse_network(token)
            continue
        except ValueError:
            pass

        # 表达式本身非法时 shrink_network 返回 None，直接向上抛错
        if shrink_network(token, 24) is None:
            raise ValueError(t("无效网段: {network!r}", "Invalid network: {network!r}", network=token))

        try:
            full_net = parse_network(token, allow_large=True)
        except ValueError as e:
            # 超过强制扫描上限（大于 /16），仍按默认行为缩小为 /24
            print(t("⚠️  {error}，将缩小为 /24 扫描", "⚠️  {error}; shrinking to /24 scan", error=e))
            continue

        answer = input(
            t("⚠️  网段 {network} 包含 {count} 个地址，完整扫描可能耗时数分钟。是否强制扫描? (y/N): ",
              "⚠️  Network {network} has {count} addresses; a full scan may take several minutes. "
              "Force scan? (y/N): ",
              network=full_net, count=full_net.num_addresses)
        ).strip().lower()
        if answer == 'y':
            print(t("⚠️  已启用强制扫描，Ping 进度会定期输出",
                    "⚠️  Force scan enabled; ping progress will be reported periodically"))
            force_networks.append(token)
        else:
            print(t("已保持默认行为：{network} 将缩小为 /24 扫描",
                    "Keeping default behavior: {network} will be shrunk to a /24 scan", network=token))

    return scanner.scan_networks(tokens, force_networks=force_networks, shrink_large=True)


def ask_force_large_networks(networks):
    """
    自动扫描前逐个询问大网段是否强制全扫描

    Args:
        networks: 发现的网段列表

    Returns:
        list[str]: 用户确认强制全扫描的网段列表
    """
    force_networks = []
    for net in networks:
        if not is_large_network(net):
            continue
        full_net = parse_network(net, allow_large=True)
        answer = input(
            t("⚠️  发现大网段 {network}（{count} 个地址）。是否全扫描该网段? (y/N): ",
              "⚠️  Large network {network} found ({count} addresses). Scan it fully? (y/N): ",
              network=net, count=full_net.num_addresses)
        ).strip().lower()
        if answer == 'y':
            print(t("⚠️  已启用强制扫描，Ping 进度会定期输出",
                    "⚠️  Force scan enabled; ping progress will be reported periodically"))
            force_networks.append(net)
        else:
            print(t("已保持默认行为：{network} 将缩小为 /24 扫描",
                    "Keeping default behavior: {network} will be shrunk to a /24 scan", network=net))
    return force_networks


def main():
    """主函数"""
    configure_language("auto")

    # 已弃用：与 src.main 相比，这里不读 config.yaml 的 language、不支持 --lang、
    # 缺 Markdown 导出。保留一个版本周期供老用户迁移（REVIEW.md P2-2）。
    print(_DEPRECATION_NOTICE)

    if sys.platform == "win32":
        try:
            sys.stdout.reconfigure(encoding='utf-8')
        except AttributeError:
            pass

    print_banner()

    # === 1. 选择要同时扫描的端口 ===
    ports = choose_ports()
    scan_ports = ports is None or bool(ports)

    # 创建扫描器（ports=None 表示使用配置文件的常见端口）
    scanner = NetworkScanner(max_workers=100, timeout=1.0, scan_ports=scan_ports, ports=ports)
    exporter = Exporter()

    print(t("\n📍 本机 IP: {ip}", "\n📍 Local IP: {ip}", ip=scanner.local_ip))
    print(t("🚪 默认网关: {gateway}", "🚪 Default gateway: {gateway}",
            gateway=localize_value(scanner.gateway)))

    # === 1. 选择扫描模式 ===
    network = choose_network(scanner)

    # === 2. 执行扫描 ===
    start_time = time.time()
    if network:
        tokens = split_network_tokens(network)
        if len(tokens) > 1:
            print(t("\n📡 同时扫描 {count} 个网段: {networks}",
                    "\n📡 Scanning {count} network(s) at once: {networks}",
                    count=len(tokens), networks=', '.join(tokens)))
        else:
            print(t("\n📡 扫描网段: {network}", "\n📡 Scanning network: {network}",
                    network=tokens[0]))
        devices = scan_chosen_network(scanner, network)
    else:
        networks = scanner.get_networks()
        print(t("\n📡 发现 {count} 个网段:", "\n📡 Found {count} network(s):", count=len(networks)))
        for net in networks:
            print(f"   - {describe_network(net)}")
        force_networks = ask_force_large_networks(networks)
        devices = scanner.scan_all_networks(force_networks=force_networks)
    total_time = time.time() - start_time

    print(t("\n✅ 发现 {count} 个活跃设备", "\n✅ Found {count} active device(s)", count=len(devices)))

    # === 3. 显示结果 ===
    if devices:
        print_results(devices)
        print_stats(devices, total_time)
    else:
        print(t("⚠️  未发现任何活跃设备", "⚠️  No active device found"))

    # === 4. 选择是否导出 ===
    if devices:
        choose_export(devices, exporter)

    print(t("\n✅ 扫描完成！", "\n✅ Scan complete!"))


if __name__ == "__main__":
    try:
        main()
    except Exception as e:
        print(t("\n❌ 程序出错: {error}", "\n❌ Program error: {error}", error=e))
        import traceback
        traceback.print_exc()
    input(t("\n按 Enter 键退出...", "\nPress Enter to exit..."))
