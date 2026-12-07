# Analyzer Module

## Responsibility

Map MAC/IP/vendor/port observations to stable Chinese device attributes. This layer is pure data logic: no UI, no translation, no network I/O.

## Files

| File | Role |
|------|------|
| `mac_analyzer.py` | Normalize MAC → detect virtual/random → OUI vendor lookup |
| `vendor_db.py` | Embedded OUI data (ordered tuple; duplicate prefixes preserved) |
| `oui_corrections.py` | Generated IEEE-verified corrections for wrong embedded entries |
| `device_analyzer.py` | Vendor / IP / MAC → device type |
| `os_detector.py` | OS guess from TTL + open ports + MAC vendor |

## OUI rules

- `utils/mac.py` is the single source of truth for MAC normalization and OUI helpers — do not duplicate parsing elsewhere.
- `vendor_db.py` is an ordered tuple so duplicate prefixes stay visible. The index is built with **first declaration wins**.
- Lookup order: embedded data → `oui_corrections.py` → explicit overrides → `config/mac_vendor.db` (highest runtime precedence).
- `config/mac_vendor.db` accepts IEEE `oui.csv` or `AABBCC<TAB>vendor`.
- Regenerate corrections with `python tools/build_oui_corrections.py --oui-csv oui.csv`; audit with `python tools/audit_oui.py --oui-csv oui.csv`. Never hand-edit the generated correction table.

## Data values

- Device types, vendor labels and fallbacks (`未知`, `无`) are **stable Chinese values** used by comparisons and tests.
- Convert to display language only at the UI/export boundary via `localize_value()`. See `docs/agent-guides/i18n.md`.
- Random/private MAC detection must not crash on malformed input; return the safe fallback.

## Tests

`tests/test_mac_analyzer.py` covers normalization, virtual/random detection, OUI lookup and device classification. Run it after changing vendor data or lookups.
