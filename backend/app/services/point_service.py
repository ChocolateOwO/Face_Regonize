"""Activity points (a game, a booth, a check-in spot): who is in front of one
now, who was chosen as the player, and how many passed, were interested or
really played. Counts are worked out when read, from the raw visits and plays,
so changing a point's settings recounts the past too."""
from __future__ import annotations

import base64
import json
import logging
from datetime import date, datetime, timedelta

import cv2
from sqlmodel import Session, select

from app.face_recognition.index import recognition_index
from app.models.models import Person, PointPlay, Setting, Visitor, VisitorVisit
from app.services import publish_privacy, visitor_service
from app.services.video_render_overlay import blur

logger = logging.getLogger(__name__)

SETTING_KEY = "point_setup"
MODES = ("quick", "interest")  # quick: seen is enough; interest: must stay
DEFAULTS = {"mode": "quick", "stay_seconds": 10, "min_face_px": 0,
            "pick": False,    # staff/players choose who is playing from the faces
            "signal": False,  # the game or app reports start and end
            "timeout_s": 10}  # how long the picker waits for a tap
NOW_SECONDS = 10
MAX_PLAY_SECONDS = 1800  # a play with no end by then has lapsed: played, but no time counted
MAX_PEOPLE = 8
MAX_PICTURE_PX = 160


def _stored(session: Session) -> dict:
    row = session.get(Setting, SETTING_KEY)
    try:
        return dict(json.loads(row.value)) if row else {}
    except (ValueError, TypeError):
        logger.warning("stored point setup is unreadable; using defaults")
        return {}


def setup(session: Session, zone: str) -> dict:
    return {**DEFAULTS, **{k: v for k, v in _stored(session).get(zone, {}).items() if k in DEFAULTS}}


def save_setup(session: Session, zone: str, changes: dict) -> dict:
    zone = zone.strip()[:80] if isinstance(zone, str) else ""
    if not zone:
        raise ValueError("which point?")
    out = setup(session, zone)
    for key, value in changes.items():
        if key == "mode":
            ok = value in MODES
        elif key in ("pick", "signal"):
            ok = isinstance(value, bool)
        elif key in ("stay_seconds", "min_face_px"):
            ok = isinstance(value, int) and not isinstance(value, bool) and 0 <= value <= 3600
        elif key == "timeout_s":
            ok = isinstance(value, int) and not isinstance(value, bool) and 3 <= value <= 60
        else:
            raise ValueError(f"unknown setting: {key}")
        if not ok:
            raise ValueError(f"bad value for {key}")
        out[key] = value
    stored = _stored(session)
    stored[zone] = out
    row = session.get(Setting, SETTING_KEY) or Setting(key=SETTING_KEY, value="")
    row.value = json.dumps(stored, ensure_ascii=False)
    session.add(row)
    session.commit()
    return out


def _picture(crop, hide: bool) -> str:
    if crop is None or not crop.size:
        return ""
    image = crop.copy()
    scale = MAX_PICTURE_PX / max(image.shape[:2])
    if scale < 1:
        image = cv2.resize(image, None, fx=scale, fy=scale)
    if hide:
        blur(image, (0, 0, image.shape[1], image.shape[0]))
    ok, jpg = cv2.imencode(".jpg", image, [cv2.IMWRITE_JPEG_QUALITY, 80])
    return "data:image/jpeg;base64," + base64.b64encode(jpg.tobytes()).decode() if ok else ""


def players(session: Session, zone: str, seconds: int = NOW_SECONDS, now: datetime | None = None) -> dict:
    """The faces in front of a point, nearest (biggest) first. Empty unless an
    admin turned picking on for this point. No real names: a booth screen is
    seen by others, and anyone who does not want to be published is sent
    already blurred."""
    rules = setup(session, zone)
    out = {"zone": zone, "picker": {"enabled": rules["pick"], "timeout_s": rules["timeout_s"]}, "people": []}
    if not rules["pick"]:
        return out
    cfg = visitor_service.get_settings(session)
    hidden = publish_privacy.blurred_people(session)
    seen = visitor_service.live_faces(zone, max(1, min(seconds, visitor_service.LIVE_KEEP_SECONDS)), now)
    for visitor_id, _, crop, embedding in sorted(seen, key=lambda f: -f[1]):
        visitor = session.get(Visitor, visitor_id)
        if not visitor or visitor.staff_only:
            continue
        person = visitor.person_id
        if person and visitor_service.declined(session, person):
            continue
        hide = (person in hidden if person else
                publish_privacy.may_be(recognition_index, [embedding], hidden, cfg["match_threshold"])[0])
        out["people"].append({"id": visitor.id, "codename": visitor.codename, "photo": _picture(crop, hide),
                              "closest": not out["people"], "publish": "blurred" if hide else "ok"})
        if len(out["people"]) == MAX_PEOPLE:
            break
    return out


def record_play(session: Session, zone: str, app: str, play_id: str, event: str,
                players: list[str], guessed: bool = False, now: datetime | None = None) -> None:
    """A game or booth says a round started or ended. Sending it again changes
    nothing. One row per player; a round nobody was picked for keeps one row."""
    zone, app, play_id = zone.strip()[:80], app.strip()[:40], play_id.strip()[:64]
    if not zone or not play_id or event not in ("start", "end"):
        raise ValueError("a play needs zone, play_id and event start or end")
    now = now or datetime.now()
    rows = session.exec(select(PointPlay).where(PointPlay.play_id == play_id, PointPlay.zone == zone)).all()
    if event == "end" and not rows:
        return  # nothing to close, and no start time to count from
    known = [i for i in dict.fromkeys(players[:MAX_PEOPLE]) if session.get(Visitor, i)]
    named = {r.visitor_id for r in rows if r.visitor_id}
    missing = [i for i in known if i not in named]
    if not rows or (event == "end" and missing):
        started = rows[0].started_at if rows else now
        for row in [r for r in rows if not r.visitor_id and missing]:
            session.delete(row)  # the players were only chosen at the end
            rows = [r for r in rows if r is not row]
        for visitor_id in (missing or ([] if rows else [None])):
            row = PointPlay(play_id=play_id, zone=zone, app=app, visitor_id=visitor_id,
                            guessed=guessed, started_at=started)
            session.add(row)
            rows.append(row)
    if event == "end":
        for row in rows:
            row.ended_at = row.ended_at or now
            session.add(row)
    session.commit()


def _seconds(play: PointPlay) -> int:
    if not play.ended_at:
        return 0
    length = (play.ended_at - play.started_at).total_seconds()
    return int(length) if length <= MAX_PLAY_SECONDS else 0


def _interested(visit: VisitorVisit, rules: dict) -> bool:
    if rules["mode"] == "quick":
        return True
    stayed = (visit.last_seen_at - visit.started_at).total_seconds()
    return stayed >= rules["stay_seconds"] and visit.max_face_px >= rules["min_face_px"]


def counts(session: Session, since: date, until: date, now: datetime | None = None) -> list[dict]:
    """One row per point. Each number is different people: `total` over the
    days asked for, `now` in front of it at this moment."""
    now = now or datetime.now()
    start = datetime.combine(since, datetime.min.time())
    end = datetime.combine(until, datetime.min.time()) + timedelta(days=1)
    declined = visitor_service._declined_people(session)
    who = {v: p or v for v, p in session.exec(select(Visitor.id, Visitor.person_id)).all() if p not in declined}
    visits, plays = {}, {}
    for row in session.exec(select(VisitorVisit).where(VisitorVisit.last_seen_at >= start,
                                                       VisitorVisit.started_at < end)).all():
        if row.visitor_id in who:
            visits.setdefault(row.zone, []).append(row)
    for row in session.exec(select(PointPlay).where(PointPlay.started_at >= start,
                                                    PointPlay.started_at < end)).all():
        plays.setdefault(row.zone, []).append(row)
    recent, stale = now - timedelta(seconds=NOW_SECONDS), now - timedelta(seconds=MAX_PLAY_SECONDS)
    out = []
    for zone in sorted(set(visits) | set(plays) | set(_stored(session))):
        rules = setup(session, zone)
        here = visits.get(zone, [])
        keen = [v for v in here if _interested(v, rules)]
        row = {"zone": zone, "setup": rules,
               "passed": {"total": len({who[v.visitor_id] for v in here}),
                          "now": len({who[v.visitor_id] for v in here if v.last_seen_at >= recent})},
               "interested": {"total": len({who[v.visitor_id] for v in keen}),
                              "now": len({who[v.visitor_id] for v in keen if v.last_seen_at >= recent})}}
        rows = plays.get(zone, [])
        if rules["signal"] or rules["pick"] or rows:
            named = [p for p in rows if p.visitor_id in who]
            row["played"] = {
                "total": len({who[p.visitor_id] for p in named}),
                "now": sum(not p.ended_at and p.started_at >= stale for p in rows),
                "rounds": len({p.play_id for p in rows}),
                "unnamed_rounds": sum(p.visitor_id not in who for p in rows),
                "guessed": len({who[p.visitor_id] for p in named if p.guessed}),
                "seconds": sum({p.play_id: _seconds(p) for p in rows}.values()),
                "estimate": False}
        else:  # no game to tell us: the camera's guess, and labelled as one
            row["played"] = {**row["interested"], "rounds": None, "unnamed_rounds": 0,
                             "guessed": 0, "seconds": 0, "estimate": True}
        out.append(row)
    return out
