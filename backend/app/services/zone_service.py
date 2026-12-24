"""What each CCTV camera is for: its place in the event, who passed it, and
which apps or hardware hear about an arrival.

A camera that was never set up logs nothing and sends nothing. The place (zone)
is kept in the visitor settings, so visits and passes always agree.
"""
from __future__ import annotations

import json
import logging
import threading
import time
import urllib.request
from datetime import datetime, timedelta

from sqlmodel import Session, or_, select

from app.models.models import Person, Setting, Visitor, ZonePass
from app.services import hub_link, visitor_service

logger = logging.getLogger(__name__)

SETTING_KEY = "camera_setup"
KINDS = ("passage", "entrance", "activity", "other")
LINK_TYPES = ("app", "hardware")
MAX_LINKS = 8
SEND_TIMEOUT_S = 3
MAX_GREETING = 200
DEFAULT_GREETING = "สวัสดีครับ {name}"
_lock = threading.Lock()
SOURCE_MEMORY_S = 600
MAX_SOURCES = 32
_sources: dict[str, float] = {}  # camera labels other programs sent to /api/look lately; memory only


def _stored(session: Session) -> dict:
    row = session.get(Setting, SETTING_KEY)
    if not row:
        return {}
    try:
        return dict(json.loads(row.value))
    except (ValueError, TypeError):
        logger.warning("stored camera setup is unreadable; ignoring it")
        return {}


def setup(session: Session) -> dict:
    """camera id -> {name, kind, zone, links}."""
    zones = visitor_service.get_settings(session)["zones"]
    return {camera: {**entry, "zone": zones.get(camera, "")} for camera, entry in _stored(session).items()}


def _text(value, limit: int) -> str:
    if not isinstance(value, str):
        raise ValueError("expected text")
    return value.strip()[:limit]


def _link(link) -> dict:
    if not isinstance(link, dict) or link.get("type") not in LINK_TYPES:
        raise ValueError("a link is either an app or hardware")
    url = _text(link.get("url"), 500)
    if not url.lower().startswith(("http://", "https://")):
        raise ValueError("a link address must start with http:// or https://")
    return {"type": link["type"], "name": _text(link.get("name", ""), 80), "url": url}


def save_camera(session: Session, camera: str, entry: dict) -> dict:
    camera = _text(camera, 128)
    kind, links = entry.get("kind", "other"), entry.get("links", [])
    if not camera or kind not in KINDS or not isinstance(links, list) or len(links) > MAX_LINKS:
        raise ValueError("bad camera setup")
    clean = {"name": _text(entry.get("name", ""), 80), "kind": kind, "links": [_link(x) for x in links]}
    clean["greet"] = entry.get("greet") is True
    clean["greeting"] = _text(entry.get("greeting", ""), MAX_GREETING)
    zone = _text(entry.get("zone", ""), 80)
    stored = _stored(session)
    stored[camera] = clean
    zones = dict(visitor_service.get_settings(session)["zones"])
    if zone:
        zones[camera] = zone
    else:
        zones.pop(camera, None)
    _put(session, stored)
    visitor_service.save_settings(session, {"zones": zones})
    return {**clean, "zone": zone}


def remove_camera(session: Session, camera: str) -> None:
    stored = _stored(session)
    stored.pop(camera, None)
    zones = dict(visitor_service.get_settings(session)["zones"])
    zones.pop(camera, None)
    _put(session, stored)
    visitor_service.save_settings(session, {"zones": zones})


def _put(session: Session, stored: dict) -> None:
    row = session.get(Setting, SETTING_KEY) or Setting(key=SETTING_KEY, value="")
    row.value = json.dumps(stored, ensure_ascii=False)
    session.add(row)
    session.commit()


def send(url: str, message: dict) -> int:
    """POST one JSON message; returns the HTTP status, raises when unreachable."""
    request = urllib.request.Request(url, data=json.dumps(message, ensure_ascii=False).encode("utf-8"),
                                     headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(request, timeout=SEND_TIMEOUT_S) as response:
        return response.status


def _deliver(links: list[dict], message: dict) -> None:
    for link in links:
        try:
            send(link["url"], message)
        except Exception as exc:  # noqa: BLE001 - one dead board must not stop the others
            logger.warning("camera link %s did not answer: %s", link["name"] or link["url"], exc)


def _dispatch(links: list[dict], message: dict) -> None:
    threading.Thread(target=_deliver, args=(links, message), daemon=True).start()


def greeting_text(template: str, name: str) -> str:
    """The sentence to say, with {name} filled in."""
    return (template.strip() or DEFAULT_GREETING).replace("{name}", name)


def call_name(session: Session, visitor: Visitor | None, person: Person | None) -> str:
    """What to call a registered person; "" for anybody not registered."""
    if visitor and not person and visitor.person_id:
        person = session.get(Person, visitor.person_id)
    if not person:
        return ""
    return (person.call_as or "").strip() or f"คุณ{person.first_name}".strip()


def say(text: str) -> None:
    """Ask Mice Hub to say this on this PC's speakers. Raises when it cannot."""
    base = hub_link.base_url()
    if not base:
        raise RuntimeError("this PC is not linked to Mice Hub")
    send(f"{base}/api/speak", {"text": text, "from": "Reconize"})


def _say_quietly(text: str) -> None:
    try:
        say(text)
    except Exception as exc:  # noqa: BLE001 - no voice must not stop recognition
        logger.warning("greeting was not said: %s", exc)


def _greet(text: str) -> None:
    threading.Thread(target=_say_quietly, args=(text,), daemon=True).start()


def _name(session: Session, visitor: Visitor | None, person: Person | None) -> tuple[str, str]:
    """(registered name or "", codename or "")."""
    if visitor and not person and visitor.person_id:
        person = session.get(Person, visitor.person_id)
    name = f"{person.first_name} {person.last_name}".strip() if person else ""
    return name, visitor.codename if visitor else ""


def arrived(session: Session, camera: str, seen: list[tuple[str | None, str | None]],
            now: datetime | None = None) -> int:
    """Record who a camera just saw, as (codename, person_id) pairs. Somebody
    still standing there is one pass, not many. Returns the new passes."""
    entry = setup(session).get(camera)
    if not entry:
        return 0
    cfg = visitor_service.get_settings(session)
    now = now or datetime.now()
    zone = entry["zone"] or entry["name"] or camera
    new = 0
    for codename, person_id in seen:
        if person_id and visitor_service.declined(session, person_id):
            continue
        visitor = (session.exec(select(Visitor).where(Visitor.codename == codename)).first()
                   if codename else None)
        if not visitor and not person_id:
            continue  # nobody to tell apart from the next unknown face
        # The same face may arrive with a codename one way and without it another
        # (two programs reading one camera), so either id means the same pass.
        pid = person_id or (visitor.person_id if visitor else None)
        same = ([ZonePass.visitor_id == visitor.id] if visitor else []) + ([ZonePass.person_id == pid] if pid else [])
        with _lock:
            who = or_(*same)
            last = session.exec(select(ZonePass).where(ZonePass.zone == zone, who)
                                .order_by(ZonePass.last_seen_at.desc()).limit(1)).first()
            if last and now - last.last_seen_at <= timedelta(seconds=cfg["rejoin_seconds"]):
                last.last_seen_at = max(last.last_seen_at, now)
                last.visitor_id = last.visitor_id or (visitor.id if visitor else None)
                last.person_id = last.person_id or pid
                session.add(last)
                session.commit()
                continue
            session.add(ZonePass(zone=zone, camera_id=camera, visitor_id=visitor.id if visitor else None,
                                 person_id=pid, at=now, last_seen_at=now))
            session.commit()
        new += 1
        person = session.get(Person, person_id) if person_id else None
        called = call_name(session, visitor, person) if entry.get("greet") else ""
        if called:
            _greet(greeting_text(entry.get("greeting", ""), called))
        if entry["links"]:
            name, code = _name(session, visitor, person)
            _dispatch(entry["links"], {
                "event": "person_arrived", "zone": zone, "zone_kind": entry["kind"],
                "camera": camera, "camera_name": entry["name"], "name": name, "codename": code,
                "registered": bool(name), "at": now.isoformat(),
            })
    return new


def looked(session: Session, source: str, faces: list[dict]) -> None:
    """A frame another program sent in (/api/look): log who is in it when that
    camera label was set up here, and remember the label so it can be set up."""
    if not source:
        return
    _sources.pop(source, None)
    _sources[source] = time.monotonic()
    while len(_sources) > MAX_SOURCES:
        _sources.pop(next(iter(_sources)))
    seen = [(f.get("codename"), f.get("person_id")) for f in faces if f.get("codename") or f.get("person_id")]
    if seen:
        arrived(session, source, seen)


def sources() -> list[str]:
    since = time.monotonic() - SOURCE_MEMORY_S
    return sorted(name for name, at in list(_sources.items()) if at >= since)


def names(session: Session) -> list[str]:
    """The places a set-up camera watches."""
    return sorted({e["zone"] or e["name"] or camera for camera, e in setup(session).items()})


def present(session: Session, zone: str, seconds: int = 10, now: datetime | None = None) -> dict:
    """Who was seen at a place within the last `seconds`. Read only, so any
    number of apps can ask about the same place. Field names match
    /api/node/{id}/present; a stranger with no codename is not counted."""
    seconds = max(1, min(int(seconds), 60))
    since = (now or datetime.now()) - timedelta(seconds=seconds)
    rows = session.exec(select(ZonePass).where(ZonePass.zone == zone, ZonePass.last_seen_at >= since)
                        .order_by(ZonePass.last_seen_at.desc()).limit(100)).all()
    people, done = [], set()
    for row in rows:
        visitor = session.get(Visitor, row.visitor_id) if row.visitor_id else None
        pid = row.person_id or (visitor.person_id if visitor else None)
        person = session.get(Person, pid) if pid else None
        key = person.id if person else (visitor.id if visitor else None)
        if not key or key in done or (person and visitor_service.declined(session, person.id)):
            continue
        done.add(key)
        code = visitor.codename if visitor else None
        if person:
            people.append({"status": "matched", "participant_id": person.participant_id,
                           "name": f"{person.first_name} {person.last_name}".strip(),
                           "first_name": person.first_name, "call_as": person.call_as, "codename": code,
                           "title": person.title, "language": person.language})
        else:
            people.append({"status": "unknown", "codename": code})
    return {"zone": zone, "seconds": seconds, "faces_now": len(people),
            "unknown_now": sum(p["status"] == "unknown" for p in people), "people": people}


def passes(session: Session, zone: str | None = None, limit: int = 100) -> list[dict]:
    stmt = select(ZonePass).order_by(ZonePass.at.desc())
    if zone:
        stmt = stmt.where(ZonePass.zone == zone)
    out = []
    show_names = visitor_service.get_settings(session)["show_names"]
    for row in session.exec(stmt.limit(max(1, min(limit, 1000)))).all():
        visitor = session.get(Visitor, row.visitor_id) if row.visitor_id else None
        person = session.get(Person, row.person_id) if row.person_id else None
        name, code = _name(session, visitor, person)
        if code and not show_names:
            name = ""
        out.append({"zone": row.zone, "camera": row.camera_id, "name": name, "codename": code,
                    "at": row.at.isoformat(), "last_seen_at": row.last_seen_at.isoformat()})
    return out
