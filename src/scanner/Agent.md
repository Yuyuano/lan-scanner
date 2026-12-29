# Scanner Module

## Responsibility

Convert a CIDR/IP range into a list of device dicts. This layer must stay free of UI and translation: it keeps stable Chinese data values (`未知`, `无`, device types) and returns plain dicts.

## Files

| File | Role |
|------|------|
| `network_scanner.py` | Orchestrator: ping sweep → ARP table (once) → batched ports → hostnames → analysis → device dicts; `scan_networks()` merges many subnets into one sweep |
| `ping_scanner.py` | Host discovery: native ICMP via `iphlpapi` on Windows, subprocess `ping` fallback; optional progress callback |
| `port_scanner.py` | TCP `connect_ex` scan; `scan_many()` runs all (IP, port) pairs in one flat thread pool with a bounded FIFO window |
| `arp_scanner.py` | ARP table access and cache refresh; parses the OS `arp` / `ip neigh` output |

## Pipeline

`NetworkScanner.scan_network()` delegates to `scan_networks()`, so a single subnet and a multi-subnet
run share exactly one pipeline (`_plan_networks()` → `_sweep()`):

1. `PingScanner.scan_hosts()` — batch alive detection over the merged, de-duplicated host list.
2. **One** `get_arp_table()` call — never one lookup per host.
3. `PortScanner.scan_many()` — single pool for all alive hosts × all requested ports.
4. `resolve_hostnames()` — bounded reverse DNS.
5. `MacAnalyzer.get_vendor()` → `DeviceAnalyzer.get_type()` → `_build_device()`; each dict carries
   `network`, the subnet the IP belongs to (comma-joined when the requested subnets overlap).
6. Return `list[dict]` sorted numerically by IP; callers optionally pass it to `Exporter`.

`on_progress(phase, done, total)` phases: `ping`, `arp`, `ports`, `hostname`, `analyze`.

`NetworkScanner.effective_ports()` is the public way for CLI/TUI to report which ports a run will use;
`ports=` accepts a list or an expression such as `"22,8000-8100"`.

## Cancellation

Every batch entry point takes an optional `cancel_event: threading.Event`:
`ping_batch()`, `scan_hosts()`, `scan_many()`, `scan_network()`, `scan_networks()`,
`_sweep()`, `resolve_hostnames()`.

- **Never wrap the pool in `with ThreadPoolExecutor(...)`.** That exits via
  `shutdown(wait=True)`, which is why a /16 scan could not be stopped. Use an
  explicit `try/finally` with `shutdown(wait=False, cancel_futures=True)`.
  In-flight sockets/subprocesses still finish (0.5–1s) — that is the accepted
  bound, not an instant interrupt.
- Cancellation returns **partial results**, never an empty list: whatever was
  already discovered is still useful.
- Progress callbacks are wrapped (`_emit_progress` / `_safe_progress`): a
  `RuntimeError` from an unmounted TUI must not break the scan loop.
- Ping and port batches submit through a bounded FIFO window
  (`INFLIGHT_WINDOW_FACTOR`); never pre-submit every address — a /16 would
  allocate tens of thousands of futures.
- `PortScanner.DEAD_HOST_TIMEOUT_LIMIT` (6) short-circuits the remaining ports
  of a host that keeps timing out.

## Guardrails

- **Never reintroduce per-host `arp` calls.** `get_mac_address(ip)` is only for single-host callers; batch scans share the one ARP map.
- Keep one flat thread pool in `scan_many()`; do not nest pools per host, per subnet or per port.
- Feed `scan_many()` a generator, never a materialized `[(ip, port), ...]` list: a /16 plus a large
  port range is millions of tasks. The drain loop pops the oldest future (FIFO); `wait(..., FIRST_COMPLETED)`
  re-scans the whole pending set per completion and is quadratic on big task counts.
- Multi-subnet scans merge their addresses into one sweep. Do not loop `scan_network()` per subnet:
  that re-reads the ARP table and re-pays pool setup for every segment.
- Validate every IP entering a subprocess with `utils.network.validate_ipv4()` (CWE-88 option injection).
- Resolve external tools with `utils.network.which_tool()` and build ping args with `utils.network.build_ping_command()`; `-W` is seconds on Linux, milliseconds on macOS.
- **On Windows every tool goes through `utils.network.windows_system_tool()`** (`ping` / `arp` / `netstat` / `ipconfig` / `tracert` / `netsh`), which resolves `%SystemRoot%\System32\*.exe`. `CreateProcess` searches the current working directory, so a bare name lets a dropped `ping.exe` hijack a portable install (CWE-426).
- Always pass `timeout=` to `subprocess.run()`; keep platform branches (`os.name == 'nt'`, `sys.platform == 'darwin'`) separate.
- Populate the system ARP cache before reading it, then filter by the parsed network object (`ipaddress`), not string prefixes.
- `ARPScanner.refresh_cache()` flushes the **system** neighbour table only when the caller passes `allow_system_flush=True`; the default only clears the in-process cache.
- Preserve the `MAX_WORKERS_LIMIT` and progress throttling behaviour.

## Large networks

`parse_network()` rejects >4096 hosts by default; `allow_large=True` / `force=True` lifts the cap to `MAX_FORCE_HOSTS` (/16, 65536 addresses). Force entry points: CLI `--force`, `scan_network(force=True)`, `scan_networks(force_networks=[...])`, `scan_all_networks(force_networks=[...])`, the TUI multi-subnet picker (per-subnet “Force” switch), `run.py` prompt. Never bypass `parse_network()`.

Multi-subnet runs are additionally bounded by `MAX_NETWORKS_PER_SCAN` (segment count) and
`MAX_TOTAL_HOSTS_PER_SCAN` (merged address count) — checked in `_plan_networks()` before any packet leaves.

## Tests

- `tests/test_scanner.py` — ping/port/ARP units.
- `tests/test_scanner_pipeline.py` — orchestration, ARP reuse, force/shrink paths, multi-subnet single-sweep behaviour.
- `tests/test_multi_scan.py` — port/subnet expression parsing, CLI multi-value flags, port windowing.
- `tests/test_cancellation.py` — `cancel_event` propagation and the 0.5s stop bound, hostname timeout ceiling, port-breaker, `exclude_ips`.
- `tests/test_platform.py` — ping args, ARP/ifconfig parsing, large-network platform helpers, `windows_system_tool`.

Run `pytest tests/test_scanner.py tests/test_scanner_pipeline.py tests/test_multi_scan.py tests/test_cancellation.py tests/test_platform.py -q` after touching this module.
