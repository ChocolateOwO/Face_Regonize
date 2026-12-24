"""A camera that posts to /api/look feeds codenames, the point's counts and the who-is-playing list."""
from __future__ import annotations

import unittest
from datetime import date
from unittest.mock import patch

from sqlmodel import Session, select

from app.api import look as look_api
from app.models.models import Visitor, VisitorVisit, ZonePass
from app.services import look_service, point_service, visitor_service, zone_service
from test_robot_contract import ROBOT_PASSWORD, ContractCase, jpeg, multipart


class LookCodenameTests(ContractCase):
    def setUp(self):
        super().setUp()
        for target, name, value in [
            (visitor_service, "STORAGE_PATH", self.storage),
            (point_service, "recognition_index", look_service.recognition_index),
            (look_service.engine, "detect_faces_batch",
             lambda imgs, timings=None, lock_timeout=None: [list(self.faces) for _ in imgs]),
        ]:
            p = patch.object(target, name, value)
            p.start()
            self.addCleanup(p.stop)
        for cache in (visitor_service._live, visitor_service._pending, visitor_service._tracks,
                      visitor_service._votes):
            cache.clear()
            self.addCleanup(cache.clear)
        with Session(self.engine) as s:
            visitor_service.save_settings(s, {"enabled": True, "new_frames": 1, "min_face_px": 40})
            zone_service.save_camera(s, "cam-1", {"name": "Gate", "kind": "activity", "links": [], "zone": "Booth"})
            point_service.save_setup(s, "Booth", {"pick": True})
        self.robot = self.login("robot-hub", ROBOT_PASSWORD)

    def look(self, source, keep=True):
        fields = {"photo": jpeg(), "source": source, **({"keep": "true"} if keep else {})}
        status, out = self.call("POST", "/api/look", self.robot, *multipart(fields))
        self.assertEqual(status, 200, out)
        return out

    def rows(self, model):
        with Session(self.engine) as s:
            return s.exec(select(model)).all()

    def playing(self):
        status, out = self.call("GET", "/api/zones/players?zone=Booth", self.robot)
        self.assertEqual(status, 200, out)
        return {p["codename"] for p in out["people"]}

    def check_counted(self, codes):
        self.assertEqual(len(codes), 2)
        self.assertEqual(self.playing(), codes)
        self.assertEqual((len(self.rows(VisitorVisit)), len(self.rows(ZonePass))), (2, 2))
        with Session(self.engine) as s:
            booth = next(r for r in point_service.counts(s, date.today(), date.today()) if r["zone"] == "Booth")
        self.assertEqual((booth["passed"]["total"], booth["interested"]["total"]), (2, 2))

    def test_a_set_up_camera_is_recorded(self):
        out = self.look("cam-1")
        self.assertIs(out["kept"], True)
        self.check_counted({f["codename"] for f in out["faces"]})

    def test_without_keep_it_counts_but_writes_no_picture(self):
        first = self.look("cam-1", keep=False)
        second = self.look("cam-1", keep=False)
        self.assertIs(first["kept"], False)
        codes = {f["codename"] for f in first["faces"]}
        self.assertEqual(codes, {f["codename"] for f in second["faces"]})
        self.check_counted(codes)
        self.assertEqual([p for p in self.storage.rglob("*") if p.is_file() and p.suffix == ".jpg"], [])

    def test_batch_is_recorded_the_same_way(self):
        boundary = "----lookbatch"
        body = (f'--{boundary}\r\nContent-Disposition: form-data; name="photos"; filename="f.jpg"\r\n'
                f"Content-Type: image/jpeg\r\n\r\n".encode() + jpeg() +
                f'\r\n--{boundary}\r\nContent-Disposition: form-data; name="sources"\r\n\r\ncam-1\r\n'
                f"--{boundary}\r\nContent-Disposition: form-data; name=\"keep\"\r\n\r\ntrue\r\n"
                f"--{boundary}--\r\n".encode())
        status, out = self.call("POST", "/api/look/batch", self.robot, body,
                                f"multipart/form-data; boundary={boundary}")
        self.assertEqual(status, 200, out)
        self.assertIs(out["items"][0]["kept"], True)
        self.check_counted({f["codename"] for f in out["items"][0]["faces"]})

    def test_other_cameras_and_codenames_off_record_nothing(self):
        out = self.look("cam-9")
        with Session(self.engine) as s:
            visitor_service.save_settings(s, {"enabled": False})
        off = self.look("cam-1")
        for result in (out, off):
            self.assertIs(result["kept"], False)
            self.assertNotIn("codename", result["faces"][0])
        self.assertEqual((self.rows(Visitor), self.playing()), ([], set()))


if __name__ == "__main__":
    unittest.main()
