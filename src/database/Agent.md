# Database Module (Reserved)

## Status

`src/database/` is the SQLAlchemy persistence layer for the removed REST API. It is **not used by the CLI or TUI path** and does not affect scanning.

## Rules

- Do **not** delete `db_manager.py` / `models.py`; history/alert features may be revived.
- Do **not** import `src.database` from scanner/TUI code unless you are actually wiring persistence (it adds SQLAlchemy as a runtime dependency).
- `sqlalchemy` is installed by `requirements-dev.txt` and the packaged build includes it.
- If persistence is revived, add migrations/tests first and keep the CLI path optional and failure-tolerant.

## Related

- `src/database/db_manager.py` — `Device`, `ScanHistory`, `AlertRule`, ORM setup.
- `src/database/models.py` — model definitions.
