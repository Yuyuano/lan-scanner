#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""导出与输入校验相关安全测试"""

import csv
from pathlib import Path

import pytest

from src.utils.export import Exporter
from src.utils.network import parse_network, validate_ipv4


DEVICE = {
    'ip': '192.168.1.10',
    'mac': 'aa:bb:cc:dd:ee:ff',
    'vendor': 'Acme',
    'device_type': '电脑',
    'hostname': 'host-1',
    'open_ports': [80, 443],
    'port_info': '80, 443',
}


class TestHtmlEscaping:
    """HTML 导出必须防 XSS"""

    def test_hostname_is_escaped(self, tmp_path):
        exporter = Exporter(output_dir=str(tmp_path))
        data = [dict(DEVICE, hostname='<script>alert(1)</script>', vendor='<img src=x onerror=alert(2)>')]

        path = exporter.to_html(data)

        content = Path(path).read_text(encoding='utf-8')
        assert '<script>alert(1)</script>' not in content
        assert '<img src=x' not in content
        assert '&lt;script&gt;' in content
        assert '&lt;img src=x' in content
        assert 'Content-Security-Policy' in content

    def test_header_is_escaped(self, tmp_path):
        exporter = Exporter(output_dir=str(tmp_path))
        data = [{'<b>字段</b>': 'value'}]

        path = exporter.to_html(data)
        content = Path(path).read_text(encoding='utf-8')
        assert '<b>字段</b>' not in content
        assert '&lt;b&gt;' in content


class TestCsvInjection:
    """CSV 公式注入防护"""

    @pytest.mark.parametrize("payload", [
        "=cmd|' /C calc'!A0",
        "+1+1",
        "-1+1",
        "@SUM(A1)",
        "\t=1+1",
    ])
    def test_formula_is_prefixed(self, tmp_path, payload):
        exporter = Exporter(output_dir=str(tmp_path))
        path = exporter.to_csv([dict(DEVICE, hostname=payload)], "result.csv")

        with open(path, encoding='utf-8-sig', newline='') as f:
            rows = list(csv.DictReader(f))

        assert rows[0]['hostname'].startswith("'")

    def test_normal_value_not_modified(self, tmp_path):
        exporter = Exporter(output_dir=str(tmp_path))
        path = exporter.to_csv([DEVICE], "result.csv")

        with open(path, encoding='utf-8-sig', newline='') as f:
            rows = list(csv.DictReader(f))

        assert rows[0]['hostname'] == 'host-1'


    def test_markdown_escapes_table_and_html(self, tmp_path):
        exporter = Exporter(output_dir=str(tmp_path))
        path = exporter.to_markdown([dict(DEVICE, hostname='a|b<script>alert(1)</script>')], "r.md")

        content = Path(path).read_text(encoding='utf-8')
        assert '<script>' not in content
        assert '\\|' in content


class TestPathHandling:
    """输出路径不能被穿越"""

    def test_traversal_rejected(self, tmp_path):
        exporter = Exporter(output_dir=str(tmp_path))
        with pytest.raises(ValueError):
            exporter.to_csv([DEVICE], "../evil.csv")

    def test_bare_filename_stays_in_output_dir(self, tmp_path):
        exporter = Exporter(output_dir=str(tmp_path))
        path = exporter.to_csv([DEVICE], "result.csv")
        assert Path(path).parent == tmp_path

    def test_explicit_relative_path(self, tmp_path, monkeypatch):
        monkeypatch.chdir(tmp_path)
        exporter = Exporter(output_dir=str(tmp_path / "output"))
        path = exporter.to_csv([DEVICE], "output/custom.csv")
        assert Path(path) == tmp_path / "output" / "custom.csv"

    def test_union_of_fields(self, tmp_path):
        exporter = Exporter(output_dir=str(tmp_path))
        path = exporter.to_csv([{'a': 1}, {'a': 2, 'b': 3}], "result.csv")

        with open(path, encoding='utf-8-sig', newline='') as f:
            rows = list(csv.DictReader(f))

        assert set(rows[0].keys()) == {'a', 'b'}


class TestInputValidation:
    """子进程参数注入与网段校验"""

    @pytest.mark.parametrize("value", [
        "-n", "192.168.1.1 -t 1", "192.168.1.999", "1.2.3", "",
        "192.168.1.1; rm -rf /", "fe80::1",
    ])
    def test_invalid_ip(self, value):
        with pytest.raises(ValueError):
            validate_ipv4(value)

    def test_valid_ip(self):
        assert validate_ipv4(" 192.168.1.10 ") == "192.168.1.10"

    def test_network_shorthand(self):
        assert str(parse_network("192.168.1")) == "192.168.1.0/24"
        assert str(parse_network("10.0.0.5")) == "10.0.0.5/32"

    def test_oversized_network_rejected(self):
        with pytest.raises(ValueError):
            parse_network("10.0.0.0/8")
