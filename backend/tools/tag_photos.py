"""Give the faces in saved photos (e.g. photobooth shots) their codenames.

Reads a folder, sends each new JPEG/PNG to /api/visitors/identify as a still
photo, and appends `file, folder, codenames` to a CSV. The CSV is also the list
of files already done, so it is safe to run again or to leave watching.
Photos are only read. Set the password in FACES_PASSWORD.

    python tools/tag_photos.py <booth data>/storage/captures --user admin --watch 10
"""
import argparse
import csv
import json
import os
import sys
import time
import urllib.error
import urllib.request
import uuid
from pathlib import Path

import cv2

LIMIT = 2 * 1024 * 1024


def jpeg_bytes(path: Path) -> bytes | None:
    """The file as a JPEG the server accepts, or None if it is not a picture."""
    data = path.read_bytes()
    if len(data) <= LIMIT and data[:2] == b"\xff\xd8":
        return data
    image = cv2.imread(str(path))
    if image is None:
        return None
    scale = min(1.0, 1920 / max(image.shape[:2]))
    if scale < 1:
        image = cv2.resize(image, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA)
    ok, out = cv2.imencode(".jpg", image, [cv2.IMWRITE_JPEG_QUALITY, 90])
    return out.tobytes() if ok else None


def post(url: str, body: bytes, headers: dict) -> dict:
    for _ in range(5):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, body, headers), timeout=60) as r:
                return json.load(r)
        except urllib.error.HTTPError as exc:
            if exc.code != 429:
                raise
            time.sleep(float(exc.headers.get("Retry-After") or 1))
    raise RuntimeError("server stayed busy")


def identify(server: str, token: str, jpeg: bytes, source: str) -> list[str]:
    boundary = uuid.uuid4().hex
    body = b"".join(
        f'--{boundary}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'.encode()
        for k, v in (("source", source), ("still", "true")))
    body += (f'--{boundary}\r\nContent-Disposition: form-data; name="photo"; filename="a.jpg"\r\n'
             "Content-Type: image/jpeg\r\n\r\n").encode() + jpeg + f"\r\n--{boundary}--\r\n".encode()
    result = post(server + "/api/visitors/identify", body,
                  {"Authorization": "Bearer " + token,
                   "Content-Type": "multipart/form-data; boundary=" + boundary})
    return [f["codename"] for f in result["faces"] if f.get("codename")]


def done_files(out: Path) -> set[str]:
    if not out.exists():
        return set()
    with out.open(newline="", encoding="utf-8") as f:
        return {row[0] for row in csv.reader(f) if row}


def run_once(folder: Path, out: Path, server: str, token: str, source: str) -> int:
    done, count = done_files(out), 0
    for path in sorted(folder.rglob("*")):
        if path.suffix.lower() not in (".jpg", ".jpeg", ".png") or str(path) in done:
            continue
        # A file still being written is left for the next round.
        if time.time() - path.stat().st_mtime < 2:
            continue
        jpeg = jpeg_bytes(path)
        if jpeg is None:
            print(f"not a picture: {path}", file=sys.stderr)
            continue
        names = identify(server, token, jpeg, source)
        with out.open("a", newline="", encoding="utf-8") as f:
            csv.writer(f).writerow([str(path), path.parent.name, " ".join(names)])
        print(f"{path.parent.name}/{path.name}: {' '.join(names) or '-'}")
        count += 1
    return count


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("folder", type=Path)
    ap.add_argument("--server", default="http://127.0.0.1:8000")
    ap.add_argument("--user", required=True)
    ap.add_argument("--source", default="photobooth", help="zone/camera name recorded on the visit")
    ap.add_argument("--out", type=Path, default=Path("photo_tags.csv"))
    ap.add_argument("--watch", type=float, default=0, help="check again every N seconds")
    args = ap.parse_args()
    password = os.environ.get("FACES_PASSWORD")
    if not password:
        ap.error("set FACES_PASSWORD")
    if not args.folder.is_dir():
        ap.error(f"no such folder: {args.folder}")
    server = args.server.rstrip("/")

    def login() -> str:
        return post(server + "/api/auth/login",
                    json.dumps({"username": args.user, "password": password}).encode(),
                    {"Content-Type": "application/json"})["access_token"]

    token = login()
    while True:
        try:
            run_once(args.folder, args.out, server, token, args.source)
        except urllib.error.HTTPError as exc:
            if exc.code != 401 or not args.watch:
                raise
            token = login()
        except OSError as exc:
            if not args.watch:
                raise
            print(f"will try again: {exc}", file=sys.stderr)
        if not args.watch:
            return
        time.sleep(args.watch)


if __name__ == "__main__":
    main()
