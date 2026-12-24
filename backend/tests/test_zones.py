"""Camera setup: the zone log, one pass per arrival, links, and deletion."""
import sys
import unittest
from datetime import timedelta
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.models.models import Visitor, ZonePass  # noqa: E402
from app.services import visitor_service as vs  # noqa: E402
from app.services import zone_service as zs  # noqa: E402
from tests.test_visitors import T0, VisitorTest, face  # noqa: E402

LINK = {"type": "hardware", "name": "Door light", "url": "http://10.0.0.9/arrived"}


class ZoneTest(unittest.TestCase):
    setUp = VisitorTest.setUp
    see = VisitorTest.see
    rows = VisitorTest.rows
    person = VisitorTest.person

    def camera(self, camera="cam1", zone="Front door", links=()):
        zs.save_camera(self.s, camera, {"name": "Door cam", "kind": "entrance", "zone": zone, "links": list(links)})

    def arrive(self, code=None, person_id=None, at=0, camera="cam1"):
        with mock.patch.object(zs, "_dispatch") as send:
            new = zs.arrived(self.s, camera, [(code, person_id)], now=T0 + timedelta(seconds=at))
        return new, send

    def test_camera_without_setup_records_nothing(self):
        self.assertEqual(self.arrive(self.see(face(1)))[0], 0)
        self.assertEqual(self.rows(ZonePass), [])

    def test_standing_there_is_one_pass_and_one_message(self):
        self.camera(links=[LINK])
        code = self.see(face(1))
        new, send = self.arrive(code)
        self.assertEqual(new, 1)
        links, message = send.call_args.args
        self.assertEqual((links[0]["url"], message["zone"], message["codename"]), (LINK["url"], "Front door", code))
        new, send = self.arrive(code, at=100)
        self.assertEqual(new, 0)
        send.assert_not_called()
        self.assertEqual(self.arrive(code, at=1000)[0], 1)  # went away and came back

    def test_place_is_shared_with_visitor_visits(self):
        self.camera()
        self.see(face(1))
        self.assertEqual(vs.get_settings(self.s)["zones"], {"cam1": "Front door"})
        zs.remove_camera(self.s, "cam1")
        self.assertEqual((vs.get_settings(self.s)["zones"], zs.setup(self.s)), ({}, {}))

    def test_greeting_is_off_until_chosen(self):
        self.camera()
        with mock.patch.object(zs, "_greet") as greet:
            zs.arrived(self.s, "cam1", [(None, self.person(face(1)))], now=T0)
        greet.assert_not_called()

    def test_greets_registered_people_by_call_name_once(self):
        zs.save_camera(self.s, "cam1", {"kind": "entrance", "zone": "Front door", "greet": True})
        person_id = self.person(face(1))
        stranger = self.see(face(2))
        with mock.patch.object(zs, "_greet") as greet:
            zs.arrived(self.s, "cam1", [(None, person_id), (stranger, None)], now=T0)
            zs.arrived(self.s, "cam1", [(None, person_id)], now=T0 + timedelta(seconds=60))
            greet.assert_called_once_with("สวัสดีครับ คุณSom")
            greet.reset_mock()
            self.s.get(zs.Person, person_id).call_as = "พี่บอส"
            zs.arrived(self.s, "cam1", [(None, person_id)], now=T0 + timedelta(seconds=1000))
            greet.assert_called_once_with("สวัสดีครับ พี่บอส")

    def test_registered_person_is_named_when_codenames_are_off(self):
        vs.save_settings(self.s, {"enabled": False})
        self.camera()
        pid = self.person(face(1))
        self.assertEqual(self.arrive(person_id=pid)[0], 1)
        self.assertEqual(zs.passes(self.s)[0]["name"], "Som Chai")
        vs.forget_person(self.s, pid)
        self.s.commit()
        self.assertEqual(zs.passes(self.s), [])

    def test_deleting_a_codename_deletes_its_passes(self):
        self.camera()
        self.arrive(self.see(face(1)))
        vs._delete_visitor(self.s, self.rows(Visitor)[0])
        self.s.commit()
        self.assertEqual(self.rows(ZonePass), [])

    def test_two_apps_read_the_same_place(self):
        self.camera()
        pid = self.person(face(1))
        self.arrive(person_id=pid)
        first = zs.present(self.s, "Front door", now=T0 + timedelta(seconds=5))
        self.assertEqual(first, zs.present(self.s, "Front door", now=T0 + timedelta(seconds=5)))
        self.assertEqual((first["faces_now"], first["unknown_now"], first["people"][0]["name"]), (1, 0, "Som Chai"))
        self.assertEqual(zs.names(self.s), ["Front door"])
        self.assertEqual(zs.present(self.s, "Hall", now=T0)["people"], [])
        self.assertEqual(zs.present(self.s, "Front door", now=T0 + timedelta(seconds=100))["people"], [])

    def test_one_person_seen_both_ways_is_one_pass(self):
        self.camera()
        pid = self.person(face(1))
        code = self.see(face(1), person_id=pid)
        self.assertEqual(self.arrive(person_id=pid)[0], 1)  # plain look
        self.assertEqual(self.arrive(code, pid, at=1)[0], 0)  # identify, with a codename
        self.assertEqual(self.arrive(code, at=2)[0], 0)
        self.assertEqual(len(self.rows(ZonePass)), 1)

    def test_frames_from_other_programs(self):
        pid = self.person(face(1))
        with mock.patch.object(zs, "_sources", {}):
            zs.looked(self.s, "PC_camera", [{"person_id": pid}])
            self.assertEqual((zs.sources(), self.rows(ZonePass)), (["PC_camera"], []))  # not set up
            self.camera("PC_camera")
            zs.looked(self.s, "PC_camera", [{"status": "unknown"}, {"person_id": pid}])
            zs.looked(self.s, "", [{"person_id": pid}])
            self.assertEqual(len(self.rows(ZonePass)), 1)

    def test_bad_setup_is_refused(self):
        for entry in ({"kind": "nowhere"}, {"links": [{"type": "app", "url": "file:///etc"}]},
                      {"links": [{"type": "robot", "url": "http://x"}]}):
            with self.assertRaises(ValueError):
                zs.save_camera(self.s, "cam1", entry)


if __name__ == "__main__":
    unittest.main()
