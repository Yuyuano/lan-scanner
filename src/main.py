#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
LAN Scanner - 主程序入口（纯命令行模式）
"""

import argparse
import sys
from pathlib import Path

# 添加项目根目录到路径
project_root = Path(__file__).parent.parent
sys.path.insert(0, str(project_root))

from src import __version__
from src.scanner import NetworkScanner
from src.utils import setup_logger, load_config
from src.utils.i18n import configure_language, localize_value, t

logger = setup_logger(__name__)


def parse_ports(value: str) -> list:
    """
    解析端口参数，支持逗号分隔与范围（如 22,80,8000-8100）

    Args:
        value: 端口表达式

    Returns:
        list: 端口列表

    Raises:
        ValueError: 表达式非法
    """
    ports = set()

    for chunk in value.split(','):
        chunk = chunk.strip()
        if not chunk:
            continue

        if '-' in chunk:
            start_text, end_text = chunk.split('-', 1)
            try:
                start, end = int(start_text), int(end_text)
            except ValueError:
                raise ValueError(
                    t("端口格式非法: {chunk}", "Invalid port format: {chunk}", chunk=chunk)
                ) from None
            if start > end:
                raise ValueError(
                    t("端口范围非法: {chunk}", "Invalid port range: {chunk}", chunk=chunk)
                )
            ports.update(range(start, end + 1))
        else:
            try:
                ports.add(int(chunk))
            except ValueError:
                raise ValueError(
                    t("端口格式非法: {chunk}", "Invalid port format: {chunk}", chunk=chunk)
                ) from None

    invalid = [p for p in ports if not 0 < p < 65536]
    if invalid or not ports:
        raise ValueError(
            t("端口超出范围: {value}", "Port out of range: {value}", value=value)
        )

    return sorted(ports)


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
  lan-scanner --network 10.3.0.0/16 --force  # 强制扫描 /16 大网段
        """,
            """
Examples:
  lan-scanner                          # scan all detected networks
  lan-scanner --network 192.168.1.0/24 # scan a specific network
  lan-scanner --network 10.3.0.0/16 --force  # force-scan a large /16 network
        """,
        ),
    )

    parser.add_argument(
        "-n", "--network",
        help=t("指定扫描网段 (例如: 192.168.1.0/24)", "Network to scan (e.g. 192.168.1.0/24)"),
        type=str,
        default=None
    )

    parser.add_argument(
        "-p", "--ports",
        help=t("指定扫描端口 (例如: 22,80,443 或 8000-8100)", "Ports to scan (e.g. 22,80,443 or 8000-8100)"),
        type=str,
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
        "-v", "--verbose",
        help=t("详细输出", "Verbose output"),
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


def run_scan(args, config):
    """执行扫描"""
    scanner_config = config.get('scanner', {})

    ports = parse_ports(args.ports) if args.ports else scanner_config.get('common_ports')

    # 初始化扫描器（命令行参数优先于配置文件）
    scanner = NetworkScanner(
        max_workers=args.workers if args.workers is not None else scanner_config.get('max_workers', 100),
        timeout=args.timeout if args.timeout is not None else scanner_config.get('ping_timeout', 1),
        scan_ports=not args.no_ports and scanner_config.get('scan_ports', True),
        ports=ports,
        resolve_hostnames=not args.no_hostname and scanner_config.get('resolve_hostnames', True),
        hostname_timeout=scanner_config.get('hostname_timeout', 3),
        port_timeout=scanner_config.get('port_timeout', 0.5),
    )

    # 获取网络信息
    networks = scanner.get_networks()

    print(t("\n📍 本机 IP: {ip}", "\n📍 Local IP: {ip}", ip=scanner.local_ip))
    print(t("🚪 默认网关: {gateway}", "🚪 Default gateway: {gateway}",
            gateway=localize_value(scanner.gateway)))

    # 执行扫描
    if args.network:
        print(t("\n📡 扫描网段: {network}", "\n📡 Scanning network: {network}", network=args.network))
        if args.force:
            print(t("⚠️  已启用强制扫描，大网段可能耗时数分钟",
                    "⚠️  Force scan enabled; a large network may take several minutes"))
        devices = scanner.scan_network(args.network, force=args.force)
    else:
        print(t("\n📡 发现 {count} 个网段:", "\n📡 Found {count} network(s):", count=len(networks)))
        for net in networks:
            print(f"   - {net}")
        devices = scanner.scan_all_networks()

    # 显示结果
    print(t("\n✅ 发现 {count} 个活跃设备", "\n✅ Found {count} active device(s)", count=len(devices)))
    scanner.print_results(devices)

    # 保存结果（带路径验证）
    if args.output:
        output_path = Path(args.output).expanduser().resolve()
        try:
            output_path.relative_to(project_root.resolve())
        except ValueError:
            logger.error(t("输出路径必须在项目目录内: %s", "Output path must be inside the project directory: %s"),
                         args.output)
            sys.exit(1)

        result = scanner.export_results(devices, str(output_path), args.format)
        if result:
            print(t("\n📄 结果已保存到: {path}", "\n📄 Results saved to: {path}", path=output_path))

    return devices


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

    # 加载配置
    config = load_config(args.config)

    # 语言：命令行 --lang 优先，其次配置文件，auto 表示跟随系统
    language = args.lang if args.lang not in (None, "auto") else config.get("language", "auto")
    configure_language(language)

    print_banner()

    try:
        # 执行扫描
        run_scan(args, config)
    except KeyboardInterrupt:
        print(t("\n\n⏹️  扫描已停止", "\n\n⏹️  Scan stopped"))
        sys.exit(0)
    except ValueError as e:
        logger.error(t("参数错误: %s", "Invalid arguments: %s"), e)
        sys.exit(2)
    except Exception as e:
        logger.error(t("程序出错: %s", "Program error: %s"), e)
        if args.verbose:
            import traceback
            traceback.print_exc()
        sys.exit(1)


if __name__ == "__main__":
    main()
