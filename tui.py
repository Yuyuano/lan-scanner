#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""LAN Scanner Pro - TUI 入口（PyInstaller 打包目标）

双击 dist/lan-scanner/lan-scanner.exe 或源码下 `python tui.py` 进入图形终端界面。
命令行批量使用请用 `python -m src.main`，旧的提示符交互保留在 run.py。
"""

import sys
from pathlib import Path

# 添加项目根目录到路径（PyInstaller 冻结环境下由自身处理，此行仅源码运行生效）
project_root = Path(__file__).resolve().parent
sys.path.insert(0, str(project_root))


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
        from src.tui.app import LanScannerApp

        LanScannerApp().run()
    finally:
        set_console_enabled(previous_console)


if __name__ == '__main__':
    try:
        main()
    except KeyboardInterrupt:
        print('\n已退出')
