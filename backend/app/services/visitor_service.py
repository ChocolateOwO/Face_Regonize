"""Codenames for every face the live cameras see: a few best pictures each,
visits per camera zone, a reversible link to a registered Person, and reward
limits. Off until `enabled` is set. A participant whose latest consent choice
is "declined" gets no pictures and no visit history.

Pictures are filed by consent group:
  storage/visitors/registered/<participant id_name>/  linked to a registration
  storage/visitors/codename/<codename>/               no registration data

Threshold measurements: docs/VISITOR_CODENAMES.md.
"""
from __future__ import annotations

import json
import logging
import re
import secrets
import shutil
import threading
from collections import Counter, deque
from datetime import date, datetime, timedelta
from weakref import WeakKeyDictionary

import cv2
import numpy as np
from sqlmodel import Session, func, select

from app.config import STORAGE_PATH
from app.services import publish_privacy
from app.models.models import (Attendance, ConsentRecord, Person, RewardClaim, Setting,
                               PointPlay, Visitor, VisitorSample, VisitorVisit, ZonePass)

logger = logging.getLogger(__name__)

SETTING_KEY = "visitor_settings"
DEFAULTS = {
    "enabled": False,
    "match_threshold": 0.45,   # same person
    "learn_threshold": 0.55,   # sure enough to keep another picture, or to link
    "new_threshold": 0.35,     # below this it is somebody new; between = unsure, skipped
    "link_margin": 0.10,       # best registration must beat the second best by this
    "link_frames": 5,          # clear frames that must agree before a name is attached
    "new_frames": 3,           # clear frames of an unknown face before it gets a codename
    "min_face_px": 80,
    "min_det_score": 0.65,
    "max_samples": 10,
    "present_seconds": 60,
    "rejoin_seconds": 300,
    "snapshot_seconds": 1800,
    "retention_days": 0, "declined_retention_days": 0,  # days; 0 = never delete
    "show_names": True,        # off = show codenames instead of registered names
    "zones": {},               # camera id -> zone name; unlisted = its own zone
    "reward_policy": "warn",   # allow | warn | block
    "reward_limit": 1,
}
REWARD_POLICIES = ("allow", "warn", "block")

_WORDS_A = ("Amber", "Blue", "Coral", "Green", "Indigo", "Ivory", "Jade", "Lime",
            "Mint", "Navy", "Olive", "Peach", "Ruby", "Silver", "Teal", "Violet")
_WORDS_B = ("Otter", "Tiger", "Panda", "Falcon", "Dolphin", "Koala", "Lynx", "Heron",
            "Gecko", "Bison", "Raven", "Seal", "Fox", "Ibis", "Yak", "Orca")

_lock = threading.RLock()
# visitor_id -> the registration each recent clear frame pointed at ("" = none clearly).
# In memory: a restart only means collecting the frames again.
_votes: dict[str, deque] = {}
AGREE = 0.7  # share of those frames that must name the same person

# Unknown faces waiting for enough frames: [embedding, last seen, frames]. One blurred
# or turned frame never comes back, so it never becomes a second codename.
_pending: list[list] = []
PENDING_SECONDS = 15
EARLY_SAMPLES = 5  # keep learning at once until a new codename has this many pictures
NEW_ANGLE = 0.75  # a sure match scoring under this is a view worth keeping

# Where each codename's face was last, so a head that turns away keeps its
# codename: (camera, visitor_id) -> (bbox, last seen). In memory only.
_tracks: dict[tuple[str, str], tuple] = {}
# (place, visitor) -> the latest look at them, for choosing who is playing
_live: dict[tuple[str, str], tuple] = {}
LIVE_KEEP_SECONDS = 30
TRACK_SECONDS = 3
TRACK_OVERLAP = 0.3


def is_frontal(kps, bbox) -> bool:
    """True when the face looks at the camera. A side view gives an embedding
    that matches nobody, not even its owner, so it must never start a codename
    or be kept as a picture of one. No landmarks = cannot tell = True."""
    if kps is None:
        return True
    left, right, nose, m1, m2 = np.asarray(kps, dtype=float)
    eyes = right - left
    width = float(np.linalg.norm(eyes))
    height = bbox[3] - bbox[1]
    if not height or width < 0.22 * height:
        return False  # both eyes nearly on top of each other
    across = eyes / width
    down = np.array([-across[1], across[0]])
    mid = (left + right) / 2
    mouth = float(((m1 + m2) / 2 - mid) @ down)
    if mouth <= 0:
        return False
    sideways = float((nose - left) @ across) / width   # 0.5 = nose between the eyes
    updown = float((nose - mid) @ down) / mouth        # 0.5 = nose halfway to mouth
    return 0.25 <= sideways <= 0.75 and 0.2 <= updown <= 0.85


def _overlap(a, b) -> float:
    w = min(a[2], b[2]) - max(a[0], b[0])
    h = min(a[3], b[3]) - max(a[1], b[1])
    if w <= 0 or h <= 0:
        return 0.0
    both = w * h
    return both / ((a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - both)


def _tracked(session: Session, camera: str, bbox, now: datetime):
    """The codename whose face was in this place a moment ago, if any."""
    best, found = TRACK_OVERLAP, None
    for key, (box, seen) in list(_tracks.items()):
        if now - seen > timedelta(seconds=TRACK_SECONDS):
            del _tracks[key]
        elif key[0] == camera and _overlap(box, bbox) > best:
            best, found = _overlap(box, bbox), key[1]
    return session.get(Visitor, found) if found else None


def get_settings(session: Session) -> dict:
    row = session.get(Setting, SETTING_KEY)
    out = dict(DEFAULTS)
    if row:
        try:
            out.update({k: v for k, v in json.loads(row.value).items() if k in DEFAULTS})
        except (ValueError, AttributeError):
            logger.warning("stored visitor settings are unreadable; using defaults")
    return out


def save_settings(session: Session, changes: dict) -> dict:
    out = get_settings(session)
    for key, value in changes.items():
        if key not in DEFAULTS:
            raise ValueError(f"unknown setting: {key}")
        default = DEFAULTS[key]
        if isinstance(default, bool):
            ok = isinstance(value, bool)
        elif isinstance(default, int):
            ok = isinstance(value, int) and not isinstance(value, bool) and value >= 0
        elif isinstance(default, float):
            ok = isinstance(value, (int, float)) and 0 <= value <= 1
        elif isinstance(default, dict):
            ok = isinstance(value, dict) and all(isinstance(v, str) for v in value.values())
        else:
            ok = value in REWARD_POLICIES
        if not ok:
            raise ValueError(f"bad value for {key}")
        out[key] = value
    if not out["new_threshold"] <= out["match_threshold"] <= out["learn_threshold"]:
        raise ValueError("thresholds must be new <= match <= learn")
    row = session.get(Setting, SETTING_KEY) or Setting(key=SETTING_KEY, value="")
    row.value = json.dumps(out)
    session.add(row)
    session.commit()
    return out


def declined(session: Session, person_id: str) -> bool:
    record = session.exec(select(ConsentRecord).where(ConsentRecord.person_id == person_id)
                          .order_by(ConsentRecord.recorded_at.desc()).limit(1)).first()
    return bool(record and record.choice == "declined")


def _declined_people(session: Session) -> set[str]:
    """Everyone whose latest answer is no."""
    latest = {}
    for person_id, choice in session.exec(select(ConsentRecord.person_id, ConsentRecord.choice)
                                          .order_by(ConsentRecord.recorded_at)).all():
        latest[person_id] = choice
    return {p for p, c in latest.items() if c == "declined"}


def _hidden(session: Session) -> set[str]:
    """Visitors whose pictures are kept but not used to recognize or learn."""
    out = _declined_people(session)
    if not out:
        return set()
    return set(session.exec(select(Visitor.id).where(Visitor.person_id.in_(out))).all())


def _vec(blob: bytes) -> np.ndarray:
    return np.frombuffer(blob, dtype=np.float32)


def _unit(v: np.ndarray) -> np.ndarray:
    n = float(np.linalg.norm(v))
    return v / n if n else v


def _matrix(blobs: list[bytes]) -> np.ndarray:
    """Unit embeddings, one per row. In one pass: normalising row by row took
    most of the time once thousands of pictures were held."""
    m = np.frombuffer(b"".join(blobs), dtype=np.float32).reshape(len(blobs), -1)
    n = np.linalg.norm(m, axis=1, keepdims=True)
    return m / np.where(n == 0, 1, n)


# Reading every kept picture for every face was most of the time once thousands
# were held. Pictures are only ever added or deleted, never edited, so their
# number and newest time say whether the copy in memory is still right.
_samples: WeakKeyDictionary = WeakKeyDictionary()  # database -> (stamp, ids, rows, matrix)


def _sample_matrix(session: Session):
    stamp = tuple(session.exec(select(func.count(VisitorSample.id),
                                      func.max(VisitorSample.created_at))).one())
    database = session.get_bind()
    held = _samples.get(database)
    if not held or held[0] != stamp:
        rows = session.exec(select(VisitorSample.visitor_id, VisitorSample.embedding)).all()
        index: dict[str, int] = {}
        which = np.array([index.setdefault(v, len(index)) for v, _ in rows], dtype=np.intp)
        matrix = _matrix([blob for _, blob in rows]) if rows else None
        held = _samples[database] = (stamp, list(index), which, matrix)
    return held[1:]


def _scores(session: Session, embedding: np.ndarray) -> dict[str, float]:
    """visitor_id -> best similarity over that visitor's pictures."""
    ids, which, matrix = _sample_matrix(session)
    if not ids:
        return {}
    best = np.full(len(ids), -1.0, dtype=np.float32)
    np.maximum.at(best, which, matrix @ _unit(embedding))
    hidden = _hidden(session)
    return {i: s for i, s in zip(ids, best.tolist()) if i not in hidden}


def _people(session: Session, keep: str = "") -> tuple[list[str], np.ndarray]:
    """Every registration that may be named: (person ids, unit embeddings)."""
    out = _declined_people(session) - {keep}
    rows = [(i, e) for i, e in session.exec(select(Person.id, Person.embedding)).all()
            if e and i not in out]
    if not rows:
        return [], np.zeros((0, 512), np.float32)
    return [i for i, _ in rows], _matrix([e for _, e in rows])


def _ranked(people, embedding: np.ndarray, top: int = 2) -> list[tuple[str, float]]:
    ids, matrix = people
    if not ids:
        return []
    scores = matrix @ _unit(embedding)
    return [(ids[i], float(scores[i])) for i in np.argsort(-scores)[:top]]


def _clear(people, embedding: np.ndarray, cfg: dict) -> str:
    """The one registration this picture clearly shows, else "". Two close
    scores are nobody: one face is at most one person."""
    best = _ranked(people, embedding)
    if not best or best[0][1] < cfg["match_threshold"]:
        return ""
    if len(best) > 1 and best[0][1] - best[1][1] < cfg["link_margin"]:
        return ""
    return best[0][0]


def _agreed(votes, needed: int) -> str:
    if len(votes) < needed:
        return ""
    name, count = Counter(votes).most_common(1)[0]
    return name if count >= AGREE * len(votes) else ""


def candidates(session: Session, visitors: list[Visitor]) -> dict[str, list[tuple[str, float]]]:
    """For staff: the likeliest registrations of each codename nobody is linked to."""
    cfg = get_settings(session)
    people = _people(session)
    out: dict[str, list[tuple[str, float]]] = {}
    for v in visitors:
        if v.person_id or not people[0]:
            continue
        best: dict[str, float] = {}
        for blob in session.exec(select(VisitorSample.embedding)
                                 .where(VisitorSample.visitor_id == v.id)).all():
            for person_id, score in _ranked(people, _vec(blob)):
                best[person_id] = max(best.get(person_id, -1.0), score)
        near = sorted(best.items(), key=lambda x: -x[1])[:2]
        if near and near[0][1] >= cfg["new_threshold"]:
            out[v.id] = near
    return out


def _confirmed(embedding: np.ndarray, now: datetime, cfg) -> bool:
    """True once this unknown face has been seen in enough frames."""
    if cfg["new_frames"] <= 1:
        return True
    _pending[:] = [p for p in _pending if now - p[1] <= timedelta(seconds=PENDING_SECONDS)]
    unit = _unit(embedding)
    for i, entry in enumerate(_pending):
        if float(entry[0] @ unit) >= cfg["match_threshold"]:
            entry[0], entry[1], entry[2] = unit, now, entry[2] + 1
            if entry[2] < cfg["new_frames"]:
                return False
            del _pending[i]  # not remove(): comparing entries compares whole embeddings
            return True
    _pending.append([unit, now, 1])
    return False


def _new_codename(session: Session) -> str:
    while True:
        name = f"{secrets.choice(_WORDS_A)}-{secrets.choice(_WORDS_B)}-{secrets.randbelow(1000):03d}"
        if not session.exec(select(Visitor.id).where(Visitor.codename == name)).first():
            return name


def _folder_for(session: Session, visitor: Visitor) -> str:
    """Where this visitor's pictures belong, relative to storage/."""
    person = session.get(Person, visitor.person_id) if visitor.person_id else None
    if not person:
        return f"visitors/codename/{visitor.codename}"
    group = "declined" if person.id in publish_privacy.blurred_people(session) else "registered"
    name = f"{person.participant_id}_{person.first_name}_{person.last_name}"
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", name).strip(" ._")
    return f"visitors/{group}/{name or person.id}"


def _drop_empty(folder) -> None:
    try:
        folder.rmdir()  # refuses while anything is still in it
    except OSError:
        pass


def _carry_answer(session: Session, visitor: Visitor) -> None:
    """A "no" given before registering stays theirs, unless they answered later."""
    if not visitor.person_id or visitor.publish != "no_publish" or not visitor.publish_at:
        return
    later = session.exec(select(ConsentRecord.id).where(ConsentRecord.person_id == visitor.person_id,
                                                        ConsentRecord.recorded_at >= visitor.publish_at)
                         .limit(1)).first()
    if not later:
        session.add(ConsentRecord(person_id=visitor.person_id, choice="no_publish",
                                  source="kiosk", recorded_at=visitor.publish_at))
        session.commit()


def file_samples(session: Session, visitor: Visitor) -> None:
    """Move this visitor's pictures to the folder its registration state says.
    A picture that cannot be moved now stays where it is and is tried again."""
    _carry_answer(session, visitor)
    target = _folder_for(session, visitor)
    moved = False
    for sample in session.exec(select(VisitorSample)
                               .where(VisitorSample.visitor_id == visitor.id)).all():
        dest = f"{target}/{sample.id}.jpg"
        old = STORAGE_PATH / sample.image_path
        if not sample.image_path or sample.image_path == dest or not old.is_file():
            continue
        try:
            (STORAGE_PATH / target).mkdir(parents=True, exist_ok=True)
            old.replace(STORAGE_PATH / dest)
        except OSError:
            logger.warning("visitor picture %s could not be moved", sample.id, exc_info=True)
            continue
        sample.image_path = dest
        session.add(sample)
        _drop_empty(old.parent)
        moved = True
    if moved:
        session.commit()


def _add_sample(session, visitor, embedding, crop, quality, cfg) -> None:
    held = session.exec(select(VisitorSample).where(VisitorSample.visitor_id == visitor.id)).all()
    if any(float(_unit(_vec(s.embedding)) @ _unit(embedding)) > 0.92 for s in held):
        return  # nearly the same picture teaches nothing
    if held and len(held) >= cfg["max_samples"]:
        units = _matrix([s.embedding for s in held])
        near = units @ units.T
        np.fill_diagonal(near, -1.0)
        crowded = near.max(axis=1)
        worst = min((s for s, c in zip(held, crowded) if c >= crowded.max() - 1e-6), key=lambda s: s.quality)
        if float((units @ _unit(embedding)).max()) >= float(crowded.max()) and worst.quality >= quality:
            return
        if worst.image_path:
            (STORAGE_PATH / worst.image_path).unlink(missing_ok=True)
        session.delete(worst)
    sample = VisitorSample(visitor_id=visitor.id, embedding=embedding.astype(np.float32).tobytes(),
                           quality=quality)
    if crop is not None and crop.size:
        relative = _folder_for(session, visitor)
        folder = STORAGE_PATH / relative
        folder.mkdir(parents=True, exist_ok=True)
        ok, jpg = cv2.imencode(".jpg", crop, [cv2.IMWRITE_JPEG_QUALITY, 85])
        if ok:
            (folder / f"{sample.id}.jpg").write_bytes(jpg.tobytes())
            sample.image_path = f"{relative}/{sample.id}.jpg"
    session.add(sample)


def _touch_visit(session, visitor, camera: str, now: datetime, cfg, face_px: int = 0) -> bool:
    """Extend or open the visit. True when a fresh snapshot is due."""
    zone = cfg["zones"].get(camera, camera)
    visit = session.exec(select(VisitorVisit).where(VisitorVisit.visitor_id == visitor.id,
                                                    VisitorVisit.zone == zone)
                         .order_by(VisitorVisit.last_seen_at.desc()).limit(1)).first()
    if not visit or now - visit.last_seen_at > timedelta(seconds=cfg["rejoin_seconds"]):
        session.add(VisitorVisit(visitor_id=visitor.id, zone=zone, cameras=[camera],
                                 started_at=now, last_seen_at=now, last_snapshot_at=now, max_face_px=face_px))
        return True
    visit.last_seen_at = max(visit.last_seen_at, now)
    visit.max_face_px = max(visit.max_face_px, face_px)
    if camera not in visit.cameras:
        visit.cameras = visit.cameras + [camera]  # a new list, so the ORM notices
    due = now - visit.last_snapshot_at >= timedelta(seconds=cfg["snapshot_seconds"])
    if due:
        visit.last_snapshot_at = now
    session.add(visit)
    return due


def crop_face(image, bbox):
    x1, y1, x2, y2 = bbox
    pad_x, pad_y = (x2 - x1) * 0.25, (y2 - y1) * 0.25
    h, w = image.shape[:2]
    return image[max(0, int(y1 - pad_y)):min(h, int(y2 + pad_y)),
                 max(0, int(x1 - pad_x)):min(w, int(x2 + pad_x))]


def observe(session: Session, *, camera: str, embedding: np.ndarray, det_score: float,
            face_px: float, person_id: str | None, crop=None, now: datetime | None = None,
            still: bool = False, bbox=None, frontal: bool = True,
            keep: bool = True) -> str | None:
    """Record one face from a live camera. Returns the codename, or None."""
    cfg = get_settings(session)
    if not cfg["enabled"] or (person_id and declined(session, person_id)):
        return None
    now = now or datetime.now()
    good = face_px >= cfg["min_face_px"] and det_score >= cfg["min_det_score"]
    with _lock:
        visitor, score = None, 0.0
        people = _people(session)
        seen_as = _clear(people, embedding, cfg)
        if person_id and seen_as != person_id:
            person_id = None  # their index named somebody, but not clearly enough to act on
        if person_id:
            visitor = session.exec(select(Visitor).where(Visitor.person_id == person_id)
                                   .order_by(Visitor.created_at)).first()
            if visitor:
                score = 1.0  # already theirs, and this frame clearly shows them
        if not visitor and not frontal and bbox is not None:
            visitor = _tracked(session, camera, bbox, now)  # their head turned
        if not visitor:
            scores = _scores(session, embedding)
            if scores:
                best_id = max(scores, key=scores.get)
                score = scores[best_id]
                if score >= cfg["match_threshold"]:
                    visitor = session.get(Visitor, best_id)
            # Unsure who: keep the codename that was just here. A clear look at
            # a stranger is never given the codename of whoever stood there.
            stranger = good and frontal and score < cfg["new_threshold"]
            if not visitor and bbox is not None and not stranger:
                visitor = _tracked(session, camera, bbox, now)
            if visitor and person_id and visitor.person_id and visitor.person_id != person_id:
                visitor = None  # belongs to somebody else; do not mix two people
            if visitor and visitor.person_id and declined(session, visitor.person_id):
                return None  # they said no: nothing new is recorded or learned
            if not visitor:
                if not (good and frontal) or (not person_id and score >= cfg["new_threshold"]):
                    return None  # poor picture, or too close to somebody to call new
                if not (person_id or still) and not _confirmed(embedding, now, cfg):
                    return None  # not seen often enough yet
                visitor = Visitor(codename=_new_codename(session), created_at=now)
                score = 1.0
        # The codename answers at once; the name waits until several frames agree.
        if good and frontal and not visitor.person_id and not visitor.staff_only:
            votes = _votes.setdefault(visitor.id, deque(maxlen=2 * cfg["link_frames"]))
            votes.append(seen_as)
            agreed = _agreed(votes, cfg["link_frames"])
            if agreed:
                visitor.person_id = agreed
                _votes.pop(visitor.id, None)
        visitor.last_seen_at = now
        session.add(visitor)
        session.flush()
        due = _touch_visit(session, visitor, camera, now, cfg, int(face_px))
        held = len(session.exec(select(VisitorSample.id)
                                .where(VisitorSample.visitor_id == visitor.id)).all())
        early = held < min(EARLY_SAMPLES, cfg["max_samples"])
        if good and frontal and (not held or ((due or early or score < NEW_ANGLE) and score >= cfg["learn_threshold"])
                                 and _surely(session, visitor, embedding, cfg)):
            _add_sample(session, visitor, embedding, crop if keep else None, det_score * min(face_px, 400) / 400, cfg)
        session.commit()
        if bbox is not None and not still:
            _tracks[(camera, visitor.id)] = (tuple(bbox), now)
        if visitor.person_id:
            visitor = _fold(session, visitor.person_id) or visitor
        elif keep:
            file_samples(session, visitor)
        if not still:
            _remember(cfg["zones"].get(camera, camera), visitor.id, now, face_px, crop, embedding)
        return visitor.codename


def observe_frame(session: Session, camera: str, image, faces, matches, scale, still: bool = False,
                  keep: bool = True) -> list[dict]:
    """observe() for every face a look already detected: one {"codename"} per
    face, in the same order. Faces are never detected or embedded again."""
    out = []
    for face, match in zip(faces, matches):
        bbox = [v / scale for v in face.bbox]
        out.append({"codename": observe(
            session, camera=camera, embedding=face.embedding, det_score=face.det_score,
            face_px=bbox[2] - bbox[0], person_id=match[0], still=still, bbox=bbox, keep=keep,
            frontal=is_frontal(getattr(face, "kps", None), face.bbox),
            crop=crop_face(image, bbox))})
    return out


def _remember(zone, visitor_id, now, face_px, crop, embedding) -> None:
    for key in [k for k, f in _live.items() if (now - f[0]).total_seconds() > LIVE_KEEP_SECONDS]:
        del _live[key]
    _live[(zone, visitor_id)] = (now, face_px, None if crop is None else crop.copy(), embedding)


def live_faces(zone: str, seconds: int, now: datetime | None = None) -> list[tuple]:
    """(visitor_id, face_px, crop, embedding) seen at a place just now. Memory only."""
    since = (now or datetime.now()) - timedelta(seconds=seconds)
    with _lock:
        return [(vid, *f[1:]) for (z, vid), f in _live.items() if z == zone and f[0] >= since]


def _surely(session, visitor, embedding, cfg) -> bool:
    """A picture is only learned when it cannot be somebody else's: clearly
    closer to this codename than to any other, and not far from the
    registration photo when there is one."""
    others = [s for i, s in _scores(session, embedding).items() if i != visitor.id]
    mine = _scores(session, embedding).get(visitor.id, 0.0)
    if others and mine - max(others) < cfg["link_margin"]:
        return False
    person = session.get(Person, visitor.person_id) if visitor.person_id else None
    if person and person.embedding:
        return float(_unit(_vec(person.embedding)) @ _unit(embedding)) >= cfg["new_threshold"]
    return True


def _fold(session: Session, person_id: str) -> Visitor | None:
    """One registered person has one codename: the oldest takes in the others."""
    held = session.exec(select(Visitor).where(Visitor.person_id == person_id)
                        .order_by(Visitor.created_at)).all()
    for extra in held[1:]:
        merge(session, extra, held[0])
    if held:
        file_samples(session, held[0])
    return held[0] if held else None


def names(session: Session, codenames: list) -> dict[str, str]:
    """codename -> the registered name it is linked to. Empty while staff have
    chosen to show codenames; the link itself is not touched."""
    wanted = [c for c in codenames if c]
    if not wanted or not get_settings(session)["show_names"]:
        return {}
    rows = session.exec(select(Visitor.codename, Person.first_name, Person.last_name)
                        .join(Person, Person.id == Visitor.person_id)
                        .where(Visitor.codename.in_(wanted))).all()
    return {code: " ".join(p for p in (first, last) if p) for code, first, last in rows}


def forget_samples(session: Session, visitor: Visitor) -> int:
    with _lock:
        extra = session.exec(select(VisitorSample).where(VisitorSample.visitor_id == visitor.id)
                             .order_by(VisitorSample.created_at)).all()[1:]
        for sample in extra:
            if sample.image_path:
                (STORAGE_PATH / sample.image_path).unlink(missing_ok=True)
            session.delete(sample)
        session.commit()
    return len(extra)


def merge(session: Session, source: Visitor, into: Visitor) -> None:
    """Staff say two codenames are one person: `into` takes the pictures, visits,
    reward claims and name of `source`, which goes. Never done automatically."""
    if source.id == into.id:
        raise ValueError("choose two different codenames")
    if source.person_id and into.person_id and source.person_id != into.person_id:
        raise ValueError("they are linked to different participants; unlink the wrong one first")
    with _lock:
        for sample in session.exec(select(VisitorSample)
                                   .where(VisitorSample.visitor_id == source.id)).all():
            sample.visitor_id = into.id
            sample.created_at = datetime.now()  # so the copy in memory is read again
            session.add(sample)
        for model in (VisitorVisit, RewardClaim, ZonePass, PointPlay):
            for row in session.exec(select(model).where(model.visitor_id == source.id)).all():
                row.visitor_id = into.id
                session.add(row)
        into.person_id = into.person_id or source.person_id
        into.staff_only = into.staff_only or source.staff_only
        answers = [x for x in (into, source) if x.publish]
        if answers:  # a "no" from either wins: two codenames, one face
            kept = max(answers, key=lambda x: (x.publish == "no_publish", x.publish_at or x.created_at))
            into.publish, into.publish_at = kept.publish, kept.publish_at
        into.created_at = min(into.created_at, source.created_at)
        into.last_seen_at = max(into.last_seen_at, source.last_seen_at)
        session.add(into)
        _votes.pop(source.id, None)
        for key in [k for k in _tracks if k[1] == source.id]:
            del _tracks[key]
        session.delete(source)
        session.commit()
        file_samples(session, into)


def link_person(session: Session, person_id: str, cfg: dict | None = None) -> list[str]:
    """Give a newly registered person the history their face already has.
    Only strong matches link by themselves; unlink() takes one back."""
    cfg = cfg or get_settings(session)
    person = session.get(Person, person_id)
    if not cfg["enabled"] or not person:
        return []
    linked = []
    with _lock:
        people = _people(session, keep=person_id)  # their history is theirs either way
        for visitor_id, score in _scores(session, _vec(person.embedding)).items():
            visitor = session.get(Visitor, visitor_id)
            if score < cfg["learn_threshold"] or not visitor or visitor.person_id or visitor.staff_only:
                continue
            # every kept picture has its say, against every registration
            votes = [_clear(people, _vec(blob), cfg) for blob in session.exec(
                select(VisitorSample.embedding).where(VisitorSample.visitor_id == visitor_id)).all()]
            if _agreed(votes, 1) == person_id:
                visitor.person_id = person_id
                session.add(visitor)
                linked.append(visitor.codename)
        session.commit()
    if linked:
        kept = _fold(session, person_id)
        return [kept.codename]
    return linked


def consent_changed(session: Session, person_id: str) -> None:
    """Keep the history; move its pictures to the folder the new answer says."""
    link_person(session, person_id)
    for visitor in session.exec(select(Visitor).where(Visitor.person_id == person_id)).all():
        file_samples(session, visitor)


def claim_reward(session: Session, visitor: Visitor, reward: str) -> dict:
    cfg = get_settings(session)
    with _lock:
        ids = [visitor.id]
        if visitor.person_id:  # one person may hold several codenames
            ids = list(session.exec(select(Visitor.id).where(Visitor.person_id == visitor.person_id)).all())
        before = len(session.exec(select(RewardClaim.id).where(RewardClaim.visitor_id.in_(ids),
                                                              RewardClaim.reward == reward)).all())
        over = before >= cfg["reward_limit"]
        allowed = not (over and cfg["reward_policy"] == "block")
        if allowed:
            session.add(RewardClaim(visitor_id=visitor.id, reward=reward))
            session.commit()
    return {"allowed": allowed, "warn": over and cfg["reward_policy"] == "warn",
            "claims_before": before, "limit": cfg["reward_limit"]}


def _delete_visitor(session: Session, visitor: Visitor) -> None:
    _votes.pop(visitor.id, None)
    for sample in session.exec(select(VisitorSample)
                               .where(VisitorSample.visitor_id == visitor.id)).all():
        if sample.image_path:
            picture = STORAGE_PATH / sample.image_path
            picture.unlink(missing_ok=True)
            _drop_empty(picture.parent)
    for model in (VisitorSample, VisitorVisit, RewardClaim, ZonePass, PointPlay):
        for row in session.exec(select(model).where(model.visitor_id == visitor.id)).all():
            session.delete(row)
    session.delete(visitor)
    shutil.rmtree(STORAGE_PATH / "visitors" / visitor.id, ignore_errors=True)  # older layout


def forget_person(session: Session, person_id: str) -> None:
    """Deleting a participant deletes what the cameras learned about them."""
    for visitor in session.exec(select(Visitor).where(Visitor.person_id == person_id)).all():
        _delete_visitor(session, visitor)
    for row in session.exec(select(ZonePass).where(ZonePass.person_id == person_id)).all():
        session.delete(row)  # passes seen while codenames were off


def purge(session: Session, now: datetime | None = None) -> int:
    """Delete unregistered visitors not seen for retention_days, and the face
    pictures of people who said no declined_retention_days ago (0 = never)."""
    cfg = get_settings(session)
    _purge_declined(session, cfg["declined_retention_days"], now or datetime.now())
    days = cfg["retention_days"]
    if not days:
        return 0
    cutoff = (now or datetime.now()) - timedelta(days=days)
    with _lock:
        old = session.exec(select(Visitor).where(Visitor.person_id.is_(None),
                                                 Visitor.last_seen_at < cutoff)).all()
        for visitor in old:
            _delete_visitor(session, visitor)
        session.commit()
    return len(old)


def _purge_declined(session: Session, days: int, now: datetime) -> None:
    """Only the face pictures go; the visits stay."""
    if not days:
        return
    answered = {}
    for person_id, choice, at in session.exec(select(
            ConsentRecord.person_id, ConsentRecord.choice, ConsentRecord.recorded_at)
            .order_by(ConsentRecord.recorded_at)).all():
        if choice != "declined":
            answered.pop(person_id, None)
        else:
            answered.setdefault(person_id, at)  # the first no of the current run
    old = [p for p, at in answered.items() if at < now - timedelta(days=days)]
    if not old:
        return
    with _lock:
        ids = select(Visitor.id).where(Visitor.person_id.in_(old))
        for sample in session.exec(select(VisitorSample).where(VisitorSample.visitor_id.in_(ids))).all():
            if sample.image_path:
                picture = STORAGE_PATH / sample.image_path
                picture.unlink(missing_ok=True)
                _drop_empty(picture.parent)
            session.delete(sample)
        session.commit()


def counts(session: Session, since: date, until: date, zone: str | None = None) -> dict:
    """Different people seen from `since` to `until` (both included).

    A registered person counts once however many codenames or visits they have.
    Declined people are not tracked by the cameras, so they are counted apart
    and only roughly (from check-ins and visits made before they said no)."""
    start = datetime.combine(since, datetime.min.time())
    end = datetime.combine(until, datetime.min.time()) + timedelta(days=1)
    stmt = (select(Visitor.id, Visitor.person_id)
            .join(VisitorVisit, VisitorVisit.visitor_id == Visitor.id)
            .where(VisitorVisit.last_seen_at >= start, VisitorVisit.started_at < end))
    if zone:
        stmt = stmt.where(VisitorVisit.zone == zone)
    seen = set(session.exec(stmt).all())
    declined_ids = _declined_people(session)
    people = {person for _, person in seen if person}
    unnamed = sum(1 for _, person in seen if not person)
    refused = people & declined_ids
    if not zone:  # a check-in has no zone
        refused |= declined_ids & set(session.exec(
            select(Attendance.person_id)
            .where(Attendance.detected_at >= start, Attendance.detected_at < end)).all())
    registered = len(people - declined_ids)
    return {"since": since.isoformat(), "until": until.isoformat(), "zone": zone,
            "registered": registered, "codename_only": unnamed,
            "total": registered + unnamed, "declined_approx": len(refused)}
