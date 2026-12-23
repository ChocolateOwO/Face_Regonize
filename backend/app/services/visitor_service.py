"""Codenames for every face the live cameras see: a few best pictures each,
visits per camera zone, a reversible link to a registered Person, and reward
limits. Off until `enabled` is set. A participant whose latest consent choice
is "declined" gets no pictures and no visit history.

The match thresholds are starting values and have not been measured yet.
"""
from __future__ import annotations

import json
import logging
import secrets
import shutil
import threading
from datetime import datetime, timedelta

import cv2
import numpy as np
from sqlmodel import Session, select

from app.config import STORAGE_PATH
from app.models.models import (ConsentRecord, Person, RewardClaim, Setting,
                               Visitor, VisitorSample, VisitorVisit)

logger = logging.getLogger(__name__)

SETTING_KEY = "visitor_settings"
DEFAULTS = {
    "enabled": False,
    "match_threshold": 0.45,   # same person
    "learn_threshold": 0.55,   # sure enough to keep another picture, or to link
    "new_threshold": 0.35,     # below this it is somebody new; between = unsure, skipped
    "min_face_px": 80,
    "min_det_score": 0.65,
    "max_samples": 10,
    "present_seconds": 60,
    "rejoin_seconds": 300,
    "snapshot_seconds": 1800,
    "retention_days": 0,       # 0 = never delete
    "zones": {},               # camera id -> zone name; unlisted = its own zone
    "reward_policy": "warn",   # allow | warn | block
    "reward_limit": 1,
}
REWARD_POLICIES = ("allow", "warn", "block")

_WORDS_A = ("Amber", "Blue", "Coral", "Green", "Indigo", "Ivory", "Jade", "Lime",
            "Mint", "Navy", "Olive", "Peach", "Ruby", "Silver", "Teal", "Violet")
_WORDS_B = ("Otter", "Tiger", "Panda", "Falcon", "Dolphin", "Koala", "Lynx", "Heron",
            "Gecko", "Bison", "Raven", "Seal", "Fox", "Ibis", "Yak", "Orca")

_lock = threading.RLock()


def get_settings(session: Session) -> dict:
    row = session.get(Setting, SETTING_KEY)
    out = dict(DEFAULTS)
    if row:
        try:
            out.update({k: v for k, v in json.loads(row.value).items() if k in DEFAULTS})
        except (ValueError, AttributeError):
            logger.warning("stored visitor settings are unreadable; using defaults")
    return out


def save_settings(session: Session, changes: dict) -> dict:
    out = get_settings(session)
    for key, value in changes.items():
        if key not in DEFAULTS:
            raise ValueError(f"unknown setting: {key}")
        default = DEFAULTS[key]
        if isinstance(default, bool):
            ok = isinstance(value, bool)
        elif isinstance(default, int):
            ok = isinstance(value, int) and not isinstance(value, bool) and value >= 0
        elif isinstance(default, float):
            ok = isinstance(value, (int, float)) and 0 <= value <= 1
        elif isinstance(default, dict):
            ok = isinstance(value, dict) and all(isinstance(v, str) for v in value.values())
        else:
            ok = value in REWARD_POLICIES
        if not ok:
            raise ValueError(f"bad value for {key}")
        out[key] = value
    if not out["new_threshold"] <= out["match_threshold"] <= out["learn_threshold"]:
        raise ValueError("thresholds must be new <= match <= learn")
    row = session.get(Setting, SETTING_KEY) or Setting(key=SETTING_KEY, value="")
    row.value = json.dumps(out)
    session.add(row)
    session.commit()
    return out


def declined(session: Session, person_id: str) -> bool:
    record = session.exec(select(ConsentRecord).where(ConsentRecord.person_id == person_id)
                          .order_by(ConsentRecord.recorded_at.desc()).limit(1)).first()
    return bool(record and record.choice == "declined")


def _vec(blob: bytes) -> np.ndarray:
    return np.frombuffer(blob, dtype=np.float32)


def _unit(v: np.ndarray) -> np.ndarray:
    n = float(np.linalg.norm(v))
    return v / n if n else v


def _scores(session: Session, embedding: np.ndarray) -> dict[str, float]:
    """visitor_id -> best similarity over that visitor's pictures."""
    rows = session.exec(select(VisitorSample.visitor_id, VisitorSample.embedding)).all()
    if not rows:
        return {}
    matrix = np.stack([_unit(_vec(blob)) for _, blob in rows])
    best: dict[str, float] = {}
    for (visitor_id, _), score in zip(rows, matrix @ _unit(embedding)):
        best[visitor_id] = max(best.get(visitor_id, -1.0), float(score))
    return best


def _new_codename(session: Session) -> str:
    while True:
        name = f"{secrets.choice(_WORDS_A)}-{secrets.choice(_WORDS_B)}-{secrets.randbelow(1000):03d}"
        if not session.exec(select(Visitor.id).where(Visitor.codename == name)).first():
            return name


def _folder(visitor_id: str):
    return STORAGE_PATH / "visitors" / visitor_id


def _add_sample(session, visitor, embedding, crop, quality, cfg) -> None:
    held = session.exec(select(VisitorSample).where(VisitorSample.visitor_id == visitor.id)).all()
    if any(float(_unit(_vec(s.embedding)) @ _unit(embedding)) > 0.92 for s in held):
        return  # nearly the same picture teaches nothing
    if held and len(held) >= cfg["max_samples"]:
        worst = min(held, key=lambda s: s.quality)
        if worst.quality >= quality:
            return
        if worst.image_path:
            (STORAGE_PATH / worst.image_path).unlink(missing_ok=True)
        session.delete(worst)
    sample = VisitorSample(visitor_id=visitor.id, embedding=embedding.astype(np.float32).tobytes(),
                           quality=quality)
    if crop is not None and crop.size:
        folder = _folder(visitor.id)
        folder.mkdir(parents=True, exist_ok=True)
        ok, jpg = cv2.imencode(".jpg", crop, [cv2.IMWRITE_JPEG_QUALITY, 85])
        if ok:
            (folder / f"{sample.id}.jpg").write_bytes(jpg.tobytes())
            sample.image_path = f"visitors/{visitor.id}/{sample.id}.jpg"
    session.add(sample)


def _touch_visit(session, visitor, camera: str, now: datetime, cfg) -> bool:
    """Extend or open the visit. True when a fresh snapshot is due."""
    zone = cfg["zones"].get(camera, camera)
    visit = session.exec(select(VisitorVisit).where(VisitorVisit.visitor_id == visitor.id,
                                                    VisitorVisit.zone == zone)
                         .order_by(VisitorVisit.last_seen_at.desc()).limit(1)).first()
    if not visit or now - visit.last_seen_at > timedelta(seconds=cfg["rejoin_seconds"]):
        session.add(VisitorVisit(visitor_id=visitor.id, zone=zone, cameras=[camera],
                                 started_at=now, last_seen_at=now, last_snapshot_at=now))
        return True
    visit.last_seen_at = max(visit.last_seen_at, now)
    if camera not in visit.cameras:
        visit.cameras = visit.cameras + [camera]  # a new list, so the ORM notices
    due = now - visit.last_snapshot_at >= timedelta(seconds=cfg["snapshot_seconds"])
    if due:
        visit.last_snapshot_at = now
    session.add(visit)
    return due


def crop_face(image, bbox):
    x1, y1, x2, y2 = bbox
    pad_x, pad_y = (x2 - x1) * 0.25, (y2 - y1) * 0.25
    h, w = image.shape[:2]
    return image[max(0, int(y1 - pad_y)):min(h, int(y2 + pad_y)),
                 max(0, int(x1 - pad_x)):min(w, int(x2 + pad_x))]


def observe(session: Session, *, camera: str, embedding: np.ndarray, det_score: float,
            face_px: float, person_id: str | None, crop=None, now: datetime | None = None) -> str | None:
    """Record one face from a live camera. Returns the codename, or None."""
    cfg = get_settings(session)
    if not cfg["enabled"] or (person_id and declined(session, person_id)):
        return None
    now = now or datetime.now()
    good = face_px >= cfg["min_face_px"] and det_score >= cfg["min_det_score"]
    with _lock:
        visitor, score = None, 0.0
        if person_id:
            visitor = session.exec(select(Visitor).where(Visitor.person_id == person_id)
                                   .order_by(Visitor.created_at)).first()
            if not visitor:
                link_person(session, person_id, cfg=cfg)
                visitor = session.exec(select(Visitor).where(Visitor.person_id == person_id)
                                       .order_by(Visitor.created_at)).first()
            score = 1.0  # the registered index already named them
        if not visitor:
            scores = _scores(session, embedding)
            if scores:
                best_id = max(scores, key=scores.get)
                score = scores[best_id]
                # a registered person only takes over a codename on a strong match
                if score >= cfg["learn_threshold" if person_id else "match_threshold"]:
                    visitor = session.get(Visitor, best_id)
            if visitor and person_id:
                if visitor.person_id and visitor.person_id != person_id:
                    visitor = None  # belongs to somebody else; do not mix two people
                else:
                    visitor.person_id = person_id
            if not visitor:
                if not good or (not person_id and score >= cfg["new_threshold"]):
                    return None  # poor picture, or too close to somebody to call new
                visitor = Visitor(codename=_new_codename(session), person_id=person_id, created_at=now)
                score = 1.0
        visitor.last_seen_at = now
        session.add(visitor)
        session.flush()
        due = _touch_visit(session, visitor, camera, now, cfg)
        has_sample = session.exec(select(VisitorSample.id)
                                  .where(VisitorSample.visitor_id == visitor.id)).first()
        if good and (not has_sample or (due and score >= cfg["learn_threshold"])):
            _add_sample(session, visitor, embedding, crop, det_score * min(face_px, 400) / 400, cfg)
        session.commit()
        return visitor.codename


def link_person(session: Session, person_id: str, cfg: dict | None = None) -> list[str]:
    """Give a newly registered person the history their face already has.
    Only strong matches link by themselves; unlink() takes one back."""
    cfg = cfg or get_settings(session)
    person = session.get(Person, person_id)
    if not cfg["enabled"] or not person or declined(session, person_id):
        return []
    linked = []
    with _lock:
        for visitor_id, score in _scores(session, _vec(person.embedding)).items():
            visitor = session.get(Visitor, visitor_id)
            if score >= cfg["learn_threshold"] and visitor and not visitor.person_id:
                visitor.person_id = person_id
                session.add(visitor)
                linked.append(visitor.codename)
        session.commit()
    return linked


def claim_reward(session: Session, visitor: Visitor, reward: str) -> dict:
    cfg = get_settings(session)
    with _lock:
        ids = [visitor.id]
        if visitor.person_id:  # one person may hold several codenames
            ids = list(session.exec(select(Visitor.id).where(Visitor.person_id == visitor.person_id)).all())
        before = len(session.exec(select(RewardClaim.id).where(RewardClaim.visitor_id.in_(ids),
                                                              RewardClaim.reward == reward)).all())
        over = before >= cfg["reward_limit"]
        allowed = not (over and cfg["reward_policy"] == "block")
        if allowed:
            session.add(RewardClaim(visitor_id=visitor.id, reward=reward))
            session.commit()
    return {"allowed": allowed, "warn": over and cfg["reward_policy"] == "warn",
            "claims_before": before, "limit": cfg["reward_limit"]}


def _delete_visitor(session: Session, visitor: Visitor) -> None:
    for model in (VisitorSample, VisitorVisit, RewardClaim):
        for row in session.exec(select(model).where(model.visitor_id == visitor.id)).all():
            session.delete(row)
    session.delete(visitor)
    shutil.rmtree(_folder(visitor.id), ignore_errors=True)


def forget_person(session: Session, person_id: str) -> None:
    """Deleting a participant deletes what the cameras learned about them."""
    for visitor in session.exec(select(Visitor).where(Visitor.person_id == person_id)).all():
        _delete_visitor(session, visitor)


def purge(session: Session, now: datetime | None = None) -> int:
    """Delete unregistered visitors not seen for retention_days (0 = never)."""
    days = get_settings(session)["retention_days"]
    if not days:
        return 0
    cutoff = (now or datetime.now()) - timedelta(days=days)
    with _lock:
        old = session.exec(select(Visitor).where(Visitor.person_id.is_(None),
                                                 Visitor.last_seen_at < cutoff)).all()
        for visitor in old:
            _delete_visitor(session, visitor)
        session.commit()
    return len(old)
