from __future__ import annotations

import os
import re
import sqlite3
from dataclasses import dataclass
from datetime import date, datetime, timedelta, UTC
from typing import Iterable, Optional


@dataclass(frozen=True)
class DbSettings:
    rotate_daily: bool
    retention_days: int
    db_dir: str
    db_prefix: str
    legacy_db_path: str
    state_db_path: str


def _ensure_dir(path: str) -> None:
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)


def daily_db_filename(prefix: str, day: date) -> str:
    return f"{prefix}_{day.strftime('%Y%m%d')}.db"


def daily_db_path(db_dir: str, prefix: str, day: date) -> str:
    return os.path.join(db_dir, daily_db_filename(prefix, day))


def iter_recent_days(now_utc: datetime, days: int) -> Iterable[date]:
    base = now_utc.date()
    for delta in range(days):
        yield base - timedelta(days=delta)


_DAILY_RE_CACHE: dict[str, re.Pattern[str]] = {}


def _daily_re(prefix: str) -> re.Pattern[str]:
    if prefix not in _DAILY_RE_CACHE:
        _DAILY_RE_CACHE[prefix] = re.compile(
            rf"^{re.escape(prefix)}_(\d{{8}})\.db$")
    return _DAILY_RE_CACHE[prefix]


def parse_daily_db_date(prefix: str, filename: str) -> Optional[date]:
    m = _daily_re(prefix).match(filename)
    if not m:
        return None
    try:
        ymd = m.group(1)
        return datetime.strptime(ymd, "%Y%m%d").date()
    except ValueError:
        return None


def list_existing_recent_db_paths(settings: DbSettings, now_utc: datetime) -> list[str]:
    paths: list[str] = []
    for day in iter_recent_days(now_utc, settings.retention_days):
        path = daily_db_path(settings.db_dir, settings.db_prefix, day)
        if os.path.exists(path):
            paths.append(path)
    return paths


def cleanup_old_daily_db_files(settings: DbSettings, now_utc: datetime) -> list[str]:
    deleted: list[str] = []
    cutoff = now_utc.date() - timedelta(days=settings.retention_days - 1)

    try:
        entries = os.listdir(settings.db_dir)
    except FileNotFoundError:
        return deleted

    for name in entries:
        day = parse_daily_db_date(settings.db_prefix, name)
        if day is None:
            continue
        if day < cutoff:
            path = os.path.join(settings.db_dir, name)
            try:
                os.remove(path)
                deleted.append(path)
            except FileNotFoundError:
                continue

    return deleted


def open_state_db(path: str) -> sqlite3.Connection:
    _ensure_dir(path)
    con = sqlite3.connect(path)
    con.execute("PRAGMA journal_mode=WAL;")
    con.execute("PRAGMA synchronous=NORMAL;")
    con.execute("PRAGMA temp_store=MEMORY;")
    con.execute("PRAGMA wal_autocheckpoint=4096;")
    con.execute("PRAGMA busy_timeout=60000;")
    con.execute(
        """
        CREATE TABLE IF NOT EXISTS processed_files (
            key TEXT PRIMARY KEY,
            processed_at DATETIME DEFAULT CURRENT_TIMESTAMP
        )
        """
    )
    con.execute(
        """
        CREATE TABLE IF NOT EXISTS meta (
            key TEXT PRIMARY KEY,
            value TEXT NOT NULL
        )
        """
    )
    con.commit()
    return con


def get_meta(con: sqlite3.Connection, key: str) -> Optional[str]:
    cur = con.execute("SELECT value FROM meta WHERE key = ?", (key,))
    row = cur.fetchone()
    return row[0] if row else None


def set_meta_once(con: sqlite3.Connection, key: str, value: str) -> None:
    con.execute(
        "INSERT OR IGNORE INTO meta (key, value) VALUES (?, ?)",
        (key, value),
    )
    con.commit()


def prune_processed_files(con: sqlite3.Connection, retention_days: int) -> int:
    cur = con.execute(
        "DELETE FROM processed_files WHERE processed_at < datetime('now', ?) ",
        (f"-{retention_days} days",),
    )
    con.commit()
    return cur.rowcount


def should_delete_legacy(state_con: sqlite3.Connection, retention_days: int, now_utc: datetime) -> bool:
    started = get_meta(state_con, "migration_started_at_utc")
    if not started:
        return False
    try:
        started_dt = datetime.fromisoformat(
            started.replace("Z", "+00:00")).astimezone(UTC)
    except ValueError:
        return False
    return now_utc >= started_dt + timedelta(days=retention_days)
