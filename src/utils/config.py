#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
配置加载工具
"""

import copy
from pathlib import Path
from typing import Any, Dict, Optional

import yaml

from .logger import setup_logger

logger = setup_logger(__name__)

_LOG_LEVELS = {"DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"}


def load_config(config_path: Optional[str] = None) -> Dict[str, Any]:
    """
    加载配置文件

    Args:
        config_path: 配置文件路径

    Returns:
        Dict: 配置字典
    """
    # 默认配置
    default_config = {
        'scanner': {
            'max_workers': 100,
            'ping_timeout': 1,
            'port_timeout': 0.5,
            'scan_interval': 300,
            'scan_ports': True,
            'resolve_hostnames': True,
            'hostname_timeout': 3,
            'common_ports': [21, 22, 23, 25, 53, 80, 110, 135, 139, 143, 443, 445, 993, 995, 1723, 3306, 3389, 5432, 5900, 8080, 8443, 8888, 9090, 10000],
        },
        'network': {
            'auto_discover': True,
            'networks': [],
            'exclude_ips': ['127.0.0.1'],
            'scan_bridges': True,
        },
        'database': {
            'type': 'sqlite',
            'sqlite_path': './data/lan_scanner.db',
            'mysql': {
                'host': 'localhost',
                'port': 3306,
                'user': 'root',
                'password': '',
                'database': 'lan_scanner',
            },
            'postgresql': {
                'host': 'localhost',
                'port': 5432,
                'user': 'postgres',
                'password': '',
                'database': 'lan_scanner',
            },
        },
        'logging': {
            'level': 'INFO',
            'file': './logs/lan_scanner.log',
            'max_size': 10,
            'backup_count': 5,
        },
        'alert': {
            'enabled': False,
            'device_online': True,
            'device_offline': True,
            'new_device': True,
            'methods': ['webhook'],
            'webhook': {
                'url': '',
                'method': 'POST',
            },
            'email': {
                'smtp_host': '',
                'smtp_port': 587,
                'username': '',
                'password': '',
                'from_addr': '',
                'to_addr': '',
            },
        },
        'export': {
            'format': 'csv',
            'directory': './output',
            'auto_export': False,
        },
        'advanced': {
            'use_arp': True,
            'use_snmp': False,
            'snmp_community': 'public',
            'os_detection': True,
            'fingerprinting': True,
            'mac_vendor_db': './config/mac_vendor.db',
        },
    }

    # 如果没有指定配置文件，返回默认配置
    if config_path is None:
        return copy.deepcopy(default_config)

    # 加载配置文件
    config_file = Path(config_path)

    if not config_file.exists():
        logger.warning(f"配置文件不存在: {config_path}，使用默认配置")
        return copy.deepcopy(default_config)

    try:
        with open(config_file, 'r', encoding='utf-8') as f:
            user_config = yaml.safe_load(f)

        if user_config is None:
            user_config = {}
        if not isinstance(user_config, dict):
            raise ValueError("配置文件根节点必须是映射（key: value）")

        # 合并配置
        config = _merge_configs(default_config, user_config)
        config = _sanitize_config(config)

        logger.info(f"配置文件加载成功: {config_path}")
        return config

    except (OSError, yaml.YAMLError, ValueError) as e:
        logger.error(f"配置文件加载失败: {e}，使用默认配置")
        return copy.deepcopy(default_config)


def _merge_configs(default: Dict, user: Dict) -> Dict:
    """
    递归合并配置

    使用 deepcopy 避免默认配置中的嵌套字典被调用方意外修改。

    Args:
        default: 默认配置
        user: 用户配置

    Returns:
        Dict: 合并后的配置
    """
    result = copy.deepcopy(default)

    for key, value in user.items():
        if key in result and isinstance(result[key], dict) and isinstance(value, dict):
            result[key] = _merge_configs(result[key], value)
        else:
            result[key] = copy.deepcopy(value)

    return result


def _sanitize_config(config: Dict[str, Any]) -> Dict[str, Any]:
    """
    对关键配置项做范围校验，避免非法配置导致线程数失控或除零等问题

    Args:
        config: 合并后的配置

    Returns:
        Dict: 校验/修正后的配置
    """
    scanner = config.get('scanner', {})

    def _clamp(key: str, minimum: float, maximum: float, cast=float):
        try:
            value = cast(scanner.get(key))
        except (TypeError, ValueError):
            logger.warning(f"配置项 scanner.{key} 非法，使用默认值")
            return
        clamped = max(minimum, min(maximum, value))
        if clamped != value:
            logger.warning(f"配置项 scanner.{key}={value} 超出范围，已修正为 {clamped}")
        scanner[key] = clamped

    _clamp('max_workers', 1, 1024, int)
    _clamp('ping_timeout', 0.1, 10.0)
    _clamp('port_timeout', 0.05, 10.0)
    _clamp('hostname_timeout', 0.0, 30.0)

    level = str(config.get('logging', {}).get('level', 'INFO')).upper()
    config.setdefault('logging', {})['level'] = level if level in _LOG_LEVELS else 'INFO'

    export_dir = config.get('export', {}).get('directory', './output')
    if not isinstance(export_dir, str) or not export_dir.strip():
        config['export']['directory'] = './output'

    return config


def save_config(config: Dict[str, Any], config_path: str) -> bool:
    """
    保存配置文件

    Args:
        config: 配置字典
        config_path: 配置文件路径

    Returns:
        bool: 是否成功
    """
    try:
        config_file = Path(config_path)
        config_file.parent.mkdir(parents=True, exist_ok=True)

        with open(config_file, 'w', encoding='utf-8') as f:
            yaml.safe_dump(config, f, default_flow_style=False, allow_unicode=True)

        logger.info(f"配置文件保存成功: {config_path}")
        return True

    except (OSError, yaml.YAMLError) as e:
        logger.error(f"配置文件保存失败: {e}")
        return False
