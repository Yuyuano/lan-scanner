#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
从 ``assets/lan-scanner.ico`` 生成跨平台图标

- ``assets/lan-scanner.png``  — Linux AppImage / 桌面入口使用（256×256）
- ``assets/lan-scanner.icns`` — macOS ``.app`` 使用（16–1024 多尺寸）

仅在修改图标后需要运行，产物已随仓库提交，因此打包脚本本身不依赖 Pillow::

    python tools/make_icons.py
"""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from src.utils.i18n import configure_language, t  # noqa: E402

ASSETS = ROOT / "assets"
ICO = ASSETS / "lan-scanner.ico"
PNG = ASSETS / "lan-scanner.png"
ICNS = ASSETS / "lan-scanner.icns"


def main() -> int:
    configure_language("auto")
    try:
        from PIL import Image
    except ImportError:
        print(t("需要 Pillow：python -m pip install pillow",
                "Pillow is required: python -m pip install pillow"))
        return 1

    if not ICO.exists():
        print(t(f"找不到源图标: {ICO}", f"Source icon not found: {ICO}"))
        return 1

    with Image.open(ICO) as source:
        image = source.convert("RGBA")
        image.save(PNG, format="PNG")
        # Pillow 会按 ICNS 规范生成多尺寸容器（小尺寸自动缩放）
        image.save(ICNS, format="ICNS")

    print(f"✅ {PNG.relative_to(ROOT)}")
    print(f"✅ {ICNS.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
