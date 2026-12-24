"""The one consent question is now about publishing: an earlier plain "no" counts as "do not publish".

Appends one no_publish ConsentRecord for everyone whose latest answer is "declined" and did not come
from a staff member (source "admin" means staff turned recognition off, which stays). History is kept.
Runs once. ROLLBACK NOTE: delete only rows with id LIKE 'm018-%'.
"""
from __future__ import annotations

import sqlite3
from datetime import datetime


def upgrade(conn: sqlite3.Connection) -> None:
    if not conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='consentrecord'").fetchone():
        return
    latest = {}
    for person_id, choice, source in conn.execute(
            "SELECT person_id, choice, source FROM consentrecord ORDER BY recorded_at"):
        latest[person_id] = (choice, source)
    now = datetime.now().isoformat(sep=" ")
    conn.executemany(
        "INSERT OR IGNORE INTO consentrecord (id, person_id, choice, source, recorded_at) VALUES (?, ?, 'no_publish', ?, ?)",
        [(f"m018-{p}", p, source, now) for p, (choice, source) in latest.items()
         if choice == "declined" and source != "admin"])
