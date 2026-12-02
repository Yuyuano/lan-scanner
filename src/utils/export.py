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

from .logger import setup_logger

logger = setup_logger(__name__)

# Excel/WPS 会把以这些字符开头的单元格当作公式执行
_CSV_FORMULA_PREFIXES = ('=', '+', '-', '@', '\t', '\r')


class Exporter:
    """导出器"""

    def __init__(self, output_dir: str = "./output"):
        """
        初始化导出器

        Args:
            output_dir: 默认输出目录
        """
        self.output_dir = Path(output_dir)
        self.output_dir.mkdir(parents=True, exist_ok=True)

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

            logger.info(f"CSV导出成功: {filepath}")
            return str(filepath)

        except (OSError, csv.Error) as e:
            logger.error(f"CSV导出失败: {e}")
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
                'devices': data,
            }

            with open(filepath, 'w', encoding='utf-8') as f:
                if pretty:
                    json.dump(export_data, f, ensure_ascii=False, indent=2, default=str)
                else:
                    json.dump(export_data, f, ensure_ascii=False, default=str)

            logger.info(f"JSON导出成功: {filepath}")
            return str(filepath)

        except (OSError, TypeError, ValueError) as e:
            logger.error(f"JSON导出失败: {e}")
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

            logger.info(f"HTML导出成功: {filepath}")
            return str(filepath)

        except OSError as e:
            logger.error(f"HTML导出失败: {e}")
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

            logger.info(f"Markdown导出成功: {filepath}")
            return str(filepath)

        except OSError as e:
            logger.error(f"Markdown导出失败: {e}")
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

    # ==================== 内容生成 ====================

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
                "<!DOCTYPE html><html lang=\"zh-CN\"><head><meta charset=\"UTF-8\">"
                "<title>局域网扫描结果</title></head>"
                "<body><h1>没有数据</h1></body></html>"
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
<html lang="zh-CN">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'">
    <title>局域网扫描结果</title>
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
    <h1>🌐 局域网扫描结果</h1>
    <div class="info">
        <p>扫描时间: {generated_at}</p>
        <p>发现设备: {len(data)} 个</p>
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
        <p>Generated by LAN Scanner Pro</p>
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
            return "# 没有数据\n"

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

        return f"""# 🌐 局域网扫描结果

**扫描时间**: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}

**发现设备**: {len(data)} 个

---

{header}
{separator}
{chr(10).join(rows)}

---

*Generated by LAN Scanner Pro*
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
        """将字段值转换为字符串（列表用逗号连接）"""
        if isinstance(value, (list, tuple, set)):
            return ', '.join(str(v) for v in value)
        return '' if value is None else str(value)

    @staticmethod
    def _csv_safe(value: str) -> str:
        """
        防止 CSV 公式注入

        Args:
            value: 单元格内容

        Returns:
            str: 安全内容
        """
        if value.startswith(_CSV_FORMULA_PREFIXES):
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
            raise ValueError(f"非法输出路径（不允许路径穿越）: {filename!r}")

        if candidate.is_absolute() or candidate.parent != Path('.'):
            path = candidate.expanduser()
        else:
            name = candidate.name
            if not name or name in ('.', '..'):
                raise ValueError(f"非法文件名: {filename!r}")
            path = self.output_dir / name

        path.parent.mkdir(parents=True, exist_ok=True)
        return path.resolve()
