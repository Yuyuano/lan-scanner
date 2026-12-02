#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""LAN Scanner - TUI 入口（PyInstaller 打包目标）

双击 dist/lan-scanner/lan-scanner.exe 或源码下 `python tui.py` 进入图形终端界面。
命令行批量使用请用 `python -m src.main`，旧的提示符交互保留在 run.py。
界面语言在启动时自动识别系统语言，也可用 LAN_SCANNER_LANG / config.yaml 指定。
"""

import sys
from pathlib import Path

# 添加项目根目录到路径（PyInstaller 冻结环境下由自身处理，此行仅源码运行生效）
project_root = Path(__file__).resolve().parent
sys.path.insert(0, str(project_root))


def _resource_base() -> Path:
    """
    资源基准目录：打包后为 exe 所在目录，源码运行为项目根目录

    Returns:
        Path: 用于定位 config/ 的目录
    """
    if getattr(sys, 'frozen', False):
        return Path(sys.executable).parent
    return project_root


def main():
    """启动 TUI 主程序"""
    if sys.platform == 'win32':
        try:
            sys.stdout.reconfigure(encoding='utf-8')
        except AttributeError:
            pass

    # 先关闭控制台日志闸门，再导入/构造 TUI：配置加载、模块导入期间
    # 产生的日志也不会先于全屏界面写到终端（Textual 启动前的空窗期）
    from src.utils.logger import set_console_enabled

    previous_console = set_console_enabled(False)
    try:
        # 先解析界面语言，再导入 App：Textual 的快捷键说明在类定义时生成，
        # 必须让 t() 在 import 时就能拿到正确语言
        from src.utils.config import find_config_file, load_config
        from src.utils.i18n import configure_language

        config = load_config(find_config_file(_resource_base()))
        configure_language(config.get('language', 'auto'))

        from src.tui.app import LanScannerApp

        LanScannerApp(config=config).run()
    finally:
        set_console_enabled(previous_console)


if __name__ == '__main__':
    from src.utils.i18n import t

    try:
        main()
    except KeyboardInterrupt:
        print(t('\n已退出', '\nExited'))
