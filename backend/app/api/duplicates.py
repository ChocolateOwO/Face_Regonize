"""Admin review of look-alike records: same person, different people, undo."""
from __future__ import annotations

import secrets
from datetime import timezone

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.security import HTTPAuthorizationCredentials
from pydantic import BaseModel, Field
from sqlmodel import Session, select

from app import config
from app.auth.deps import bearer_scheme, get_current_user, require_admin
from app.database.db import get_session
from app.face_recognition.index import recognition_index
from app.models.models import EnrollmentDuplicate, Person, PersonFaceReference, User
from app.services import person_links, settings_cache
from app.services.consent_mask import declined_ids

router = APIRouter(prefix="/api/duplicates", tags=["duplicates"])


class PairBody(BaseModel):
    keep_id: str
    other_id: str


class MergeBody(BaseModel):
    keep_id: str
    other_ids: list[str] = Field(min_length=1, max_length=50)


class OneBody(BaseModel):
    person_id: str


class SheetDelivery(BaseModel):
    ids: list[str] = Field(min_length=1, max_length=20)


def _require_sheet_delivery(
    request: Request,
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer_scheme),
    session: Session = Depends(get_session),
) -> None:
    token = config.FACE_DUPLICATE_RELAY_TOKEN
    if (credentials is not None and 32 <= len(token) <= 128 and secrets.compare_digest(
            credentials.credentials.encode("utf-8"), token.encode("utf-8"))):
        return
    require_admin(get_current_user(request, credentials, session))


def _require(session: Session, *person_ids: str) -> None:
    if len(set(person_ids)) != len(person_ids):
        raise HTTPException(422, "Pick two different records.")
    if any(session.get(Person, p) is None for p in person_ids):
        raise HTTPException(404, "Person not found")


def _reload(session: Session) -> None:
    recognition_index.set_links(person_links.links(session))


@router.get("")
def review_list(session: Session = Depends(get_session), user: User = Depends(require_admin)):
    pairs = person_links.undecided_pairs(session, settings_cache.get_threshold())
    links = person_links.links(session)
    different = person_links.distinct_groups(session, links)
    enrollment_pairs = []
    seen = set()

    def group_pair(a: str, b: str) -> tuple[str, str]:
        return tuple(sorted((links.get(a, a), links.get(b, b))))

    alerts = session.exec(select(EnrollmentDuplicate).order_by(EnrollmentDuplicate.created_at.desc())).all()
    for alert in alerts:
        group = group_pair(alert.person_id, alert.matched_id)
        if group[0] == group[1] or group in different or group in seen:
            continue
        seen.add(group)
        enrollment_pairs.append(alert)
        if len(enrollment_pairs) == person_links.MAX_PAIRS:
            break
    reference_ids = [alert.reference_id for alert in enrollment_pairs if alert.reference_id is not None]
    references = {ref.id: ref.image_path for ref in session.exec(
        select(PersonFaceReference).where(PersonFaceReference.id.in_(reference_ids))).all()} if reference_ids else {}
    ids = {i for a, b, _, _ in pairs for i in (a, b)} | set(links) | set(links.values())
    ids.update(i for alert in enrollment_pairs for i in (alert.person_id, alert.matched_id))
    people = {p.id: p for p in session.exec(select(Person).where(Person.id.in_(ids))).all()} if ids else {}
    declined = declined_ids(session, ids)

    def card(person_id: str) -> dict:
        p = people[person_id]
        return {"id": p.id, "participant_id": p.participant_id, "name": f"{p.first_name} {p.last_name}".strip(),
                "image_path": p.image_path, "updated_at": p.updated_at, "declined": p.id in declined}

    groups: dict[str, list[str]] = {}
    for member, primary in links.items():
        groups.setdefault(primary, []).append(member)
    review = []
    for alert in enrollment_pairs:
        if alert.person_id in people and alert.matched_id in people:
            matched = card(alert.matched_id)
            matched["image_path"] = references.get(alert.reference_id, matched["image_path"])
            review.append({"a": card(alert.person_id), "b": matched, "score": round(alert.score, 2),
                           "reasons": ["face"], "enrollment": True})
    for a, b, score, reasons in pairs:
        group = group_pair(a, b)
        if group not in seen:
            seen.add(group)
            review.append({"a": card(a), "b": card(b), "score": round(score, 2), "reasons": reasons})
    return {
        "pairs": review[:person_links.MAX_PAIRS],
        "groups": [{"primary": card(primary), "members": [card(m) for m in members if m in people]}
                   for primary, members in groups.items() if primary in people],
    }


@router.get("/sheet-alerts", dependencies=[Depends(_require_sheet_delivery)])
def pending_sheet_alerts(session: Session = Depends(get_session)):
    rows = session.exec(select(EnrollmentDuplicate).where(EnrollmentDuplicate.sheet_delivered.is_(False))
                        .order_by(EnrollmentDuplicate.created_at, EnrollmentDuplicate.id).limit(20)).all()
    return [{"id": row.id, "created_at": row.created_at.replace(tzinfo=timezone.utc).isoformat()} for row in rows]


@router.post("/sheet-alerts/delivered", dependencies=[Depends(_require_sheet_delivery)])
def mark_sheet_delivered(body: SheetDelivery, session: Session = Depends(get_session)):
    rows = session.exec(select(EnrollmentDuplicate).where(EnrollmentDuplicate.id.in_(body.ids),
                                                          EnrollmentDuplicate.sheet_delivered.is_(False))).all()
    for row in rows:
        row.sheet_delivered = True
    session.commit()
    return {"ok": True}


@router.post("/same")
def mark_same(body: MergeBody, session: Session = Depends(get_session), user: User = Depends(require_admin)):
    _require(session, body.keep_id, *body.other_ids)
    person_links.same_person(session, body.keep_id, body.other_ids, user.id)
    _reload(session)
    return {"ok": True}


@router.post("/different")
def mark_different(body: PairBody, session: Session = Depends(get_session), user: User = Depends(require_admin)):
    _require(session, body.keep_id, body.other_id)
    person_links.different_people(session, body.keep_id, body.other_id, user.id)
    return {"ok": True}


@router.post("/separate")
def separate(body: OneBody, session: Session = Depends(get_session), user: User = Depends(require_admin)):
    person_links.unlink(session, body.person_id)
    _reload(session)
    return {"ok": True}
