#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""LAN Scanner TUI 主程序（Textual 全屏界面）

布局：左侧栏（本机信息 / 网段列表 / 开关 / 操作按钮），右侧（阶段进度 + 日志/结果标签页）。
快捷键：s 扫描选中、a 全部网段、e 导出、f 过滤、q 退出。
界面支持中英双语：语言在启动时由系统语言/配置/环境变量决定（见 ``src/utils/i18n.py``）。
"""

import sys
import threading
from pathlib import Path
from typing import Dict, List, Optional, Set, Tuple

from rich.text import Text
from textual import work
from textual.app import App, ComposeResult
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.message import Message
from textual.screen import ModalScreen
from textual.widgets import (
    Button,
    DataTable,
    Footer,
    Header,
    Input,
    Label,
    ListItem,
    ListView,
    ProgressBar,
    RadioButton,
    RadioSet,
    RichLog,
    Static,
    Switch,
    TabbedContent,
    TabPane,
)

from ..utils.config import find_config_file
from ..utils.export import Exporter
from ..utils.i18n import configure_language, localize_value, t
from ..utils.logger import setup_logger
from ..utils.network import parse_network, parse_port_spec, split_network_tokens
from ..utils.paths import user_data_dir, writable_base_dir
from .log_bridge import (
    attach_tui_log_handler,
    detach_tui_log_handler,
    ensure_tui_log_handler,
    mute_console_logging,
    restore_console_logging,
)
from .worker import (
    build_scanner,
    collect_environment,
    describe_network,
    is_large_network,
    load_tui_config,
    phase_label,
    run_scan,
)

logger = setup_logger(__name__)

EXPORT_FORMATS = ('csv', 'json', 'html', 'markdown')

# 过滤输入防抖间隔（秒）：上千主机时每敲一键全量重建表格会卡顿
FILTER_DEBOUNCE_SECONDS = 0.15


def safe_text(value: object) -> Text:
    """
    把任意动态内容包成 :class:`rich.text.Text`

    Textual 的 ``Label`` / ``Static.update`` / ``DataTable.add_row`` 默认按
    Rich **标记**解析字符串，因此主机名里出现 ``[red]`` / ``[link=...]`` 时
    会被当成标记：``Text.from_markup('PC-[red]evil')`` 渲染成 ``PC-evil``，
    ``[link=...]`` 甚至变成可点击的超链接。用 ``Text`` 包装后按纯文本渲染，
    主机名、厂商名等外部可控内容不会被吞字或注入样式。

    Args:
        value: 任意内容（字符串、数字、None、Text）

    Returns:
        Text: 纯文本渲染对象
    """
    if isinstance(value, Text):
        return value
    if value is None:
        return Text('')
    return Text(str(value))


def results_columns() -> tuple:
    """
    结果表列名（与 _build_device 字段对应，按当前语言生成）

    Returns:
        tuple: 八列标题（新增「状态」列标记 🆕/⬇，最后一列为设备所属网段）
    """
    return (
        t('状态', 'Status'),
        t('IP地址', 'IP address'),
        t('MAC地址', 'MAC address'),
        t('厂商', 'Vendor'),
        t('设备类型', 'Device type'),
        t('主机名', 'Hostname'),
        t('开放端口', 'Open ports'),
        t('网段', 'Network'),
    )


def _resource_base() -> Path:
    """
    资源基准目录：打包后为 exe 所在目录，源码运行为项目根目录

    Returns:
        Path: 用于定位 config/ 与 output/ 的目录
    """
    if getattr(sys, 'frozen', False):
        return Path(sys.executable).parent
    return Path(__file__).resolve().parent.parent.parent


def _find_config_path() -> Optional[str]:
    """
    定位 config.yaml：源码运行在项目根；打包后 PyInstaller 6 会把数据文件
    放进 _internal/，因此两处都要探测

    Returns:
        Optional[str]: 存在的配置文件路径；找不到返回 None（走内置默认值）
    """
    return find_config_file(_resource_base())


# ==================== 消息 ====================

class ProgressUpdate(Message):
    """跨线程投递的扫描进度消息

    扫描线程通过 ``post_message`` 异步发送，UI 线程在
    :meth:`LanScannerApp.on_progress_update` 中消费。这样扫描线程不再等待
    界面渲染（旧实现 ``call_from_thread`` 会同步阻塞）。
    """

    def __init__(self, phase: str, done: int, total: int) -> None:
        """
        Args:
            phase: 阶段标识（ping / arp / ports / hostname / analyze）
            done: 已完成数量
            total: 总数量
        """
        super().__init__()
        self.phase = phase
        self.done = done
        self.total = total


# ==================== 弹窗 ====================

class ForceScanModal(ModalScreen[bool]):
    """单一大网段强制扫描确认：True=全扫描，False=降级 /24"""

    CSS = """
    ForceScanModal { align: center middle; }
    #force-box { width: 62; height: auto; padding: 1 2;
                 border: round $accent; background: $surface; }
    #force-buttons { height: auto; align-horizontal: center; margin-top: 1; }
    #force-buttons Button { margin: 0 1; }
    """
    BINDINGS = [('escape', 'cancel', t('取消', 'Cancel'))]

    def __init__(self, message: str):
        super().__init__()
        self._message = message

    def compose(self) -> ComposeResult:
        with Vertical(id='force-box'):
            yield Label(self._message)
            with Horizontal(id='force-buttons'):
                yield Button(t('强制全扫描', 'Force full scan'), variant='warning', id='yes')
                yield Button(t('缩小为 /24', 'Shrink to /24'), id='no')

    def action_cancel(self) -> None:
        self.dismiss(False)

    def on_button_pressed(self, event: Button.Pressed) -> None:
        self.dismiss(event.button.id == 'yes')


class LargeNetworksModal(ModalScreen[Optional[Tuple[List[str], List[str]]]]):
    """多网段扫描选择器：勾选要同时扫描的网段，大网段可单独强制全扫描

    确认后 dismiss 为 ``([勾选的网段], [强制全扫描的网段])``；取消时 dismiss(None)。
    """

    CSS = """
    LargeNetworksModal { align: center middle; }
    #large-box { width: 78; height: auto; padding: 1 2;
                 border: round $accent; background: $surface; }
    #large-scroll { height: auto; max-height: 16; }
    .large-row { height: 2; align-vertical: middle; }
    .large-row Label { margin-left: 1; }
    .row-scan { width: 8; }
    .row-force { width: 8; }
    .row-label { width: 1fr; }
    .row-caption { width: 7; }
    #large-legend { color: $text-muted; }
    #large-buttons { height: auto; align-horizontal: center; margin-top: 1; }
    #large-buttons Button { margin: 0 1; }
    """
    BINDINGS = [('escape', 'cancel', t('取消', 'Cancel'))]

    def __init__(self, networks: List[str], force_default: bool = False,
                 checked: Optional[List[str]] = None):
        super().__init__()
        self._rows: List[Dict] = []
        checked_set = set(checked or [])
        for net in networks:
            large = is_large_network(net)
            self._rows.append({
                'network': net,
                'large': large,
                # 勾选框默认状态：调用方指定则用指定值，否则全选
                'scan_on': (net in checked_set) if checked is not None else True,
                # 强制全扫描只对大网段有意义
                'force_on': bool(force_default and large),
            })

    def compose(self) -> ComposeResult:
        with Vertical(id='large-box'):
            yield Label(t(
                '勾选要【同时扫描】的网段（合并为一轮并发扫描）：',
                'Tick the subnets to scan 【at the same time】 (merged into one sweep):',
            ))
            with VerticalScroll(id='large-scroll'):
                for row in self._rows:
                    with Horizontal(classes='large-row'):
                        yield Switch(value=row['scan_on'], classes='row-scan large-switch')
                        yield Label(t('扫描', 'Scan'), classes='row-caption')
                        yield Label(describe_network(row['network']), classes='row-label')
                        if row['large']:
                            yield Switch(value=row['force_on'], classes='row-force force-switch')
                            yield Label(t('强制', 'Force'), classes='row-caption')
            yield Label(t(
                '强制＝大网段完整扫描（不降级为 /24）',
                'Force = scan the large subnet fully instead of shrinking it to /24',
            ), id='large-legend')
            with Horizontal(id='large-buttons'):
                yield Button(t('▶ 开始扫描', '▶ Start scan'), variant='primary', id='go')
                yield Button(t('取消', 'Cancel'), id='cancel')

    def action_cancel(self) -> None:
        self.dismiss(None)

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == 'cancel':
            self.dismiss(None)
            return
        scan_switches = list(self.query('.large-switch').results(Switch))
        force_switches = list(self.query('.force-switch').results(Switch))
        # 强制开关只出现在大网段行上，按网段文本对齐
        force_flags = {
            row['network']: sw.value
            for row, sw in zip(
                [r for r in self._rows if r['large']], force_switches
            )
        }
        selected: List[str] = []
        force: List[str] = []
        for row, switch in zip(self._rows, scan_switches):
            if not switch.value:
                continue
            selected.append(row['network'])
            if force_flags.get(row['network']):
                force.append(row['network'])
        self.dismiss((selected, force))


class ExportModal(ModalScreen[Optional[str]]):
    """选择导出格式；取消时 dismiss(None)"""

    CSS = """
    ExportModal { align: center middle; }
    #export-box { width: 50; height: auto; padding: 1 2;
                  border: round $accent; background: $surface; }
    #fmt { margin-bottom: 1; }
    #export-buttons { height: auto; align-horizontal: center; }
    #export-buttons Button { margin: 0 1; }
    """
    BINDINGS = [('escape', 'cancel', t('取消', 'Cancel'))]

    def compose(self) -> ComposeResult:
        with Vertical(id='export-box'):
            yield Label(t(
                '选择导出格式（保存到 output/ 目录）',
                'Choose an export format (saved to the output/ directory)',
            ))
            with RadioSet(id='fmt'):
                yield RadioButton('CSV', value=True)
                yield RadioButton('JSON')
                yield RadioButton('HTML')
                yield RadioButton('Markdown')
            with Horizontal(id='export-buttons'):
                yield Button(t('导出', 'Export'), variant='primary', id='do')
                yield Button(t('取消', 'Cancel'), id='cancel')

    def action_cancel(self) -> None:
        self.dismiss(None)

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == 'cancel':
            self.dismiss(None)
            return
        fmt_set = self.query_one('#fmt', RadioSet)
        index = max(0, fmt_set.pressed_index)
        self.dismiss(EXPORT_FORMATS[index])


class DeviceDetailModal(ModalScreen[None]):
    """单台设备详情"""

    CSS = """
    DeviceDetailModal { align: center middle; }
    #detail-box { width: 72; height: auto; max-height: 80%;
                  padding: 1 2; border: round $primary; background: $surface; }
    #detail-box Label { margin-bottom: 1; }
    #detail-box Button { margin-top: 1; }
    """
    BINDINGS = [('escape', 'close', t('关闭', 'Close'))]

    def __init__(self, device: Dict):
        super().__init__()
        self._device = device

    def compose(self) -> ComposeResult:
        fields = (
            ('ip', t('IP 地址', 'IP address')),
            ('mac', t('MAC 地址', 'MAC address')),
            ('vendor', t('厂商', 'Vendor')),
            ('device_type', t('设备类型', 'Device type')),
            ('hostname', t('主机名', 'Hostname')),
            ('open_ports', t('开放端口', 'Open ports')),
            ('network', t('所属网段', 'Subnet')),
        )
        with VerticalScroll(id='detail-box'):
            for key, label in fields:
                value = self._device.get(key)
                if key == 'open_ports':
                    value = ', '.join(str(p) for p in value) if value else t('无', 'None')
                else:
                    value = localize_value(value) if value else t('未知', 'Unknown')
                # 主机名等外部可控内容按纯文本渲染，避免 [markup] 被吞掉
                yield Label(safe_text(f"{label}: {value}"))
            yield Button(t('关闭', 'Close'), id='close')

    def action_close(self) -> None:
        self.dismiss(None)

    def on_button_pressed(self, event: Button.Pressed) -> None:
        self.dismiss(None)


# ==================== 主应用 ====================

class LanScannerApp(App):
    """LAN Scanner 主界面"""

    TITLE = 'LAN Scanner'
    CSS = """
    #body { height: 1fr; }
    #sidebar { width: 46; border-right: heavy $panel; padding: 0 1; }
    #sidebar .section { margin-top: 1; text-style: bold; color: $accent; }
    #host-info { color: $text-muted; margin-bottom: 1; }
    #net-list { height: 1fr; border: round $primary; margin-bottom: 1; }
    #net-input { margin-bottom: 1; }
    .switch-row { height: 3; }
    .switch-row Label { margin-left: 1; padding-top: 1; }
    #btn-row { height: auto; align-horizontal: center; margin-top: 1; }
    #btn-row Button { margin: 0 1; }
    #main { width: 1fr; padding: 0 1; }
    #phase { text-style: bold; color: $accent; }
    #progress { margin-bottom: 1; }
    #result-pane { height: 1fr; }
    #filter { margin-bottom: 1; }
    #devices { height: 1fr; }
    """
    BINDINGS = [
        ('s', 'start_scan', t('扫描勾选', 'Scan ticked')),
        ('a', 'scan_all', t('多网段', 'Subnets')),
        ('e', 'export_results', t('导出', 'Export')),
        ('f', 'focus_filter', t('过滤', 'Filter')),
        ('d', 'toggle_changes', t('只看变化', 'Changes only')),
        ('x', 'stop_scan', t('停止扫描', 'Stop scan')),
        ('q', 'quit', t('退出', 'Quit')),
    ]

    def __init__(self, config: Optional[Dict] = None):
        """
        初始化应用

        Args:
            config: 已加载的配置；None 时按运行目录自动定位 config.yaml
        """
        super().__init__()
        # 先静音控制台日志，再加载配置：配置加载本身也会写日志，
        # 若等到 on_mount 才静音，启动瞬间仍会在终端留下一行原始日志
        self._muted_console = mute_console_logging()
        self.config = config if config is not None else load_tui_config(_find_config_path())
        # 语言以配置/环境变量为准（环境变量 LAN_SCANNER_LANG 优先级最高）
        configure_language(self.config.get('language', 'auto'))
        self.sub_title = t('局域网设备探测工具', 'LAN device discovery')
        self.networks: List[str] = []
        self.selected_network: Optional[str] = None
        self.devices: List[Dict] = []
        self._row_map: Dict[str, Dict] = {}
        self.scanning = False
        # 多网段勾选（列表回车 = 累加勾选，s = 扫描勾选的网段）
        self._checked_networks: List[str] = []
        # 待确认强制扫描的网段（单个大网段弹窗回填用）
        self._pending_network: Optional[str] = None
        self._log_handler = None
        self._ui_thread_id = threading.get_ident()
        # 扫描取消令牌：动作的停止按钮 / x 键都通过它中断后台扫描
        self._cancel_event: Optional[threading.Event] = None
        # 过滤输入防抖计时器
        self._filter_timer = None
        # diff 状态：IP -> 状态标记；已下线设备行；是否只看变化
        self._diff_status: Dict[str, str] = {}
        self._offline_devices: List[Dict] = []
        self._only_changes = False
        # 最近一次扫描的 diff（导出差异报告时使用）
        self._last_diff: Optional[Dict] = None

    # ---------- 布局 ----------

    def compose(self) -> ComposeResult:
        yield Header(show_clock=True)
        with Horizontal(id='body'):
            with Vertical(id='sidebar'):
                yield Static(t('初始化中…', 'Initializing…'), id='host-info')
                yield Label(t(
                    '网段（回车勾选多个，s 同时扫描）',
                    'Networks (Enter ticks several, s scans them at once)',
                ), classes='section')
                yield ListView(id='net-list')
                yield Input(
                    placeholder=t(
                        '多个网段用逗号分隔，如 192.168.1.0/24,10.0.0.0/24',
                        'Subnets separated by commas, e.g. 192.168.1.0/24,10.0.0.0/24',
                    ),
                    id='net-input',
                )
                yield Input(
                    placeholder=t(
                        '多个端口用逗号分隔，如 22,80,8000-8100（留空=常用端口）',
                        'Ports separated by commas, e.g. 22,80,8000-8100 (blank = common)',
                    ),
                    id='ports-input',
                )
                with Horizontal(classes='switch-row'):
                    yield Switch(value=True, id='sw-ports')
                    yield Label(t('扫描端口', 'Scan ports'))
                with Horizontal(classes='switch-row'):
                    yield Switch(value=True, id='sw-hostname')
                    yield Label(t('解析主机名', 'Resolve hostnames'))
                with Horizontal(id='btn-row'):
                    yield Button(t('▶ 扫描勾选 (s)', '▶ Scan ticked (s)'), variant='primary', id='btn-scan')
                    yield Button(t('🌐 多网段选择 (a)', '🌐 Subnet picker (a)'), id='btn-all')
                    yield Button(t('⏹ 停止', '⏹ Stop'), id='btn-stop', disabled=True)
            with Vertical(id='main'):
                yield Static(
                    t('待机 — 勾选/输入网段后按 s 同时扫描', 'Idle — tick or type networks, then press s'),
                    id='phase',
                )
                yield ProgressBar(total=1, show_eta=False, id='progress')
                with TabbedContent(id='tabs'):
                    with TabPane(t('📋 扫描日志', '📋 Scan log'), id='pane-log'):
                        yield RichLog(wrap=True, max_lines=2000, id='log')
                    with TabPane(t('📊 扫描结果', '📊 Results'), id='pane-result'):
                        with Vertical(id='result-pane'):
                            yield Input(
                                placeholder=t('过滤结果（f 聚焦）…', 'Filter results (press f)…'),
                                id='filter',
                            )
                            yield DataTable(cursor_type='row', id='devices')
        yield Footer()

    def on_mount(self) -> None:
        table = self.query_one('#devices', DataTable)
        table.add_columns(*results_columns())

        # 扫描日志桥接：日志行跨线程投递到 RichLog
        self._log_handler = attach_tui_log_handler(self._on_log_line)
        # 兼容直接构造 App（未经 tui.py 入口）的场景：确保控制台已静音
        if self._muted_console is None:
            self._muted_console = mute_console_logging()
        self._init_env()

    def on_unmount(self) -> None:
        restore_console_logging(self._muted_console)
        self._muted_console = None
        if self._log_handler is not None:
            detach_tui_log_handler(self._log_handler)
            self._log_handler = None

    def _on_log_line(self, line: str) -> None:
        """日志行投递到界面日志面板（兼容 UI 线程与扫描线程两类调用方）

        Args:
            line: 已格式化的日志文本
        """
        if threading.get_ident() == self._ui_thread_id:
            self._write_log(line)
            return
        self.call_from_thread(self._write_log, line)

    def _write_log(self, line: str) -> None:
        """把一行日志写入 RichLog（必须在 UI 线程执行）

        Args:
            line: 日志文本
        """
        self.query_one('#log', RichLog).write(line)

    # ---------- 初始化 ----------

    @work(thread=True, exclusive=True, exit_on_error=False)
    def _init_env(self) -> None:
        """后台线程收集本机信息与网段列表，避免阻塞界面"""
        try:
            env = collect_environment()
        except Exception as e:  # noqa: BLE001 - 任何失败都必须在界面上说明
            # 旧实现没有保护：collect_environment 抛异常时界面会永久停在
            # "初始化中…"，既没有错误提示也没有日志。
            logger.exception(t('收集本机信息失败: %s', 'Failed to collect host info: %s'), e)
            self.call_from_thread(self._show_init_error, str(e))
            return

        def apply() -> None:
            gateway = env.get('gateway')
            # get_gateway() 失败返回 None：localize_value(None) 是空串，
            # 旧实现会渲染出“网关: ”空白，这里显式回退为「未知」
            gateway_text = localize_value(gateway) or t('未知', 'Unknown')
            self.query_one('#host-info', Static).update(safe_text(t(
                "本机: {ip}（{hostname}）\n网关: {gateway}",
                "Host: {ip} ({hostname})\nGateway: {gateway}",
                ip=env['local_ip'],
                hostname=env['hostname'],
                gateway=gateway_text,
            )))
            self.networks = list(env['networks'])
            # 统一按勾选状态渲染（☐/☑），回车可累加勾选多个网段
            self._refresh_net_list()

        self.call_from_thread(apply)

    def _show_init_error(self, message: str) -> None:
        """
        初始化失败时在阶段行与日志面板给出可读错误

        Args:
            message: 错误摘要
        """
        text = t('初始化失败: {message}（可按 e 查看日志）',
                 'Initialization failed: {message} (press e has no effect; see the log pane)',
                 message=message)
        self.query_one('#phase', Static).update(safe_text(text))
        self.query_one('#log', RichLog).write(safe_text(text))
        self.notify(text, severity='error', title=t('初始化失败', 'Init failed'))

    # ---------- 进度 ----------

    def _make_progress_cb(self):
        """生成跨线程进度回调 on_progress(phase, done, total)

        旧实现每来一条进度都 ``call_from_thread`` 同步等待 UI 渲染，ping 进度
        密集时会把扫描线程串行化。这里改用 ``post_message`` 异步投递：扫描线程
        只负责把消息放进队列，UI 线程按自己的节奏消费，不再互相阻塞。
        """
        def cb(phase, done, total):
            try:
                self.post_message(ProgressUpdate(phase, done, total))
            except Exception as e:  # noqa: BLE001 - 界面已关闭时不应影响扫描
                logger.debug('progress post failed: %s', e)
        return cb

    def ui_update_progress(self, phase: str, done: int, total: int) -> None:
        """更新阶段文案与进度条（UI 线程）"""
        label = phase_label(phase)
        if total:
            text = f"{label}  {done}/{total}"
        else:
            text = label
        self.query_one('#phase', Static).update(safe_text(text))

        bar = self.query_one('#progress', ProgressBar)
        if total:
            if bar.total != total:
                bar.total = total
            bar.progress = done
        else:
            bar.total = 1
            bar.progress = 0

    def on_progress_update(self, message: ProgressUpdate) -> None:
        """
        消费扫描线程异步投递的进度消息（UI 线程）

        Args:
            message: 进度消息
        """
        self.ui_update_progress(message.phase, message.done, message.total)

    # ---------- 扫描入口 ----------

    def action_start_scan(self) -> None:
        """按当前输入/选择启动扫描（输入框可写多个网段，逗号分隔）"""
        text = self.query_one('#net-input', Input).value.strip()
        tokens = split_network_tokens(text) or (
            list(self._checked_networks)
            or ([self.selected_network] if self.selected_network else [])
        )
        if not tokens:
            self.notify(
                t('请先选择网段、输入一个或多个网段，或按 a 扫描全部',
                  'Select networks, type one or more, or press a to scan all'),
                severity='warning',
            )
            return
        self._start_multi(tokens)

    def action_scan_all(self) -> None:
        """打开多网段选择器：勾选要同时扫描的网段（大网段可强制全扫描）"""
        if self.scanning:
            self.notify(t('扫描进行中，请等待完成', 'A scan is already running, please wait'),
                        severity='warning')
            return
        candidates = self._candidate_networks()
        if not candidates:
            self.notify(t('未发现网段，请手动输入', 'No networks found, please type one'),
                        severity='error')
            return
        self.push_screen(
            LargeNetworksModal(candidates, checked=list(self._checked_networks)),
            self._on_multi_decided,
        )

    def _candidate_networks(self) -> List[str]:
        """选择器候选网段：自动发现的网段 + 输入框里手写的网段"""
        typed = split_network_tokens(self.query_one('#net-input', Input).value)
        merged = list(self.networks)
        for net in typed:
            if net not in merged:
                merged.append(net)
        return merged

    def _on_multi_decided(self, decision: Optional[tuple]) -> None:
        """多网段选择器回调：decision = ([勾选网段], [强制全扫描网段])"""
        if decision is None:
            return
        selected, force = decision
        if not selected:
            self.notify(t('请至少勾选一个网段', 'Select at least one network'),
                        severity='warning')
            return
        self._checked_networks = list(selected)
        self._run_scan(list(selected), set(force))

    def _start_multi(self, networks: List[str]) -> None:
        """扫描一个或多个网段；含大网段时先确认是否强制全扫描"""
        if self.scanning:
            self.notify(t('扫描进行中，请等待完成', 'A scan is already running, please wait'),
                        severity='warning')
            return

        large: List[str] = []
        for network in networks:
            try:
                parse_network(network)
            except ValueError:
                try:
                    parse_network(network, allow_large=True)
                except ValueError:
                    self.notify(
                        t('网段表达式无效: {network}', 'Invalid network expression: {network}',
                          network=network),
                        severity='error',
                    )
                    return
                large.append(network)

        if len(networks) == 1 and large:
            # 单个大网段：沿用精简的“强制全扫描 / 缩小为 /24”确认弹窗
            self._pending_network = networks[0]
            total = parse_network(networks[0], allow_large=True).num_addresses
            self.push_screen(
                ForceScanModal(t(
                    '网段 {network} 包含 {total} 个地址，完整扫描可能耗时数分钟。\n是否强制全扫描？',
                    'Subnet {network} contains {total} addresses; a full scan may take minutes.\n'
                    'Force a full scan?',
                    network=networks[0],
                    total=total,
                )),
                self._on_force_decided,
            )
            return

        if not large:
            self._checked_networks = list(networks)
            self._run_scan(list(networks), set())
            return

        # 多网段且含大网段：交给勾选弹窗，逐段决定是否强制全扫描
        self.push_screen(
            LargeNetworksModal(networks, checked=networks),
            self._on_multi_decided,
        )

    def _on_force_decided(self, force: bool) -> None:
        """单个大网段的强制扫描确认"""
        network = self._pending_network
        self._pending_network = None
        if not network:
            return
        self._checked_networks = [network]
        self._run_scan([network], {network} if force else set())

    def _start_single(self, network: str) -> None:
        """扫描单个网段（保留的旧入口，等价于 _start_multi([network])）"""
        self._start_multi([network])

    def _run_scan(self, networks: List[str], force_set: Set[str]) -> None:
        """启动后台扫描 worker"""
        if self.scanning:
            self.notify(t('扫描进行中，请等待完成', 'A scan is already running, please wait'),
                        severity='warning')
            return
        if not networks:
            self.notify(t('未发现网段，请手动输入', 'No networks found, please type one'),
                        severity='error')
            return
        if not self._ports_text_valid():
            return

        self.scanning = True
        # 每轮扫描新建取消令牌：停止按钮 / x 键 / q 键通过它中断扫描
        self._cancel_event = threading.Event()
        self._set_buttons_enabled(False)
        self.query_one('#tabs', TabbedContent).active = 'pane-log'
        # TUI 启动后仍可能有模块被延迟导入并新建 logger，这里补齐桥接
        if self._log_handler is not None:
            ensure_tui_log_handler(self._log_handler)
        # 开关与输入框必须在 UI 线程读取，扫描线程只拿纯数据
        self._scan_job(
            networks,
            set(force_set),
            self._switch_value('#sw-ports'),
            self._switch_value('#sw-hostname'),
            self.query_one('#ports-input', Input).value.strip(),
        )

    def action_stop_scan(self) -> None:
        """停止当前扫描（x 键 / ⏹ 按钮）

        置位取消令牌后扫描线程会在窗口边界退出；已在执行的单个 socket /
        子进程仍会走完当前这一个（0.5~1s），这是可接受的上限而不是瞬时中断。
        """
        if not self.scanning or self._cancel_event is None:
            self.notify(t('当前没有正在进行的扫描', 'No scan is running'),
                        severity='information')
            return
        self._cancel_event.set()
        self.query_one('#phase', Static).update(
            safe_text(t('正在停止扫描…', 'Stopping the scan…'))
        )
        self.notify(t('已请求停止，正在收尾…', 'Stop requested, finishing up…'),
                    severity='warning', timeout=2)

    def _ports_text_valid(self) -> bool:
        """校验端口输入框（非法时提示并返回 False，避免把脏输入带进扫描线程）"""
        text = self.query_one('#ports-input', Input).value.strip()
        if not text:
            return True
        try:
            parse_port_spec(text)
        except ValueError as e:
            self.notify(
                t('端口写法无效: {error}', 'Invalid port expression: {error}', error=e),
                severity='error',
            )
            return False
        return True

    @work(thread=True, exclusive=True, exit_on_error=False)
    def _scan_job(
        self,
        networks: List[str],
        force_set: Set[str],
        scan_ports: bool = True,
        resolve_hostnames: bool = True,
        ports_text: str = '',
    ) -> None:
        """后台线程：按当前开关构建扫描器，把多个网段合并为一轮并发扫描"""
        try:
            scanner = build_scanner(
                self.config,
                scan_ports=scan_ports,
                resolve_hostnames=resolve_hostnames,
                ports_text=ports_text,
            )
        except Exception as e:  # 端口表达式已在 UI 线程校验过，这里只兜底构建异常
            logger.exception(t('构建扫描器失败: %s', 'Failed to build the scanner: %s'), e)
            self.call_from_thread(self.ui_scan_error, str(e))
            return
        try:
            devices = run_scan(
                self, scanner, networks, force_set, self._make_progress_cb(),
                cancel_event=self._cancel_event,
            )
        except Exception as e:  # noqa: BLE001 - 后台线程绝不静默退出
            logger.exception(t('扫描线程异常: %s', 'Scan worker crashed: %s'), e)
            self.call_from_thread(self.ui_scan_error, str(e))
            return
        if devices is None:
            return  # 失败信息已由 ui_scan_error 处理
        self.call_from_thread(self.ui_finish_scan, devices)

    # ---------- 扫描过程 UI 回调（供 worker 跨线程调用） ----------

    def ui_network_start(self, network: str) -> None:
        """一轮扫描开始（network 可能是逗号连接的多个网段）"""
        count = len(split_network_tokens(network))
        self.query_one('#phase', Static).update(
            t('开始同时扫描 {count} 个网段: {network}',
              'Scanning {count} network(s) at once: {network}',
              count=count, network=network)
            if count > 1
            else t('开始扫描网段: {network}', 'Scanning network: {network}', network=network)
        )
        bar = self.query_one('#progress', ProgressBar)
        bar.total = 1
        bar.progress = 0

    def ui_scan_error(self, message: str) -> None:
        """扫描异常收尾"""
        text = t('扫描出错: {message}', 'Scan failed: {message}', message=message)
        self.query_one('#log', RichLog).write(safe_text(text))
        self.notify(text, severity='error', title=t('失败', 'Failed'))
        self._cleanup_scan()

    def ui_finish_scan(self, devices: List[Dict]) -> None:
        """扫描完成：写历史 → 算 diff → 填充结果表并切到结果页"""
        cancelled = self._cancel_event is not None and self._cancel_event.is_set()
        self.devices = devices

        # 历史与 diff 在 UI 线程做（SQLite 写入是毫秒级的本地操作）
        if not cancelled:
            self._record_history(devices)

        self._populate_table(devices)
        self._cleanup_scan()
        self.query_one('#tabs', TabbedContent).active = 'pane-result'
        if cancelled:
            self.notify(
                t('扫描已停止，已完成 {count} 个设备',
                  'Scan stopped; {count} device(s) collected',
                  count=len(devices)),
                severity='warning', title=t('已停止', 'Stopped'),
            )
            return

        summary = t('扫描完成，发现 {count} 个设备',
                    'Scan complete, {count} device(s) found', count=len(devices))
        if self._last_diff:
            new_count = len(self._last_diff.get('new') or [])
            offline_count = len(self._last_diff.get('offline') or [])
            changed_count = len(self._last_diff.get('changed') or [])
            if new_count or offline_count or changed_count:
                summary += t('（🆕 {new} / ⬇ {offline} / 🔁 {changed}）',
                             ' (🆕 {new} / ⬇ {offline} / 🔁 {changed})',
                             new=new_count, offline=offline_count,
                             changed=changed_count)
        self.notify(summary, title=t('完成', 'Done'))

    def _record_history(self, devices: List[Dict]) -> None:
        """
        落库本轮扫描并计算与上一轮的 diff

        历史库不可用（只读文件系统、磁盘满等）时只记录警告，绝不影响扫描结果
        的展示——diff 是增强功能，不是扫描的前置条件。

        Args:
            devices: 本轮设备列表
        """
        try:
            from ..database.history import (
                ScanHistoryStore,
                devices_to_snapshots,
                diff_snapshots,
            )

            db_cfg = (self.config.get('database') or {})
            store = ScanHistoryStore(db_cfg.get('sqlite_path') or None)
            try:
                previous_id = store.latest_run_id()
                networks = sorted({
                    str(device.get('network', ''))
                    for device in devices if device.get('network')
                })
                from .. import __version__

                run_id = store.record_run(networks, devices, version=__version__)
                if previous_id is None:
                    self.apply_diff(None)
                    return
                diff = diff_snapshots(
                    store.get_observations(previous_id),
                    store.get_observations(run_id),
                )
                diff['previous_run'] = previous_id
                diff['current_run'] = run_id
            finally:
                store.close()
        except Exception as e:  # noqa: BLE001 - diff 失败不应影响结果展示
            logger.warning(t('扫描历史 / diff 不可用: %s',
                             'Scan history / diff unavailable: %s'), e)
            self.apply_diff(None)
            return

        self._last_diff = diff
        self.apply_diff(diff)

    def _cleanup_scan(self) -> None:
        self.scanning = False
        self._cancel_event = None
        self._set_buttons_enabled(True)
        self.query_one('#phase', Static).update(
            safe_text(t('待机 — 按 s 重新扫描', 'Idle — press s to rescan'))
        )

    # ---------- 结果表 ----------

    def _populate_table(self, devices: List[Dict]) -> None:
        """按当前过滤词填充结果表（展示值按当前语言本地化）

        「状态」列来自最近一次 diff：🆕 新设备 / ⬇ 已下线（历史里的设备本轮
        没出现时由 :meth:`_merge_offline_rows` 补进来）。
        """
        table = self.query_one('#devices', DataTable)
        table.clear()
        self._row_map = {}
        filter_text = self.query_one('#filter', Input).value.strip().lower()
        only_changes = getattr(self, '_only_changes', False)

        rows_source = self._rows_with_status(devices)
        for idx, device in enumerate(rows_source):
            status = device.get('status') or ''
            if only_changes and not status:
                continue
            row = (
                status,
                device['ip'],
                localize_value(device.get('mac')),
                localize_value(device.get('vendor')),
                localize_value(device.get('device_type')),
                localize_value(device.get('hostname')),
                localize_value(device.get('port_info')),
                localize_value(device.get('network', '未知')),
            )
            if filter_text and not any(
                filter_text in str(col).lower() for col in row
            ):
                continue
            key = str(idx)
            self._row_map[key] = device
            # Text 包装：主机名中的 [red] / [link=...] 不会被当作富文本标记
            table.add_row(*(safe_text(col) for col in row), key=key)

    def _rows_with_status(self, devices: List[Dict]) -> List[Dict]:
        """
        给设备补上 status 字段，并追加已下线的历史设备

        Args:
            devices: 本轮扫描到的设备

        Returns:
            List[Dict]: 供表格渲染的行（新增设备在前，下线设备追加在后）
        """
        status_map = getattr(self, '_diff_status', {}) or {}
        rows: List[Dict] = []
        for device in devices:
            view = dict(device)
            view['status'] = status_map.get(str(device.get('ip', '')), '')
            rows.append(view)

        offline = getattr(self, '_offline_devices', []) or []
        rows.extend(offline)
        return rows

    def apply_diff(self, diff: Optional[Dict]) -> None:
        """
        应用 diff 结果到结果表（CLI/TUI 共用同一份 diff 结构）

        Args:
            diff: :func:`src.database.history.diff_snapshots` 的结果；None 清空
        """
        if not diff:
            self._diff_status = {}
            self._offline_devices = []
            return

        status: Dict[str, str] = {}
        for item in diff.get('new') or []:
            status[str(item.get('ip', ''))] = t('🆕 新设备', '🆕 New')
        for item in diff.get('changed') or []:
            status[str(item.get('ip', ''))] = t('🔁 变化', '🔁 Changed')

        offline_rows: List[Dict] = []
        for item in diff.get('offline') or []:
            ports = list(item.get('open_ports') or [])
            offline_rows.append({
                'ip': item.get('ip', ''),
                'mac': item.get('mac'),
                'vendor': item.get('vendor'),
                'device_type': item.get('device_type'),
                'hostname': item.get('hostname'),
                'open_ports': ports,
                'port_info': ', '.join(str(p) for p in ports) if ports else t('无', 'None'),
                'network': item.get('network', '未知'),
                'status': t('⬇ 已下线', '⬇ Offline'),
            })

        self._diff_status = status
        self._offline_devices = offline_rows

    def action_toggle_changes(self) -> None:
        """`d` 键：在「只看变化」与「全部设备」之间切换"""
        if not getattr(self, '_diff_status', None) and not getattr(
            self, '_offline_devices', None
        ):
            self.notify(t('暂无差异数据（需要至少两轮扫描）',
                          'No diff data yet (needs at least two scans)'),
                        severity='information')
            return

        self._only_changes = not getattr(self, '_only_changes', False)
        self._populate_table(self.devices)
        self.notify(
            t('只显示变化', 'Showing changes only') if self._only_changes
            else t('显示全部设备', 'Showing all devices'),
            timeout=2,
        )


    def on_input_changed(self, event: Input.Changed) -> None:
        """过滤输入防抖刷新结果表

        上千主机时每敲一键都 ``table.clear()`` + 全量 ``add_row`` 会明显卡顿，
        还会重置滚动位置与光标。这里改为 150ms 防抖，输入停顿后才重建。
        """
        if event.input.id != 'filter':
            return
        if self._filter_timer is not None:
            self._filter_timer.stop()
        self._filter_timer = self.set_timer(
            FILTER_DEBOUNCE_SECONDS, self._refresh_filtered_table
        )

    def _refresh_filtered_table(self) -> None:
        """防抖到期后重建结果表"""
        self._filter_timer = None
        self._populate_table(self.devices)

    def action_focus_filter(self) -> None:
        self.query_one('#filter', Input).focus()

    def on_data_table_row_selected(self, event: DataTable.RowSelected) -> None:
        """回车查看设备详情"""
        device = self._row_map.get(str(event.row_key.value))
        if device:
            self.push_screen(DeviceDetailModal(device))

    # ---------- 导出 ----------

    def action_export_results(self) -> None:
        if self.scanning:
            self.notify(t('扫描进行中，请稍后再导出', 'Scanning, please export later'),
                        severity='warning')
            return
        if not self.devices:
            self.notify(t('暂无扫描结果可导出', 'No scan results to export'),
                        severity='warning')
            return
        self.push_screen(ExportModal(), self._do_export)

    def _do_export(self, fmt: Optional[str]) -> None:
        if not fmt:
            return
        out_path = self._resolve_export_dir()

        exporter = Exporter(output_dir=str(out_path))
        handlers = {
            'csv': exporter.to_csv,
            'json': exporter.to_json,
            'html': exporter.to_html,
            'markdown': exporter.to_markdown,
        }
        result = handlers[fmt](self.devices)
        if result:
            self.notify(t('已导出: {path}', 'Exported: {path}', path=result),
                        title=t('导出成功', 'Export complete'))
            # 有 diff 且格式支持着色时，另存一份差异报告
            if self._last_diff and fmt in ('html', 'markdown'):
                diff_path = Path(result).with_name(
                    f"{Path(result).stem}_diff{Path(result).suffix}"
                )
                diff_handler = (exporter.to_diff_markdown if fmt == 'markdown'
                                else exporter.to_diff_html)
                if diff_handler(self._last_diff, str(diff_path)):
                    self.notify(
                        t('差异报告: {path}', 'Diff report: {path}', path=diff_path),
                        title=t('导出成功', 'Export complete'),
                    )
        else:
            self.notify(t('导出失败，详见日志', 'Export failed, see the log'),
                        severity='error', title=t('失败', 'Failed'))

    def _resolve_export_dir(self) -> Path:
        """
        解析并校验 TUI 的导出目录

        旧实现直接使用 ``config.export.directory``：写绝对路径即可在任意位置
        建目录/写文件，与 CLI 的 ``-o``（限制在项目目录内）两套逻辑不一致。
        现在统一约束：合法基准目录只有「可写基准目录」与「用户数据目录」，
        绝对路径必须先 ``resolve()`` 再 ``relative_to`` 校验，越界回退。

        Returns:
            Path: 可写的导出目录
        """
        export_cfg = self.config.get('export', {}) or {}
        raw = export_cfg.get('directory') or './output'
        default_dir = writable_base_dir(_resource_base()) / 'output'

        try:
            candidate = Path(raw).expanduser()
        except (TypeError, ValueError):
            logger.warning('invalid export.directory: %r', raw)
            return default_dir

        if candidate.is_absolute():
            base = writable_base_dir(_resource_base())
            for allowed in (base.resolve(), user_data_dir().resolve()):
                try:
                    resolved = candidate.resolve()
                    resolved.relative_to(allowed)
                    return resolved
                except (ValueError, OSError):
                    continue
            logger.warning(
                t('导出目录越界，已回退到默认目录: %s',
                  'Export directory outside the allowed roots, falling back to the default: %s'),
                raw,
            )
            return default_dir

        # 相对路径一律挂在可写基准目录下（AppImage / .app 安装目录只读）
        return writable_base_dir(_resource_base()) / raw

    # ---------- 控件事件 ----------

    def on_list_view_selected(self, event: ListView.Selected) -> None:
        """回车勾选 / 取消勾选网段（可累加多个，再按 s 同时扫描）"""
        net_list = self.query_one('#net-list', ListView)
        try:
            idx = list(net_list.children).index(event.item)
        except ValueError:
            return
        if 0 <= idx < len(self.networks):
            self.selected_network = self.networks[idx]
            self._toggle_checked(self.selected_network)

    def _toggle_checked(self, network: str) -> None:
        """切换某个网段的勾选状态并刷新列表标记

        Args:
            network: 网段表达式
        """
        if network in self._checked_networks:
            self._checked_networks.remove(network)
        else:
            self._checked_networks.append(network)
        self._refresh_net_list()
        self.notify(
            t('已勾选 {count} 个网段，按 s 同时扫描',
              '{count} network(s) ticked — press s to scan them at once',
              count=len(self._checked_networks)),
            timeout=2,
        )

    def _refresh_net_list(self) -> None:
        """按当前勾选状态重建左侧网段列表（保持顺序与选中项）"""
        net_list = self.query_one('#net-list', ListView)
        net_list.remove_children()
        for net in self.networks:
            mark = '☑ ' if net in self._checked_networks else '☐ '
            net_list.append(ListItem(Label(mark + describe_network(net))))

    def on_input_submitted(self, event: Input.Submitted) -> None:
        """手动输入网段回车（支持逗号分隔的多个网段）"""
        if event.input.id != 'net-input':
            return
        text = event.value.strip()
        if text:
            self._start_multi(split_network_tokens(text))

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == 'btn-scan':
            self.action_start_scan()
        elif event.button.id == 'btn-all':
            self.action_scan_all()
        elif event.button.id == 'btn-stop':
            self.action_stop_scan()

    # ---------- 内部工具 ----------

    def _switch_value(self, selector: str) -> bool:
        return self.query_one(selector, Switch).value

    def _set_buttons_enabled(self, enabled: bool) -> None:
        """
        扫描期间禁用启动按钮并启用停止按钮

        Args:
            enabled: True 表示回到待机状态（可开始新扫描）
        """
        for button in self.query('#btn-scan, #btn-all').results(Button):
            button.disabled = not enabled
        for button in self.query('#btn-stop').results(Button):
            button.disabled = enabled

    def action_quit(self) -> None:
        """退出前若正在扫描，先请求停止并提示

        旧实现按 q 会直接退出，但后台线程池仍在跑完整轮扫描（``wait=True``
        在解释器 atexit 阶段 join），表现为"关不掉"。这里先置位取消令牌。
        """
        if self.scanning:
            if self._cancel_event is not None:
                self._cancel_event.set()
            self.notify(
                t('正在停止扫描并退出…', 'Stopping the scan and exiting…'),
                severity='warning', timeout=1,
            )
        self.exit()
