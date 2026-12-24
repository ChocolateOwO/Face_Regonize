"""An unregistered visitor's own answer to the publishing question is kept on the codename.

Additive and idempotent: visitor.publish TEXT NOT NULL DEFAULT '' and visitor.publish_at.

ROLLBACK NOTE: revert the code; never drop the columns.
"""
from __future__ import annotations

import sqlite3

from app.migrations.runner import add_column_if_missing, table_exists


def upgrade(conn: sqlite3.Connection) -> None:
    if not table_exists(conn, "visitor"):
        return
    add_column_if_missing(conn, "visitor", "publish", "TEXT NOT NULL DEFAULT ''")
    add_column_if_missing(conn, "visitor", "publish_at", "TIMESTAMP")
