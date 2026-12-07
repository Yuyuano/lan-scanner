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
from typing import Dict, List, Optional, Set

from textual import work
from textual.app import App, ComposeResult
from textual.containers import Horizontal, Vertical, VerticalScroll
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
    TabPane,
    TabbedContent,
)

from ..utils.config import find_config_file
from ..utils.export import Exporter
from ..utils.i18n import configure_language, localize_value, t
from ..utils.network import parse_network
from ..utils.paths import writable_base_dir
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

EXPORT_FORMATS = ('csv', 'json', 'html', 'markdown')


def results_columns() -> tuple:
    """
    结果表列名（与 _build_device 字段对应，按当前语言生成）

    Returns:
        tuple: 六列标题
    """
    return (
        t('IP地址', 'IP address'),
        t('MAC地址', 'MAC address'),
        t('厂商', 'Vendor'),
        t('设备类型', 'Device type'),
        t('主机名', 'Hostname'),
        t('开放端口', 'Open ports'),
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


class LargeNetworksModal(ModalScreen[Optional[List[str]]]):
    """自动发现的大网段勾选强制扫描；取消时 dismiss(None)"""

    CSS = """
    LargeNetworksModal { align: center middle; }
    #large-box { width: 72; height: auto; padding: 1 2;
                 border: round $accent; background: $surface; }
    .large-row { height: 3; align-vertical: middle; }
    .large-row Label { margin-left: 1; }
    #large-buttons { height: auto; align-horizontal: center; margin-top: 1; }
    #large-buttons Button { margin: 0 1; }
    """
    BINDINGS = [('escape', 'cancel', t('取消', 'Cancel'))]

    def __init__(self, large_networks: List[str]):
        super().__init__()
        self._large = list(large_networks)

    def compose(self) -> ComposeResult:
        with Vertical(id='large-box'):
            yield Label(t(
                '以下网段超过默认上限，勾选需要强制全扫描的网段：',
                'These subnets exceed the default limit. Check the ones to scan fully:',
            ))
            for net in self._large:
                with Horizontal(classes='large-row'):
                    yield Switch(classes='large-switch')
                    yield Label(describe_network(net))
            with Horizontal(id='large-buttons'):
                yield Button(t('开始扫描', 'Start scan'), variant='primary', id='go')
                yield Button(t('取消', 'Cancel'), id='cancel')

    def action_cancel(self) -> None:
        self.dismiss(None)

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == 'cancel':
            self.dismiss(None)
            return
        switches = list(self.query('.large-switch').results(Switch))
        force = [net for net, sw in zip(self._large, switches) if sw.value]
        self.dismiss(force)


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
        )
        with VerticalScroll(id='detail-box'):
            for key, label in fields:
                value = self._device.get(key)
                if key == 'open_ports':
                    value = ', '.join(str(p) for p in value) if value else t('无', 'None')
                else:
                    value = localize_value(value) if value else t('未知', 'Unknown')
                yield Label(f"{label}: {value}")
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
        ('s', 'start_scan', t('扫描选中', 'Scan selected')),
        ('a', 'scan_all', t('全部网段', 'All networks')),
        ('e', 'export_results', t('导出', 'Export')),
        ('f', 'focus_filter', t('过滤', 'Filter')),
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
        self._pending_network: Optional[str] = None
        self._log_handler = None
        self._ui_thread_id = threading.get_ident()

    # ---------- 布局 ----------

    def compose(self) -> ComposeResult:
        yield Header(show_clock=True)
        with Horizontal(id='body'):
            with Vertical(id='sidebar'):
                yield Static(t('初始化中…', 'Initializing…'), id='host-info')
                yield Label(t('网段（回车选择）', 'Networks (Enter to select)'), classes='section')
                yield ListView(id='net-list')
                yield Input(
                    placeholder=t(
                        '手动输入网段，如 192.168.1.0/24',
                        'Type a subnet, e.g. 192.168.1.0/24',
                    ),
                    id='net-input',
                )
                with Horizontal(classes='switch-row'):
                    yield Switch(value=True, id='sw-ports')
                    yield Label(t('扫描端口', 'Scan ports'))
                with Horizontal(classes='switch-row'):
                    yield Switch(value=True, id='sw-hostname')
                    yield Label(t('解析主机名', 'Resolve hostnames'))
                with Horizontal(id='btn-row'):
                    yield Button(t('▶ 扫描 (s)', '▶ Scan (s)'), variant='primary', id='btn-scan')
                    yield Button(t('🌐 全部网段 (a)', '🌐 All networks (a)'), id='btn-all')
            with Vertical(id='main'):
                yield Static(
                    t('待机 — 选择网段后按 s 开始扫描', 'Idle — select a network and press s'),
                    id='phase',
                )
                yield ProgressBar(total=1, show_eta=False, id='progress')
                with TabbedContent(id='tabs'):
                    with TabPane(t('📋 扫描日志', '📋 Scan log'), id='pane-log'):
                        yield RichLog(wrap=True, id='log')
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
        env = collect_environment()

        def apply() -> None:
            self.query_one('#host-info', Static).update(t(
                "本机: {ip}（{hostname}）\n网关: {gateway}",
                "Host: {ip} ({hostname})\nGateway: {gateway}",
                ip=env['local_ip'],
                hostname=env['hostname'],
                gateway=localize_value(env['gateway']),
            ))
            net_list = self.query_one('#net-list', ListView)
            for net in env['networks']:
                net_list.append(ListItem(Label(describe_network(net))))
            self.networks = list(env['networks'])

        self.call_from_thread(apply)

    # ---------- 进度 ----------

    def _make_progress_cb(self):
        """生成跨线程进度回调 on_progress(phase, done, total)"""
        def cb(phase, done, total):
            self.call_from_thread(self.ui_update_progress, phase, done, total)
        return cb

    def ui_update_progress(self, phase: str, done: int, total: int) -> None:
        """更新阶段文案与进度条（UI 线程）"""
        label = phase_label(phase)
        if total:
            text = f"{label}  {done}/{total}"
        else:
            text = label
        self.query_one('#phase', Static).update(text)

        bar = self.query_one('#progress', ProgressBar)
        if total:
            if bar.total != total:
                bar.total = total
            bar.progress = done
        else:
            bar.total = 1
            bar.progress = 0

    # ---------- 扫描入口 ----------

    def action_start_scan(self) -> None:
        """按当前选择启动扫描"""
        text = self.query_one('#net-input', Input).value.strip()
        if text:
            self._start_single(text)
        elif self.selected_network:
            self._start_single(self.selected_network)
        else:
            self.notify(
                t('请先选择网段、输入网段，或按 a 扫描全部',
                  'Select a network, type one, or press a to scan all'),
                severity='warning',
            )

    def action_scan_all(self) -> None:
        """扫描全部发现的网段（大网段弹窗勾选强制）"""
        if self.scanning:
            self.notify(t('扫描进行中，请等待完成', 'A scan is already running, please wait'),
                        severity='warning')
            return
        large = [n for n in self.networks if is_large_network(n)]
        if large:
            self.push_screen(LargeNetworksModal(large), self._on_large_decided)
        else:
            self._run_scan(list(self.networks), set())

    def _on_large_decided(self, force_list: Optional[List[str]]) -> None:
        if force_list is None:
            return
        self._run_scan(list(self.networks), set(force_list))

    def _start_single(self, network: str) -> None:
        """扫描单个网段；大网段先弹确认"""
        if self.scanning:
            self.notify(t('扫描进行中，请等待完成', 'A scan is already running, please wait'),
                        severity='warning')
            return
        try:
            parse_network(network)
            self._run_scan([network], set())
            return
        except ValueError:
            pass

        try:
            total = parse_network(network, allow_large=True).num_addresses
        except ValueError:
            self.notify(
                t('网段表达式无效: {network}', 'Invalid network expression: {network}',
                  network=network),
                severity='error',
            )
            return

        self._pending_network = network
        self.push_screen(
            ForceScanModal(t(
                '网段 {network} 包含 {total} 个地址，完整扫描可能耗时数分钟。\n是否强制全扫描？',
                'Subnet {network} contains {total} addresses; a full scan may take minutes.\n'
                'Force a full scan?',
                network=network,
                total=total,
            )),
            self._on_force_decided,
        )

    def _on_force_decided(self, force: bool) -> None:
        network = self._pending_network
        self._pending_network = None
        if not network:
            return
        if force:
            self._run_scan([network], {network})
        else:
            self._run_scan([network], set())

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

        self.scanning = True
        self._set_buttons_enabled(False)
        self.query_one('#tabs', TabbedContent).active = 'pane-log'
        # TUI 启动后仍可能有模块被延迟导入并新建 logger，这里补齐桥接
        if self._log_handler is not None:
            ensure_tui_log_handler(self._log_handler)
        self._scan_job(networks, set(force_set))

    @work(thread=True, exclusive=True, exit_on_error=False)
    def _scan_job(self, networks: List[str], force_set: Set[str]) -> None:
        """后台线程：按当前开关构建扫描器并逐网段扫描"""
        scanner = build_scanner(
            self.config,
            scan_ports=self._switch_value('#sw-ports'),
            resolve_hostnames=self._switch_value('#sw-hostname'),
        )
        devices = run_scan(
            self, scanner, networks, force_set, self._make_progress_cb()
        )
        if devices is None:
            return  # 失败信息已由 ui_scan_error 处理
        self.call_from_thread(self.ui_finish_scan, devices)

    # ---------- 扫描过程 UI 回调（供 worker 跨线程调用） ----------

    def ui_network_start(self, network: str) -> None:
        """单个网段开始扫描"""
        self.query_one('#phase', Static).update(
            t('开始扫描网段: {network}', 'Scanning network: {network}', network=network)
        )
        bar = self.query_one('#progress', ProgressBar)
        bar.total = 1
        bar.progress = 0

    def ui_scan_error(self, message: str) -> None:
        """扫描异常收尾"""
        text = t('扫描出错: {message}', 'Scan failed: {message}', message=message)
        self.query_one('#log', RichLog).write(text)
        self.notify(text, severity='error', title=t('失败', 'Failed'))
        self._cleanup_scan()

    def ui_finish_scan(self, devices: List[Dict]) -> None:
        """扫描完成：填充结果表并切到结果页"""
        self.devices = devices
        self._populate_table(devices)
        self._cleanup_scan()
        self.query_one('#tabs', TabbedContent).active = 'pane-result'
        self.notify(
            t('扫描完成，发现 {count} 个设备', 'Scan complete, {count} device(s) found',
              count=len(devices)),
            title=t('完成', 'Done'),
        )

    def _cleanup_scan(self) -> None:
        self.scanning = False
        self._set_buttons_enabled(True)
        self.query_one('#phase', Static).update(
            t('待机 — 按 s 重新扫描', 'Idle — press s to rescan')
        )

    # ---------- 结果表 ----------

    def _populate_table(self, devices: List[Dict]) -> None:
        """按当前过滤词填充结果表（展示值按当前语言本地化）"""
        table = self.query_one('#devices', DataTable)
        table.clear()
        self._row_map = {}
        filter_text = self.query_one('#filter', Input).value.strip().lower()

        for idx, device in enumerate(devices):
            row = (
                device['ip'],
                localize_value(device.get('mac')),
                localize_value(device.get('vendor')),
                localize_value(device.get('device_type')),
                localize_value(device.get('hostname')),
                localize_value(device.get('port_info')),
            )
            if filter_text and not any(
                filter_text in str(col).lower() for col in row
            ):
                continue
            key = str(idx)
            self._row_map[key] = device
            table.add_row(*row, key=key)

    def on_input_changed(self, event: Input.Changed) -> None:
        """过滤输入实时刷新结果表"""
        if event.input.id == 'filter':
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
        export_cfg = self.config.get('export', {})
        out_dir = export_cfg.get('directory', './output')
        out_path = Path(out_dir).expanduser()
        if not out_path.is_absolute():
            # Linux AppImage / macOS .app 的安装目录只读，相对路径落到用户数据目录
            out_path = writable_base_dir(_resource_base()) / out_dir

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
        else:
            self.notify(t('导出失败，详见日志', 'Export failed, see the log'),
                        severity='error', title=t('失败', 'Failed'))

    # ---------- 控件事件 ----------

    def on_list_view_selected(self, event: ListView.Selected) -> None:
        """选择网段后立即询问并扫描"""
        net_list = self.query_one('#net-list', ListView)
        try:
            idx = list(net_list.children).index(event.item)
        except ValueError:
            return
        if 0 <= idx < len(self.networks):
            self.selected_network = self.networks[idx]
            self._start_single(self.selected_network)

    def on_input_submitted(self, event: Input.Submitted) -> None:
        """手动输入网段回车"""
        if event.input.id != 'net-input':
            return
        text = event.value.strip()
        if text:
            self._start_single(text)

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == 'btn-scan':
            self.action_start_scan()
        elif event.button.id == 'btn-all':
            self.action_scan_all()

    # ---------- 内部工具 ----------

    def _switch_value(self, selector: str) -> bool:
        return self.query_one(selector, Switch).value

    def _set_buttons_enabled(self, enabled: bool) -> None:
        for button in self.query('#btn-scan, #btn-all').results(Button):
            button.disabled = not enabled
