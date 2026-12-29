# Alert Module

Device change notifications for watch mode (`--watch`). Only `notifier.py` is
real code; the whole package is stdlib-only (`urllib`, `smtplib`, `ssl`).

## Security contract (do not weaken)

These rules exist because alert endpoints are a classic data-exfiltration and
credential-leak surface:

1. **https only.** `validate_webhook_url()` rejects `http://` unless the caller
   passes `allow_http=True` (CLI `--allow-http`, meant for a local httpbin).
   Never add an environment variable or config key that silently relaxes this.
2. **TLS verification is always on.** `ssl.create_default_context()` with no
   override. There is deliberately no `verify=False` escape hatch.
3. **URLs are redacted in every log line.** `redact_url()` keeps only
   `scheme://host[:port]/path` — query strings and userinfo routinely carry
   tokens. Log the redacted form, never the original.
4. **Bounded retries.** Webhook does one retry (`WEBHOOK_RETRIES = 1`) with a
   short delay and a 5s timeout. Never loop forever inside the scan cycle.
5. **Bad config fails loudly at construction.** An invalid webhook URL raises
   `ValueError` from `AlertNotifier(...)`; `main.run_watch()` turns that into
   exit code `2`. Silently skipping alerts is worse than refusing to start.

## Wiring

- `AlertNotifier(config['alert'], allow_http=...)` reads `alert.enabled`,
  the three event flags (`new_device`, `device_online`, `device_offline`) and
  `alert.methods` (`webhook` / `email`).
- `build_alert_payload()` defines the JSON body — keep it stable, it is the
  integration contract for downstream webhooks.
- `main.run_watch()` rescans on an interval, diffs consecutive history runs
  (`_latest_diff`) and maps diff buckets to events: `new` → `new_device`,
  `offline` → `device_offline`, `changed` → `device_online`.
- `--once` runs a single round (cron / smoke tests).

## Tests

`tests/test_history_alert.py::TestWebhookSecurity` and `TestAlertPayload` cover
the https-only rule, redaction, invalid-URL rejection at construction, and the
payload shape. Add a case there for any new channel.

## Related

- `src/alert/notifier.py` — `WebhookNotifier`, `EmailNotifier`, `AlertNotifier`.
- `src/database/Agent.md` — the diff structure consumed by alerts.
