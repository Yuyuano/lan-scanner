#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
LAN Scanner Pro — 独立运行入口
"""

import os
import sys
import time
from pathlib import Path

# 添加项目路径
project_root = Path(__file__).parent
sys.path.insert(0, str(project_root))

from src.scanner import NetworkScanner
from src.utils.export import Exporter
from src.utils.logger import setup_logger
from src.utils.network import parse_network, shrink_network

logger = setup_logger(__name__)


def print_banner():
    """打印横幅"""
    banner = """
======================================================================
🌐 LAN Scanner Pro v1.0.0
   局域网设备探测工具
   支持：设备类型识别 | MAC厂商识别 | 端口扫描 | 跨网段扫描
======================================================================
    """
    print(banner)


def print_results(devices):
    """打印扫描结果表格"""
    print("\n" + "=" * 90)
    print(f"{'序号':<4} {'IP地址':<16} {'MAC地址':<18} {'厂商':<12} {'设备类型':<15} {'主机名':<15} {'开放端口'}")
    print("-" * 90)
    for idx, device in enumerate(devices, 1):
        port_info = ', '.join(str(p) for p in device.get('open_ports', [])) or '无'
        print(f"{idx:<4} {device['ip']:<16} {device.get('mac', '未知'):<18} "
              f"{device.get('vendor', '未知'):<12} {device.get('device_type', '未知'):<15} "
              f"{device.get('hostname', '未知'):<15} {port_info}")
    print("=" * 90)


def print_stats(devices, total_time):
    """打印统计信息"""
    type_count = {}
    vendor_count = {}
    for device in devices:
        dtype = device.get('device_type', '未知')
        vendor = device.get('vendor', '未知')
        type_count[dtype] = type_count.get(dtype, 0) + 1
        vendor_count[vendor] = vendor_count.get(vendor, 0) + 1

    print("\n📊 设备类型统计:")
    for dtype, count in sorted(type_count.items(), key=lambda x: x[1], reverse=True):
        print(f"   {dtype}: {count} 个")
    print("\n🏢 厂商统计:")
    for vendor, count in sorted(vendor_count.items(), key=lambda x: x[1], reverse=True):
        if vendor != "未知":
            print(f"   {vendor}: {count} 个")
    print(f"\n⏱️  总扫描耗时: {total_time:.2f} 秒")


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
            return f"{network}（大网段，{full_net.num_addresses} 个地址）"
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
    """让用户选择扫描模式"""
    print("\n📡 扫描模式:")
    print("   [1] 自动扫描所有网段")
    print("   [2] 指定网段扫描")

    while True:
        choice = input("\n请选择 (1/2): ").strip()
        if choice == "1":
            return None  # None 表示自动扫描所有网段
        elif choice == "2":
            networks = scanner.get_networks()
            if not networks:
                print("⚠️  未发现任何网段，将自动扫描")
                return None
            print("\n📡 发现以下网段:")
            for i, net in enumerate(networks, 1):
                print(f"   [{i}] {describe_network(net)}")
            print(f"   [0] 手动输入网段")
            while True:
                sub = input("\n请选择网段编号，或输入自定义网段: ").strip()
                if sub == "0":
                    custom = input("请输入网段 (例如 192.168.1.0/24): ").strip()
                    if custom:
                        return custom
                elif sub.isdigit():
                    idx = int(sub) - 1
                    if 0 <= idx < len(networks):
                        return networks[idx]
                print("⚠️  输入无效，请重试")
        else:
            print("⚠️  请输入 1 或 2")


def choose_export(devices, exporter):
    """让用户选择导出格式"""
    print("\n📄 导出扫描结果:")
    print("   [1] 不导出")
    print("   [2] CSV")
    print("   [3] JSON")
    print("   [4] HTML")
    print("   [5] 全部格式")

    while True:
        choice = input("\n请选择 (1/2/3/4/5): ").strip()
        if choice == "1":
            print("已跳过导出")
            return
        elif choice == "2":
            path = exporter.to_csv(devices)
            if path:
                print(f"✅ CSV 已保存: {path}")
            break
        elif choice == "3":
            path = exporter.to_json(devices)
            if path:
                print(f"✅ JSON 已保存: {path}")
            break
        elif choice == "4":
            path = exporter.to_html(devices)
            if path:
                print(f"✅ HTML 已保存: {path}")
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
                print("✅ 全部格式已保存:")
                for p in paths:
                    print(f"   {p}")
            break
        else:
            print("⚠️  请输入 1-5")


def scan_chosen_network(scanner, network):
    """
    扫描用户指定的网段；遇到过大网段（如 /16）时询问是否强制扫描

    Args:
        scanner: NetworkScanner 实例
        network: 网段表达式

    Returns:
        list: 设备列表
    """
    try:
        parse_network(network)
        return scanner.scan_network(network)
    except ValueError:
        pass

    # 表达式本身非法时 shrink_network 返回 None，直接向上抛错
    if shrink_network(network, 24) is None:
        raise ValueError(f"无效网段: {network!r}")

    try:
        full_net = parse_network(network, allow_large=True)
    except ValueError as e:
        # 超过强制扫描上限（大于 /16），仍按默认行为缩小为 /24
        print(f"⚠️  {e}，将缩小为 /24 扫描")
        return scanner.scan_network(network, shrink_large=True)

    answer = input(
        f"⚠️  网段 {full_net} 包含 {full_net.num_addresses} 个地址，"
        f"完整扫描可能耗时数分钟。是否强制扫描? (y/N): "
    ).strip().lower()
    if answer == 'y':
        print("⚠️  已启用强制扫描，Ping 进度会定期输出")
        return scanner.scan_network(network, force=True)

    print("已保持默认行为：缩小为 /24 扫描")
    return scanner.scan_network(network, shrink_large=True)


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
            f"⚠️  发现大网段 {net}（{full_net.num_addresses} 个地址）。"
            f"是否全扫描该网段? (y/N): "
        ).strip().lower()
        if answer == 'y':
            print("⚠️  已启用强制扫描，Ping 进度会定期输出")
            force_networks.append(net)
        else:
            print(f"已保持默认行为：{net} 将缩小为 /24 扫描")
    return force_networks


def main():
    """主函数"""
    if sys.platform == "win32":
        try:
            sys.stdout.reconfigure(encoding='utf-8')
        except AttributeError:
            pass

    print_banner()

    # 创建扫描器
    scanner = NetworkScanner(max_workers=100, timeout=1.0, scan_ports=True)
    exporter = Exporter()

    print(f"\n📍 本机 IP: {scanner.local_ip}")
    print(f"🚪 默认网关: {scanner.gateway}")

    # === 1. 选择扫描模式 ===
    network = choose_network(scanner)

    # === 2. 执行扫描 ===
    start_time = time.time()
    if network:
        print(f"\n📡 扫描网段: {network}")
        devices = scan_chosen_network(scanner, network)
    else:
        networks = scanner.get_networks()
        print(f"\n📡 发现 {len(networks)} 个网段:")
        for net in networks:
            print(f"   - {describe_network(net)}")
        force_networks = ask_force_large_networks(networks)
        devices = scanner.scan_all_networks(force_networks=force_networks)
    total_time = time.time() - start_time

    print(f"\n✅ 发现 {len(devices)} 个活跃设备")

    # === 3. 显示结果 ===
    if devices:
        print_results(devices)
        print_stats(devices, total_time)
    else:
        print("⚠️  未发现任何活跃设备")

    # === 4. 选择是否导出 ===
    if devices:
        choose_export(devices, exporter)

    print("\n✅ 扫描完成！")


if __name__ == "__main__":
    try:
        main()
    except Exception as e:
        print(f"\n❌ 程序出错: {e}")
        import traceback
        traceback.print_exc()
    input("\n按 Enter 键退出...")
