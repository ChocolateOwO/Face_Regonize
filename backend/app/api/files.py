"""Serves stored images and files to signed-in users (token or file cookie)."""

from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import FileResponse
from fastapi.security import HTTPAuthorizationCredentials
from sqlmodel import Session

from app.auth.deps import bearer_scheme, get_station_user, is_machine
from app.auth.security import FILE_COOKIE, FILE_SCOPE, decode_access_token
from app.config import STORAGE_PATH
from app.database.db import get_session
from app.models.models import User
from app.services.photo_thumbnail_service import ensure_thumbnail, is_thumbnail_path

router = APIRouter(prefix="/api/files", tags=["files"])

# A participant photo lives at a fixed url (people/{id}/profile.jpg) and is
# overwritten in place when replaced - and participant ids get reused. Without
# revalidation the browser may serve its cached copy without asking, showing
# the previous occupant's face beside the new name. "no-cache" does not forbid
# caching, only using a copy that has not been revalidated. This is the
# default for everything.
_REVALIDATE = "no-cache, must-revalidate"

# Grid thumbnails are the one exception. They are requested 50-100 at a time
# on every page change, and their URLs carry an ?v=<mtime> stamp (see
# photo_thumbnail_service.versioned), so a RE-RENDERED photo asks for a
# different URL rather than reusing a tile that may show a face the new render
# masks. Only these may be cached without revalidating.
_IMMUTABLE = "private, max-age=31536000, immutable"


def _cache_control(path: str) -> str:
    return _IMMUTABLE if is_thumbnail_path(path) else _REVALIDATE


def file_reader(
    request: Request,
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer_scheme),
    session: Session = Depends(get_session),
) -> User:
    """Stored participant/event images are personal data: a signed-in human
    is required. Browsers authenticate <img>/<a> requests with the file-read
    cookie set at login; API clients may send their normal Bearer token.
    Machine accounts are refused either way."""
    if credentials is not None:
        return get_station_user(credentials, session)
    payload = decode_access_token(request.cookies.get(FILE_COOKIE, ""))
    if payload is None or payload.get("scope") != FILE_SCOPE:
        raise HTTPException(401, "Sign in to view stored files.")
    user = session.get(User, payload.get("sub"))
    if user is None:
        raise HTTPException(401, "Sign in to view stored files.")
    if is_machine(user):
        raise HTTPException(403, "Machine accounts cannot read stored files.")
    return user


@router.get("/{path:path}")
def get_file(path: str, user: User = Depends(file_reader)):
    resolved = (STORAGE_PATH / path).resolve()
    if not resolved.is_relative_to(STORAGE_PATH.resolve()):
        raise HTTPException(400, "Invalid path")
    if resolved.is_relative_to(STORAGE_PATH.resolve() / "face-references") and user.role != "admin":
        raise HTTPException(403, "Admin access required")
    # A grid thumbnail is derived and disposable, so a batch that predates
    # thumbnails (or one whose tile was cleaned up) generates it here, on the
    # image request itself. Doing it per image rather than per page keeps the
    # photo-list response fast and lets the browser's parallel image fetches
    # spread the cost. The path has already been confined to STORAGE_PATH.
    if not resolved.is_file() and is_thumbnail_path(path):
        ensure_thumbnail(STORAGE_PATH, path)
        resolved = (STORAGE_PATH / path).resolve()
    if not resolved.exists() or not resolved.is_file():
        raise HTTPException(404, "File not found")
    return FileResponse(resolved, headers={"Cache-Control": _cache_control(path)})
