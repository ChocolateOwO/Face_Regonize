"""Whose face is blurred in anything published or broadcast.

Two separate answers can end in a blur: "do not publish my pictures"
(no_publish - still recognized and counted) and "do not recognize my face"
(declined). A face that might be one of those people is blurred too.
"""
from __future__ import annotations

from sqlalchemy import inspect
from sqlmodel import Session, select

from app.models.models import ConsentRecord

BLURRED_CHOICES = ("declined", "no_publish")
CHOICES = ("consented", *BLURRED_CHOICES)
UNSURE = "unsure"          # nobody was matched, but it may be one of those people
UNSURE_MARGIN = 0.10       # how far under the match threshold still counts as "may be"


def blurred_people(session: Session) -> set[str]:
    """Everyone whose latest answer means their face is blurred."""
    if not inspect(session.connection()).has_table("consentrecord"):
        return set()       # a store with no answers yet has nobody to blur
    latest = {}
    for person_id, choice in session.exec(select(ConsentRecord.person_id, ConsentRecord.choice)
                                          .order_by(ConsentRecord.recorded_at)).all():
        latest[person_id] = choice
    return {p for p, c in latest.items() if c in BLURRED_CHOICES}


def face_blurred(person_id: str | None, status: str) -> bool:
    return status == UNSURE or (bool(person_id) and status in BLURRED_CHOICES)


def may_be(index, embeddings, people: set[str], threshold: float) -> list[bool]:
    """Per face: could it be one of `people`?"""
    if not people or len(embeddings) == 0:
        return [False] * len(embeddings)
    return index.near(embeddings, people, threshold - UNSURE_MARGIN)
