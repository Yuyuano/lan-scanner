# Scanner Module

## Responsibility

Convert a CIDR/IP range into a list of device dicts. This layer must stay free of UI and translation: it keeps stable Chinese data values (`未知`, `无`, device types) and returns plain dicts.

## Files

| File | Role |
|------|------|
| `network_scanner.py` | Orchestrator: ping sweep → ARP table (once) → batched ports → hostnames → analysis → device dicts |
| `ping_scanner.py` | Host discovery: native ICMP via `iphlpapi` on Windows, subprocess `ping` fallback; optional progress callback |
| `port_scanner.py` | TCP `connect_ex` scan; `scan_many()` uses one flat thread pool |
| `arp_scanner.py` | ARP table access and cache refresh; parses the OS `arp` / `ip neigh` output |

## Pipeline

`NetworkScanner.scan_network(on_progress)`:

1. `PingScanner.scan_hosts()` — batch alive detection.
2. **One** `get_arp_table()` call — never one lookup per host.
3. `PortScanner.scan_many()` — single pool for all alive hosts.
4. `resolve_hostnames()` — bounded reverse DNS.
5. `MacAnalyzer.get_vendor()` → `DeviceAnalyzer.get_type()` → `_build_device()`.
6. Return `list[dict]`; callers optionally pass it to `Exporter`.

`on_progress(phase, done, total)` phases: `ping`, `arp`, `ports`, `hostname`, `analyze`.

## Guardrails

- **Never reintroduce per-host `arp` calls.** `get_mac_address(ip)` is only for single-host callers; batch scans share the one ARP map.
- Keep one flat thread pool in `scan_many()`; do not nest pools per host.
- Validate every IP entering a subprocess with `utils.network.validate_ipv4()` (CWE-88 option injection).
- Resolve external tools with `utils.network.which_tool()` and build ping args with `utils.network.build_ping_command()`; `-W` is seconds on Linux, milliseconds on macOS.
- Always pass `timeout=` to `subprocess.run()`; keep platform branches (`os.name == 'nt'`, `sys.platform == 'darwin'`) separate.
- Populate the system ARP cache before reading it, then filter by the parsed network object (`ipaddress`), not string prefixes.
- Preserve the `MAX_WORKERS_LIMIT` and progress throttling behaviour.

## Large networks

`parse_network()` rejects >4096 hosts by default; `allow_large=True` / `force=True` lifts the cap to `MAX_FORCE_HOSTS` (/16, 65536 addresses). Force entry points: CLI `--force`, `scan_network(force=True)`, `scan_all_networks(force_networks=[...])`, TUI confirmation modal, `run.py` prompt. Never bypass `parse_network()`.

## Tests

- `tests/test_scanner.py` — ping/port/ARP units.
- `tests/test_scanner_pipeline.py` — orchestration, ARP reuse, force/shrink paths.
- `tests/test_platform.py` — ping args, ARP/ifconfig parsing, large-network platform helpers.

Run `pytest tests/test_scanner.py tests/test_scanner_pipeline.py tests/test_platform.py -q` after touching this module.
