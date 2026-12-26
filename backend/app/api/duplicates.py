"""Admin review of look-alike records: same person, different people, undo."""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlmodel import Session, select

from app.auth.deps import get_current_user
from app.database.db import get_session
from app.face_recognition.index import recognition_index
from app.models.models import Person, User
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


def _require(session: Session, *person_ids: str) -> None:
    if len(set(person_ids)) != len(person_ids):
        raise HTTPException(422, "Pick two different records.")
    if any(session.get(Person, p) is None for p in person_ids):
        raise HTTPException(404, "Person not found")


def _reload(session: Session) -> None:
    recognition_index.set_links(person_links.links(session))


@router.get("")
def review_list(session: Session = Depends(get_session), user: User = Depends(get_current_user)):
    pairs = person_links.undecided_pairs(session, settings_cache.get_threshold())
    links = person_links.links(session)
    ids = {i for a, b, _, _ in pairs for i in (a, b)} | set(links) | set(links.values())
    people = {p.id: p for p in session.exec(select(Person).where(Person.id.in_(ids))).all()} if ids else {}
    declined = declined_ids(session, ids)

    def card(person_id: str) -> dict:
        p = people[person_id]
        return {"id": p.id, "participant_id": p.participant_id, "name": f"{p.first_name} {p.last_name}".strip(),
                "image_path": p.image_path, "updated_at": p.updated_at, "declined": p.id in declined}

    groups: dict[str, list[str]] = {}
    for member, primary in links.items():
        groups.setdefault(primary, []).append(member)
    return {
        "pairs": [{"a": card(a), "b": card(b), "score": round(score, 2), "reasons": reasons}
                  for a, b, score, reasons in pairs],
        "groups": [{"primary": card(primary), "members": [card(m) for m in members if m in people]}
                   for primary, members in groups.items() if primary in people],
    }


@router.post("/same")
def mark_same(body: MergeBody, session: Session = Depends(get_session), user: User = Depends(get_current_user)):
    _require(session, body.keep_id, *body.other_ids)
    person_links.same_person(session, body.keep_id, body.other_ids, user.id)
    _reload(session)
    return {"ok": True}


@router.post("/different")
def mark_different(body: PairBody, session: Session = Depends(get_session), user: User = Depends(get_current_user)):
    _require(session, body.keep_id, body.other_id)
    person_links.different_people(session, body.keep_id, body.other_id, user.id)
    return {"ok": True}


@router.post("/separate")
def separate(body: OneBody, session: Session = Depends(get_session), user: User = Depends(get_current_user)):
    person_links.unlink(session, body.person_id)
    _reload(session)
    return {"ok": True}
