#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
导出工具

安全要点：
- HTML 导出对所有单元格做转义，防止主机名/厂商名注入脚本（XSS）；
- CSV 导出对以 = + - @ 开头的值加前缀，防止 Excel 公式注入；
- Markdown 导出转义 ``|`` 与换行，避免表格结构被破坏；
- 裸文件名只能落在输出目录内，防止 ``../`` 路径穿越。
"""

import csv
import html
import json
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional

from .i18n import get_language, localize_value, t
from .logger import setup_logger
from .paths import user_data_dir

logger = setup_logger(__name__)

# Excel/WPS 会把以这些字符开头的单元格当作公式执行。
# 前导空格可绕过 Excel 的公式识别（`' =cmd'` 仍会被求值），因此判断前先 lstrip()。
_CSV_FORMULA_PREFIXES = ('=', '+', '-', '@', '|', '\t', '\r', '\n')


class Exporter:
    """导出器"""

    def __init__(self, output_dir: str = "./output"):
        """
        初始化导出器

        输出目录不可写时（如安装在只读目录、CWD 无权限）自动回退到用户数据
        目录下的 ``output``，仍失败才抛 ``OSError``——导出失败应给出清晰错误，
        而不是在构造阶段就崩溃。

        Args:
            output_dir: 默认输出目录

        Raises:
            OSError: 默认目录与用户数据目录都不可写
        """
        self.output_dir = Path(output_dir)
        try:
            self.output_dir.mkdir(parents=True, exist_ok=True)
        except OSError as e:
            fallback = user_data_dir() / 'output'
            logger.warning(
                t("输出目录不可写 {path}（{error}），回退到 {fallback}",
                  "Output directory not writable {path} ({error}), falling back to {fallback}",
                  path=self.output_dir, error=e, fallback=fallback)
            )
            fallback.mkdir(parents=True, exist_ok=True)
            self.output_dir = fallback

    # ==================== 对外接口 ====================

    def to_csv(self, data: List[Dict], filename: str = None) -> str:
        """
        导出为CSV文件

        Args:
            data: 数据列表
            filename: 文件名或路径

        Returns:
            str: 文件路径；失败返回空字符串
        """
        filepath = self._resolve_path(filename, 'csv')

        try:
            with open(filepath, 'w', newline='', encoding='utf-8-sig') as f:
                if not data:
                    return str(filepath)

                fieldnames = self._collect_fields(data)
                writer = csv.DictWriter(f, fieldnames=fieldnames)
                writer.writeheader()

                rows = []
                for row in data:
                    rows.append({
                        field: self._csv_safe(self._format_value(row.get(field, '')))
                        for field in fieldnames
                    })
                writer.writerows(rows)

            logger.info(t("CSV导出成功: %s", "CSV export succeeded: %s"), filepath)
            return str(filepath)

        except (OSError, csv.Error) as e:
            logger.error(t("CSV导出失败: %s", "CSV export failed: %s"), e)
            return ""

    def to_json(self, data: List[Dict], filename: str = None, pretty: bool = True) -> str:
        """
        导出为JSON文件

        Args:
            data: 数据列表
            filename: 文件名或路径
            pretty: 是否格式化

        Returns:
            str: 文件路径；失败返回空字符串
        """
        filepath = self._resolve_path(filename, 'json')

        try:
            export_data = {
                'scan_time': datetime.now().isoformat(),
                'total_devices': len(data),
                # 字段名保持英文 key，只把字符串值本地化为当前语言
                'devices': [self._localize_record(item) for item in data],
            }

            with open(filepath, 'w', encoding='utf-8') as f:
                if pretty:
                    json.dump(export_data, f, ensure_ascii=False, indent=2, default=str)
                else:
                    json.dump(export_data, f, ensure_ascii=False, default=str)

            logger.info(t("JSON导出成功: %s", "JSON export succeeded: %s"), filepath)
            return str(filepath)

        except (OSError, TypeError, ValueError) as e:
            logger.error(t("JSON导出失败: %s", "JSON export failed: %s"), e)
            return ""

    def to_html(self, data: List[Dict], filename: str = None) -> str:
        """
        导出为HTML文件

        Args:
            data: 数据列表
            filename: 文件名或路径

        Returns:
            str: 文件路径；失败返回空字符串
        """
        filepath = self._resolve_path(filename, 'html')

        try:
            html_content = self._generate_html(data)

            with open(filepath, 'w', encoding='utf-8') as f:
                f.write(html_content)

            logger.info(t("HTML导出成功: %s", "HTML export succeeded: %s"), filepath)
            return str(filepath)

        except OSError as e:
            logger.error(t("HTML导出失败: %s", "HTML export failed: %s"), e)
            return ""

    def to_markdown(self, data: List[Dict], filename: str = None) -> str:
        """
        导出为Markdown文件

        Args:
            data: 数据列表
            filename: 文件名或路径

        Returns:
            str: 文件路径；失败返回空字符串
        """
        filepath = self._resolve_path(filename, 'md')

        try:
            md_content = self._generate_markdown(data)

            with open(filepath, 'w', encoding='utf-8') as f:
                f.write(md_content)

            logger.info(
                t("Markdown导出成功: %s", "Markdown export succeeded: %s"), filepath
            )
            return str(filepath)

        except OSError as e:
            logger.error(t("Markdown导出失败: %s", "Markdown export failed: %s"), e)
            return ""

    def get_output_path(self, filename: str) -> Path:
        """
        获取输出文件路径

        Args:
            filename: 文件名

        Returns:
            Path: 文件路径
        """
        return self._resolve_path(filename, 'csv')

    # ==================== diff 导出 ====================

    def to_diff_html(self, diff: Dict, filename: str = None) -> str:
        """
        把扫描差异导出为 HTML（新增绿、下线红、端口变更高亮）

        Args:
            diff: :func:`src.database.history.diff_snapshots` 的结果
            filename: 文件名或路径

        Returns:
            str: 文件路径；失败返回空字符串
        """
        filepath = self._resolve_path(filename, 'html')

        try:
            with open(filepath, 'w', encoding='utf-8') as f:
                f.write(self._generate_diff_html(diff))
            logger.info(t("差异HTML导出成功: %s", "Diff HTML export succeeded: %s"), filepath)
            return str(filepath)
        except OSError as e:
            logger.error(t("差异HTML导出失败: %s", "Diff HTML export failed: %s"), e)
            return ""

    def to_diff_markdown(self, diff: Dict, filename: str = None) -> str:
        """
        把扫描差异导出为 Markdown

        Args:
            diff: :func:`src.database.history.diff_snapshots` 的结果
            filename: 文件名或路径

        Returns:
            str: 文件路径；失败返回空字符串
        """
        filepath = self._resolve_path(filename, 'md')

        try:
            with open(filepath, 'w', encoding='utf-8') as f:
                f.write(self._generate_diff_markdown(diff))
            logger.info(t("差异Markdown导出成功: %s",
                          "Diff Markdown export succeeded: %s"), filepath)
            return str(filepath)
        except OSError as e:
            logger.error(t("差异Markdown导出失败: %s", "Diff Markdown export failed: %s"), e)
            return ""

    def _generate_diff_html(self, diff: Dict) -> str:
        """
        生成差异 HTML 内容（所有动态内容均转义）

        Args:
            diff: diff 结果

        Returns:
            str: HTML 文本
        """
        generated_at = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
        sections = (
            ('new', t('🆕 新设备', '🆕 New devices'), '#e8f5e9', '#2e7d32'),
            ('offline', t('⬇ 已下线', '⬇ Went offline'), '#ffebee', '#c62828'),
            ('changed', t('🔁 端口变化', '🔁 Port changes'), '#fff8e1', '#ef6c00'),
        )

        blocks = []
        for key, title, _bg, color in sections:
            items = diff.get(key) or []
            if not items:
                continue
            rows = []
            for item in items:
                ports = ', '.join(str(p) for p in item.get('open_ports') or []) or t('无', 'None')
                detail = ''
                if key == 'changed':
                    added = ', '.join(str(p) for p in item.get('added_ports') or [])
                    removed = ', '.join(str(p) for p in item.get('removed_ports') or [])
                    detail = html.escape(
                        f"+{added or '-'} / -{removed or '-'}", quote=True
                    )
                rows.append(
                    "<tr>"
                    f"<td>{html.escape(str(item.get('ip', '')), quote=True)}</td>"
                    f"<td>{html.escape(str(item.get('mac', '')), quote=True)}</td>"
                    f"<td>{html.escape(localize_value(item.get('device_type')), quote=True)}</td>"
                    f"<td>{html.escape(localize_value(item.get('hostname')), quote=True)}</td>"
                    f"<td>{html.escape(ports, quote=True)}</td>"
                    f"<td>{detail}</td>"
                    "</tr>"
                )
            blocks.append(
                f"<h2 style=\"color:{color}\">{html.escape(title, quote=True)}"
                f" ({len(items)})</h2>"
                "<table><thead><tr>"
                + ''.join(
                    f"<th>{html.escape(h, quote=True)}</th>" for h in (
                        t('IP地址', 'IP address'), t('MAC地址', 'MAC address'),
                        t('设备类型', 'Device type'), t('主机名', 'Hostname'),
                        t('开放端口', 'Open ports'), t('变化', 'Delta'),
                    )
                )
                + "</tr></thead><tbody>"
                + ''.join(rows)
                + "</tbody></table>"
            )

        if not blocks:
            blocks.append(
                f"<p>{html.escape(t('没有变化', 'No changes'), quote=True)}</p>"
            )

        return f"""<!DOCTYPE html>
<html lang="{self._html_lang()}">
<head>
    <meta charset="UTF-8">
    <meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'">
    <title>{html.escape(t('扫描差异', 'Scan diff'), quote=True)}</title>
    <style>
        body {{ font-family: 'Segoe UI', Tahoma, sans-serif; margin: 20px; background: #f5f5f5; }}
        table {{ width: 100%; border-collapse: collapse; background: #fff; margin-bottom: 24px; }}
        th, td {{ padding: 10px; text-align: left; border-bottom: 1px solid #ddd; }}
        th {{ background: #4CAF50; color: #fff; }}
        .info {{ color: #666; }}
    </style>
</head>
<body>
    <h1>{html.escape(t('🔍 扫描差异', '🔍 Scan diff'), quote=True)}</h1>
    <p class="info">
        {html.escape(t('生成时间', 'Generated at'), quote=True)}: {html.escape(generated_at)} ·
        {html.escape(t('对比轮次', 'Comparisons'), quote=True)}:
        {html.escape(str(diff.get('previous_run', '-')))} → {html.escape(str(diff.get('current_run', '-')))}
    </p>
    {''.join(blocks)}
</body>
</html>"""

    def _generate_diff_markdown(self, diff: Dict) -> str:
        """
        生成差异 Markdown 内容

        Args:
            diff: diff 结果

        Returns:
            str: Markdown 文本
        """
        lines = [
            f"# {t('🔍 扫描差异', '🔍 Scan diff')}",
            '',
            f"**{t('生成时间', 'Generated at')}**: "
            f"{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}",
            '',
            f"**{t('对比轮次', 'Comparisons')}**: {diff.get('previous_run', '-')} → "
            f"{diff.get('current_run', '-')}",
            '',
        ]

        sections = (
            ('new', t('🆕 新设备', '🆕 New devices')),
            ('offline', t('⬇ 已下线', '⬇ Went offline')),
            ('changed', t('🔁 端口变化', '🔁 Port changes')),
        )

        empty = True
        for key, title in sections:
            items = diff.get(key) or []
            if not items:
                continue
            empty = False
            lines.append(f"## {title} ({len(items)})")
            lines.append('')
            lines.append('| IP | MAC | ' + t('设备类型', 'Device type') + ' | '
                         + t('主机名', 'Hostname') + ' | '
                         + t('开放端口', 'Open ports') + ' |')
            lines.append('| --- | --- | --- | --- | --- |')
            for item in items:
                ports = ', '.join(str(p) for p in item.get('open_ports') or []) or t('无', 'None')
                lines.append(
                    '| ' + ' | '.join((
                        self._md_safe(str(item.get('ip', ''))),
                        self._md_safe(str(item.get('mac', ''))),
                        self._md_safe(localize_value(item.get('device_type'))),
                        self._md_safe(localize_value(item.get('hostname'))),
                        self._md_safe(ports),
                    )) + ' |'
                )
            lines.append('')

        if empty:
            lines.append(t('没有变化', 'No changes'))
            lines.append('')

        return '\n'.join(lines)

    # ==================== 内容生成 ====================

    @staticmethod
    def _html_lang() -> str:
        """HTML ``lang`` 属性随当前界面语言变化（zh → ``zh-CN``，en → ``en``）"""
        return 'zh-CN' if get_language() == 'zh' else 'en'

    def _generate_html(self, data: List[Dict]) -> str:
        """
        生成HTML内容（所有动态内容均经过转义）

        Args:
            data: 数据列表

        Returns:
            str: HTML内容
        """
        generated_at = datetime.now().strftime('%Y-%m-%d %H:%M:%S')

        if not data:
            return (
                f"<!DOCTYPE html><html lang=\"{self._html_lang()}\">"
                "<head><meta charset=\"UTF-8\">"
                f"<title>{html.escape(t('局域网扫描结果', 'LAN Scan Results'), quote=True)}</title>"
                "</head>"
                f"<body><h1>{html.escape(t('没有数据', 'No data'), quote=True)}</h1></body></html>"
            )

        fields = self._collect_fields(data)

        header_cells = "".join(
            f"<th>{html.escape(str(field), quote=True)}</th>" for field in fields
        )

        rows = []
        for item in data:
            cells = "".join(
                f"<td>{html.escape(self._format_value(item.get(field, '')), quote=True)}</td>"
                for field in fields
            )
            rows.append(f"<tr>{cells}</tr>")

        return f"""<!DOCTYPE html>
<html lang="{self._html_lang()}">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'">
    <title>{html.escape(t('局域网扫描结果', 'LAN Scan Results'), quote=True)}</title>
    <style>
        body {{
            font-family: 'Segoe UI', Tahoma, Geneva, Verdana, sans-serif;
            margin: 20px;
            background-color: #f5f5f5;
        }}
        h1 {{
            color: #333;
            text-align: center;
        }}
        .info {{
            text-align: center;
            color: #666;
            margin-bottom: 20px;
        }}
        table {{
            width: 100%;
            border-collapse: collapse;
            background-color: white;
            box-shadow: 0 2px 4px rgba(0,0,0,0.1);
        }}
        th, td {{
            padding: 12px;
            text-align: left;
            border-bottom: 1px solid #ddd;
        }}
        th {{
            background-color: #4CAF50;
            color: white;
            font-weight: bold;
        }}
        tr:hover {{
            background-color: #f5f5f5;
        }}
        tr:nth-child(even) {{
            background-color: #f9f9f9;
        }}
        .footer {{
            text-align: center;
            margin-top: 20px;
            color: #999;
            font-size: 12px;
        }}
    </style>
</head>
<body>
    <h1>{html.escape(t('🌐 局域网扫描结果', '🌐 LAN Scan Results'), quote=True)}</h1>
    <div class="info">
        <p>{html.escape(t('扫描时间', 'Scan time'), quote=True)}: {html.escape(generated_at)}</p>
        <p>{html.escape(t('发现设备: {n} 个', 'Devices found: {n}', n=len(data)), quote=True)}</p>
    </div>
    <table>
        <thead>
            <tr>{header_cells}</tr>
        </thead>
        <tbody>
            {''.join(rows)}
        </tbody>
    </table>
    <div class="footer">
        <p>{html.escape(t('由 LAN Scanner 生成', 'Generated by LAN Scanner'), quote=True)}</p>
    </div>
</body>
</html>"""

    def _generate_markdown(self, data: List[Dict]) -> str:
        """
        生成Markdown内容

        Args:
            data: 数据列表

        Returns:
            str: Markdown内容
        """
        if not data:
            return f"# {t('没有数据', 'No data')}\n"

        fields = self._collect_fields(data)
        header = "| " + " | ".join(self._md_safe(str(f)) for f in fields) + " |"
        separator = "| " + " | ".join(["---"] * len(fields)) + " |"

        rows = []
        for item in data:
            values = [
                self._md_safe(self._format_value(item.get(field, '')))
                for field in fields
            ]
            rows.append("| " + " | ".join(values) + " |")

        return f"""# {t('🌐 局域网扫描结果', '🌐 LAN Scan Results')}

**{t('扫描时间', 'Scan time')}**: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}

**{t('发现设备: {n} 个', 'Devices found: {n}', n=len(data))}**

---

{header}
{separator}
{chr(10).join(rows)}

---

*{t('由 LAN Scanner 生成', 'Generated by LAN Scanner')}*
"""

    # ==================== 工具方法 ====================

    @staticmethod
    def _collect_fields(data: Iterable[Dict]) -> List[str]:
        """
        收集所有字段名（保持首次出现顺序）

        旧实现只取第一行的键，后续行若含新字段会直接抛异常。

        Args:
            data: 数据列表

        Returns:
            List[str]: 字段名列表
        """
        fields: List[str] = []
        seen = set()
        for row in data:
            for key in row.keys():
                if key not in seen:
                    seen.add(key)
                    fields.append(key)
        return fields

    @staticmethod
    def _format_value(value: Any) -> str:
        """
        将字段值转换为展示字符串（列表用逗号连接，中文数据值本地化）

        本地化只发生在展示层：设备类型、厂商、``未知``/``无`` 等中文数据值
        按当前语言转换；IP、MAC、端口等原文值原样输出。

        Args:
            value: 原始值

        Returns:
            str: 展示用文本
        """
        if isinstance(value, (list, tuple, set)):
            return ', '.join(Exporter._format_value(item) for item in value)
        return localize_value(value)

    @staticmethod
    def _localize_json_value(value: Any) -> Any:
        """
        JSON 值的本地化（只转换字符串，数字/布尔等保持原类型）

        Args:
            value: 原始值

        Returns:
            Any: 本地化后的值
        """
        if isinstance(value, str):
            return localize_value(value)
        if isinstance(value, (list, tuple)):
            return [Exporter._localize_json_value(item) for item in value]
        return value

    @staticmethod
    def _localize_record(record: Dict) -> Dict:
        """
        导出前本地化记录的字符串值（字段名保持原样）

        Args:
            record: 单条设备记录

        Returns:
            Dict: 值已本地化的新记录
        """
        return {
            key: Exporter._localize_json_value(value)
            for key, value in record.items()
        }

    @staticmethod
    def _csv_safe(value: str) -> str:
        """
        防止 CSV 公式注入

        先 ``lstrip()`` 再判断首字符：``' =cmd'``（前导空格）同样会被 Excel
        当作公式求值，旧实现因此可被绕过。``\\n`` 与 ``|`` 一并纳入前缀表，
        避免 ``=cmd|...`` 之类的 DDE 载荷拼接。

        Args:
            value: 单元格内容

        Returns:
            str: 安全内容
        """
        if value.lstrip()[:1] in _CSV_FORMULA_PREFIXES:
            return "'" + value
        return value

    @staticmethod
    def _md_safe(value: str) -> str:
        """
        转义 Markdown 表格中的特殊字符

        Args:
            value: 单元格内容

        Returns:
            str: 安全内容
        """
        return (value.replace('|', '\\|')
                .replace('<', '&lt;')
                .replace('>', '&gt;')
                .replace('\r', ' ')
                .replace('\n', ' '))

    def _resolve_path(self, filename: Optional[str], extension: str) -> Path:
        """
        解析输出路径

        - 裸文件名：只允许落在 output_dir 内（防路径穿越）
        - 带目录的相对/绝对路径：视为调用方显式指定，自动创建父目录

        Args:
            filename: 文件名或路径
            extension: 默认扩展名

        Returns:
            Path: 最终路径

        Raises:
            ValueError: 文件名非法
        """
        if not filename:
            filename = f"scan_result_{datetime.now().strftime('%Y%m%d_%H%M%S')}.{extension}"

        candidate = Path(filename)

        if '..' in candidate.parts:
            raise ValueError(
                t(
                    "非法输出路径（不允许路径穿越）: {filename}",
                    "Illegal output path (path traversal is not allowed): {filename}",
                    filename=repr(filename),
                )
            )

        if candidate.is_absolute() or candidate.parent != Path('.'):
            path = candidate.expanduser()
        else:
            name = candidate.name
            if not name or name in ('.', '..'):
                raise ValueError(
                    t(
                        "非法文件名: {filename}",
                        "Illegal filename: {filename}",
                        filename=repr(filename),
                    )
                )
            path = self.output_dir / name

        path.parent.mkdir(parents=True, exist_ok=True)
        return path.resolve()
