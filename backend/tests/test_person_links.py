"""Look-alike review: same person / different people, on a temporary database."""
from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import numpy as np
from sqlmodel import Session

from app.api import duplicates as duplicates_api
from app.api import people as people_api
from app.api import recognition as recognition_api
from app.face_recognition.index import RecognitionIndex
from app.models.models import ConsentRecord, Person
from app.services import person_links
from app.services.consent_mask import declined_ids
from test_robot_contract import STATION_PASSWORD, ContractCase, unit


class PersonLinkTests(ContractCase):
    def setUp(self):
        super().setUp()
        self.index = RecognitionIndex()
        for target in (duplicates_api, people_api):
            p = patch.object(target, "recognition_index", self.index)
            p.start()
            self.addCleanup(p.stop)
        self.station = self.login("station", STATION_PASSWORD)
        self.face = unit(7)
        with Session(self.engine) as s:
            for name in ("ZzReal", "ZzAlias"):
                s.add(Person(id=name, participant_id=name, first_name=name, image_path="people/x.jpg",
                             embedding=self.face.astype(np.float32).tobytes()))
            s.commit()
            self.index.rebuild([s.get(Person, "ZzReal"), s.get(Person, "ZzAlias")])

    def post(self, path, body):
        status, out = self.call("POST", f"/api/duplicates/{path}", self.station,
                                json.dumps(body).encode(), "application/json")
        self.assertEqual(status, 200, out)

    def pairs(self):
        _, out = self.call("GET", "/api/duplicates", self.station)
        return [{p["a"]["id"], p["b"]["id"]} for p in out["pairs"] if p["a"]["id"].startswith("Zz")]

    def shown(self):
        return self.index.match_batch(self.face.reshape(1, -1), 0.45)[0].person_id

    def test_same_person_answers_with_the_chosen_name_and_can_be_undone(self):
        self.assertEqual(self.pairs(), [{"ZzReal", "ZzAlias"}])
        self.assertEqual(self.shown(), "ZzReal")
        self.post("same", {"keep_id": "ZzAlias", "other_ids": ["ZzReal"]})
        self.assertEqual(self.pairs(), [])
        self.assertEqual(self.shown(), "ZzAlias")
        self.assertEqual({row["participant_id"] for row in self.index.snapshot()}, {"ZzAlias"})
        self.post("same", {"keep_id": "ZzReal", "other_ids": ["ZzAlias"]})  # switch the shown name
        self.assertEqual(self.shown(), "ZzReal")
        self.post("separate", {"person_id": "ZzAlias"})
        self.assertEqual(self.pairs(), [{"ZzReal", "ZzAlias"}])

    def test_same_name_is_suggested_and_several_records_merge_at_once(self):
        with Session(self.engine) as s:
            for name, key in (("ZzThird", 8), ("ZzFourth", 9)):
                s.add(Person(id=name, participant_id=name, first_name="ZzSame", image_path="people/x.jpg",
                             embedding=unit(key).astype(np.float32).tobytes()))
            s.commit()
        self.assertIn({"ZzThird", "ZzFourth"}, self.pairs())
        self.post("same", {"keep_id": "ZzReal", "other_ids": ["ZzAlias", "ZzThird", "ZzFourth"]})
        self.assertEqual(self.pairs(), [])
        with Session(self.engine) as s:
            self.assertEqual(set(person_links.links(s).values()), {"ZzReal"})

    def test_different_people_are_not_asked_again(self):
        self.post("different", {"keep_id": "ZzReal", "other_id": "ZzAlias"})
        self.assertEqual(self.pairs(), [])

    def test_a_decline_covers_the_linked_record(self):
        with Session(self.engine) as s:
            s.add(ConsentRecord(person_id="ZzAlias", choice="declined"))
            s.commit()
            self.assertEqual(declined_ids(s, ["ZzReal"]), set())
            person_links.same_person(s, "ZzReal", ["ZzAlias"], None)
            self.assertIn("ZzReal", declined_ids(s, ["ZzReal"]))
            self.assertEqual(recognition_api.group_ids(s, ["ZzReal"]), {"ZzReal", "ZzAlias"})

    def test_linked_record_cannot_be_deleted(self):
        self.post("same", {"keep_id": "ZzReal", "other_ids": ["ZzAlias"]})
        status, out = self.call("DELETE", "/api/people/ZzAlias", self.station)
        self.assertEqual(status, 409, out)


if __name__ == "__main__":
    unittest.main()
