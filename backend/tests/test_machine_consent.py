"""A machine account is never told about a participant who declined consent; people still are."""
from __future__ import annotations

import asyncio
import json
import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from fastapi import BackgroundTasks, UploadFile, WebSocketDisconnect
from sqlmodel import Session, SQLModel, create_engine

from app.api import history, nodes, recognition, reports
from app.models.models import ConsentRecord, FaceDetection, Person, User
from app.services import presence_service

MACHINE = User(id="m", username="robot", password_hash="x", role="machine")
ADMIN = User(id="a", username="admin", password_hash="x", role="admin")


class MachineConsentTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="reconize-consent-")
        self.addCleanup(temp.cleanup)
        self.engine = create_engine(f"sqlite:///{Path(temp.name) / 'app.db'}")
        self.addCleanup(self.engine.dispose)
        SQLModel.metadata.create_all(self.engine)
        self.session = Session(self.engine)
        self.addCleanup(self.session.close)
        for pid, first, choice in (("p0", "Ann", "declined"), ("p1", "Ben", "consented")):
            self.session.add(Person(id=pid, participant_id=f"00{pid}", first_name=first, last_name="X",
                                    image_path="x.jpg", embedding=b"\0" * 2048))
            self.session.add(ConsentRecord(person_id=pid, choice=choice, recorded_at=datetime(2026, 1, 1)))
            self.session.add(FaceDetection(person_id=pid, status="matched", confidence=0.9, bbox="0,0,1,1",
                                           upload_id="none"))
        self.session.commit()
        presence_service.reset()
        self.addCleanup(presence_service.reset)

    def names(self, items, key="name"):
        return sorted(str(i[key]) for i in items)

    def test_history_hides_and_cannot_be_searched(self):
        seen = history.recognition_history(session=self.session, user=MACHINE)["items"]
        self.assertEqual(self.names(seen), ["Ben X", "None"])
        for kwargs in ({"q": "Ann"}, {"person_id": "p0"}):
            self.assertEqual(history.recognition_history(session=self.session, user=MACHINE, **kwargs)["total"], 0)
        for status, names in (("matched", ["Ben X"]), ("unknown", ["None"])):
            out = history.recognition_history(status=status, session=self.session, user=MACHINE)
            self.assertEqual((self.names(out["items"]), out["total"]), (names, 1))
        everyone = history.recognition_history(session=self.session, user=ADMIN)["items"]
        self.assertEqual(self.names(everyone), ["Ann X", "Ben X"])

    def test_dashboard(self):
        seen = reports.dashboard(session=self.session, user=MACHINE)["recent_activity"]
        self.assertEqual(self.names(seen, "person_name"), ["Ben X", "Unknown"])
        everyone = reports.dashboard(session=self.session, user=ADMIN)["recent_activity"]
        self.assertEqual(self.names(everyone, "person_name"), ["Ann X", "Ben X"])

    def test_presence(self):
        presence_service.record("n", 10, 10, [
            {"box": None, "participant_id": f"00{p}", "person_id": p, "name": p, "confidence": 0.9} for p in ("p0", "p1")])
        seen = nodes.node_present("n", 10, session=self.session, user=MACHINE)
        self.assertEqual((self.names(seen["people"]), seen["faces_now"], seen["unknown_now"]), (["p1"], 2, 1))
        self.assertEqual(len(nodes.node_present("n", 10, session=self.session, user=ADMIN)["people"]), 2)
        # The declined person has left: nobody unknown is in front of the camera now.
        presence_service.record("n", 10, 10, [
            {"box": None, "participant_id": "00p1", "person_id": "p1", "name": "p1", "confidence": 0.9}])
        seen = nodes.node_present("n", 10, session=self.session, user=MACHINE)
        self.assertEqual((self.names(seen["people"]), seen["faces_now"], seen["unknown_now"]), (["p1"], 1, 0))

    def test_observe_only_upload(self):
        def fake(*_args, **_kwargs):
            return {"faces_matched": 2, "faces_unknown": 0, "results": [
                {"bbox": [0, 0, 1, 1], "confidence": 0.9, "status": "matched", "person_id": p, "name": p} for p in ("p0", "p1")]}
        with patch.object(recognition, "run_recognition", fake):
            out = recognition.recognize(BackgroundTasks(), photo=UploadFile(__import__("io").BytesIO(b"x"), filename="f.jpg"),
                                        activity_id=None, persist=False, session=self.session, user=MACHINE)
        self.assertEqual((out["faces_matched"], out["faces_unknown"]), (1, 1))
        self.assertEqual(set(out["results"][0]), {"bbox", "confidence", "status"})

    def test_live_event_rule(self):
        with patch.object(nodes, "db_engine", self.engine):
            self.assertTrue(nodes._is_declined_event({"participant_id": "00p0"}))
            self.assertFalse(nodes._is_declined_event({"participant_id": "00p1"}))
            self.assertFalse(nodes._is_declined_event({"type": "presence"}))

    def feed(self, machine):
        """participant_ids a subscriber of the live feed receives."""
        sent = []

        class Socket:
            async def accept(self):
                pass

            async def send_text(self, text):
                sent.append(json.loads(text)["participant_id"])
                if sent[-1] == "00p1":
                    raise WebSocketDisconnect()

        async def run():
            queue = asyncio.Queue()
            for pid in ("00p0", "00p1"):
                queue.put_nowait({"participant_id": pid})
            with patch.object(nodes, "db_engine", self.engine), \
                    patch.object(nodes, "_ws_user", lambda _t, allow_machine=False: allow_machine or not machine), \
                    patch.object(nodes.events_feed, "subscribe", lambda presence=False: queue):
                await asyncio.wait_for(nodes.events_feed_ws(Socket()), 10)

        asyncio.run(run())
        return sent

    def test_live_feed_skips_the_declined_person_for_machines_only(self):
        self.assertEqual(self.feed(machine=True), ["00p1"])
        self.assertEqual(self.feed(machine=False), ["00p0", "00p1"])


if __name__ == "__main__":
    unittest.main()
