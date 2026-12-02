#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
LAN Scanner Pro - 主程序入口（纯命令行模式）
"""

import argparse
import sys
from pathlib import Path

# 添加项目根目录到路径
project_root = Path(__file__).parent.parent
sys.path.insert(0, str(project_root))

from src.scanner import NetworkScanner
from src.utils import setup_logger, load_config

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
            start, end = int(start_text), int(end_text)
            if start > end:
                raise ValueError(f"端口范围非法: {chunk}")
            ports.update(range(start, end + 1))
        else:
            ports.add(int(chunk))

    invalid = [p for p in ports if not 0 < p < 65536]
    if invalid or not ports:
        raise ValueError(f"端口超出范围: {value}")

    return sorted(ports)


def parse_args():
    """解析命令行参数"""
    parser = argparse.ArgumentParser(
        description="LAN Scanner Pro - 局域网设备探测工具",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
示例:
  lan-scanner                          # 自动扫描所有网段
  lan-scanner --network 192.168.1.0/24 # 指定网段扫描
  lan-scanner --network 10.3.0.0/16 --force  # 强制扫描 /16 大网段
        """
    )

    parser.add_argument(
        "-n", "--network",
        help="指定扫描网段 (例如: 192.168.1.0/24)",
        type=str,
        default=None
    )

    parser.add_argument(
        "-p", "--ports",
        help="指定扫描端口 (例如: 22,80,443 或 8000-8100)",
        type=str,
        default=None
    )

    parser.add_argument(
        "-w", "--workers",
        help="并发线程数 (默认读取配置文件，缺省 100)",
        type=int,
        default=None
    )

    parser.add_argument(
        "-t", "--timeout",
        help="Ping超时时间/秒 (默认读取配置文件，缺省 1)",
        type=float,
        default=None
    )

    parser.add_argument(
        "-o", "--output",
        help="输出文件路径（必须在项目目录内）",
        type=str,
        default=None
    )

    parser.add_argument(
        "-f", "--format",
        help="输出格式 (csv, json, html, markdown)",
        choices=["csv", "json", "html", "markdown"],
        default="csv"
    )

    parser.add_argument(
        "--no-ports",
        help="不扫描端口",
        action="store_true"
    )

    parser.add_argument(
        "--force",
        help="强制扫描大网段（如 172.16.0.0/16，最多 65536 个地址，耗时较长）",
        action="store_true"
    )

    parser.add_argument(
        "--no-hostname",
        help="不反向解析主机名（可显著加快扫描速度）",
        action="store_true"
    )

    parser.add_argument(
        "-v", "--verbose",
        help="详细输出",
        action="store_true"
    )

    parser.add_argument(
        "-c", "--config",
        help="配置文件路径",
        type=str,
        default="config/config.yaml"
    )

    return parser.parse_args()


def print_banner():
    """打印程序横幅"""
    banner = r"""
======================================================================
🌐 LAN Scanner Pro v1.0.0
   局域网设备探测工具
   支持：设备类型识别 | MAC厂商识别 | 端口扫描 | 跨网段扫描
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

    print(f"\n📍 本机 IP: {scanner.local_ip}")
    print(f"🚪 默认网关: {scanner.gateway}")

    # 执行扫描
    if args.network:
        print(f"\n📡 扫描网段: {args.network}")
        if args.force:
            print("⚠️  已启用强制扫描，大网段可能耗时数分钟")
        devices = scanner.scan_network(args.network, force=args.force)
    else:
        print(f"\n📡 发现 {len(networks)} 个网段:")
        for net in networks:
            print(f"   - {net}")
        devices = scanner.scan_all_networks()

    # 显示结果
    print(f"\n✅ 发现 {len(devices)} 个活跃设备")
    scanner.print_results(devices)

    # 保存结果（带路径验证）
    if args.output:
        output_path = Path(args.output).expanduser().resolve()
        try:
            output_path.relative_to(project_root.resolve())
        except ValueError:
            logger.error(f"输出路径必须在项目目录内: {args.output}")
            sys.exit(1)

        result = scanner.export_results(devices, str(output_path), args.format)
        if result:
            print(f"\n📄 结果已保存到: {output_path}")

    return devices


def main():
    """主函数"""
    print_banner()

    # 解析参数
    args = parse_args()

    # 加载配置
    config = load_config(args.config)

    try:
        # 执行扫描
        run_scan(args, config)
    except KeyboardInterrupt:
        print("\n\n⏹️  扫描已停止")
        sys.exit(0)
    except ValueError as e:
        logger.error(f"参数错误: {e}")
        sys.exit(2)
    except Exception as e:
        logger.error(f"程序出错: {e}")
        if args.verbose:
            import traceback
            traceback.print_exc()
        sys.exit(1)


if __name__ == "__main__":
    main()
