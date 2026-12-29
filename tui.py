#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""LAN Scanner - 统一入口（PyInstaller 打包目标）

同一个可执行文件同时提供两种界面：

- 无参数（或参数无法识别为 CLI 选项）→ 进入 Textual TUI 全屏界面；
- 出现 ``--help`` / ``--version`` / ``--network`` / ``--json`` 等 CLI 选项
  → 转到 :mod:`src.main` 的 argparse 实现。

源码运行时等价于::

    python tui.py                    # TUI
    python tui.py --network 10.0.0.0/24 --json

命令行批量使用也可直接用 `python -m src.main`，旧的提示符交互保留在 run.py。
界面语言在启动时自动识别系统语言，也可用 LAN_SCANNER_LANG / config.yaml 指定。
"""

import sys
from pathlib import Path

# 添加项目根目录到路径（PyInstaller 冻结环境下由自身处理，此行仅源码运行生效）
project_root = Path(__file__).resolve().parent
sys.path.insert(0, str(project_root))

# 只要出现下列任一选项，就走 CLI 分支。
# 冻结产物此前完全没有 CLI 出口（--hidden-import src.main 打进去也无入口），
# 导致打包后无法被脚本消费、也无法做 `--version` 冒烟测试。
CLI_FLAGS = (
    '--help', '-h',
    '--version',
    '--network', '-n',
    '--ports', '-p',
    '--workers', '-w',
    '--timeout', '-t',
    '--output', '-o',
    '--format', '-f',
    '--json', '--ndjson',
    '--no-ports', '--no-hostname', '--no-history',
    '--force', '--diff',
    '--watch', '--once', '--allow-http',
    '--config', '-c',
    '--lang',
    '--verbose', '-v',
)


def wants_cli(argv) -> bool:
    """
    判断命令行参数是否应交给 CLI 模式

    Args:
        argv: 不含程序名的参数列表

    Returns:
        bool: True 表示走 :mod:`src.main`
    """
    for arg in argv:
        if arg in CLI_FLAGS:
            return True
        # 支持 --network=10.0.0.0/24 这类写法
        if arg.startswith('--') and arg.split('=', 1)[0] in CLI_FLAGS:
            return True
    return False


def _resource_base() -> Path:
    """
    资源基准目录：打包后为 exe 所在目录，源码运行为项目根目录

    Returns:
        Path: 用于定位 config/ 的目录
    """
    if getattr(sys, 'frozen', False):
        return Path(sys.executable).parent
    return project_root


def run_cli() -> int:
    """
    以 CLI 模式运行（复用 src.main 的 argparse 与退出码语义）

    Returns:
        int: 进程退出码
    """
    from src.main import main as cli_main

    try:
        cli_main()
    except SystemExit as e:  # argparse 与语义化退出码都会走这里
        return int(e.code) if isinstance(e.code, int) else 0
    return 0


def run_tui() -> int:
    """
    以 TUI 模式运行

    Returns:
        int: 进程退出码
    """
    if sys.platform == 'win32':
        try:
            sys.stdout.reconfigure(encoding='utf-8')
        except (AttributeError, ValueError):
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
    return 0


def main(argv=None) -> int:
    """
    入口分发

    Args:
        argv: 参数列表（默认取 ``sys.argv[1:]``）

    Returns:
        int: 进程退出码
    """
    args = list(sys.argv[1:] if argv is None else argv)
    if wants_cli(args):
        return run_cli()
    return run_tui()


if __name__ == '__main__':
    from src.utils.i18n import t

    try:
        sys.exit(main())
    except KeyboardInterrupt:
        print(t('\n已退出', '\nExited'))
        sys.exit(130)
