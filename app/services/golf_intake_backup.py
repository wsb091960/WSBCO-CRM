"""Preserve an existing SQLite CRM before the additive golf intake schema is created."""
from datetime import datetime, timezone
from pathlib import Path
import sqlite3
import os


def backup_before_golf_intake(engine):
    if engine.dialect.name != "sqlite" or not engine.url.database:
        return
    source = Path(engine.url.database)
    if not source.is_file() or source.stat().st_size == 0:
        return
    with sqlite3.connect(source) as connection:
        has_schema = connection.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='golf_inquiry_receipts'"
        ).fetchone()
        nonce_schema = connection.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='golf_dev_mail_nonce'"
        ).fetchone()
        signed_dev = (os.getenv("RENDER_SERVICE_NAME") == "wsbco-crm-golf-dev"
                      and os.getenv("GOLF_INTAKE_DEV") == "1")
        if has_schema and (not signed_dev or nonce_schema):
            return
        destination = source.parent / "backups"
        destination.mkdir(exist_ok=True)
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
        with sqlite3.connect(destination / f"before_golf_intake_{stamp}.db") as backup:
            connection.backup(backup)
