"""Realtime Google Sheet sync: while on, re-reads one sheet and imports what changed."""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
from datetime import datetime

from sqlmodel import Session

from app.database.db import engine
from app.models.models import ImportJob, Setting
from app.services import maintenance
from app.services.google_sheet_service import fetch_sheet_csv, sheet_display_name
from app.services.import_service import (
    create_sheet_job,
    parse_spreadsheet,
    run_import_job,
    sheet_preview_rows,
)

logger = logging.getLogger(__name__)

SETTING_KEY = "sheet_autosync"
INTERVAL_SECONDS = 30


def _load(session: Session) -> dict:
    row = session.get(Setting, SETTING_KEY)
    return json.loads(row.value) if row else {}


def _save(session: Session, state: dict) -> None:
    row = session.get(Setting, SETTING_KEY) or Setting(key=SETTING_KEY, value="")
    row.value = json.dumps(state)
    session.add(row)
    session.commit()


def status(session: Session) -> dict:
    state = _load(session)
    return {
        "on": bool(state.get("on")),
        "url": state.get("url", ""),
        "interval_seconds": INTERVAL_SECONDS,
        "last_check": state.get("last_check"),
        "last_error": state.get("last_error"),
        "last_import_id": state.get("last_import_id"),
        "last_failed": state.get("last_failed", 0),
    }


def enable(session: Session, url: str, name_column: str, photo_column: str | None, user_id) -> None:
    _save(session, {"on": True, "url": url, "name_column": name_column,
                    "photo_column": photo_column, "user_id": user_id})


def disable(session: Session) -> None:
    _save(session, {**_load(session), "on": False})


def check_once() -> str:
    """One look at the sheet. Returns "off", "unchanged", "imported" or "error"."""
    with Session(engine) as session:
        state = _load(session)
    if not state.get("on") or maintenance.is_active():
        return "off"
    update: dict = {"last_check": datetime.now().isoformat(timespec="seconds"), "last_error": None}
    result = "unchanged"
    try:
        data = fetch_sheet_csv(state["url"])
        digest = hashlib.sha256(data).hexdigest()
        if digest != state.get("digest"):
            df, _ = parse_spreadsheet(data, "sheet.csv")
            name, photo = state["name_column"], state.get("photo_column")
            # A renamed column must stop the sync, not import blank or wrong data.
            missing = [c for c in (name, photo) if c and c not in df.columns]
            if missing:
                raise ValueError(f"Column not found in the sheet: {', '.join(missing)}")
            if not df.empty:
                with Session(engine) as session:
                    rows = sheet_preview_rows(session, df, name, photo)
                    job = create_sheet_job(session, rows, sheet_display_name(state["url"]), state.get("user_id"))
                    job_id = job.id
                run_import_job(job_id, "update", "merge", unattended=True)
                with Session(engine) as session:
                    update["last_failed"] = session.get(ImportJob, job_id).failed_count
                update["last_import_id"] = job_id
                result = "imported"
            update["digest"] = digest
    except Exception as e:  # noqa: BLE001 - shown on the page, retried next round
        logger.warning("Realtime sheet sync failed: %s", e)
        update["last_error"] = str(e)[:300]
        result = "error"
    with Session(engine) as session:
        current = _load(session)
        # Stopped or pointed at another sheet while this round ran: keep that.
        if current.get("on") and current.get("url") == state["url"]:
            _save(session, {**current, **update})
    return result


async def loop() -> None:
    while True:
        await asyncio.sleep(INTERVAL_SECONDS)
        try:
            await asyncio.to_thread(check_once)
        except Exception:  # noqa: BLE001 - a failed round must never end the loop
            logger.exception("Realtime sheet sync round failed")
