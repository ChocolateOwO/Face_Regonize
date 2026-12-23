"""POST /api/visitors/identify — what games and photobooths call.

Detection is faked as in test_look_api; codenames use an in-memory database."""
from __future__ import annotations

import io
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from fastapi import UploadFile
from sqlalchemy.pool import StaticPool
from sqlmodel import Session, SQLModel, create_engine, select

from app.api import visitors as api
from app.face_recognition.engine import DetectedFace
from app.models.models import VisitorVisit
from app.services import look_service, visitor_service
from tests.test_look_api import USER, LookCase, jpeg, unit


class IdentifyTest(LookCase):
    def setUp(self):
        super().setUp()
        engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
        SQLModel.metadata.create_all(engine)
        self.session = Session(engine)
        self.addCleanup(self.session.close)
        p = patch.object(visitor_service, "STORAGE_PATH", self.storage)
        p.start()
        self.addCleanup(p.stop)
        p = patch.object(look_service, "address_for", lambda session, ids: {})
        p.start()
        self.addCleanup(p.stop)

    def identify(self):
        return api.identify(photo=UploadFile(io.BytesIO(jpeg(640, 480)), filename="f.jpg"),
                            source="game-1", session=self.session, user=USER)

    def test_off_records_nothing(self):
        self.faces = [DetectedFace(unit(500), (10, 10, 210, 210), 0.9)]
        out = self.identify()
        self.assertEqual([f["codename"] for f in out["faces"]], [None])
        self.assertFalse(out["kept"])

    def test_each_face_gets_its_own_codename_and_keeps_it(self):
        visitor_service.save_settings(self.session, {"enabled": True, "new_frames": 1})
        small = DetectedFace(unit(300), (0, 0, 100, 100), 0.9)
        big = DetectedFace(unit(500), (200, 100, 500, 400), 0.9)
        self.faces = [small, big]  # the reply is sorted largest first
        first = [f["codename"] for f in self.identify()["faces"]]
        self.faces = [big]
        self.assertEqual(self.identify()["faces"][0]["codename"], first[0])
        self.faces = [small]
        self.assertEqual(self.identify()["faces"][0]["codename"], first[1])
        self.assertNotEqual(first[0], first[1])
        zones = {v.zone for v in self.session.exec(select(VisitorVisit)).all()}
        self.assertEqual(zones, {"game-1"})


del LookCase  # do not run the look tests a second time


if __name__ == "__main__":
    unittest.main()
