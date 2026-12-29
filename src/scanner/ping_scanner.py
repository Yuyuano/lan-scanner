#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Ping扫描器 - 主机存活检测
"""

import concurrent.futures
import ctypes
import os
import socket
import subprocess
import threading
from collections import deque
from typing import Deque, Iterable, List, Optional, Set, Tuple

from ..utils.i18n import t
from ..utils.logger import setup_logger
from ..utils.network import (
    build_ping_command,
    validate_ipv4,
    which_tool,
    windows_system_tool,
)

logger = setup_logger(__name__)

# Ping进度日志的最小任务量与间隔：小网段不输出进度，大网段（如强制扫描的 /16）
# 每 4096 个地址输出一次，方便观察长时间扫描。
PROGRESS_MIN_TASKS = 4096
PROGRESS_INTERVAL = 4096

# 同时在途的 Ping 任务窗口（workers 的倍数）。
# 旧实现一次性 submit 全部地址，/16 强制扫描会瞬间创建 6.5 万个 Future 与
# 同尺寸字典（数百 MB）；改为按窗口提交后内存占用与地址总数无关。
INFLIGHT_WINDOW_FACTOR = 16
MIN_INFLIGHT_WINDOW = 256

# 原生 ICMP 探测负载（32 字节，与 Windows ping 默认一致）
_ICMP_PAYLOAD = b'abcdefghijklmnopqrstuvwabcdefghi'

# ICMP_ECHO_REPLY 结构体（Windows SDK，ipexport.h）
class _ICMP_ECHO_REPLY(ctypes.Structure):
    _fields_ = [
        ('address', ctypes.c_ulong),        # IPAddr（网络字节序）
        ('status', ctypes.c_ulong),         # IP_STATUS，0 = IP_SUCCESS
        ('round_trip_time', ctypes.c_ulong),
        ('data_size', ctypes.c_ushort),
        ('reserved', ctypes.c_ushort),
        ('data', ctypes.c_void_p),
        ('ttl', ctypes.c_ubyte),
        ('tos', ctypes.c_ubyte),
        ('flags', ctypes.c_ubyte),
        ('options_size', ctypes.c_ubyte),
        ('options_data', ctypes.c_void_p),
    ]


def _load_icmp_api():
    """
    加载 Windows iphlpapi 的 ICMP 接口

    Returns:
        tuple: (IcmpCreateFile, IcmpSendEcho, IcmpCloseHandle)；非 Windows 或加载失败返回 None
    """
    if os.name != 'nt':
        return None
    try:
        iphlpapi = ctypes.WinDLL('iphlpapi')
        icmp_create = iphlpapi.IcmpCreateFile
        icmp_send = iphlpapi.IcmpSendEcho
        icmp_close = iphlpapi.IcmpCloseHandle

        icmp_create.restype = ctypes.c_void_p
        icmp_send.restype = ctypes.c_ulong
        icmp_send.argtypes = [
            ctypes.c_void_p,   # IcmpHandle
            ctypes.c_ulong,    # DestinationAddress（网络字节序）
            ctypes.c_void_p,   # RequestData
            ctypes.c_ushort,   # RequestSize
            ctypes.c_void_p,   # RequestOptions（可为 NULL）
            ctypes.c_void_p,   # ReplyBuffer
            ctypes.c_ulong,    # ReplySize
            ctypes.c_ulong,    # Timeout（毫秒）
        ]
        icmp_close.argtypes = [ctypes.c_void_p]
        return icmp_create, icmp_send, icmp_close
    except (OSError, AttributeError) as e:
        logger.debug(t("原生 ICMP 接口不可用，回退 subprocess ping: %s",
                       "Native ICMP API unavailable, falling back to subprocess ping: %s"), e)
        return None


_ICMP_API = _load_icmp_api()
_INVALID_HANDLE = ctypes.c_void_p(-1).value if os.name == 'nt' else None


def _safe_progress(progress: Optional[callable], done: int, total: int) -> None:
    """
    调用进度回调，吞掉回调自身的异常

    进度回调常常横跨线程更新界面（TUI 用 ``call_from_thread``）；App 卸载后
    该调用会抛 ``RuntimeError``。旧实现没有保护，异常会直接跳出扫描主循环，
    再叠加线程池 ``wait=True`` 导致"扫描关不掉"。回调失败不该中断扫描本身。

    Args:
        progress: 进度回调 progress(done, total)
        done: 已完成任务数
        total: 任务总数
    """
    if progress is None:
        return
    try:
        progress(done, total)
    except Exception as e:  # noqa: BLE001 - 回调异常一律不应影响扫描
        logger.debug(t("进度回调异常（已忽略）: %s", "Progress callback error (ignored): %s"), e)


def _win_address(ip: str) -> int:
    """
    把点分十进制地址转换成 Win32 ``IPAddr``（即网络字节序的 DWORD）

    **不能**用 ``ctypes.c_ulong.from_buffer_copy(inet_aton(ip))``：``c_ulong``
    在 Windows 上是 4 字节，但在 Linux/macOS 上是 8 字节，于是同一段代码在
    非 Windows 平台会抛 ``ValueError: Buffer size too small``。这里显式用
    ``c_uint32`` 解析网络字节序，再取 Python int 作为实参，跨平台行为一致。

    Args:
        ip: 已校验的 IPv4 地址

    Returns:
        int: 网络字节序的无符号 32 位整数（可直接传给 IcmpSendEcho）
    """
    return ctypes.c_uint32.from_buffer_copy(socket.inet_aton(ip)).value


def _icmp_ping_windows(ip: str, timeout_ms: int, api: tuple) -> Optional[bool]:
    """
    使用 Windows 原生 IcmpSendEcho 检测主机存活

    相比每 IP 启动一个 ping.exe 子进程，原生调用无进程创建开销，
    扫描 /16 这类大网段时速度提升数十倍。ctypes 调用会释放 GIL，
    线程池可正常并发。

    Args:
        ip: 已校验的目标 IPv4 地址
        timeout_ms: 超时时间（毫秒）
        api: _load_icmp_api() 返回的 (create, send, close) 三元组

    Returns:
        Optional[bool]: 是否存活；接口调用失败（无法创建句柄等）返回 None，
            由调用方回退 subprocess 实现
    """
    icmp_create, icmp_send, icmp_close = api
    handle = icmp_create()
    if not handle or handle == _INVALID_HANDLE:
        return None

    try:
        address = _win_address(ip)
        payload = ctypes.create_string_buffer(_ICMP_PAYLOAD, len(_ICMP_PAYLOAD))
        # 回复缓冲区必须 ≥ sizeof(ICMP_ECHO_REPLY) + RequestSize + 8（SDK 要求）
        reply = _ICMP_ECHO_REPLY()
        reply_size = ctypes.sizeof(reply) + len(_ICMP_PAYLOAD) + 8
        buffer = ctypes.create_string_buffer(reply_size)

        count = icmp_send(
            handle,
            address,
            payload,
            len(_ICMP_PAYLOAD),
            None,
            buffer,
            reply_size,
            max(1, int(timeout_ms)),
        )
        if count == 0:
            return False

        status = ctypes.cast(buffer, ctypes.POINTER(_ICMP_ECHO_REPLY)).contents.status
        return status == 0  # IP_SUCCESS
    finally:
        icmp_close(handle)


class PingScanner:
    """Ping扫描器"""

    # 防止配置错误导致线程数失控
    MAX_WORKERS_LIMIT = 1024

    def __init__(self, max_workers: int = 100, timeout: float = 1.0):
        """
        初始化Ping扫描器

        Args:
            max_workers: 并发线程数
            timeout: Ping超时时间（秒）
        """
        self.max_workers = max(1, min(int(max_workers), self.MAX_WORKERS_LIMIT))
        self.timeout = max(0.1, float(timeout))

    def ping(self, ip: str) -> bool:
        """
        Ping单个主机

        Args:
            ip: 目标IP地址

        Returns:
            bool: 是否存活
        """
        try:
            ip = validate_ipv4(ip)
        except ValueError as e:
            logger.debug(str(e))
            return False

        try:
            if os.name == 'nt' and _ICMP_API is not None:
                # 优先使用原生 ICMP（无子进程开销）；接口失败时回退 subprocess
                try:
                    alive = _icmp_ping_windows(ip, int(self.timeout * 1000), _ICMP_API)
                except OSError as e:
                    logger.debug(t("原生 ICMP 异常 %s: %s", "Native ICMP error %s: %s"), ip, e)
                    alive = None
                if alive is not None:
                    return alive

            # 跨平台 ping 参数差异（-W 单位、工具路径）集中在 utils.network
            cmd = build_ping_command(ip, self.timeout)

            # 不读取输出可避免管道缓冲区开销，扫描大量主机时更快
            result = subprocess.run(
                cmd,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=self.timeout + 1,
            )
            return result.returncode == 0
        except (subprocess.SubprocessError, OSError) as e:
            logger.debug(t("Ping 失败 %s: %s", "Ping failed %s: %s"), ip, e)
            return False

    def ping_batch(
        self,
        ips: Iterable[str],
        max_workers: Optional[int] = None,
        progress: Optional[callable] = None,
        cancel_event: Optional[threading.Event] = None,
    ) -> List[Tuple[str, bool]]:
        """
        批量Ping多个主机

        Args:
            ips: IP地址列表
            max_workers: 本次批量的并发线程数，缺省使用实例配置；
                强制扫描大网段时由调用方调高以提升吞吐
            progress: 可选进度回调 progress(done, total)，节流为约 100 次；
                TUI 等图形界面用于实时显示进度
            cancel_event: 可选取消令牌；置位后尽快返回已完成的结果，
                取消所有尚未开始的探测任务

        Returns:
            List[Tuple[str, bool]]: (IP, 是否存活) 元组列表
        """
        targets = list(ips)
        if not targets:
            return []

        if max_workers is None:
            workers = self.max_workers
        else:
            workers = max(1, min(int(max_workers), self.MAX_WORKERS_LIMIT))

        # 结果按输入顺序返回，便于调用方对应 IP 与状态
        results: List[Optional[Tuple[str, bool]]] = [None] * len(targets)

        total = len(targets)
        workers = max(1, min(workers, total))
        window = min(max(MIN_INFLIGHT_WINDOW, workers * INFLIGHT_WINDOW_FACTOR), total)
        # 回调节流：每 1% 通知一次，避免高频回调拖慢扫描
        progress_step = max(1, total // 100)

        task_iter = iter(enumerate(targets))
        completed = 0
        cancelled = False

        executor = concurrent.futures.ThreadPoolExecutor(max_workers=workers)
        try:
            inflight: Deque[Tuple[concurrent.futures.Future, int, str]] = deque()

            def _fill() -> None:
                """补充在途任务，直到窗口填满或地址耗尽"""
                while len(inflight) < window:
                    if cancel_event is not None and cancel_event.is_set():
                        return
                    try:
                        idx, ip = next(task_iter)
                    except StopIteration:
                        return
                    inflight.append((executor.submit(self.ping, ip), idx, ip))

            _fill()
            while inflight:
                if cancel_event is not None and cancel_event.is_set():
                    cancelled = True
                    break

                future, idx, ip = inflight.popleft()
                try:
                    results[idx] = (ip, future.result())
                except Exception as e:  # 线程内部异常不应中断整轮扫描
                    logger.debug(t("Ping 异常 %s: %s", "Ping error %s: %s"), ip, e)
                    results[idx] = (ip, False)

                completed += 1
                if total > PROGRESS_MIN_TASKS and completed % PROGRESS_INTERVAL == 0:
                    logger.info(t("Ping 进度: %d/%d", "Ping progress: %d/%d"), completed, total)
                if progress is not None and (
                    completed % progress_step == 0 or completed == total
                ):
                    _safe_progress(progress, completed, total)
                _fill()
        finally:
            # 关键：with 块退出是 shutdown(wait=True)，在跑的探测会把退出拖到
            # 整轮结束；这里改为不等待并取消尚未开始的任务，实现"秒退"。
            executor.shutdown(wait=False, cancel_futures=True)

        if cancelled:
            logger.info(
                t("Ping 扫描已取消（已完成 %d/%d）",
                  "Ping scan cancelled (%d/%d completed)"),
                completed, total,
            )

        return [item for item in results if item is not None]

    def scan_hosts(
        self,
        ips: Iterable[str],
        max_workers: Optional[int] = None,
        progress: Optional[callable] = None,
        cancel_event: Optional[threading.Event] = None,
    ) -> Set[str]:
        """
        批量检测存活主机

        Args:
            ips: 待检测的 IP 集合
            max_workers: 本次批量的并发线程数，缺省使用实例配置
            progress: 可选进度回调 progress(done, total)
            cancel_event: 可选取消令牌

        Returns:
            Set[str]: 存活主机集合
        """
        return {
            ip for ip, alive in self.ping_batch(
                ips, max_workers=max_workers, progress=progress,
                cancel_event=cancel_event,
            )
            if alive
        }

    def scan_network(
        self,
        ip_range: str,
        start: int = 1,
        end: int = 254,
        cancel_event: Optional[threading.Event] = None,
    ) -> List[str]:
        """
        扫描网段内的存活主机

        Args:
            ip_range: IP前缀（例如: 192.168.1）
            start: 起始IP（含）
            end: 结束IP（含，默认 254；旧实现的 ``range(start, end)`` 会漏掉 254）
            cancel_event: 可选取消令牌

        Returns:
            List[str]: 存活主机IP列表
        """
        start = max(1, int(start))
        end = min(255, int(end))
        if end < start:
            return []
        # end 是"结束IP"，必须包含在内（旧实现漏掉最后一个地址）
        ip_list = [f"{ip_range}.{i}" for i in range(start, end + 1)]

        logger.info(t("开始 Ping 扫描: %s.%d-%d", "Starting ping scan: %s.%d-%d"),
                    ip_range, start, end)

        alive_hosts = sorted(
            self.scan_hosts(ip_list, cancel_event=cancel_event),
            key=lambda ip: tuple(int(part) for part in ip.split('.')),
        )

        logger.info(t("Ping 扫描完成: 发现 %d 个存活主机", "Ping scan complete: %d live host(s) found"),
                    len(alive_hosts))
        return alive_hosts

    def traceroute(self, ip: str, max_hops: int = 30) -> List[str]:
        """
        路由追踪

        Args:
            ip: 目标IP
            max_hops: 最大跳数

        Returns:
            List[str]: 路由节点列表
        """
        try:
            ip = validate_ipv4(ip)
        except ValueError:
            return []

        try:
            if os.name == 'nt':
                cmd = [windows_system_tool('tracert'), '-h', str(max_hops), '-w', '2000', ip]
                timeout = 120
            else:
                traceroute = which_tool(
                    'traceroute', '/usr/sbin/traceroute', '/usr/bin/traceroute', '/bin/traceroute'
                ) or 'traceroute'
                cmd = [traceroute, '-m', str(max_hops), '-w', '2', ip]
                timeout = 60

            result = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                timeout=timeout,
                encoding='utf-8',
                errors='replace',
            )

            hops = []
            for line in result.stdout.splitlines()[1:]:
                parts = line.split()
                if len(parts) >= 2:
                    hops.append(parts[1])

            return hops
        except (subprocess.SubprocessError, OSError) as e:
            logger.error(t("路由追踪失败 %s: %s", "Traceroute failed %s: %s"), ip, e)
            return []
