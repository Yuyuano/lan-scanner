#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
LAN Scanner — Windows 安装包构建脚本

依赖：
- PyInstaller 产物 ``dist/lan-scanner/lan-scanner.exe``（缺失时自动调用 build.py）
- Inno Setup 6.5+ / 7（需要 ISCC.exe；可用 --iscc 或环境变量 INNO_SETUP_DIR 指定）

用法::

    python build_installer.py            # 缺少 exe 时先自动打包，再生成安装包
    python build_installer.py --rebuild  # 强制重新打包 exe 后再生成安装包
    python build_installer.py --skip-build --iscc "D:\\Inno Setup 7"

产物（dist/）：
- installer/LAN-Scanner-<version>-Setup.exe
- LAN-Scanner-<version>-portable.zip
- SHA256SUMS.txt
"""

import argparse
import hashlib
import os
import re
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path
from typing import Iterable, List, Optional

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

from src.utils.i18n import configure_language, t  # noqa: E402

DIST_DIR = ROOT / "dist"
APP_DIR = DIST_DIR / "lan-scanner"
EXE_PATH = APP_DIR / "lan-scanner.exe"
INSTALLER_DIR = DIST_DIR / "installer"
ISS_PATH = ROOT / "installer" / "lan-scanner.iss"
VERSION_FILE = ROOT / "src" / "__init__.py"


def _force_utf8_console() -> None:
    """让 Windows 中文控制台（GBK）也能输出 emoji 与中文提示"""
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass


def read_version() -> str:
    """
    读取 src/__init__.py 中的 __version__

    Returns:
        str: 形如 1.1.0 的版本号

    Raises:
        SystemExit: 找不到 __version__ 时退出
    """
    match = re.search(
        r'__version__\s*=\s*["\']([^"\']+)["\']',
        VERSION_FILE.read_text(encoding="utf-8"),
    )
    if not match:
        raise SystemExit(
            t(
                f"❌ 无法从 {VERSION_FILE} 读取 __version__",
                f"❌ Cannot read __version__ from {VERSION_FILE}",
            )
        )
    return match.group(1)


def to_numeric_version(version: str) -> str:
    """
    把版本号转换成 Windows 版本资源要求的四段数字

    Args:
        version: 形如 1.1.0 / 1.2.0-rc1 的版本号

    Returns:
        str: 形如 1.1.0.0 的四段数字（非数字后缀会被忽略）
    """
    match = re.search(r"(\d+)(?:\.(\d+))?(?:\.(\d+))?(?:\.(\d+))?", version)
    if not match:
        return "0.0.0.0"
    return ".".join(str(int(part or 0)) for part in match.groups())


def _as_iscc(path: Path) -> Optional[Path]:
    """
    把文件或目录路径解析成 ISCC.exe 路径

    Args:
        path: ISCC.exe、Inno Setup 安装目录或任意其他路径

    Returns:
        Optional[Path]: 存在的 ISCC.exe；否则 None
    """
    path = path.expanduser()
    if path.is_file() and path.name.lower() == "iscc.exe":
        return path
    if path.is_dir():
        candidate = path / "ISCC.exe"
        if candidate.is_file():
            return candidate
    return None


def _registry_iscc() -> Iterable[Path]:
    """从卸载注册表项（Inno Setup 安装时写入）读取安装目录"""
    if os.name != "nt":
        return
    try:
        import winreg
    except ImportError:  # pragma: no cover - 非 Windows 平台不会进入
        return

    roots = (
        (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall"),
        (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall"),
        (winreg.HKEY_CURRENT_USER, r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall"),
    )
    for hive, subkey in roots:
        try:
            with winreg.OpenKey(hive, subkey) as root:
                index = 0
                while True:
                    try:
                        name = winreg.EnumKey(root, index)
                    except OSError:
                        break
                    index += 1
                    if not name.lower().startswith("inno setup"):
                        continue
                    try:
                        with winreg.OpenKey(root, name) as entry:
                            location, _ = winreg.QueryValueEx(entry, "InstallLocation")
                    except OSError:
                        continue
                    if location:
                        yield Path(location)
        except OSError:
            continue


def _path_version_key(path: Path) -> tuple:
    """
    从路径中提取版本号，用于在多个 Inno Setup 安装之间排序

    Args:
        path: 安装目录路径（如 ``D:\\Inno Setup 7``）

    Returns:
        tuple: 路径中出现的数字元组（无数字时为 (0,)）
    """
    numbers = re.findall(r"\d+", str(path))
    return tuple(int(number) for number in numbers) or (0,)


def find_iscc(explicit: Optional[str] = None) -> Optional[Path]:
    """
    定位 Inno Setup 的命令行编译器

    查找顺序：--iscc 参数 → INNO_SETUP_DIR → INNO_SETUP_ISCC/ISCC →
    PATH → 注册表 → Program Files 下的 Inno Setup 目录。

    Args:
        explicit: 用户通过 --iscc 指定的路径

    Returns:
        Optional[Path]: ISCC.exe 路径；找不到返回 None
    """
    if explicit:
        found = _as_iscc(Path(explicit))
        if found:
            return found

    for env_name in ("INNO_SETUP_DIR", "INNO_SETUP_ISCC", "ISCC"):
        raw = os.environ.get(env_name)
        if raw:
            found = _as_iscc(Path(raw))
            if found:
                return found

    which = shutil.which("ISCC") or shutil.which("iscc")
    if which:
        return Path(which)

    # 注册表可能同时存在多个版本（例如 6 与 7），优先使用版本号最高的
    for location in sorted(_registry_iscc(), key=_path_version_key, reverse=True):
        found = _as_iscc(location)
        if found:
            return found

    for env_name in ("ProgramFiles", "ProgramFiles(x86)", "ProgramW6432"):
        base = os.environ.get(env_name)
        if not base:
            continue
        base_path = Path(base)
        if not base_path.is_dir():
            continue
        for child in sorted(base_path.glob("Inno Setup*")):
            found = _as_iscc(child)
            if found:
                return found

    return None


def build_exe(*, force: bool) -> None:
    """
    调用 build.py 生成 PyInstaller onedir 产物

    Args:
        force: 为 True 时即使 exe 已存在也重新打包
    """
    if EXE_PATH.exists() and not force:
        print(
            t(
                "⏭️  已存在打包产物，跳过 PyInstaller（--rebuild 可强制重建）",
                "⏭️  Build output already exists, skipping PyInstaller (use --rebuild to force)",
            )
        )
        return

    print(t("📦 正在打包可执行文件（python build.py）...",
            "📦 Building executable (python build.py)..."))
    sys.stdout.flush()
    try:
        subprocess.check_call([sys.executable, str(ROOT / "build.py")], cwd=str(ROOT))
    except subprocess.CalledProcessError as exc:
        raise SystemExit(
            t(
                f"❌ 可执行文件打包失败 (exit code {exc.returncode})",
                f"❌ Executable build failed (exit code {exc.returncode})",
            )
        ) from exc

    if not EXE_PATH.exists():
        raise SystemExit(
            t(f"❌ 未找到打包产物: {EXE_PATH}", f"❌ Build output not found: {EXE_PATH}")
        )


def compile_installer(iscc: Path, version: str) -> Path:
    """
    调用 ISCC 编译 Inno Setup 脚本

    Args:
        iscc: ISCC.exe 路径
        version: 应用版本号

    Returns:
        Path: 生成的安装包路径
    """
    INSTALLER_DIR.mkdir(parents=True, exist_ok=True)
    numeric = to_numeric_version(version)
    print(
        t(
            f"🔧 正在编译安装包（Inno Setup: {iscc}）...",
            f"🔧 Compiling installer (Inno Setup: {iscc})...",
        )
    )
    sys.stdout.flush()
    cmd = [
        str(iscc),
        f"/DAppVersion={version}",
        f"/DAppVersionNumeric={numeric}",
        str(ISS_PATH),
    ]
    try:
        subprocess.check_call(cmd, cwd=str(ROOT))
    except subprocess.CalledProcessError as exc:
        raise SystemExit(
            t(
                f"❌ 安装包编译失败 (exit code {exc.returncode})",
                f"❌ Installer compilation failed (exit code {exc.returncode})",
            )
        ) from exc

    installer = INSTALLER_DIR / f"LAN-Scanner-{version}-Setup.exe"
    if not installer.exists():
        raise SystemExit(
            t(
                f"❌ 未找到安装包: {installer}",
                f"❌ Installer not found: {installer}",
            )
        )
    return installer


def make_portable_zip(version: str) -> Path:
    """
    把 dist/lan-scanner/ 打包成免安装 zip

    Args:
        version: 应用版本号

    Returns:
        Path: 生成的 zip 路径
    """
    archive = DIST_DIR / f"LAN-Scanner-{version}-portable.zip"
    if archive.exists():
        archive.unlink()
    print(t("🗜️  正在生成便携版 zip...", "🗜️  Creating portable zip..."))
    # 与安装目录保持一致：应用文件 + README + LICENSE 都放进 lan-scanner/
    with zipfile.ZipFile(
        archive, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9
    ) as bundle:
        for path in sorted(APP_DIR.rglob("*")):
            if path.is_file():
                bundle.write(path, Path(APP_DIR.name) / path.relative_to(APP_DIR))
        bundle.write(ROOT / "README.md", Path(APP_DIR.name) / "README.md")
        bundle.write(ROOT / "LICENSE", Path(APP_DIR.name) / "LICENSE.txt")
    return archive


def sha256_file(path: Path) -> str:
    """
    计算文件的 SHA-256

    Args:
        path: 文件路径

    Returns:
        str: 小写十六进制摘要
    """
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def write_checksums(files: List[Path]) -> Path:
    """
    写出 SHA256SUMS.txt

    Args:
        files: 需要计算校验和的文件

    Returns:
        Path: 校验和文件路径
    """
    checksum_path = DIST_DIR / "SHA256SUMS.txt"
    lines = [f"{sha256_file(path)}  {path.name}" for path in files]
    checksum_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return checksum_path


def parse_args(argv: Optional[List[str]] = None) -> argparse.Namespace:
    """解析命令行参数"""
    parser = argparse.ArgumentParser(
        description=t("构建 LAN Scanner Windows 安装包", "Build the LAN Scanner Windows installer"),
    )
    build_group = parser.add_mutually_exclusive_group()
    build_group.add_argument(
        "--skip-build",
        action="store_true",
        help=t("跳过 PyInstaller，直接使用 dist/lan-scanner/ 现有产物",
               "Skip PyInstaller and reuse the existing dist/lan-scanner/ output"),
    )
    build_group.add_argument(
        "--rebuild",
        action="store_true",
        help=t("强制重新运行 build.py 打包 exe", "Force a fresh build.py run"),
    )
    parser.add_argument(
        "--iscc",
        metavar="PATH",
        help=t("ISCC.exe 或 Inno Setup 安装目录（默认自动探测）",
               "Path to ISCC.exe or the Inno Setup directory (auto-detected by default)"),
    )
    parser.add_argument(
        "--version",
        metavar="VERSION",
        help=t("覆盖版本号（默认读取 src/__init__.py）",
               "Override the version (defaults to src/__init__.py)"),
    )
    parser.add_argument(
        "--no-zip",
        action="store_true",
        help=t("不生成便携版 zip", "Do not create the portable zip"),
    )
    parser.add_argument(
        "--no-checksums",
        action="store_true",
        help=t("不生成 SHA256SUMS.txt", "Do not write SHA256SUMS.txt"),
    )
    return parser.parse_args(argv)


def _print_artifact(path: Path) -> None:
    """打印产物路径、大小与 SHA-256"""
    size_mb = path.stat().st_size / (1024 * 1024)
    print(f"  - {path}  ({size_mb:.1f} MB)  SHA256: {sha256_file(path)}")


def main(argv: Optional[List[str]] = None) -> int:
    """构建入口"""
    _force_utf8_console()
    configure_language("auto")
    args = parse_args(argv)

    print("=" * 64)
    print("  " + t("LAN Scanner — 安装包构建", "LAN Scanner — installer build"))
    print("=" * 64)

    version = args.version or read_version()
    print(t(f"🏷️  版本: {version}", f"🏷️  Version: {version}"))
    print(t(f"🧩 版本资源: {to_numeric_version(version)}",
            f"🧩 Version resource: {to_numeric_version(version)}"))

    if not args.skip_build:
        build_exe(force=args.rebuild)
    elif not EXE_PATH.exists():
        raise SystemExit(
            t(
                f"❌ --skip-build 但未找到打包产物: {EXE_PATH}",
                f"❌ --skip-build was given but the build output is missing: {EXE_PATH}",
            )
        )

    iscc = find_iscc(args.iscc)
    if iscc is None:
        raise SystemExit(
            t(
                "❌ 未找到 Inno Setup 编译器 ISCC.exe。\n"
                "   请安装 Inno Setup，或用 --iscc 指定路径，或设置环境变量 "
                "INNO_SETUP_DIR（例如 D:\\Inno Setup 7）。",
                "❌ Inno Setup compiler (ISCC.exe) was not found.\n"
                "   Install Inno Setup, pass --iscc PATH, or set INNO_SETUP_DIR "
                "(for example D:\\Inno Setup 7).",
            )
        )

    artifacts = [compile_installer(iscc, version)]
    if not args.no_zip:
        artifacts.append(make_portable_zip(version))

    checksums = None
    if not args.no_checksums:
        checksums = write_checksums(artifacts)

    print()
    print("=" * 64)
    print("  " + t("✅ 构建完成", "✅ Build complete"))
    print("=" * 64)
    for artifact in artifacts:
        _print_artifact(artifact)
    if checksums is not None:
        print(f"  - {checksums}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
