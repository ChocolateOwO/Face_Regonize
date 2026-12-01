"""Hub camera list deadline (services/hub_camera.camera_list and GET
/api/hub/cameras): a page request never waits longer than LIST_WAIT; a slow
(cold) Hub is fetched in the background and its list shows up on the next
request; a Hub that stops answering leaves the last good list, marked stale,
for at most LAST_GOOD_TTL. Local fake Hub only, no real Hub or camera."""
from __future__ import annotations

import json
import os
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest.mock import patch

from app.services import hub_camera
from test_hub_camera import RouteTests, free_port

CAMERAS = [{"dev": "pc:Desk Cam", "name": "Desk Cam", "kind": "usb", "live": True}]


class SlowHub(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.0"
    delay = 0.0
    status = 200
    hits = 0
    lock = threading.Lock()

    def log_message(self, *a):
        pass

    def do_GET(self):  # noqa: N802
        with SlowHub.lock:
            SlowHub.hits += 1
        time.sleep(SlowHub.delay)                 # the Hub's ffmpeg -list_devices
        body = json.dumps({"ok": True, "cameras": CAMERAS}).encode()
        try:
            self.send_response(SlowHub.status)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(body)
        except OSError:
            pass


class Base(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.port = free_port()
        cls.server = ThreadingHTTPServer(("127.0.0.1", cls.port), SlowHub)
        cls.server.daemon_threads = True
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()

    def setUp(self):
        SlowHub.delay, SlowHub.status, SlowHub.hits = 0.0, 200, 0
        hub_camera._list_cache.reset()
        self.env = patch.dict(os.environ, {"MICE_HUB_URL": f"http://127.0.0.1:{self.port}"})
        self.env.start()
        self.addCleanup(self.env.stop)
        # Short timings keep the suite fast; the ratios match the real ones
        # (wait 3 s < Hub cold listing up to 10 s < deadline 12 s < TTL 60 s).
        for name, value in (("LIST_WAIT", 0.5), ("LIST_DEADLINE", 2.0), ("LAST_GOOD_TTL", 4.0)):
            p = patch.object(hub_camera, name, value)
            p.start()
            self.addCleanup(p.stop)
        self.addCleanup(self.drain)

    def drain(self):
        deadline = time.monotonic() + 5
        while hub_camera._list_cache.fetch is not None and time.monotonic() < deadline:
            time.sleep(0.02)

    def ask(self):
        began = time.monotonic()
        out = hub_camera.camera_list()
        return out, time.monotonic() - began


class ListDeadlineTests(Base):
    def test_fast_hub_is_fresh(self):
        out, took = self.ask()
        self.assertEqual(out, {"cameras": CAMERAS, "reason": "", "stale": False, "age_seconds": 0.0, "pending": False})
        self.assertLess(took, 0.5)

    def test_cold_discovery_answers_pending_then_fresh_on_the_next_request(self):
        SlowHub.delay = 1.2                      # longer than a page waits, shorter than the deadline
        out, took = self.ask()
        self.assertLess(took, 0.5 + 0.3)
        self.assertEqual((out["cameras"], out["pending"], out["stale"]), ([], True, False))
        self.assertEqual(out["reason"], hub_camera.PENDING_REASON)
        time.sleep(1.0)                          # the background fetch finishes meanwhile
        SlowHub.delay = 0.0
        out, _ = self.ask()
        self.assertEqual((out["cameras"], out["pending"], out["stale"]), (CAMERAS, False, False))

    def test_repeat_requests_share_one_hub_fetch(self):
        SlowHub.delay = 1.2
        results = []
        threads = [threading.Thread(target=lambda: results.append(self.ask())) for _ in range(4)]
        for t in threads: t.start()
        for t in threads: t.join()
        self.assertTrue(all(took < 0.8 for _, took in results))
        self.assertEqual(hub_camera._list_cache.fetches, 1)
        self.drain()
        self.assertEqual(SlowHub.hits, 1)

    def test_hub_past_the_deadline_gives_the_last_good_list_marked_stale(self):
        self.ask()                               # good list
        SlowHub.delay = 3.0                      # beyond LIST_DEADLINE (2 s)
        out, took = self.ask()
        self.assertLess(took, 0.8)
        self.assertEqual((out["cameras"], out["stale"], out["pending"]), (CAMERAS, True, True))
        self.drain()                             # the fetch gives up at the deadline
        out, _ = self.ask()                      # a new fetch starts; still too slow
        self.assertTrue(out["stale"])
        self.assertIsNotNone(out["age_seconds"])
        self.assertGreater(out["age_seconds"], 0.0)

    def test_failed_hub_reason_is_passed_on_with_the_stale_list(self):
        self.ask()
        SlowHub.status = 500
        out, _ = self.ask()
        self.assertEqual((out["cameras"], out["stale"], out["pending"]), (CAMERAS, True, False))
        self.assertIn("HTTP 500", out["reason"])

    def test_last_good_list_expires(self):
        self.ask()
        SlowHub.status = 500
        time.sleep(4.2)                          # LAST_GOOD_TTL = 4 s
        out, _ = self.ask()
        self.assertEqual((out["cameras"], out["stale"]), ([], False))
        self.assertIn("HTTP 500", out["reason"])

    def test_another_hub_address_does_not_inherit_the_old_list(self):
        self.ask()
        with patch.dict(os.environ, {"MICE_HUB_URL": f"http://127.0.0.1:{free_port()}"}):
            out, _ = self.ask()
        self.assertEqual((out["cameras"], out["stale"]), ([], False))

    def test_whole_fetch_deadline_includes_a_hub_that_trickles(self):
        SlowHub.delay = 5.0
        began = time.monotonic()
        with self.assertRaises(hub_camera.HubCameraError) as ctx:
            hub_camera.list_cameras(deadline=1.0)
        self.assertLess(time.monotonic() - began, 1.6)
        self.assertEqual(ctx.exception.status, 503)

    def test_stream_timeouts_are_unchanged(self):
        self.assertEqual((hub_camera.CONNECT_TIMEOUT, hub_camera.READ_TIMEOUT), (3.0, 10.0))


class RouteDeadlineTests(RouteTests):
    """The same through GET /api/hub/cameras (the page's request)."""

    def setUp(self):
        hub_camera._list_cache.reset()
        self.slow_port = free_port()
        self.slow = ThreadingHTTPServer(("127.0.0.1", self.slow_port), SlowHub)
        self.slow.daemon_threads = True
        threading.Thread(target=self.slow.serve_forever, daemon=True).start()
        self.addCleanup(self.slow.shutdown)
        SlowHub.delay, SlowHub.status, SlowHub.hits = 0.0, 200, 0
        p = patch.object(hub_camera, "LIST_WAIT", 0.5)
        p.start()
        self.addCleanup(p.stop)

    def test_route_is_bounded_and_reports_pending_then_fresh(self):
        with patch.dict(os.environ, {"MICE_HUB_URL": f"http://127.0.0.1:{self.slow_port}"}):
            SlowHub.delay = 1.2
            began = time.monotonic()
            status, body, _ = self.get("/api/hub/cameras", self.human)
            took = time.monotonic() - began
            first = json.loads(body)
            time.sleep(1.2)
            SlowHub.delay = 0.0
            second = json.loads(self.get("/api/hub/cameras", self.human)[1])
        self.assertEqual(status, 200)
        self.assertLess(took, 1.0)
        self.assertEqual((first["enabled"], first["cameras"], first["pending"]), (True, [], True))
        self.assertEqual((second["cameras"], second["pending"], second["stale"]), (CAMERAS, False, False))

    # Only the setup and get() are borrowed; the relay tests run in test_hub_camera.
    test_human_gets_relayed_frames = None
    test_machine_and_anonymous_are_refused = None
    test_busy_and_unconfigured_answers = None


if __name__ == "__main__":
    unittest.main()
