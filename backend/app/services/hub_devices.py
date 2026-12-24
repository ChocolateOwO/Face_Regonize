"""Apps that are open and boards that are connected, asked from the Mice Hub, for picking a camera link."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor

import requests

from app.services import hub_link

HUB_TIMEOUT = 20      # the Hub probes cables before it answers
APP_TIMEOUT = 1.5
OURSELVES = "reconize"
# Every picked address ends like this, so a test can never hit a command route.
ARRIVED = "/arrived"


def _json(url: str, timeout: float, get) -> dict:
    response = get(url, timeout=timeout, allow_redirects=False)
    response.raise_for_status()
    return response.json()


def _apps(base: str, get) -> list[dict]:
    partners = _json(base + "/api/partners", HUB_TIMEOUT, get).get("partners") or {}

    def running(pair):
        key, app = pair
        address = str(app.get("api") or "").rstrip("/")
        if key == OURSELVES or not address.startswith(("http://", "https://")):
            return None
        try:
            get(address + str(app.get("health") or "/"), timeout=APP_TIMEOUT,
                allow_redirects=False).raise_for_status()
        except requests.RequestException:
            return None
        return {"type": "app", "name": str(app.get("name") or key)[:80],
                "url": address + ARRIVED, "note": "open on this PC"}

    with ThreadPoolExecutor(max_workers=8) as pool:
        return [item for item in pool.map(running, partners.items()) if item]


def _boards(base: str, get) -> list[dict]:
    out = []
    for board in _json(base + "/api/modules", HUB_TIMEOUT, get).get("modules") or []:
        ip = str(board.get("ip") or "")
        name = str(board.get("name") or f"id {board.get('id')}")[:80]
        wired = ", ".join(str(r["port"]) for r in board.get("routes") or [] if r.get("port"))
        note = " · ".join(filter(None, [
            str(board.get("type") or ""), ip or "no network address", wired,
            "not answering" if board.get("stale") else ""]))
        out.append({"type": "hardware", "name": name,
                    "url": f"http://{ip}{ARRIVED}" if ip else "", "note": note})
    return out


def found(get=requests.get) -> dict:
    """{linked, items, problems}. Only reads; nothing is sent to a board."""
    base = hub_link.base_url()
    if not base:
        return {"linked": False, "items": [], "problems": []}
    items, problems = [], []
    for what, read in (("apps", _apps), ("boards", _boards)):
        try:
            items += read(base, get)
        except (requests.RequestException, ValueError):
            problems.append(f"Mice Hub did not list the {what}.")
    return {"linked": True, "items": items, "problems": problems}
