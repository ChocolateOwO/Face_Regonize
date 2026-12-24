"""Codenamed visitors: list by zone, history, link and unlink, rewards, settings."""
from __future__ import annotations

from datetime import date, datetime, timedelta

from fastapi import APIRouter, Body, Depends, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse
from sqlmodel import Session, select

from app.auth.deps import get_api_client, get_current_user, require_admin
from app.api.look import log_zone
from app.config import STORAGE_PATH
from app.database.db import get_session
from app.models.models import Person, User, Visitor, VisitorSample, VisitorVisit
from app.services import look_service, visitor_service

router = APIRouter(prefix="/api/visitors", tags=["visitors"])


def _get(session: Session, codename: str) -> Visitor:
    visitor = session.exec(select(Visitor).where(Visitor.codename == codename)).first()
    if not visitor:
        raise HTTPException(404, "Visitor not found")
    return visitor


def _full_name(person: Person) -> str:
    return f"{person.first_name} {person.last_name}".strip()


def _out(session: Session, v: Visitor, present_after: datetime, near=()) -> dict:
    person = session.get(Person, v.person_id) if v.person_id else None
    visits = session.exec(select(VisitorVisit).where(VisitorVisit.visitor_id == v.id)
                          .order_by(VisitorVisit.started_at)).all()
    return {"codename": v.codename,
            "name": _full_name(person) if person else None,
            "candidates": [{"person_id": i, "name": _full_name(session.get(Person, i)),
                            "score": round(score, 2)} for i, score in near],
            "person_id": v.person_id,
            "declined": bool(person) and visitor_service.declined(session, v.person_id),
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
    near = visitor_service.candidates(session, rows)
    return [_out(session, v, after, near.get(v.id, ())) for v in rows]


@router.get("/counts")
def counts(since: date | None = None, until: date | None = None, zone: str | None = None,
           session: Session = Depends(get_session), user: User = Depends(get_current_user)):
    """How many different people: registered, codename only, total. Today if no dates."""
    since = since or date.today()
    until = until or since
    if until < since:
        raise HTTPException(422, "until is before since")
    return visitor_service.counts(session, since, until, zone)


@router.post("/identify")
def identify(photo: UploadFile = File(..., description="JPEG, at most 2 MiB."),
             source: str = Form(..., description="Where the player is, e.g. game-jump or photobooth-1."),
             still: bool = Form(False, description="One deliberate photo (photobooth), not a camera stream."),
             session: Session = Depends(get_session), user: User = Depends(get_api_client)):
    """For games and photobooths: /api/look plus a `codename` per face, and the
    visit is recorded under `source`. codename is null when tracking is off, the
    picture is too poor to name somebody new, or the person declined consent."""
    camera = look_service.clean_source(source)
    if not camera:
        raise HTTPException(422, "source is required")

    def codenames(image, faces, matches, scale):
        out = []
        for face, match in zip(faces, matches):
            bbox = [v / scale for v in face.bbox]
            out.append({"codename": visitor_service.observe(
                session, camera=camera, embedding=face.embedding, det_score=face.det_score,
                face_px=bbox[2] - bbox[0], person_id=match[0], still=still, bbox=bbox,
                frontal=visitor_service.is_frontal(getattr(face, "kps", None), face.bbox),
                crop=visitor_service.crop_face(image, bbox))})
        return out

    data = photo.file.read(look_service.MAX_PHOTO_BYTES + 1)
    try:
        result = look_service.look(data, source=source, user_id=user.id, on_faces=codenames)
    except look_service.LookError as exc:
        raise HTTPException(exc.status, exc.detail, headers=exc.headers) from exc
    result["kept"] = any(f.get("codename") for f in result["faces"])
    log_zone(source, result["faces"])
    return result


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
    visitor.staff_only = True
    session.add(visitor)
    session.commit()
    visitor_service._fold(session, person_id)
    return {"linked": True}


@router.post("/{codename}/unlink")
def unlink(codename: str, session: Session = Depends(get_session), user: User = Depends(require_admin)):
    visitor = _get(session, codename)
    visitor.person_id = None
    visitor.staff_only = True
    session.add(visitor)
    session.commit()
    visitor_service.file_samples(session, visitor)
    return {"linked": False}


@router.delete("/{codename}/samples")
def forget_samples(codename: str, session: Session = Depends(get_session), user: User = Depends(require_admin)):
    """Drop the pictures learned on the way, keeping the first one."""
    return {"removed": visitor_service.forget_samples(session, _get(session, codename))}


@router.post("/{codename}/merge")
def merge(codename: str, into: str = Body(..., embed=True), session: Session = Depends(get_session),
          user: User = Depends(require_admin)):
    try:
        visitor_service.merge(session, _get(session, codename), _get(session, into))
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc
    return {"merged_into": into}


@router.post("/{codename}/reward")
def reward(codename: str, reward: str = Body(..., embed=True), session: Session = Depends(get_session),
           user: User = Depends(get_api_client)):
    return visitor_service.claim_reward(session, _get(session, codename), reward.strip()[:80])
