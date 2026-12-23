"""Codenamed visitors: list by zone, history, link and unlink, rewards, settings."""
from __future__ import annotations

from datetime import datetime, timedelta

from fastapi import APIRouter, Body, Depends, HTTPException
from fastapi.responses import FileResponse
from sqlmodel import Session, select

from app.auth.deps import get_current_user, require_admin
from app.config import STORAGE_PATH
from app.database.db import get_session
from app.models.models import Person, User, Visitor, VisitorSample, VisitorVisit
from app.services import visitor_service

router = APIRouter(prefix="/api/visitors", tags=["visitors"])


def _get(session: Session, codename: str) -> Visitor:
    visitor = session.exec(select(Visitor).where(Visitor.codename == codename)).first()
    if not visitor:
        raise HTTPException(404, "Visitor not found")
    return visitor


def _out(session: Session, v: Visitor, present_after: datetime) -> dict:
    person = session.get(Person, v.person_id) if v.person_id else None
    visits = session.exec(select(VisitorVisit).where(VisitorVisit.visitor_id == v.id)
                          .order_by(VisitorVisit.started_at)).all()
    return {"codename": v.codename,
            "name": f"{person.first_name} {person.last_name}".strip() if person else None,
            "person_id": v.person_id,
            "present": v.last_seen_at >= present_after,
            "last_seen_at": v.last_seen_at.isoformat(),
            "visits": [{"zone": x.zone, "cameras": x.cameras, "from": x.started_at.isoformat(),
                        "to": x.last_seen_at.isoformat()} for x in visits]}


@router.get("/settings")
def read_settings(session: Session = Depends(get_session), user: User = Depends(get_current_user)):
    return visitor_service.get_settings(session)


@router.put("/settings")
def write_settings(changes: dict = Body(...), session: Session = Depends(get_session),
                   user: User = Depends(require_admin)):
    try:
        return visitor_service.save_settings(session, changes)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


@router.get("")
def list_visitors(zone: str | None = None, limit: int = 200, session: Session = Depends(get_session),
                  user: User = Depends(get_current_user)):
    cfg = visitor_service.get_settings(session)
    after = datetime.now() - timedelta(seconds=cfg["present_seconds"])
    stmt = select(Visitor).order_by(Visitor.last_seen_at.desc())
    if zone:
        stmt = stmt.where(Visitor.id.in_(select(VisitorVisit.visitor_id).where(VisitorVisit.zone == zone)))
    rows = session.exec(stmt.limit(max(1, min(limit, 1000)))).all()
    return [_out(session, v, after) for v in rows]


@router.get("/{codename}/photo")
def photo(codename: str, session: Session = Depends(get_session), user: User = Depends(get_current_user)):
    visitor = _get(session, codename)
    sample = session.exec(select(VisitorSample).where(VisitorSample.visitor_id == visitor.id,
                                                      VisitorSample.image_path != "")
                          .order_by(VisitorSample.quality.desc())).first()
    if not sample:
        raise HTTPException(404, "No picture")
    return FileResponse(STORAGE_PATH / sample.image_path, media_type="image/jpeg")


@router.post("/{codename}/link")
def link(codename: str, person_id: str = Body(..., embed=True), session: Session = Depends(get_session),
         user: User = Depends(require_admin)):
    visitor = _get(session, codename)
    if not session.get(Person, person_id):
        raise HTTPException(404, "Person not found")
    if visitor_service.declined(session, person_id):
        raise HTTPException(409, "This participant declined consent")
    visitor.person_id = person_id
    session.add(visitor)
    session.commit()
    return {"linked": True}


@router.post("/{codename}/unlink")
def unlink(codename: str, session: Session = Depends(get_session), user: User = Depends(require_admin)):
    visitor = _get(session, codename)
    visitor.person_id = None
    session.add(visitor)
    session.commit()
    return {"linked": False}


@router.post("/{codename}/reward")
def reward(codename: str, reward: str = Body(..., embed=True), session: Session = Depends(get_session),
           user: User = Depends(get_current_user)):
    return visitor_service.claim_reward(session, _get(session, codename), reward.strip()[:80])
