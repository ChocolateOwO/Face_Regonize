"""The publish answer of somebody who is not registered: saved by codename, blurred, carried on registration."""
from __future__ import annotations

import json
import unittest
from unittest.mock import patch

from sqlmodel import Session, select

from app.api import pdpa as pdpa_api
from app.models.models import ConsentRecord, Visitor
from app.services import look_service, publish_privacy, visitor_service
from app.face_recognition.engine import DetectedFace
from test_robot_contract import STATION_PASSWORD, ContractCase, jpeg, multipart, unit


class GuestAnswerTests(ContractCase):
    def setUp(self):
        super().setUp()
        self.guest = DetectedFace(unit(300), (100.0, 40.0, 300.0, 270.0), 0.9)
        self.seen = [self.guest]
        for target, name, value in [
            (visitor_service, "STORAGE_PATH", self.storage),
            (pdpa_api, "recognition_index", look_service.recognition_index),
            (pdpa_api, "detect_faces", lambda img, timings=None, lock_timeout=None: list(self.seen)),
        ]:
            p = patch.object(target, name, value)
            p.start()
            self.addCleanup(p.stop)
        for cache in (visitor_service._live, visitor_service._pending, visitor_service._tracks,
                      visitor_service._votes):
            cache.clear()
            self.addCleanup(cache.clear)
        with Session(self.engine) as s:
            visitor_service.save_settings(s, {"enabled": True})
        self.token = self.login("station", STATION_PASSWORD)

    def answer(self, choice="no_publish"):
        status, out = self.call("POST", "/api/pdpa/face-answer", self.token,
                                *multipart({"photo": jpeg(), "choice": choice}))
        self.assertEqual(status, 200, out)
        return out["codename"]

    def blurred(self, *axes):
        with Session(self.engine) as s:
            people = publish_privacy.blurred_people(s)
            return publish_privacy.may_be(look_service.recognition_index, [unit(a) for a in axes], people, 0.45)

    def listed(self, codename):
        status, out = self.call("GET", "/api/visitors", self.token)
        self.assertEqual(status, 200, out)
        rows = out if isinstance(out, list) else out["visitors"]
        return next(v for v in rows if v["codename"] == codename)

    def post(self, path, body):
        status, out = self.call("POST", path, self.token, json.dumps(body).encode())
        self.assertEqual(status, 200, out)

    def test_no_is_kept_and_blurred_until_they_agree(self):
        code = self.answer()
        self.assertTrue(code)
        self.assertEqual(self.blurred(300, 500), [True, False])
        self.assertIs(self.listed(code)["no_publish"], True)
        self.post("/api/pdpa/record", {"codenames": [code], "choice": "consented", "source": "admin"})
        self.assertEqual(self.blurred(300), [False])
        self.assertIs(self.listed(code)["no_publish"], False)

    def test_no_follows_them_when_they_register(self):
        code = self.answer()
        self.post(f"/api/visitors/{code}/link", {"person_id": self.ann.id})
        with Session(self.engine) as s:
            self.assertEqual([r.choice for r in s.exec(select(ConsentRecord)).all()], ["no_publish"])
            self.assertIn(self.ann.id, publish_privacy.blurred_people(s))

    def test_yes_by_codename_never_lifts_a_registered_no(self):
        code = self.answer()
        self.post(f"/api/visitors/{code}/link", {"person_id": self.ann.id})
        self.assertEqual(self.answer("consented"), code)  # weak match: kiosk did not know them
        with Session(self.engine) as s:
            self.assertEqual([r.choice for r in s.exec(select(ConsentRecord)).all()], ["no_publish"])
            self.assertIn(self.ann.id, publish_privacy.blurred_people(s))

    def test_registered_face_and_tracking_off_keep_nothing(self):
        self.seen = [DetectedFace(unit(0), (100.0, 40.0, 300.0, 270.0), 0.9)]
        self.assertIsNone(self.answer())
        self.seen = [self.guest]
        with Session(self.engine) as s:
            visitor_service.save_settings(s, {"enabled": False})
        self.assertIsNone(self.answer())
        with Session(self.engine) as s:
            self.assertEqual(s.exec(select(Visitor)).all(), [])


if __name__ == "__main__":
    unittest.main()
