"""Look-alike review: same person / different people, on a temporary database."""
from __future__ import annotations

import json
import sys
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Event
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import numpy as np
from sqlmodel import Session

from node_agent import Agent
from app.api import duplicates as duplicates_api
from app.api import files as files_api
from app.api import people as people_api
from app.api import recognition as recognition_api
from app.face_recognition.index import RecognitionIndex
from app.models.models import ConsentRecord, Person, User
from app.services import person_links, storage_service
from app.services.consent_mask import declined_ids
from app.services.index_sync import rebuild_index
from test_robot_contract import ROBOT_PASSWORD, STATION_PASSWORD, ContractCase, hash_password, jpeg, multipart, unit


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

    def upload_face(self, path, vector, **fields):
        body, ctype = multipart({"photo": jpeg(), **fields})
        face = SimpleNamespace(embedding=vector, bbox=(0, 0, 100, 100), det_score=0.95)
        with patch.object(people_api, "detect_faces", return_value=[face]), \
                patch.object(storage_service, "PEOPLE_DIR", self.storage / "people"):
            return self.call("POST", path, self.station, body, ctype)

    def test_enrollment_alert_uses_reference_and_stays_private(self):
        reference_face = unit(60)
        status, ref = self.upload_face("/api/people/ZzReal/references", reference_face)
        self.assertEqual(status, 201, ref)
        status, person = self.upload_face("/api/people", reference_face,
                                         participant_id="QR-test", first_name="Guest", tags="qr")
        self.assertEqual(status, 200, person)
        self.assertNotIn("ZzReal", json.dumps(person))
        self.assertNotIn("duplicate", json.dumps(person))
        with Session(self.engine) as session:
            session.add(User(username="viewer", role="viewer", password_hash=hash_password("test-viewer-pass")))
            session.commit()
        viewer = self.login("viewer", "test-viewer-pass")
        for path in ("/api/duplicates", "/api/duplicates/sheet-alerts", "/api/people/ZzReal/references"):
            self.assertEqual(self.call("GET", path)[0], 401)
            self.assertEqual(self.call("GET", path, viewer)[0], 403)
        with patch.object(files_api, "STORAGE_PATH", self.storage):
            path = f"/api/files/{ref['image_path']}"
            self.assertEqual(self.call("GET", path, viewer)[0], 403)
            self.assertEqual(self.call("GET", path, self.station)[0], 200)
        status, report = self.call("GET", "/api/duplicates", self.station)
        self.assertEqual(status, 200, report)
        alert = next(pair for pair in report["pairs"] if pair.get("enrollment"))
        self.assertEqual(alert["a"]["id"], person["id"])
        self.assertEqual(alert["b"]["image_path"], ref["image_path"])
        status, pending = self.call("GET", "/api/duplicates/sheet-alerts", self.station)
        self.assertEqual(status, 200, pending)
        self.assertEqual(set(pending[0]), {"id", "created_at"})
        self.post("different", {"keep_id": person["id"], "other_id": "ZzReal"})
        _, report = self.call("GET", "/api/duplicates", self.station)
        self.assertFalse(any(pair.get("enrollment") for pair in report["pairs"]))
        _, still_pending = self.call("GET", "/api/duplicates/sheet-alerts", self.station)
        self.assertEqual(still_pending, pending)
        robot = self.login("robot-hub", ROBOT_PASSWORD)
        token = "relay-test-" * 4
        outbox = "/api/duplicates/sheet-alerts"
        delivered = outbox + "/delivered"
        body = json.dumps({"ids": [pending[0]["id"]]}).encode()
        for configured, credential, expected in (("", token, 401), ("", None, 401),
                                                  (token, "wrong-relay-token", 401),
                                                  (token, viewer, 403), (token, robot, 403)):
            with patch.object(duplicates_api.config, "FACE_DUPLICATE_RELAY_TOKEN", configured):
                self.assertEqual(self.call("GET", outbox, credential)[0], expected)
                self.assertEqual(self.call("POST", delivered, credential, body)[0], expected)
        with patch.object(duplicates_api.config, "FACE_DUPLICATE_RELAY_TOKEN", token):
            for path in ("/api/duplicates", "/api/people/ZzReal/references",
                         f"/api/files/{ref['image_path']}", "/api/auth/me"):
                self.assertEqual(self.call("GET", path, token)[0], 401, path)
            merge = json.dumps({"keep_id": person["id"], "other_ids": ["ZzReal"]}).encode()
            self.assertEqual(self.call("POST", "/api/duplicates/same", token, merge)[0], 401)
            self.assertEqual(self.call("GET", outbox, token), (200, pending))
            self.assertEqual(self.call("POST", delivered, token, body), (200, {"ok": True}))
        self.post("sheet-alerts/delivered", {"ids": [pending[0]["id"]]})  # Existing admin access and retry.
        self.assertEqual(self.call("GET", "/api/duplicates/sheet-alerts", self.station), (200, []))

    def test_reference_survives_rebuild_merge_rename_undo_and_deletion(self):
        reference_face = unit(60)
        status, ref = self.upload_face("/api/people/ZzReal/references", reference_face)
        self.assertEqual(status, 201, ref)
        self.post("same", {"keep_id": "ZzAlias", "other_ids": ["ZzReal"]})
        self.assertEqual(self.index.match_batch(reference_face[None, :], 0.45)[0].person_id, "ZzAlias")
        with Session(self.engine) as session:
            rebuild_index(session, self.index)
        self.assertEqual(self.index.match_batch(reference_face[None, :], 0.45)[0].person_id, "ZzAlias")
        self.assertIn("ZzAlias", {row["participant_id"] for row in self.index.snapshot()})
        self.post("separate", {"person_id": "ZzReal"})
        self.assertEqual(self.index.match_batch(reference_face[None, :], 0.45)[0].person_id, "ZzReal")
        body, ctype = multipart({"first_name": "New name"})
        status, out = self.call("PUT", "/api/people/ZzReal", self.station, body, ctype)
        self.assertEqual(status, 200, out)
        self.assertEqual(self.index.match_batch(reference_face[None, :], 0.45)[0].full_name, "New name")
        self.assertEqual(self.call("DELETE", "/api/people/ZzReal", self.station)[0], 200)
        self.assertFalse((self.storage / ref["image_path"]).exists())
        self.assertIsNone(self.index.match_batch(reference_face[None, :], 0.45)[0].person_id)

    def test_delete_cleans_up_a_concurrent_reference_upload(self):
        saved = Event()
        finish_upload = Event()
        save_photo = storage_service.save_face_reference
        reference_face = unit(60)

        def save_then_wait(*args):
            path = save_photo(*args)
            saved.set()
            self.assertTrue(finish_upload.wait(5))
            return path

        with patch.object(storage_service, "save_face_reference", side_effect=save_then_wait), ThreadPoolExecutor(2) as pool:
            upload = pool.submit(self.upload_face, "/api/people/ZzReal/references", reference_face)
            try:
                self.assertTrue(saved.wait(5))
                delete = pool.submit(self.call, "DELETE", "/api/people/ZzReal", self.station)
            finally:
                finish_upload.set()
            status, ref = upload.result()
            self.assertEqual(status, 201, ref)
            self.assertEqual(delete.result()[0], 200)

        self.assertFalse((self.storage / ref["image_path"]).exists())
        self.assertEqual(self.call("GET", "/api/people/ZzReal/references", self.station), (200, []))
        self.assertIsNone(self.index.match_batch(reference_face[None, :], 0.45)[0].person_id)

    def test_simultaneous_enrollments_create_one_alert(self):
        face = SimpleNamespace(embedding=unit(60), bbox=(0, 0, 100, 100), det_score=0.95)

        def sign_up(number):
            body, ctype = multipart({"photo": jpeg(), "participant_id": f"QR-{number}", "first_name": f"Guest {number}"})
            return self.call("POST", "/api/people", self.station, body, ctype)

        with patch.object(people_api, "detect_faces", return_value=[face]), \
                patch.object(storage_service, "PEOPLE_DIR", self.storage / "people"), ThreadPoolExecutor(2) as pool:
            responses = list(pool.map(sign_up, (1, 2)))
        self.assertEqual([status for status, _ in responses], [200, 200], responses)
        _, pending = self.call("GET", "/api/duplicates/sheet-alerts", self.station)
        self.assertEqual(len(pending), 1)


class NodeReferenceTests(unittest.TestCase):
    def test_node_loads_new_reference_when_remote_version_matches_local(self):
        agent = Agent("test", "http://127.0.0.1")
        reference = unit(60)
        snapshot = {"version": 1, "threshold": 0.45, "participants": [
            {"participant_id": "QR-1", "name": "Synthetic guest", "embedding": unit(0).tolist()}
        ]}
        with patch("node_agent.requests.get") as get:
            def refresh():
                get.return_value.content = json.dumps(snapshot).encode()
                get.return_value.json.return_value = snapshot
                self.assertTrue(agent.refresh_index())

            refresh()
            snapshot["participants"].append({
                "participant_id": "QR-1", "name": "Synthetic guest", "embedding": reference.tolist()
            })
            refresh()
            self.assertEqual(agent.index.match_batch(reference[None, :], agent.threshold)[0].person_id, "QR-1")
            local_version = agent.index.version()
            refresh()
            self.assertEqual(agent.index.version(), local_version)


if __name__ == "__main__":
    unittest.main()
