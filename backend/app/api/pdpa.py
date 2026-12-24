from __future__ import annotations

from datetime import datetime

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from pydantic import BaseModel
from sqlmodel import Session, select

from app.face_recognition.engine import detect_faces, resize_for_detection
from app.face_recognition.index import recognition_index
from app.services import consent_apply_service
from app.services import live_scheduler, settings_cache, storage_service, visitor_service
from app.services import publish_privacy
from app.auth.deps import ADMIN_ROLE, get_current_user, get_station_user
from app.database.db import get_session
from app.models.models import ConsentRecord, Person, User, Visitor

router = APIRouter(prefix="/api/pdpa", tags=["pdpa"])


class RecordConsentBody(BaseModel):
    person_ids: list[str] = []
    codenames: list[str] = []  # visitors who are not registered
    choice: str  # "consented" | "declined"
    source: str = "kiosk"  # "kiosk" | "admin" — who made this consent decision


def _latest_per_person(session: Session, person_ids: list[str] | None = None) -> dict[str, ConsentRecord]:
    """Latest ConsentRecord per person_id — one query, grouped in Python since
    the table stays small (one row per consent action, not per scan)."""
    stmt = select(ConsentRecord).order_by(ConsentRecord.recorded_at.asc())
    if person_ids is not None:
        stmt = stmt.where(ConsentRecord.person_id.in_(person_ids))
    latest: dict[str, ConsentRecord] = {}
    for record in session.exec(stmt).all():
        latest[record.person_id] = record  # later rows overwrite earlier ones — ascending order means the last write wins
    return latest


@router.post("/record")
def record_consent(body: RecordConsentBody, session: Session = Depends(get_session), user: User = Depends(get_station_user)):
    """The kiosk records a participant's own answer (source "kiosk"); an admin
    may record an override (source "admin"). A non-admin station account may
    only record kiosk answers."""
    if body.choice not in publish_privacy.CHOICES:
        raise HTTPException(400, "choice must be one of: " + ", ".join(publish_privacy.CHOICES))
    if body.source not in ("kiosk", "admin"):
        raise HTTPException(400, "source must be 'kiosk' or 'admin'")
    if body.source == "admin" and user.role != ADMIN_ROLE:
        raise HTTPException(403, "Only an admin may record an admin consent override.")
    person_ids, guests = list(body.person_ids), 0
    for codename in body.codenames:
        visitor = session.exec(select(Visitor).where(Visitor.codename == codename)).first()
        if not visitor:
            continue
        if visitor.person_id:
            person_ids.append(visitor.person_id)
        elif body.choice != "declined":  # turning recognition off needs a registration
            _answer(session, visitor, body.choice)
            guests += 1
    created = []
    for person_id in dict.fromkeys(person_ids):
        if not session.get(Person, person_id):
            continue  # ignore unknown ids rather than failing the whole batch
        record = ConsentRecord(person_id=person_id, choice=body.choice, source=body.source)
        session.add(record)
        created.append(record)
    session.commit()
    photos = {"updated": 0, "waiting": 0, "failed": 0, "on_drive": 0}
    for person_id in [r.person_id for r in created]:
        done = consent_apply_service.apply(session, person_id, unmask=body.source == "admin")
        photos = {k: photos[k] + done[k] for k in photos}
    result = {"recorded": len(created) + guests}
    if any(photos.values()):
        result["photos"] = photos
    return result


def _answer(session: Session, visitor: Visitor, choice: str) -> None:
    visitor.publish, visitor.publish_at = choice, datetime.now()
    session.add(visitor)


@router.post("/face-answer")
def face_answer(photo: UploadFile = File(...), choice: str = Form(...),
                session: Session = Depends(get_session), user: User = Depends(get_station_user)):
    """The kiosk keeps the answer of somebody who is not registered, under the
    codename of the biggest face in the picture. codename is null when nothing
    could be kept (codenames off, or no clear unregistered face). `registered`
    is true when the codename already belongs to a registration."""
    if choice not in ("consented", "no_publish"):
        raise HTTPException(400, "choice must be consented or no_publish")
    nothing = {"codename": None}
    if not visitor_service.get_settings(session)["enabled"]:
        return nothing
    image = storage_service.decode_image(photo.file.read(8 * 1024 * 1024))
    if image is None:
        raise HTTPException(400, "Could not decode the uploaded image.")
    working, scale = resize_for_detection(image)
    try:
        with live_scheduler.live_turn(source=f"kiosk:{user.id}", workload="kiosk", timeout=10, drop=False):
            faces = detect_faces(working)
    except live_scheduler.LiveBusy as exc:
        raise HTTPException(503, f"Recognition is busy: {exc}") from exc
    if not faces:
        return nothing
    face = max(faces, key=lambda f: f.bbox[2] - f.bbox[0])
    if recognition_index.match_batch(face.embedding[None, :], settings_cache.get_threshold_for("kiosk"))[0][0]:
        return nothing  # registered: the kiosk records that answer by person
    bbox = [float(v) / scale for v in face.bbox]
    codename = visitor_service.observe(
        session, camera="kiosk", embedding=face.embedding, det_score=face.det_score,
        face_px=bbox[2] - bbox[0], person_id=None, still=True,
        frontal=visitor_service.is_frontal(getattr(face, "kps", None), face.bbox),
        crop=visitor_service.crop_face(image, bbox))
    visitor = codename and session.exec(select(Visitor).where(Visitor.codename == codename)).first()
    if not visitor:
        return nothing
    if not visitor.person_id:
        _answer(session, visitor, choice)
    elif choice == "no_publish":
        session.add(ConsentRecord(person_id=visitor.person_id, choice=choice, source="kiosk"))
    # A "yes" is never written to a registration from here: the kiosk itself did
    # not recognize this face, and a lookalike must not lift somebody's "no".
    session.commit()
    return {"codename": visitor.codename, "registered": bool(visitor.person_id)}


@router.get("/status")
def list_status(page: int | None = None, page_size: int = 50, status: str | None = None, q: str | None = None,
                session: Session = Depends(get_session), user: User = Depends(get_current_user)):
    """Phase I2 — with `page`, the Uploads envelope plus `counts` for the
    status tabs (always over everyone, whatever the filter). A participant's
    status is derived from their LATEST consent record, so the status filter
    and the slice are applied after that derivation rather than in SQL; the
    response itself is what pagination bounds. Without `page` the bare list is
    returned exactly as before."""
    people = session.exec(select(Person).order_by(Person.created_at, Person.id) if page is not None
                          else select(Person)).all()
    latest = _latest_per_person(session)
    out = []
    for p in people:
        record = latest.get(p.id)
        out.append({
            "person_id": p.id,
            "participant_id": p.participant_id,
            "first_name": p.first_name,
            "last_name": p.last_name,
            "status": record.choice if record else "pending",
            "last_updated": record.recorded_at if record else None,
            # Where the current answer came from: "registration" (their sign-up
            # form), "kiosk" (they tapped it themselves) or "admin". Without
            # this the page cannot distinguish a form answer from a tap, which
            # matters for a record kept as compliance evidence.
            "source": record.source if record else None,
        })
    if page is None:
        return out

    from app.api.uploads import ALLOWED_PAGE_SIZES, DEFAULT_PAGE_SIZE

    page = max(1, int(page))
    page_size = page_size if page_size in ALLOWED_PAGE_SIZES else DEFAULT_PAGE_SIZE
    counts = {"all": len(out), "consented": 0, "no_publish": 0, "declined": 0, "pending": 0}
    for row in out:
        counts[row["status"]] = counts.get(row["status"], 0) + 1
    if status in (*publish_privacy.CHOICES, "pending"):
        out = [r for r in out if r["status"] == status]
    if q and q.strip():
        needle = q.strip().lower()
        out = [r for r in out if needle in f"{r['first_name']} {r['last_name']}".lower()
               or needle in r["participant_id"].lower()]
    start = (page - 1) * page_size
    return {"items": out[start:start + page_size], "total": len(out), "page": page, "page_size": page_size,
            "counts": counts}


@router.get("/status/{person_id}")
def person_status(person_id: str, session: Session = Depends(get_session), user: User = Depends(get_current_user)):
    p = session.get(Person, person_id)
    if not p:
        raise HTTPException(404, "Person not found")
    history = session.exec(
        select(ConsentRecord).where(ConsentRecord.person_id == person_id).order_by(ConsentRecord.recorded_at.desc())
    ).all()
    return {
        "person_id": p.id,
        "participant_id": p.participant_id,
        "first_name": p.first_name,
        "last_name": p.last_name,
        "status": history[0].choice if history else "pending",
        "last_updated": history[0].recorded_at if history else None,
        # Additive: the participant page shows where the CURRENT answer came
        # from, the same way the list endpoint already does. A form answer is
        # not the same evidence as someone tapping the kiosk themselves.
        "source": history[0].source if history else None,
        "history": [{"choice": h.choice, "source": h.source, "recorded_at": h.recorded_at} for h in history],
    }
