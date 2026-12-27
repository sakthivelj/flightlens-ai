"""Flight records in SQLite, results as files. The uploaded log is deleted as soon as it is analysed."""
import json
import os
import secrets
import shutil
import sqlite3
from datetime import UTC, datetime, timedelta
from pathlib import Path

DATA = Path(os.environ.get("DATA_DIR", Path(__file__).parent.parent / "data")).resolve()
RETENTION_DAYS = float(os.environ.get("RETENTION_DAYS", "30"))  # 0 keeps flights until they are deleted

# Version 0.1 stored no incidents, EKF, motors, spectrum or waypoints.
OUTDATED = ("An earlier version of FlightLens AI made this analysis. It did not look for incidents and did not analyse the EKF, "
            "the motors or the frequencies. Upload the log again to get these checks.")

SCHEMA = """
CREATE TABLE IF NOT EXISTS flights (
    id          TEXT PRIMARY KEY,               -- unguessable; knowing it is what grants access
    filename    TEXT NOT NULL,
    size_bytes  INTEGER NOT NULL,
    created_at  TEXT NOT NULL,                  -- ISO 8601, UTC
    expires_at  TEXT,                           -- NULL: never deleted automatically
    status      TEXT NOT NULL CHECK (status IN ('queued', 'processing', 'done', 'failed')),
    error       TEXT
);
CREATE INDEX IF NOT EXISTS flights_expiry ON flights (expires_at);
"""


def _db() -> sqlite3.Connection:
    DATA.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(DATA / "flightlens.db", timeout=10)
    con.row_factory = sqlite3.Row
    return con


def _run(sql: str, *args) -> list[sqlite3.Row]:
    con = _db()
    try:
        with con:
            return con.execute(sql, args).fetchall()
    finally:
        con.close()


def init() -> None:
    con = _db()
    con.executescript(SCHEMA)
    con.close()


def folder(id: str) -> Path:
    return DATA / "flights" / id


def create(filename: str, size: int) -> str:
    """Reserve an id and its folder. The caller then writes folder(id)/upload."""
    id = secrets.token_urlsafe(16)
    now = datetime.now(UTC)
    expires = (now + timedelta(days=RETENTION_DAYS)).isoformat(timespec="seconds") if RETENTION_DAYS > 0 else None
    _run("INSERT INTO flights VALUES (?, ?, ?, ?, ?, 'queued', NULL)", id, filename, size,
         now.isoformat(timespec="seconds"), expires)
    folder(id).mkdir(parents=True)  # after the record exists, so purge() never sees an unknown folder
    return id


def get(id: str) -> dict | None:
    rows = _run("SELECT * FROM flights WHERE id = ? AND (expires_at IS NULL OR expires_at > ?)", id,
                datetime.now(UTC).isoformat(timespec="seconds"))
    return dict(rows[0]) if rows else None


def set_status(id: str, status: str, error: str | None = None) -> None:
    _run("UPDATE flights SET status = ?, error = ? WHERE id = ?", status, error, id)


def analysis(id: str) -> dict:
    a = json.loads((folder(id) / "analysis.json").read_text("utf-8"))
    # The missing parts stay missing: an empty list would say that the check was made and found nothing.
    return a if "incidents" in a else {"outdated": OUTDATED} | a


def delete(id: str) -> None:
    _run("DELETE FROM flights WHERE id = ?", id)
    shutil.rmtree(folder(id), ignore_errors=True)


def purge() -> None:
    """Remove expired flights and folders that no record points to."""
    now = datetime.now(UTC).isoformat(timespec="seconds")
    for row in _run("SELECT id FROM flights WHERE expires_at <= ?", now):
        delete(row["id"])
    root = DATA / "flights"
    # List folders before records: an upload that starts in between then has a record and is kept.
    folders = list(root.iterdir()) if root.exists() else []
    known = {r["id"] for r in _run("SELECT id FROM flights")}
    for d in folders:
        if d.name not in known:
            shutil.rmtree(d, ignore_errors=True)


def unfinished() -> list[str]:
    return [r["id"] for r in _run("SELECT id FROM flights WHERE status IN ('queued', 'processing')")]
