#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""pytest 公共配置：把项目根目录加入 sys.path，统一使用 src.* 导入。"""

import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))
