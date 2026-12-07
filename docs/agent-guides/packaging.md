# Packaging Guide

## Shared payload

`python build.py` creates the PyInstaller `--onedir` payload used by every platform:

- Windows → `dist/lan-scanner/lan-scanner.exe`
- Linux / macOS → `dist/lan-scanner/lan-scanner`

`build.py` is the only PyInstaller packaging path; `lan-scanner.spec` is regenerated on every run and never read back. The payload embeds `config/config.yaml` under `_internal/config/`. On Windows it forces UTF-8 stdout/stderr so emoji/Chinese progress lines do not crash a GBK console.

## Platform scripts

| Command | Host | Outputs |
|---------|------|---------|
| `python build_installer.py --skip-build` | Windows (+ Inno Setup 6.5+/7) | `dist/installer/LAN-Scanner-<v>-Setup.exe`, `dist/LAN-Scanner-<v>-portable.zip`, `dist/SHA256SUMS.txt` |
| `python build_linux.py --skip-build` | Linux | `dist/LAN-Scanner-<v>-linux-<arch>.AppImage`, `.tar.gz`, `dist/SHA256SUMS-linux-<arch>.txt` |
| `python build_macos.py --skip-build` | macOS | `dist/LAN Scanner.app`, `dist/LAN-Scanner-<v>-macOS-<arch>.zip`, `dist/SHA256SUMS-macos-<arch>.txt` |

- PyInstaller **cannot cross-compile**. Build Linux on Linux and macOS on macOS.
- `build_linux.py` auto-downloads `appimagetool` to `build/tools/`; override with `--appimagetool PATH` or `APPIMAGETOOL`. It runs with `--appimage-extract-and-run`, so FUSE is not required to build.
- The AppImage `AppRun` relaunches inside a terminal emulator when double-clicked without a TTY; the `.desktop` entry uses `Terminal=true`.
- `build_macos.py` writes `Info.plist`, a `Contents/MacOS` launcher (opens Terminal on Finder launch), `launch.command`, and ad-hoc signs with `codesign -s -` (disable with `--no-sign`).

## Icons

| Asset | Use |
|-------|-----|
| `assets/lan-scanner.ico` | Windows exe / installer |
| `assets/lan-scanner.png` | Linux AppImage / desktop entry |
| `assets/lan-scanner.icns` | macOS `.app` |

Regenerate PNG/ICNS after changing the `.ico`: `python tools/make_icons.py` (needs Pillow). `build.py` passes `--icon` only on Windows.

## Versioning

- Single source: `src/__init__.py:__version__`.
- The release tag (`vX.Y.Z`) must equal that value; `release.yml` fails otherwise.
- Never hand-edit the version in `installer/lan-scanner.iss`; `build_installer.py` passes `/DAppVersion` and `/DAppVersionNumeric`.

## PyInstaller hidden imports

Any new `src/` submodule must be added to `build.py`'s `--hidden-import` list. CI enforces the two-way sync via:

```bash
python tools/check_pyinstaller_hidden_imports.py
pytest tests/test_packaging.py -q
```

## Inno Setup detection

`build_installer.py` tries `--iscc` → `INNO_SETUP_DIR` / `INNO_SETUP_ISCC` / `ISCC` → `PATH` → uninstall registry → `Program Files`. Keep this order in sync with `.github/actions/setup-inno-setup/` when changing installation.

## Read-only installs

Linux AppImage and macOS `.app` install dirs are read-only. Relative export paths must resolve through `src/utils/paths.py:writable_base_dir()`; user config lives in `~/.config/lan-scanner/` or `~/Library/Application Support/LAN Scanner/`.
