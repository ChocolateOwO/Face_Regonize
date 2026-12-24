"""Picking a camera link: what the Mice Hub lists, with a pretend Hub (nothing is contacted)."""
import os
import unittest
from unittest import mock

import requests

from app.services import hub_devices

PARTNERS = {"partners": {
    "game": {"name": "Games", "api": "http://127.0.0.1:4173", "health": "/"},
    "closed": {"name": "Booth", "api": "http://127.0.0.1:8121", "health": "/api/health"},
    "reconize": {"name": "Reconize", "api": "http://127.0.0.1:8000"},
}}
MODULES = {"modules": [
    {"name": "gacha-2", "type": "gacha", "ip": "192.168.1.9", "routes": [{"port": "COM9"}]},
    {"name": "cable-only", "type": "lift", "routes": [{"port": "COM3"}]},
]}


class Answer:
    def __init__(self, body=None):
        self.body = body

    def raise_for_status(self):
        pass

    def json(self):
        return self.body


def hub(url, **kwargs):
    if url.endswith("/api/partners"):
        return Answer(PARTNERS)
    if url.endswith("/api/modules"):
        return Answer(MODULES)
    if url.startswith("http://127.0.0.1:4173"):
        return Answer()
    raise requests.ConnectionError(url)


class FoundTest(unittest.TestCase):
    def test_no_hub_means_no_list_and_no_request(self):
        with mock.patch.dict(os.environ, {"MICE_HUB_URL": ""}):
            self.assertEqual(hub_devices.found(get=self.fail), {"linked": False, "items": [], "problems": []})

    def test_open_apps_and_boards(self):
        with mock.patch.dict(os.environ, {"MICE_HUB_URL": "http://127.0.0.1:8642"}):
            got = hub_devices.found(get=hub)
        self.assertEqual([(i["name"], i["url"]) for i in got["items"]], [
            ("Games", "http://127.0.0.1:4173/arrived"),
            ("gacha-2", "http://192.168.1.9/arrived"),
            ("cable-only", ""),
        ])
        self.assertEqual(got["problems"], [])

    def test_hub_closed_says_so(self):
        def down(url, **kwargs):
            raise requests.ConnectionError(url)

        with mock.patch.dict(os.environ, {"MICE_HUB_URL": "http://127.0.0.1:8642"}):
            got = hub_devices.found(get=down)
        self.assertEqual((got["items"], len(got["problems"])), ([], 2))


if __name__ == "__main__":
    unittest.main()
