"""Set up what each CCTV camera is for, and read who passed where."""
from __future__ import annotations

from datetime import date, datetime
from urllib.error import HTTPError

from fastapi import APIRouter, Body, Depends, HTTPException
from sqlmodel import Session

from app.auth.deps import get_api_client, get_current_user, require_admin
from app.database.db import get_session
from app.models.models import User
from app.services import hub_devices, point_service, zone_service

router = APIRouter(prefix="/api/zones", tags=["zones"])


@router.get("/cameras")
def read_cameras(session: Session = Depends(get_session), user: User = Depends(get_current_user)):
    return zone_service.setup(session)


@router.put("/cameras/{camera}")
def write_camera(camera: str, entry: dict = Body(...), session: Session = Depends(get_session),
                 user: User = Depends(require_admin)):
    try:
        return zone_service.save_camera(session, camera, entry)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


@router.delete("/cameras/{camera}")
def delete_camera(camera: str, session: Session = Depends(get_session), user: User = Depends(require_admin)):
    zone_service.remove_camera(session, camera)
    return {"removed": camera}


@router.get("/sources")
def read_sources(user: User = Depends(get_current_user)):
    """Camera labels other programs used in the last minutes, to set them up too."""
    return zone_service.sources()


@router.get("/names")
def read_names(session: Session = Depends(get_session), user: User = Depends(get_api_client)):
    return zone_service.names(session)


@router.get("/present")
def read_present(zone: str, seconds: int = 10, session: Session = Depends(get_session),
                 user: User = Depends(get_api_client)):
    """Who is at a place now - for a game, a photobooth or a greeting."""
    return zone_service.present(session, zone, seconds)


@router.get("/found")
def read_found(user: User = Depends(require_admin)):
    """Open apps and connected boards, to pick instead of typing an address."""
    return hub_devices.found()


@router.post("/test-link")
def test_link(link: dict = Body(...), user: User = Depends(require_admin)):
    """Send one message marked as a test, so the other side can ignore it."""
    try:
        url = zone_service._link({"type": "app", "url": link.get("url"), "name": ""})["url"]
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    try:
        status = zone_service.send(url, {"event": "test", "at": datetime.now().isoformat()})
    except HTTPError as exc:
        return {"ok": False, "detail": f"it is there, but it does not take this message ({exc.code})"}
    except Exception as exc:  # noqa: BLE001 - say why to the person setting it up
        return {"ok": False, "detail": str(exc)[:200]}
    return {"ok": True, "detail": f"answered {status}"}


@router.post("/test-greeting")
def test_greeting(body: dict = Body(...), user: User = Depends(require_admin)):
    """Say the greeting once, with a sample name, to hear it."""
    text = str(body.get("text") or "")[: zone_service.MAX_GREETING]
    try:
        zone_service.say(zone_service.greeting_text(text, "คุณทดสอบ"))
    except HTTPError as exc:
        return {"ok": False, "detail": f"Mice Hub refused ({exc.code})"}
    except Exception as exc:  # noqa: BLE001 - say why to the person setting it up
        return {"ok": False, "detail": str(exc)[:200]}
    return {"ok": True, "detail": "sent to this computer's speaker"}


@router.get("/players")
def read_players(zone: str, seconds: int = 10, session: Session = Depends(get_session),
                 user: User = Depends(get_api_client)):
    """Faces in front of a point, to choose who is playing."""
    return point_service.players(session, zone, seconds)


@router.post("/plays")
def write_play(body: dict = Body(...), session: Session = Depends(get_session),
               user: User = Depends(get_api_client)):
    players = body.get("players") or []
    if not isinstance(players, list) or not all(isinstance(p, str) for p in players):
        raise HTTPException(400, "players is a list of ids")
    text = lambda key: str(body.get(key) or "")
    try:
        point_service.record_play(session, text("zone"), text("app"), text("play_id"), text("event"),
                                  players, body.get("guessed") is True)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    return {"ok": True}


@router.get("/counts")
def read_point_counts(since: date | None = None, until: date | None = None,
                      session: Session = Depends(get_session), user: User = Depends(get_current_user)):
    today = date.today()
    return point_service.counts(session, since or today, until or today)


@router.put("/points")
def write_point(body: dict = Body(...), session: Session = Depends(get_session),
                user: User = Depends(require_admin)):
    changes = dict(body)
    try:
        return point_service.save_setup(session, changes.pop("zone", ""), changes)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


@router.get("/passes")
def read_passes(zone: str | None = None, limit: int = 100, session: Session = Depends(get_session),
                user: User = Depends(get_current_user)):
    return zone_service.passes(session, zone, limit)
