"""Admin decisions about look-alike records: "same person" links, "different
people" pairs, and the list of pairs still waiting for a decision."""
from __future__ import annotations

from typing import Iterable

import numpy as np
from sqlmodel import Session, select

from app.models.models import EnrollmentDuplicate, Person, PersonFaceReference, PersonLink, PersonNotSame

MAX_PAIRS = 100


def record_enrollment_duplicate(session: Session, person: Person, threshold: float) -> None:
    """Compare within the enrollment write transaction so concurrent signups see the earlier insert."""
    primary = session.exec(select(Person.id, Person.embedding).where(Person.id != person.id)).all()
    references = session.exec(select(PersonFaceReference)).all()
    candidates = [(pid, None, embedding) for pid, embedding in primary]
    candidates.extend((ref.person_id, ref.id, ref.embedding) for ref in references)
    if not candidates:
        return
    matrix = np.stack([np.frombuffer(embedding, dtype=np.float32) for _, _, embedding in candidates])
    scores = matrix @ np.frombuffer(person.embedding, dtype=np.float32)
    best = int(np.argmax(scores))
    if scores[best] >= threshold:
        matched_id, reference_id, _ = candidates[best]
        session.add(EnrollmentDuplicate(person_id=person.id, matched_id=matched_id,
                                        reference_id=reference_id, score=float(scores[best])))


def distinct_groups(session: Session, table: dict[str, str]) -> set[tuple[str, str]]:
    return {tuple(sorted((table.get(a, a), table.get(b, b))))
            for a, b in session.exec(select(PersonNotSame.a_id, PersonNotSame.b_id)).all()}


def links(session: Session) -> dict[str, str]:
    """{member person_id: primary person_id}."""
    return dict(session.exec(select(PersonLink.person_id, PersonLink.primary_id)).all())


def group_ids(session: Session, person_ids: Iterable[str]) -> set[str]:
    """The given ids plus every record linked to any of them."""
    ids = {p for p in person_ids if p}
    if not ids:
        return set()
    table = links(session)
    primaries = {table.get(p, p) for p in ids}
    return ids | primaries | {member for member, primary in table.items() if primary in primaries}


def same_person(session: Session, keep_id: str, other_ids: list[str], user_id: str | None) -> None:
    """All these records (and anything already linked to them) answer as
    keep_id. Also used to switch which name a group shows."""
    members = group_ids(session, [keep_id, *other_ids])
    for row in session.exec(select(PersonLink).where(PersonLink.person_id.in_(members))).all():
        session.delete(row)
    session.flush()
    for member in members - {keep_id}:
        session.add(PersonLink(person_id=member, primary_id=keep_id, created_by=user_id))
    session.commit()


def unlink(session: Session, person_id: str) -> None:
    """Take one record out of its group; taking out the primary ends the group."""
    for row in session.exec(select(PersonLink).where(
            (PersonLink.person_id == person_id) | (PersonLink.primary_id == person_id))).all():
        session.delete(row)
    session.commit()


def different_people(session: Session, first_id: str, second_id: str, user_id: str | None) -> None:
    a_id, b_id = sorted([first_id, second_id])
    if not session.get(PersonNotSame, (a_id, b_id)):
        session.add(PersonNotSame(a_id=a_id, b_id=b_id, created_by=user_id))
        session.commit()


def undecided_pairs(session: Session, threshold: float) -> list[tuple[str, str, float, list[str]]]:
    """(a, b, face similarity, reasons) for records worth a look: faces the
    scanner would accept as each other, the same full name, or the same email.
    Linked pairs and pairs marked different are left out. Face matches first."""
    rows = session.exec(select(Person.id, Person.embedding, Person.first_name, Person.last_name, Person.email)
                        .order_by(Person.created_at, Person.id)).all()
    if len(rows) < 2:
        return []
    ids = [r[0] for r in rows]
    matrix = np.stack([np.frombuffer(r[1], dtype=np.float32) for r in rows])
    sims = matrix @ matrix.T
    found: dict[tuple[int, int], list[str]] = {}
    for i, j in zip(*np.nonzero(np.triu(sims >= threshold, k=1))):
        found[(int(i), int(j))] = ["face"]
    for reason, keys in (("name", [" ".join(f"{r[2]} {r[3]}".split()).casefold() for r in rows]),
                         ("email", [(r[4] or "").strip().casefold() for r in rows])):
        seen: dict[str, list[int]] = {}
        for j, key in enumerate(keys):
            if not key:
                continue
            for i in seen.setdefault(key, []):
                found.setdefault((i, j), []).append(reason)
            seen[key].append(j)
    table = links(session)
    different = distinct_groups(session, table)
    pairs = []
    for (i, j), reasons in found.items():
        a, b = ids[i], ids[j]
        group_a, group_b = table.get(a, a), table.get(b, b)
        if group_a == group_b or tuple(sorted((group_a, group_b))) in different:
            continue
        pairs.append((a, b, float(sims[i, j]), reasons))
    pairs.sort(key=lambda p: ("face" not in p[3], -p[2]))
    return pairs[:MAX_PAIRS]
