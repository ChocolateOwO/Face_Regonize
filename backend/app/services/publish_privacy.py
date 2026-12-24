"""Whose face is blurred in anything published or broadcast.

Two separate answers can end in a blur: "do not publish my pictures"
(no_publish - still recognized and counted) and "do not recognize my face"
(declined). A face that might be one of those people is blurred too.
"""
from __future__ import annotations

import numpy as np
from sqlalchemy import inspect
from sqlmodel import Session, select

from app.models.models import ConsentRecord, Visitor, VisitorSample

BLURRED_CHOICES = ("declined", "no_publish")
CHOICES = ("consented", *BLURRED_CHOICES)
UNSURE = "unsure"          # nobody was matched, but it may be one of those people
UNSURE_MARGIN = 0.10       # how far under the match threshold still counts as "may be"


class Blurred(set):
    """Person ids to blur, plus the pictures of unregistered visitors who said no."""

    faces: np.ndarray | None = None  # unit embeddings, one per row

    def __bool__(self) -> bool:
        return len(self) > 0 or self.faces is not None


def _guest_faces(session: Session) -> np.ndarray | None:
    """A linked visitor is left out: their answer is the person's by then."""
    if not inspect(session.connection()).has_table("visitorsample"):
        return None
    blobs = session.exec(select(VisitorSample.embedding)
                         .join(Visitor, Visitor.id == VisitorSample.visitor_id)
                         .where(Visitor.publish == "no_publish", Visitor.person_id.is_(None))).all()
    if not blobs:
        return None
    rows = np.stack([np.frombuffer(b, dtype=np.float32) for b in blobs])
    norm = np.linalg.norm(rows, axis=1, keepdims=True)
    return rows / np.where(norm == 0, 1, norm)


def blurred_people(session: Session) -> Blurred:
    """Everyone whose latest answer means their face is blurred."""
    if not inspect(session.connection()).has_table("consentrecord"):
        return Blurred()   # a store with no answers yet has nobody to blur
    latest = {}
    for person_id, choice in session.exec(select(ConsentRecord.person_id, ConsentRecord.choice)
                                          .order_by(ConsentRecord.recorded_at)).all():
        latest[person_id] = choice
    out = Blurred(p for p, c in latest.items() if c in BLURRED_CHOICES)
    out.faces = _guest_faces(session)
    return out


def face_blurred(person_id: str | None, status: str) -> bool:
    return status == UNSURE or (bool(person_id) and status in BLURRED_CHOICES)


def may_be(index, embeddings, people: set[str], threshold: float) -> list[bool]:
    """Per face: could it be one of `people`?"""
    if not people or len(embeddings) == 0:
        return [False] * len(embeddings)
    floor = threshold - UNSURE_MARGIN
    near = index.near(embeddings, people, floor) if len(people) else [False] * len(embeddings)
    guests = getattr(people, "faces", None)
    if guests is None:
        return near
    best = (np.asarray(embeddings, dtype=np.float32) @ guests.T).max(axis=1)
    return [bool(a or b >= floor) for a, b in zip(near, best)]
