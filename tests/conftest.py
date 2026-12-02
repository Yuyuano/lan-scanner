#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""pytest 公共配置：把项目根目录加入 sys.path，统一使用 src.* 导入。

测试固定使用中文界面，保证断言文案稳定；i18n 用例内部会自行切换语言。
"""

import os
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

# 必须在导入 src.*（尤其是 src.tui.app 的 t() 类属性）之前固定语言
os.environ['LAN_SCANNER_LANG'] = 'zh'
