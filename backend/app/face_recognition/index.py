"""In-memory recognition index: registered embeddings kept as one NumPy matrix
so the hot recognition path never touches the database.

Rebuilt from the DB once at startup, then kept in sync incrementally via
upsert()/remove() whenever a Person is created/updated/deleted (People API,
bulk import) — no restart required. Thread-safe: FastAPI runs endpoint code
in a threadpool for sync def handlers, so concurrent requests are possible.

version() exists for distributed recognition nodes (see api/nodes.py): a
Windows Local Agent keeps its OWN copy of this index and needs a cheap way to
ask "is mine still current?" without re-downloading every embedding on every
heartbeat. It is a plain incrementing counter, bumped on every mutation -
not a hash of the contents - because nothing here needs to detect two
different states landing on the same number, only "has anything changed
since I last asked."
"""
from __future__ import annotations

import threading
from typing import Iterable, NamedTuple

import numpy as np


class MatchResult(NamedTuple):
    person_id: str | None
    first_name: str | None
    full_name: str | None
    participant_id: str | None
    score: float


class RecognitionIndex:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._ids: list[str] = []
        self._first_names: list[str] = []
        self._full_names: list[str] = []
        self._participant_ids: list[str] = []
        self._matrix: np.ndarray = np.zeros((0, 512), dtype=np.float32)
        self._version: int = 0
        # {member person_id: primary person_id}, set by an admin ("same person").
        self._links: dict[str, str] = {}

    def rebuild(self, people: Iterable, references: Iterable = (), *,
                links: dict[str, str] | None = None) -> None:
        people = list(people)
        owners = {p.id: p for p in people}
        embeddings = [p.embedding for p in people]
        for reference in references:
            if reference.person_id in owners:
                people.append(owners[reference.person_id])
                embeddings.append(reference.embedding)
        with self._lock:
            self._ids = [p.id for p in people]
            self._first_names = [p.first_name for p in people]
            self._full_names = [f"{p.first_name} {p.last_name}".strip() for p in people]
            self._participant_ids = [p.participant_id for p in people]
            if people:
                self._matrix = np.stack([np.frombuffer(embedding, dtype=np.float32) for embedding in embeddings])
            else:
                self._matrix = np.zeros((0, 512), dtype=np.float32)
            if links is not None:
                self._links = dict(links)
            self._version += 1

    # Copy-on-write (2026-10-20): upsert/remove build NEW lists and a new
    # matrix and swap them in under the lock. match_batch() takes references
    # under the lock and then works outside it; when writers used to mutate
    # those same lists in place, a delete landing mid-match could shift the ids
    # against the matrix rows it had already read, naming the wrong person.
    # Writes are rare (enrollment, import, delete); reads are every frame.
    def upsert(self, person, *, reference=None) -> None:
        embedding = person.embedding if reference is None else reference.embedding
        emb = np.frombuffer(embedding, dtype=np.float32).reshape(1, -1)
        full_name = f"{person.first_name} {person.last_name}".strip()
        with self._lock:
            if reference is not None and person.id not in self._ids:
                return  # A late update must not put a deleted participant back.
            ids, firsts = list(self._ids), list(self._first_names)
            fulls, participant_ids = list(self._full_names), list(self._participant_ids)
            if reference is None and person.id in ids:
                for i, person_id in enumerate(ids):
                    if person_id == person.id:
                        firsts[i], fulls[i], participant_ids[i] = person.first_name, full_name, person.participant_id
                matrix = self._matrix.copy()
                matrix[ids.index(person.id)] = emb[0]
            else:
                ids.append(person.id)
                firsts.append(person.first_name)
                fulls.append(full_name)
                participant_ids.append(person.participant_id)
                # vstack returns a fresh writable array; frombuffer's view is
                # read-only, so the empty-index case needs its own copy.
                matrix = np.vstack([self._matrix, emb]) if self._matrix.shape[0] else emb.copy()
            self._ids, self._first_names, self._full_names, self._participant_ids = ids, firsts, fulls, participant_ids
            self._matrix = matrix
            self._version += 1

    def remove(self, person_id: str) -> None:
        with self._lock:
            if person_id in self._ids:
                indices = [i for i, owner in enumerate(self._ids) if owner != person_id]
                self._ids = [self._ids[i] for i in indices]
                self._first_names = [self._first_names[i] for i in indices]
                self._participant_ids = [self._participant_ids[i] for i in indices]
                self._full_names = [self._full_names[i] for i in indices]
                self._matrix = self._matrix[indices]
                self._version += 1

    def set_links(self, links: dict[str, str]) -> None:
        with self._lock:
            self._links = dict(links)
            self._version += 1

    def version(self) -> int:
        with self._lock:
            return self._version

    def snapshot(self) -> list[dict]:
        """Everything a distributed node needs to build its OWN local index:
        participant_id, a display name, and the raw embedding as a plain list
        of floats (JSON-serializable). Never returns image paths, emails, or
        anything else Person carries - a node's cache is deliberately narrower
        than the database (see api/nodes.py's recognition-index endpoint)."""
        with self._lock:
            row_of = {pid: i for i, pid in enumerate(self._ids)}
            out = []
            for i, person_id in enumerate(self._ids):
                shown = row_of.get(self._links.get(person_id), i)
                out.append({
                    "participant_id": self._participant_ids[shown],
                    "name": self._full_names[shown] or self._first_names[shown] or "",
                    "embedding": self._matrix[i].tolist(),
                })
            return out

    def match_batch(self, embeddings: np.ndarray, threshold: float) -> list[MatchResult]:
        """embeddings: (K, 512) L2-normalized rows, one per detected face.
        Returns one MatchResult per row — person_id is None when the best
        score is below threshold. A single matrix multiply compares every
        face against every registered person at once (vectorized batch
        comparison), so this scales to hundreds of participants cheaply
        regardless of how many faces (K) are in the frame.
        """
        with self._lock:
            ids, firsts, fulls, participant_ids, matrix = (
                self._ids, self._first_names, self._full_names, self._participant_ids, self._matrix
            )
            links = self._links

        if matrix.shape[0] == 0 or embeddings.shape[0] == 0:
            return [MatchResult(None, None, None, None, -1.0) for _ in range(embeddings.shape[0])]

        sims = embeddings @ matrix.T  # (K, N)
        results = []
        for row in sims:
            best_i = int(np.argmax(row))
            best_score = float(row[best_i])
            if best_score >= threshold:
                primary = links.get(ids[best_i])
                if primary in ids:  # linked records answer as the primary
                    best_i = ids.index(primary)
                results.append(MatchResult(ids[best_i], firsts[best_i], fulls[best_i], participant_ids[best_i], best_score))
            else:
                results.append(MatchResult(None, None, None, None, best_score))
        return results

    def size(self) -> int:
        return len(set(self._ids))


recognition_index = RecognitionIndex()
