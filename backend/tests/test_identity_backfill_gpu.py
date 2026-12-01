"""Identity backfill GPU coordination: one Mice Hub lease per model call on
its dedicated instance, fail-open, released on error, never the kiosk
inference lock, and the same output with or without the Hub."""
from __future__ import annotations

import os
import threading
import unittest
from unittest.mock import patch

import numpy as np
from sqlmodel import Session, delete

from app.models.identity_models import EventIdentityCandidate

from app.services import hub_scheduler, inference_priority
from app.services import identity_backfill_service as bf
from test_hub_scheduler import FakeScheduler, free_port, handler_for
from test_identity_backfill import BOXES, BackfillCase, FakeDetector, FakeRecognizer
from http.server import ThreadingHTTPServer


def snapshot(rows):
    return sorted((r.photo_id, r.face_index, r.face_id, r.predicted_person_id, r.top1_person_id,
                   round(r.top1_score, 6), r.capture_bucket) for r in rows)


class HubBackfillTests(BackfillCase):
    def setUp(self):
        super().setUp()
        self.sched = FakeScheduler()
        self.port = free_port()
        self.server = ThreadingHTTPServer(("127.0.0.1", self.port), handler_for(self.sched))
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.shutdown)
        hub_scheduler.reset()
        self.addCleanup(hub_scheduler.reset)

    def env(self, **extra):
        values = {"MICE_HUB_URL": f"http://127.0.0.1:{self.port}", "MICE_HUB_GPU_LEASE": "1",
                  "MICE_HUB_LEASE_WAIT": "1", **extra}
        return patch.dict(os.environ, values)

    def test_one_lease_per_model_call_held_during_the_call(self):
        self.make_batch(photos=1)
        held = []
        real_detect, real_get = FakeDetector.detect, FakeRecognizer.get
        def detect(this, *a, **k):
            held.append(("det", self.sched.held_now))
            return real_detect(this, *a, **k)
        def get(this, *a, **k):
            held.append(("rec", self.sched.held_now))
            return real_get(this, *a, **k)
        with self.env(), patch.object(FakeDetector, "detect", detect), patch.object(FakeRecognizer, "get", get):
            self.backfill()
        self.assertEqual(held, [("det", 1), ("rec", 1), ("rec", 1)])   # 400 px photo: one pass, one chunk
        acquires = [e for e in self.sched.log if e[0] == "acquire"]
        releases = [e for e in self.sched.log if e[0] == "release"]
        self.assertEqual(len(acquires), 2)                              # detector call + embed chunk
        self.assertEqual([r[2] for r in releases], [True, True])
        self.assertTrue(all(a[2] == "background" and a[3] == "reconize:backfill" for a in acquires))
        self.assertEqual(self.sched.held_now, 0)

    def test_the_hub_is_asked_without_any_local_inference_lock(self):
        # BackfillCase replaces engine.inference_lock with a lock that fails the
        # test if taken; also prove the lease is requested before the model runs.
        self.make_batch(photos=1)
        order = []
        real = hub_scheduler.acquire
        with self.env(), patch.object(hub_scheduler, "acquire", lambda *a, **k: order.append("lease") or real(*a, **k)), \
             patch.object(FakeDetector, "detect", lambda this, *a, **k: order.append("det") or (
                 np.array([[*b, 0.9] for b in BOXES], dtype=np.float32),
                 np.array([[[b[0] + 5, b[1] + 5]] * 5 for b in BOXES], dtype=np.float32))):
            self.backfill()
        self.assertEqual(order[:2], ["lease", "det"])

    def test_steps_aside_for_a_waiting_live_caller(self):
        self.make_batch(photos=1)
        with patch.object(inference_priority, "yield_to_interactive", wraps=inference_priority.yield_to_interactive) as y:
            self.backfill()
        self.assertEqual(y.call_count, 2)

    def test_fail_open_when_the_hub_is_down_and_output_is_unchanged(self):
        self.make_batch(photos=2)
        self.backfill()                                   # no Hub configured
        baseline = snapshot(self.candidates())
        self.assertTrue(baseline)
        with self.subTest("hub unreachable"):
            with Session(self.engine) as s:
                s.exec(delete(EventIdentityCandidate)); s.commit()
            bf._status.clear(); bf._status["state"] = "idle"
            with self.env(MICE_HUB_URL=f"http://127.0.0.1:{free_port()}"):
                summary = self.backfill()
            self.assertEqual(snapshot(self.candidates()), baseline)
            self.assertEqual(summary["state"], "done")
            self.assertGreaterEqual(hub_scheduler.stats()["failed_open"], 1)
        with self.subTest("hub answering"):
            with Session(self.engine) as s:
                s.exec(delete(EventIdentityCandidate)); s.commit()
            bf._status.clear(); bf._status["state"] = "idle"
            hub_scheduler.reset()
            with self.env():
                self.backfill()
            self.assertEqual(snapshot(self.candidates()), baseline)
            self.assertGreater(hub_scheduler.stats()["acquired"], 0)

    def test_lease_released_when_the_model_call_fails(self):
        self.make_batch(photos=1)
        def boom(this, *a, **k):
            raise RuntimeError("model failed")
        with self.env(), patch.object(FakeRecognizer, "get", boom):
            summary = self.backfill()
        releases = [e for e in self.sched.log if e[0] == "release"]
        self.assertEqual(len(releases), len([e for e in self.sched.log if e[0] == "acquire"]))
        self.assertTrue(all(r[2] for r in releases))
        self.assertEqual(self.sched.held_now, 0)
        self.assertIn(summary["state"], {"done", "failed"})


if __name__ == "__main__":
    unittest.main()
