"""Who has declined consent, and how an answer hides them from other programs."""
from __future__ import annotations

from typing import Iterable

from sqlmodel import Session, select

from app.models.models import ConsentRecord, Person
from app.services.person_links import group_ids


def declined_ids(session: Session, person_ids: Iterable[str] | None = None) -> set[str]:
    """Person ids whose LATEST consent choice is "declined" (all of them when
    person_ids is None). Records linked as the same person share a decline."""
    stmt = select(ConsentRecord.person_id, ConsentRecord.choice).order_by(ConsentRecord.recorded_at.asc())
    if person_ids is not None:
        ids = {p for p in person_ids if p}
        if not ids:
            return set()
        ids = group_ids(session, ids)
        stmt = stmt.where(ConsentRecord.person_id.in_(ids))
    latest = dict(session.exec(stmt).all())  # ascending order: the last write wins
    declined = {person_id for person_id, choice in latest.items() if choice == "declined"}
    return group_ids(session, declined)


def declined_participant_ids(session: Session) -> set[str]:
    """The same people by participant_id (the live feed and presence carry that)."""
    ids = declined_ids(session)
    if not ids:
        return set()
    return set(session.exec(select(Person.participant_id).where(Person.id.in_(ids))).all())
