"""App settings (threshold, retention, cameras and others): read and update."""

from __future__ import annotations

import json

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlmodel import Session, select

from app.auth.deps import get_api_client, get_current_user, is_machine
from app.config import (
    DEFAULT_FACE_DETECTION_CONFIDENCE,
    DEFAULT_FACE_MATCH_THRESHOLD,
    STORAGE_PATH,
)
from app.database.db import get_session
from app.models.models import Setting, User
from app.services import retention_policy, settings_cache

router = APIRouter(prefix="/api/settings", tags=["settings"])

DEFAULTS = {
    "face_match_threshold": str(DEFAULT_FACE_MATCH_THRESHOLD),
    "face_detection_confidence": str(DEFAULT_FACE_DETECTION_CONFIDENCE),
    "event_name": "My Conference",
    "event_date": "",
    "event_location": "",
    "app_name": "Reconize",
    "timezone": "UTC",
    "debug_mode": "false",
    # App-wide default camera, stored as the device LABEL rather than the
    # browser deviceId: a deviceId is scoped to one browser profile and
    # origin, so it would be meaningless on any other machine. Empty means
    # "let the browser choose", which is the original behaviour.
    "camera_label": "",
    # "tap"    - show TAP TO SCAN, ask PDPA consent, then scan (original behaviour)
    # "always" - camera runs continuously, no prompt, recognised people are
    #            checked in as they are seen. Consent for this mode comes from
    #            the registration form, not the kiosk.
    "kiosk_mode": "tap",
    # Event Photo retention pre-selected for NEW batches: "1".."7" days, or
    # "never" (no automatic deletion). Existing batches are never changed by
    # this - see services/retention_policy.py.
    retention_policy.DEFAULT_SETTING_KEY: retention_policy.DEFAULT_SETTING_VALUE,
    # Per-source match threshold overrides, a JSON object {source: 0.2-0.8},
    # e.g. {"far-cctv-1": 0.40}. Sources not listed use face_match_threshold.
    settings_cache.THRESHOLD_OVERRIDES_KEY: "{}",
}


class SettingsUpdate(BaseModel):
    values: dict[str, str]


# The only settings a machine account (robot voice service) is shown.
MACHINE_VISIBLE_SETTINGS = ("camera_label", "app_name", "event_name")


@router.get("")
def get_settings(session: Session = Depends(get_session), user: User = Depends(get_api_client)):
    """The user-editable settings (DEFAULTS' keys) only. The Setting table
    also stores internal state and integration secrets (e.g. the Google
    Drive OAuth refresh token); those are never returned here - their own
    features read them server-side. PUT already accepts only these keys."""
    stored = {s.key: s.value for s in session.exec(select(Setting).where(Setting.key.in_(list(DEFAULTS)))).all()}
    merged = {**DEFAULTS, **stored}
    if is_machine(user):
        return {key: merged[key] for key in MACHINE_VISIBLE_SETTINGS}
    merged["storage_path"] = str(STORAGE_PATH)
    return merged


@router.put("")
def update_settings(body: SettingsUpdate, session: Session = Depends(get_session), user: User = Depends(get_current_user)):
    chosen = body.values.get(retention_policy.DEFAULT_SETTING_KEY)
    if chosen is not None and chosen not in retention_policy.SETTING_CHOICES:
        raise HTTPException(400, "photo_retention_default must be 1-7 or 'never'.")
    overrides = None
    if settings_cache.THRESHOLD_OVERRIDES_KEY in body.values:
        try:
            overrides = settings_cache.parse_threshold_overrides(body.values[settings_cache.THRESHOLD_OVERRIDES_KEY])
        except settings_cache.OverrideError as e:
            raise HTTPException(400, str(e)) from e
        body.values[settings_cache.THRESHOLD_OVERRIDES_KEY] = json.dumps(overrides, sort_keys=True)
    for key, value in body.values.items():
        if key not in DEFAULTS:
            continue
        setting = session.get(Setting, key)
        if setting:
            setting.value = value
        else:
            setting = Setting(key=key, value=value)
        session.add(setting)
    session.commit()

    # Recognition reads these from memory, not the DB, so push changes into
    # the cache immediately — no restart required for a threshold tweak to
    # take effect on the very next scan.
    if "face_match_threshold" in body.values:
        settings_cache.set_threshold(float(body.values["face_match_threshold"]))
    if "debug_mode" in body.values:
        settings_cache.set_debug_mode(body.values["debug_mode"].lower() == "true")
    if overrides is not None:
        settings_cache.set_threshold_overrides(overrides)

    stored = {s.key: s.value for s in session.exec(select(Setting)).all()}
    merged = {**DEFAULTS, **stored}
    merged["storage_path"] = str(STORAGE_PATH)
    return merged
