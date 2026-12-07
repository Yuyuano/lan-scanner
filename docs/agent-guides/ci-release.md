# CI & Release Guide

## Workflows

| File | Trigger | Jobs |
|------|---------|------|
| `.github/workflows/ci.yml` | push/PR to `main`, manual | `lint` (ruff + hidden-import sync), `test` (Windows/Linux/macOS matrix), non-PR: `package-windows`, `package-linux` (x86_64 + aarch64), `package-macos` (arm64 + x86_64) |
| `.github/workflows/release.yml` | push tag `v*` | `verify` (tag == `__version__`, checks, tests) → `build-windows`, `build-linux` (2 arches), `build-macos` (2 arches) → `publish` |

CI installs `requirements-dev.txt` (not the full historical dependency list) to avoid source-building `netifaces` etc.

## Runners

- Linux: `ubuntu-22.04` and `ubuntu-22.04-arm` (older glibc = wider compatibility).
- macOS: `macos-15-intel` (x86_64) and `macos-latest` (arm64).
- Windows: `windows-latest` + Inno Setup via `.github/actions/setup-inno-setup/` (pinned download in that action).

## Release process

1. Bump `src/__init__.py:__version__`; update README version line and `CHANGELOG.md`.
2. `pytest tests -q` and `python tools/check_pyinstaller_hidden_imports.py`.
3. Commit, tag, push:
   ```bash
   git tag v1.2.0
   git push origin main
   git push origin v1.2.0
   ```
4. `verify` fails if the tag does not match `__version__`; fix the version and re-tag.
5. Check the release assets: Setup.exe, portable zip, Linux AppImage/tar.gz (2 arches), macOS zips (2 arches), per-platform `SHA256SUMS*`.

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
