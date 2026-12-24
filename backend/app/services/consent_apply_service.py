"""A changed consent answer, applied to what was already kept.

Camera face pictures move between storage/visitors/registered and
storage/visitors/declined, and published event photos are rendered again from
their ORIGINAL. Blurring a face someone declined always happens at once.
Removing a blur happens only when staff record the answer (``unmask``)."""
from __future__ import annotations

import logging

from sqlmodel import Session, select

from app.config import PHOTO_BATCHES_DIR, STORAGE_PATH
from app.models.models import PhotoBatch, PhotoBatchFace, PhotoBatchPhoto
from app.services import batch_edit_lock, visitor_service
from app.services import face_geometry_service as geometry
from app.services import photo_regeneration_service as prs
from app.services import publish_privacy

logger = logging.getLogger(__name__)


def apply(session: Session, person_id: str, *, unmask: bool) -> dict:
    """Call after the new ConsentRecord is committed. Returns how many
    published photos were redone, and how many could not be."""
    visitor_service.consent_changed(session, person_id)
    return republish(session, person_id, unmask=unmask)


def _covering(face: PhotoBatchFace) -> str:
    """The box to mask. A box staff resized while the face was visible must
    still cover the face the detector found."""
    if not face.detected_bbox:
        return face.bbox
    a, b = geometry.parse_bbox(face.bbox), geometry.parse_bbox(face.detected_bbox)
    return geometry.format_bbox((min(a[0], b[0]), min(a[1], b[1]), max(a[2], b[2]), max(a[3], b[3])))


def republish(session: Session, person_id: str, *, unmask: bool) -> dict:
    from app.services.photo_processing_service import _consent_status

    status = _consent_status(session, person_id)
    masked = status in publish_privacy.BLURRED_CHOICES
    out = {"updated": 0, "waiting": 0, "failed": 0, "on_drive": 0}
    mine = session.exec(select(PhotoBatchFace).where(PhotoBatchFace.person_id == person_id)).all()
    if masked:
        stale = {f.photo_id for f in mine if f.consent_status_at_processing != status or not f.blurred}
    elif unmask:
        stale = {f.photo_id for f in mine if f.consent_status_at_processing in publish_privacy.BLURRED_CHOICES}
    else:
        stale = set()

    for photo_id in sorted(stale):
        photo = session.get(PhotoBatchPhoto, photo_id)
        batch = session.get(PhotoBatch, photo.batch_id) if photo else None
        if not batch or not photo.media_path:
            continue  # nothing published from it yet
        if geometry.edit_block_reason(batch) or not batch_edit_lock.reserve_edit(batch.id):
            out["waiting"] += 1
            continue
        try:
            faces = session.exec(select(PhotoBatchFace).where(PhotoBatchFace.photo_id == photo_id)).all()
            snapshots = [geometry._snapshot(f) for f in faces]
            changed = []
            for face, snap in zip(faces, snapshots):
                if face.person_id != person_id:
                    continue
                snap.consent_status_at_processing = status
                if masked:
                    snap.bbox = _covering(face)
                changed.append((face, snap))

            def commit() -> None:
                with session.no_autoflush:
                    for face, snap in changed:
                        face.consent_status_at_processing = status
                        face.bbox = snap.bbox
                        face.blurred = prs.face_is_masked(snap)
                        session.add(face)
                session.commit()

            prs.regenerate_photo(session, batch, photo, snapshots, storage_path=STORAGE_PATH,
                                 photo_batches_dir=PHOTO_BATCHES_DIR, commit=commit)
            out["updated"] += 1
            if photo.media_drive_file_id:
                out["on_drive"] += 1  # the copy on Drive is still the old one
        except prs.RegenerationError:
            logger.exception("photo %s could not be redone after a consent change", photo_id)
            out["failed"] += 1
        finally:
            batch_edit_lock.release_edit(batch.id)
    return out
