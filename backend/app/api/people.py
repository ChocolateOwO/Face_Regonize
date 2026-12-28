"""Participants: list, create, edit, delete, photo, tags, call-as and voice profile."""

from __future__ import annotations

from datetime import datetime

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from pydantic import BaseModel
from sqlalchemy import String, cast, func, or_, text
from sqlalchemy.exc import IntegrityError
from sqlmodel import Session, select

from app.services.person_links import group_ids
from app.auth.deps import get_current_user, require_admin
from app.database.db import get_session
from app.face_recognition.engine import detect_faces
from app.face_recognition.enrollment import EnrollmentFaceError, select_primary_enrollment_face
from app.face_recognition.index import recognition_index
from app.services.index_sync import apply_index_change
from app.services.import_service import bump_high_water_if_greater, next_auto_id_start
from app.models.models import (
    Attendance, ConsentRecord, EnrollmentDuplicate, FaceDetection, Person, PersonFaceReference,
    PersonLink, PersonNotSame, User,
)
from app.services import person_links, person_tags, settings_cache, storage_service
from app.services.local_time import aware
from app.services.person_address import CallAsError, normalize_call_as, normalize_language, normalize_title

router = APIRouter(prefix="/api/people", tags=["people"])


def _person_out(session: Session, p: Person, summary: tuple[int, datetime | None, datetime | None] | None = None) -> dict:
    if summary is None:
        detections = session.exec(select(Attendance).where(Attendance.person_id == p.id)).all()
        times = sorted(d.detected_at for d in detections)
        summary = (len(detections), times[0] if times else None, times[-1] if times else None)
    detection_count, first_detected, last_detected = summary
    return {
        "id": p.id,
        # The same stable id under the name /api/look and /api/history use
        # (additive; "id" stays for existing clients).
        "person_id": p.id,
        "participant_id": p.participant_id,
        "first_name": p.first_name,
        "last_name": p.last_name,
        "email": p.email,
        "image_path": p.image_path,
        "image_source": p.image_source,
        "original_image_url": p.original_image_url,
        "det_score": p.det_score,
        "is_demo": p.is_demo,
        "call_as": p.call_as,
        "title": p.title,
        "language": p.language,
        "tags": list(p.tags or []),
        "created_at": p.created_at,
        "updated_at": p.updated_at,
        "detection_count": detection_count,
        "first_detected": first_detected,
        "last_detected": last_detected,
    }


def _normalize_page(page: int, page_size: int) -> tuple[int, int]:
    from app.api.uploads import ALLOWED_PAGE_SIZES, DEFAULT_PAGE_SIZE

    return max(1, int(page)), (page_size if page_size in ALLOWED_PAGE_SIZES else DEFAULT_PAGE_SIZE)


@router.get("")
def list_people(q: str | None = None, page: int | None = None, page_size: int = 50, tag: str | None = None,
                session: Session = Depends(get_session), user: User = Depends(get_current_user)):
    """Phase I1 — with `page`, a real SQL page in the Uploads envelope
    {items,total,page,page_size}: search, count, offset and limit all run in
    the database, and detection summaries are computed for that page only.
    Without `page` the bare list is returned exactly as before, so any caller
    not yet migrated keeps working. `tag` (optional) keeps only people who
    have that tag."""
    wanted_tag = None
    if tag is not None:
        valid, _invalid = person_tags.sort_out([tag])
        if not valid:
            raise HTTPException(422, "tag is not a valid tag.")
        wanted_tag = valid[0]
    if page is not None:
        page, page_size = _normalize_page(page, page_size)
        stmt = select(Person)
        if wanted_tag:
            # Tags are stored as a JSON list of normalised strings, which never
            # contain a quote, so the quoted value matches exactly one element.
            stmt = stmt.where(cast(Person.tags, String).like(f'%"{wanted_tag}"%'))
        if q:
            like = f"%{q.strip().lower()}%"
            stmt = stmt.where(or_(
                func.lower(Person.first_name).like(like), func.lower(Person.last_name).like(like),
                func.lower(Person.participant_id).like(like), func.lower(func.coalesce(Person.email, "")).like(like),
            ))
        total = session.exec(select(func.count()).select_from(stmt.subquery())).one()
        rows = session.exec(stmt.order_by(Person.created_at, Person.id)
                            .offset((page - 1) * page_size).limit(page_size)).all()
        ids = [p.id for p in rows]
        summary_rows = session.exec(
            select(Attendance.person_id, func.count(Attendance.id), func.min(Attendance.detected_at),
                   func.max(Attendance.detected_at))
            .where(Attendance.person_id.in_(ids)).group_by(Attendance.person_id)
        ).all() if ids else []
        summaries = {person_id: (count, first, last) for person_id, count, first, last in summary_rows}
        return {"items": [_person_out(session, p, summaries.get(p.id, (0, None, None))) for p in rows],
                "total": total, "page": page, "page_size": page_size}

    stmt = select(Person)
    people = session.exec(stmt).all()
    if wanted_tag:
        people = [p for p in people if wanted_tag in (p.tags or [])]
    if q:
        ql = q.lower()
        people = [
            p for p in people
            if ql in p.first_name.lower() or ql in p.last_name.lower()
            or ql in p.participant_id.lower() or (p.email and ql in p.email.lower())
        ]
    summary_rows = session.exec(select(Attendance.person_id, func.count(Attendance.id), func.min(Attendance.detected_at), func.max(Attendance.detected_at)).group_by(Attendance.person_id)).all()
    summaries = {person_id: (count, first, last) for person_id, count, first, last in summary_rows}
    return [_person_out(session, p, summaries.get(p.id, (0, None, None))) for p in people]


@router.get("/next-id")
def next_participant_id(session: Session = Depends(get_session), user: User = Depends(get_current_user)):
    """Read-only preview for the Add-Person form (Phase L1) — does NOT
    itself reserve or consume a number, so showing this and then not
    creating a person never wastes one. MUST be registered before
    /{person_id} below, or FastAPI would match "next-id" as a person_id."""
    return {"next_id": f"{next_auto_id_start(session):04d}"}


@router.get("/{person_id}")
def get_person(person_id: str, session: Session = Depends(get_session), user: User = Depends(get_current_user)):
    p = session.get(Person, person_id)
    if not p:
        raise HTTPException(404, "Person not found")
    out = _person_out(session, p)

    history = session.exec(
        select(Attendance).where(Attendance.person_id == person_id).order_by(Attendance.detected_at.desc())
    ).all()
    out["attendance_history"] = [
        {
            "id": h.id,
            "upload_id": h.upload_id,
            "confidence": h.confidence,
            "detected_at": aware(h.detected_at),  # stored local time + its offset
        }
        for h in history
    ]
    return out


@router.post("")
def create_person(
    participant_id: str = Form(...),
    first_name: str = Form(...),
    last_name: str = Form(""),
    email: str | None = Form(None),
    photo: UploadFile = File(...),
    tags: str | None = Form(None, description='Optional: JSON list or comma/semicolon-separated, e.g. "vip,staff".'),
    session: Session = Depends(get_session),
    user: User = Depends(get_current_user),
):
    existing = session.exec(select(Person).where(Person.participant_id == participant_id)).first()
    if existing:
        raise HTTPException(409, f"Participant ID '{participant_id}' already exists.")
    session.rollback()  # The enrollment transaction starts with the insert after photo processing.
    tag_list = _parse_tags(tags) if isinstance(tags, str) else []

    file_bytes = photo.file.read()
    img = storage_service.decode_image(file_bytes)
    if img is None:
        raise HTTPException(400, "Could not decode the uploaded image.")

    # Detection itself is unchanged and still returns every face; only the
    # choice of which one owns this enrollment photo happens here.
    try:
        face = select_primary_enrollment_face(detect_faces(img, workload="enrollment"))
    except EnrollmentFaceError as e:
        raise HTTPException(422, e.message) from e

    # Re-encoded only if the upload was HEIC, so the photo is displayable in a
    # browser. The embedding above came from the original bytes either way.
    display_bytes, ext = storage_service.to_displayable_bytes(file_bytes)
    person = Person(
        participant_id=participant_id,
        first_name=first_name,
        last_name=last_name,
        email=email or None,
        image_path="",
        image_source="manual",
        embedding=face.embedding.tobytes(),
        det_score=face.det_score,
        tags=tag_list,
    )
    session.add(person)
    try:
        session.flush()
    except IntegrityError as exc:
        session.rollback()
        if session.exec(select(Person.id).where(Person.participant_id == participant_id)).first():
            raise HTTPException(409, f"Participant ID '{participant_id}' already exists.") from exc
        raise
    person_links.record_enrollment_duplicate(session, person, settings_cache.get_threshold())
    person.image_path = storage_service.save_person_image(participant_id, display_bytes, ext)
    session.commit()
    session.refresh(person)
    # Advances the persistent participant-ID high-water mark (Phase L1) if
    # this numeric ID is above the current one — a manually-typed high
    # custom ID must still push the auto-counter forward so a later blank-
    # field Add-Person never collides with it.
    bump_high_water_if_greater(session, person.participant_id)
    # DB is already committed; if the index update fails, rebuild it from the
    # committed rows so RAM cannot silently disagree with the database.
    apply_index_change(session, lambda: recognition_index.upsert(person), what="create participant")
    return _person_out(session, person)


@router.get("/{person_id}/references")
def list_references(person_id: str, session: Session = Depends(get_session), user: User = Depends(require_admin)):
    refs = session.exec(select(PersonFaceReference).where(PersonFaceReference.person_id == person_id)).all()
    return [{"id": ref.id, "image_path": ref.image_path} for ref in refs]


@router.post("/{person_id}/references", status_code=201)
def add_reference(person_id: str, photo: UploadFile = File(...),
                  session: Session = Depends(get_session), user: User = Depends(require_admin)):
    file_bytes = photo.file.read()
    img = storage_service.decode_image(file_bytes)
    if img is None:
        raise HTTPException(400, "Could not decode the uploaded image.")
    try:
        face = select_primary_enrollment_face(detect_faces(img, workload="enrollment"))
    except EnrollmentFaceError as exc:
        raise HTTPException(422, exc.message) from exc
    display_bytes, ext = storage_service.to_displayable_bytes(file_bytes)
    _begin_reference_write(session)
    person = session.get(Person, person_id)
    if person is None:
        raise HTTPException(404, "Person not found")
    reference = PersonFaceReference(person_id=person_id, image_path="", embedding=face.embedding.tobytes())
    reference.image_path = storage_service.save_face_reference(reference.id, display_bytes, ext)
    session.add(reference)
    try:
        session.commit()
    except Exception:
        storage_service.storage_abs_path(reference.image_path).unlink(missing_ok=True)
        raise
    apply_index_change(session, lambda: recognition_index.upsert(person, reference=reference),
                       what="add face reference")
    return {"id": reference.id, "image_path": reference.image_path}


@router.put("/{person_id}")
def update_person(
    person_id: str,
    first_name: str = Form(...),
    last_name: str = Form(""),
    email: str | None = Form(None),
    photo: UploadFile | None = File(None),
    tags: str | None = Form(None, description="Optional; left out = tags unchanged, empty = no tags."),
    session: Session = Depends(get_session),
    user: User = Depends(get_current_user),
):
    p = session.get(Person, person_id)
    if not p:
        raise HTTPException(404, "Person not found")
    if isinstance(tags, str):  # unlike the other fields, an omitted tags field keeps the current tags
        p.tags = _parse_tags(tags)

    p.first_name = first_name
    p.last_name = last_name
    p.email = email or None
    p.updated_at = datetime.now()

    if photo is not None:
        file_bytes = photo.file.read()
        img = storage_service.decode_image(file_bytes)
        if img is None:
            raise HTTPException(400, "Could not decode the uploaded image.")
        try:
            face = select_primary_enrollment_face(detect_faces(img, workload="enrollment"))
        except EnrollmentFaceError as e:
            raise HTTPException(422, e.message) from e
        display_bytes, ext = storage_service.to_displayable_bytes(file_bytes)
        p.image_path = storage_service.save_person_image(p.participant_id, display_bytes, ext)
        p.embedding = face.embedding.tobytes()
        p.det_score = face.det_score
        p.image_source = "manual"

    session.add(p)
    session.commit()
    session.refresh(p)
    apply_index_change(session, lambda: recognition_index.upsert(p), what="update participant")
    return _person_out(session, p)


def _parse_tags(text: str) -> list[str]:
    try:
        return person_tags.normalize(person_tags.split_text(text))
    except person_tags.TagError as e:
        raise HTTPException(422, str(e)) from e


class CallAsBody(BaseModel):
    call_as: str | None = None


@router.put("/{person_id}/call-as")
def set_call_as(person_id: str, body: CallAsBody, session: Session = Depends(get_session),
                user: User = Depends(require_admin)):
    """How a voice client should address this person (e.g. "พี่บอส"). Its own
    endpoint so the full-form PUT above - which resets omitted fields - can
    never wipe it. Empty or null clears it (the name is used instead)."""
    p = session.get(Person, person_id)
    if not p:
        raise HTTPException(404, "Person not found")
    try:
        p.call_as = normalize_call_as(body.call_as)
    except CallAsError as e:
        raise HTTPException(422, str(e)) from e
    p.updated_at = datetime.now()
    session.add(p)
    session.commit()
    session.refresh(p)
    return _person_out(session, p)


class VoiceProfileBody(BaseModel):
    title: str | None = None
    language: str | None = None


@router.put("/{person_id}/voice-profile")
def set_voice_profile(person_id: str, body: VoiceProfileBody, session: Session = Depends(get_session),
                      user: User = Depends(require_admin)):
    """Title/position and spoken language for a voice client. Like call-as,
    its own endpoint so the full-form PUT can never wipe it. A field left out
    of the body is unchanged; empty or null clears it. Never inferred."""
    p = session.get(Person, person_id)
    if not p:
        raise HTTPException(404, "Person not found")
    try:
        if "title" in body.model_fields_set:
            p.title = normalize_title(body.title)
        if "language" in body.model_fields_set:
            p.language = normalize_language(body.language)
    except CallAsError as e:
        raise HTTPException(422, str(e)) from e
    p.updated_at = datetime.now()
    session.add(p)
    session.commit()
    session.refresh(p)
    return _person_out(session, p)


@router.delete("")
def delete_all_people(session: Session = Depends(get_session), user: User = Depends(get_current_user)):
    """Full wipe: deletes every Person plus everything that references
    them — Attendance, PDPA ConsentRecord, and any FaceDetection tied to a
    person (unknown-face detections with no person_id are left alone, since
    they don't reference anyone). Also clears the in-memory recognition
    index so it stops matching against embeddings that no longer exist."""
    _begin_reference_write(session)
    people = session.exec(select(Person)).all()
    count = len(people)

    for a in session.exec(select(Attendance)).all():
        session.delete(a)
    for c in session.exec(select(ConsentRecord)).all():
        session.delete(c)
    for d in session.exec(select(FaceDetection)).all():
        if d.person_id:
            session.delete(d)
    from app.services import identity_candidate_service
    identity_candidate_service.forget_person(session, None)
    reference_paths = _delete_references(session)
    for p in people:
        session.delete(p)
    for row in [*session.exec(select(PersonLink)).all(), *session.exec(select(PersonNotSame)).all()]:
        session.delete(row)
    session.commit()
    for path in reference_paths:
        storage_service.storage_abs_path(path).unlink(missing_ok=True)
    recognition_index.set_links({})

    apply_index_change(session, lambda: recognition_index.rebuild([]), what="delete all participants")
    return {"deleted": count}


@router.delete("/{person_id}")
def delete_person(person_id: str, session: Session = Depends(get_session), user: User = Depends(get_current_user)):
    _begin_reference_write(session)
    p = session.get(Person, person_id)
    if not p:
        raise HTTPException(404, "Person not found")
    if len(group_ids(session, [person_id])) > 1:
        # Deleting one side would silently change who the other answers as
        # (a hidden name could reappear, a decline could be lost).
        raise HTTPException(409, "This person is linked to another record. Separate them in Reports first.")
    for pair in session.exec(select(PersonNotSame).where(or_(PersonNotSame.a_id == person_id, PersonNotSame.b_id == person_id))).all():
        session.delete(pair)
    session.exec(select(FaceDetection).where(FaceDetection.person_id == person_id))
    for a in session.exec(select(Attendance).where(Attendance.person_id == person_id)).all():
        session.delete(a)
    from app.services import identity_candidate_service
    identity_candidate_service.forget_person(session, person_id)
    reference_paths = _delete_references(session, person_id)
    session.delete(p)
    session.commit()
    apply_index_change(session, lambda: recognition_index.remove(person_id), what="delete participant")
    for path in reference_paths:
        storage_service.storage_abs_path(path).unlink(missing_ok=True)
    return {"deleted": True}


def _begin_reference_write(session: Session) -> None:
    """Serialize reference uploads with participant deletion in SQLite."""
    session.rollback()  # End the read transaction from authentication.
    session.execute(text("BEGIN IMMEDIATE"))


def _delete_references(session: Session, person_id: str | None = None) -> list[str]:
    alerts = select(EnrollmentDuplicate)
    references = select(PersonFaceReference)
    if person_id is not None:
        alerts = alerts.where(or_(EnrollmentDuplicate.person_id == person_id, EnrollmentDuplicate.matched_id == person_id))
        references = references.where(PersonFaceReference.person_id == person_id)
    for alert in session.exec(alerts).all():
        session.delete(alert)
    rows = session.exec(references).all()
    for ref in rows:
        session.delete(ref)
    return [ref.image_path for ref in rows]
