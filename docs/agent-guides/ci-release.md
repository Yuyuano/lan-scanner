# CI & Release Guide

## Workflows

| File | Trigger | Jobs |
|------|---------|------|
| `.github/workflows/ci.yml` | push/PR to `main`, manual | `lint` (ruff + mypy + hidden-import sync), `test` (Windows/Linux/macOS matrix, incl. coverage gate), non-PR: `package-windows`, `package-linux` (x86_64 + aarch64), `package-macos` (arm64 + x86_64) |
| `.github/workflows/release.yml` | push tag `v*` | `verify` (tag == `__version__`, checks, tests) → `build-windows`, `build-linux` (2 arches), `build-macos` (2 arches) → `publish` |

CI installs `requirements-dev.txt -c constraints.txt`, so lint/type/test/package tooling versions are pinned.

## Gates (run locally with `python tools/check_all.py`)

| Gate | Command | Scope |
|------|---------|-------|
| ruff (fatal) | `python -m ruff check --isolated --select E9,F63,F7,F82 .` | whole repo |
| ruff (extended) | `python -m ruff check --isolated --select E9,F63,F7,F82,F,I --ignore F401 src tui.py` | `src/` + `tui.py` |
| mypy | `python tools/check_types.py` | strict core modules listed in `mypy.ini` |
| hidden imports | `python tools/check_pyinstaller_hidden_imports.py` | `build.py` ↔ `src/` |
| tests | `python -m pytest tests -q` (+ `--cov-fail-under=58`) | `tests/` |

**Why ruff is split in two:** `--select E,F,W,I` over the whole tree emits ~260 legacy warnings (140 `E501` line-length, 99 `W293` blank-line whitespace). Gating on those would drown real findings, so the extended set applies to `src/` + the entry points only, and `E501`/`W29x` stay out of scope until they are cleaned up.

**Why mypy is staged:** see `mypy.ini` — only `src/utils/{mac,paths,i18n}.py`, `src/database/history.py` and `src/alert/notifier.py` are `strict`. Widen the set one module at a time; never relax `strict` for a module already listed.

`mypy.ini` must stay **ASCII-only**: mypy parses it with the platform default encoding, so CJK comments crash it under a GBK console.

## Runners

- Linux: `ubuntu-22.04` and `ubuntu-22.04-arm` (older glibc = wider compatibility).
- macOS: `macos-15-intel` (x86_64) and `macos-latest` (arm64).
- Windows: `windows-latest` + Inno Setup via `.github/actions/setup-inno-setup/` (pinned download in that action).

## Release process

1. Bump `src/__init__.py:__version__`; update README version line and `CHANGELOG.md`.
2. `python tools/check_all.py` (ruff + mypy + hidden imports + tests).
3. Commit, tag, push:
   ```bash
   git tag v1.3.0
   git push origin main
   git push origin v1.3.0
   ```
4. `verify` fails if the tag does not match `__version__`; fix the version and re-tag.
5. Check the release assets: Setup.exe, portable zip, Linux AppImage/tar.gz (2 arches), macOS zips (2 arches), per-platform `SHA256SUMS*`.

## Packaged smoke tests

Every `package-*` job runs the frozen binary before uploading:

```bash
dist/lan-scanner/lan-scanner --version                  # Linux / macOS
dist/lan-scanner/lan-scanner.exe --version              # Windows
dist/lan-scanner/lan-scanner --json --network 127.0.0.0/30 --no-ports --no-history
```

The smoke test only exists because `tui.py` dispatches on argv: without it the
frozen build had **no CLI entry point at all** and `--hidden-import src.main`
was dead weight. Keep `CLI_FLAGS` in `tui.py` in sync when adding CLI options.

## Publish job details

`upload-artifact` preserves subdirectories (e.g. `installer/Setup.exe`). The publish job **flattens** downloaded artifacts before globbing `release-assets/*`; do not remove that step or the Windows setup disappears from the release. `softprops/action-gh-release@v3` publishes all files; tags containing `-` become prereleases.

## Common failures

| Symptom | Fix |
|---------|-----|
| `Tag vX does not match __version__` | Bump `src/__init__.py` before tagging |
| Windows setup missing from release | Check the flatten step and `publish` glob |
| Linux AppImage build fails | Check `appimagetool` download/`--no-appstream`; run `python build_linux.py --no-tarball` locally on Linux |
| macOS zip/sign issues | Check `codesign`/`ditto`, `Info.plist`, and `MACOSX_DEPLOYMENT_TARGET=11.0` |
| Hidden-import check fails | Sync `build.py` `--hidden-import` with `src/` modules |
