"""Hub cameras for the CCTV station: the Hub's camera list and its MJPEG
stream, relayed to the browser on Reconize's own origin.

Why a relay: on a PC where the Mice Hub already holds a camera, Windows lets
only one program open it, so the station must not open it again. The Hub
shares every camera at GET /api/dev/cam.stream?dev=<dev> (multipart/x-mixed-
replace, boundary "mice", one image/jpeg part per frame, or 503 + Retry-After
while the camera is busy). A page on Reconize's origin cannot read another
origin's pixels, so the backend reads that stream from the trusted Hub
(services/hub_link.py) and passes validated JPEG frames through unchanged.

The relay never decodes or runs inference: the station page turns the frames
into its camera's MediaStream and scans it under the existing Detection
Session rules, exactly like a local camera.

Bounds: connect 3 s, read 10 s (a Hub that goes quiet ends the stream and the
page reconnects with backoff), at most MAX_FRAME_BYTES per frame and
MAX_BUFFER_BYTES buffered; anything else is dropped as an invalid frame.

Camera list: the Hub answers /api/cameras only after it has listed this PC's
webcams (ffmpeg -list_devices: up to 10 s when cold, then cached by the Hub
for 60 s). The CCTV page lists local and Hub cameras together, so a page
request never waits longer than LIST_WAIT. One background fetch per Hub
(whole deadline LIST_DEADLINE) keeps going meanwhile. Until it answers, the
page gets the last good list, marked stale and at most LAST_GOOD_TTL old, or
an empty list marked pending, and asks again.
"""
from __future__ import annotations

import json
import re
import threading
import time
from collections.abc import Iterator

import requests

from app.services import hub_link

CONNECT_TIMEOUT = 3.0
READ_TIMEOUT = 10.0
LIST_TIMEOUT = 3.0          # connect timeout of the list request
LIST_WAIT = 3.0             # longest a page request waits for the list
LIST_DEADLINE = 12.0        # whole background list fetch (the Hub's cold ffmpeg probe takes up to 10 s)
LAST_GOOD_TTL = 60.0        # how long a last good list may stand in for a slow or failed Hub
CHUNK = 64 * 1024
MAX_FRAME_BYTES = 4 * 1024 * 1024
MAX_BUFFER_BYTES = 2 * MAX_FRAME_BYTES
MAX_LIST_BYTES = 256 * 1024
# The Hub's camera ids: "pc:<webcam name>", "cam:<id>", "wifi:<address>".
DEV_RE = re.compile(r"^(pc|cam|wifi):[^\x00-\x1f\x7f]{1,120}$")

SOI, EOI = b"\xff\xd8", b"\xff\xd9"


class HubCameraError(Exception):
    def __init__(self, message: str, status: int = 502, retry_after: int | None = None):
        super().__init__(message)
        self.status = status
        self.retry_after = retry_after


def valid_dev(dev: str | None) -> bool:
    return bool(dev) and DEV_RE.match(dev) is not None


def _base() -> str:
    base = hub_link.base_url()
    if not base:
        raise HubCameraError("The Mice Hub is not configured on this PC (MICE_HUB_URL).", status=404)
    return base


def list_cameras(get=requests.get, deadline: float | None = None) -> list[dict]:
    """The Hub's cameras as [{dev, name, kind, live}] - nothing else is passed on.
    Gives up after `deadline` (default LIST_DEADLINE) seconds in all: connect,
    the Hub's answer, body."""
    deadline = LIST_DEADLINE if deadline is None else deadline
    ends = time.monotonic() + deadline
    try:
        resp = get(_base() + "/api/cameras", timeout=(min(LIST_TIMEOUT, deadline), deadline),
                   allow_redirects=False, stream=True)
    except requests.RequestException as exc:
        raise HubCameraError(f"The Mice Hub did not answer ({type(exc).__name__}).", status=503) from exc
    try:
        if resp.status_code != 200:
            raise HubCameraError(f"The Mice Hub answered HTTP {resp.status_code} for its camera list.", status=502)
        body = bytearray()
        try:
            while len(body) <= MAX_LIST_BYTES:
                if time.monotonic() > ends:
                    raise HubCameraError("The Mice Hub's camera list took too long.", status=503)
                chunk = resp.raw.read(min(CHUNK, MAX_LIST_BYTES + 1 - len(body)), decode_content=True)
                if not chunk:
                    break
                body += chunk
        except (requests.RequestException, OSError) as exc:
            raise HubCameraError(f"The Mice Hub's camera list was cut off ({type(exc).__name__}).", status=503) from exc
        if len(body) > MAX_LIST_BYTES:
            raise HubCameraError("The Mice Hub's camera list is too large.", status=502)
        data = json.loads(bytes(body).decode("utf-8"))
    except (ValueError, UnicodeDecodeError) as exc:
        raise HubCameraError("The Mice Hub's camera list could not be read.", status=502) from exc
    finally:
        resp.close()
    rows = data.get("cameras", data.get("items")) if isinstance(data, dict) else data
    out = []
    for row in rows if isinstance(rows, list) else []:
        if not isinstance(row, dict):
            continue
        dev = str(row.get("dev") or "")
        if not valid_dev(dev):
            continue
        out.append({"dev": dev, "name": str(row.get("name") or dev)[:120], "kind": str(row.get("kind") or "")[:40],
                    "live": bool(row.get("live", True))})
    return out


PENDING_REASON = "The Mice Hub is still listing its cameras."


class _ListCache:
    """At most one background list fetch per Hub, plus its last good list."""

    def __init__(self):
        self.lock = threading.Lock()
        self.base: str | None = None
        self.fetch: threading.Thread | None = None
        self.done = threading.Event()
        self.good: list[dict] | None = None
        self.good_at = 0.0
        self.good_seq = 0  # counts good lists; the clock is too coarse on Windows to order them
        self.error = ""
        self.fetches = 0  # Hub list requests started (tests, diagnostics)

    def reset(self) -> None:
        with self.lock:
            self.base, self.good, self.good_at, self.error, self.fetches = None, None, 0.0, "", 0

    def _run(self, base: str, get) -> None:
        try:
            cameras, error = list_cameras(get=get), ""
        except HubCameraError as exc:
            cameras, error = None, str(exc)
        except Exception as exc:  # noqa: BLE001 - a failed fetch must not break the page
            cameras, error = None, f"The Mice Hub's camera list failed ({type(exc).__name__})."
        with self.lock:
            if self.base == base:
                if cameras is not None:
                    self.good, self.good_at, self.error = cameras, time.monotonic(), ""
                    self.good_seq += 1
                else:
                    self.error = error
            self.fetch = None
            self.done.set()

    def snapshot(self, get, wait: float) -> dict:
        base = _base()
        with self.lock:
            if self.base != base:  # another Hub address: its old list does not apply
                self.base, self.good, self.good_at, self.error = base, None, 0.0, ""
            asked_seq = self.good_seq
            if self.fetch is None:
                self.done = threading.Event()
                self.fetch = threading.Thread(target=self._run, args=(base, get), name="hub-camera-list", daemon=True)
                self.fetches += 1
                self.fetch.start()
            done = self.done
        done.wait(wait)
        with self.lock:
            if self.good is not None and self.good_seq > asked_seq:
                return {"cameras": [dict(c) for c in self.good], "reason": "", "stale": False,
                        "age_seconds": 0.0, "pending": False}
            pending = self.fetch is not None
            reason = PENDING_REASON if pending else (self.error or PENDING_REASON)
            age = time.monotonic() - self.good_at if self.good is not None else None
            if age is not None and age <= LAST_GOOD_TTL:
                return {"cameras": [dict(c) for c in self.good], "reason": reason, "stale": True,
                        "age_seconds": round(age, 1), "pending": pending}
            return {"cameras": [], "reason": reason, "stale": False, "age_seconds": None, "pending": pending}


_list_cache = _ListCache()


def camera_list(get=requests.get, wait: float | None = None) -> dict:
    """The camera list for a page request, never waiting longer than `wait`:
    {cameras, reason, stale, age_seconds, pending}. stale=True: the Hub did not
    answer in time, these are the cameras it last listed (age_seconds ago).
    pending=True: a list fetch is still running; ask again shortly."""
    return _list_cache.snapshot(get=get, wait=LIST_WAIT if wait is None else wait)


class MjpegParser:
    """Bytes in, complete JPEG frames out. Uses each part's Content-Length when
    present and the JPEG start/end markers otherwise, so it accepts the Hub's
    framing and plain multipart MJPEG alike. A part that is not a JPEG, or is
    larger than MAX_FRAME_BYTES, is dropped and counted in `invalid`."""

    def __init__(self, max_frame: int = MAX_FRAME_BYTES, max_buffer: int = MAX_BUFFER_BYTES):
        self.buf = bytearray()
        self.max_frame, self.max_buffer = max_frame, max_buffer
        self.invalid = 0
        self.frames = 0

    def feed(self, chunk: bytes) -> list[bytes]:
        self.buf += chunk
        out: list[bytes] = []
        while True:
            frame = self._next()
            if frame is None:
                break
            out.append(frame)
        if len(self.buf) > self.max_buffer:  # garbage without a frame end: start over
            self.invalid += 1
            del self.buf[:]
        return out

    def _next(self) -> bytes | None:
        buf = self.buf
        start = buf.find(SOI)
        header_end = buf.find(b"\r\n\r\n")
        # A part header announcing its length, before the JPEG starts.
        if header_end != -1 and (start == -1 or header_end < start):
            header = bytes(buf[:header_end]).lower()
            m = re.search(rb"content-length:\s*(\d+)", header)
            if m:
                length = int(m.group(1))
                body_at = header_end + 4
                if length > self.max_frame:
                    self.invalid += 1
                    del buf[:body_at]
                    return self._next()
                if len(buf) < body_at + length:
                    return None
                frame = bytes(buf[body_at:body_at + length])
                del buf[:body_at + length]
                if frame.startswith(SOI) and frame.rstrip(b"\r\n").endswith(EOI):
                    self.frames += 1
                    return frame
                self.invalid += 1
                return self._next()
            if start == -1:
                del buf[:header_end + 4]
                return self._next()
        if start == -1:
            # Keep only a possible half marker at the end.
            if len(buf) > 1:
                del buf[:-1]
            return None
        end = buf.find(EOI, start + 2)
        if end == -1:
            if len(buf) - start > self.max_frame:
                self.invalid += 1
                del buf[:start + 2]
            return None
        frame = bytes(buf[start:end + 2])
        del buf[:end + 2]
        if len(frame) > self.max_frame:
            self.invalid += 1
            return self._next()
        self.frames += 1
        return frame


def open_stream(dev: str, get=requests.get):
    """Connect to the Hub's stream for `dev`. Returns the open response, or
    raises HubCameraError (404 no Hub, 400 bad camera id, 503 busy/unreachable,
    502 anything else)."""
    if not valid_dev(dev):
        raise HubCameraError("Not a Hub camera id.", status=400)
    try:
        resp = get(_base() + "/api/dev/cam.stream", params={"dev": dev}, stream=True,
                   timeout=(CONNECT_TIMEOUT, READ_TIMEOUT), allow_redirects=False)
    except requests.RequestException as exc:
        raise HubCameraError(f"The Mice Hub did not answer ({type(exc).__name__}).", status=503, retry_after=2) from exc
    if resp.status_code != 200:
        retry = resp.headers.get("Retry-After")
        resp.close()
        status = 503 if resp.status_code in (408, 429, 503) else 502
        raise HubCameraError(f"The Mice Hub could not stream this camera (HTTP {resp.status_code}).", status=status,
                             retry_after=int(retry) if retry and retry.isdigit() else None)
    ctype = resp.headers.get("Content-Type", "").lower()
    if not ctype.startswith("multipart/x-mixed-replace"):
        resp.close()
        raise HubCameraError("The Mice Hub did not answer with an MJPEG stream.", status=502)
    return resp


def frames(resp, parser: MjpegParser | None = None) -> Iterator[bytes]:
    """Valid JPEG frames from an open stream until it ends or stalls."""
    import urllib3

    parser = parser or MjpegParser()
    try:
        while True:
            # read1: whatever has arrived (at most CHUNK), so each frame is
            # passed on as soon as it is complete, not when 64 KB piled up.
            chunk = resp.raw.read1(CHUNK)
            if not chunk:
                return  # the Hub ended the stream
            yield from parser.feed(chunk)
    except (requests.RequestException, urllib3.exceptions.HTTPError, OSError):
        return  # dropped or stalled: the caller (the page) reconnects
    finally:
        resp.close()
