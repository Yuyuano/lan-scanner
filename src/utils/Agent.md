# Utils Module

## Responsibility

Shared primitives used by scanner, analyzer, TUI and CLI. Keep this layer free of UI code and avoid importing `src.tui` from here.

## Files

| File | Role |
|------|------|
| `network.py` | IP validation, subnet/port expression parsing and caps, cross-platform ping/ARP/gateway/interface discovery, hostname resolution |
| `mac.py` | MAC normalization and OUI helpers (single source of truth) |
| `config.py` | YAML loader, deep-merge defaults, range sanitizing, config discovery |
| `export.py` | `Exporter`: CSV / JSON / HTML / Markdown with injection defenses |
| `i18n.py` | Language resolution, `t(zh, en)`, `localize_value()`, `set_language()` |
| `logger.py` | Named logger helper + globally switchable console stream |
| `paths.py` | Per-user data/config dirs for read-only bundles |

## Network

- `validate_ipv4()` is mandatory before passing any address to a subprocess.
- `parse_network()` enforces `MAX_HOSTS_PER_NETWORK` (4096) and `MAX_FORCE_HOSTS` (/16); `allow_large=True` only lifts the first cap.
- Multi-value input has one shared grammar: `split_network_tokens()` / `parse_networks()` accept
  commas (also `，`), semicolons, blanks and newlines; `parse_port_spec()` (strict, user input) and
  `sanitize_ports()` (lenient, scanner internals) accept `22,80`, `22 80`, `8000-8100` and lists.
  Whole-scan budgets: `MAX_NETWORKS_PER_SCAN` (256 subnets) and `MAX_TOTAL_HOSTS_PER_SCAN` (262144
  addresses, i.e. four /16s) — the multi-subnet sweep merges addresses, so one total cap is what
  bounds memory and duration.
- `which_tool()` prefers absolute paths (`/sbin/ping`, `/usr/sbin/arp`, `/usr/sbin/route`, …) before `PATH`, because bundled apps start with a minimal environment.
- `build_ping_command()` is the only place ping flags are built: Windows `-n/-w` (ms), Linux `-W` (s), macOS `-W` (ms).
- Platform paths: Windows `ipconfig`/`netstat`/`arp -a`; Linux `ip` + `ifconfig` fallback, `ip neigh show` + `arp -an`; macOS `ifconfig`, `route -n get default`, `arp -an`.
- Parse helper functions (`_networks_from_ifconfig`, `gateway_from_netstat`, `parse_arp_output`) are pure and covered by `tests/test_platform.py`.

## Config

- Defaults + user YAML are deep-merged, then `_sanitize_config()` clamps thread/timeout values and validates `language`.
- `find_config_file(base)` order: user config (frozen Linux/macOS only) → `config/config.yaml` → `_internal/config/config.yaml`.
- Keep top-level `language: auto|zh|en`; see `docs/agent-guides/i18n.md`.

## Export

- HTML cells are escaped; CSV values starting with `= + - @ \t \r` are prefixed; Markdown escapes `|`/newlines.
- Bare filenames may only resolve inside `output_dir`; reject `../` traversal.
- Do not remove the security protections in `export.py`; `tests/test_security.py` asserts them.

## Logger

- Always `from ..utils.logger import setup_logger; logger = setup_logger(__name__)`.
- No `print()` for diagnostics. Never hand-roll a stdout `StreamHandler`; TUI muting depends on the shared `ConsoleStream`.

## i18n

All user-facing text uses paired `t('中文', 'English', **kwargs)`. Data-layer values stay Chinese until `localize_value()`. Full rules: `docs/agent-guides/i18n.md`.
