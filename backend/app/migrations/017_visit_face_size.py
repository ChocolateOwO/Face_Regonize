"""Biggest face seen during a visit, so a point can ask "did they come close".

Additive and idempotent: visitorvisit.max_face_px INTEGER NOT NULL DEFAULT 0.
Older visits keep 0: unknown, so they only fail a point that sets a minimum.
The pointplay table is new and created by the normal startup.

ROLLBACK NOTE: revert the code; never drop the column.
"""
from __future__ import annotations

import sqlite3

from app.migrations.runner import add_column_if_missing


def upgrade(conn: sqlite3.Connection) -> None:
    add_column_if_missing(conn, "visitorvisit", "max_face_px", "INTEGER NOT NULL DEFAULT 0")
