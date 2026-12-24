"""Codename tracking: visits, learning, linking, consent, rewards, deletion."""
import sys
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest import mock

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlmodel import Session, SQLModel, create_engine, select  # noqa: E402

from app.models.models import (ConsentRecord, Person, Visitor, VisitorSample,  # noqa: E402
                               VisitorVisit)
from app.services import visitor_service as vs  # noqa: E402


def face(axis, mix=0.0):
    """A unit vector; `mix` tilts it toward another axis (similarity = 1 - mix)."""
    v = np.zeros(512, dtype=np.float32)
    v[axis] = 1 - mix
    v[500] = float(np.sqrt(1 - (1 - mix) ** 2))
    return v


T0 = datetime(2026, 1, 1, 10, 0, 0)


class VisitorTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        patch = mock.patch.object(vs, "STORAGE_PATH", Path(tmp.name))
        patch.start()
        self.addCleanup(patch.stop)
        engine = create_engine("sqlite://")
        SQLModel.metadata.create_all(engine)
        self.s = Session(engine)
        self.addCleanup(self.s.close)
        vs._pending.clear()
        vs._tracks.clear()
        vs._live.clear()
        vs.save_settings(self.s, {"enabled": True, "new_frames": 1})

    def see(self, emb, at=0, person_id=None, camera="cam1", px=200.0, **more):
        return vs.observe(self.s, camera=camera, embedding=emb, det_score=0.9, face_px=px,
                          person_id=person_id, crop=np.zeros((50, 50, 3), np.uint8),
                          now=T0 + timedelta(seconds=at), **more)

    def rows(self, model):
        return self.s.exec(select(model)).all()

    def person(self, emb):
        p = Person(participant_id="P1", first_name="Som", last_name="Chai", image_path="x",
                   embedding=emb.tobytes())
        self.s.add(p)
        self.s.commit()
        return p.id

    def test_deleted_pictures_leave_the_memory_copy(self):
        first = self.see(face(1))
        self.assertEqual(self.see(face(1), at=5), first)  # the copy is in memory now
        vs._delete_visitor(self.s, self.rows(Visitor)[0])
        self.s.commit()
        self.see(face(2), at=10)  # same number of pictures as before, but not the same ones
        self.assertNotEqual(self.see(face(1), at=20), first)
        self.assertEqual(len(self.rows(Visitor)), 2)

    def test_turned_head_keeps_its_codename_and_teaches_nothing(self):
        here, turned = (100, 100, 300, 350), (130, 100, 320, 350)
        first = self.see(face(1), bbox=here)
        self.assertEqual(self.see(face(2), at=1, bbox=turned, frontal=False), first)
        self.assertEqual(self.see(face(3), at=3, bbox=turned, frontal=False), first)
        self.assertEqual(len(self.rows(Visitor)), 1)
        self.assertEqual(len(self.rows(VisitorSample)), 1)

    def test_two_new_faces_at_once_both_get_a_codename(self):
        vs.save_settings(self.s, {"new_frames": 3})
        now = datetime(2026, 12, 24, 12)
        first = [vs._confirmed(face(a), now, vs.get_settings(self.s)) for a in (1, 2)]
        second = [vs._confirmed(face(a), now, vs.get_settings(self.s)) for a in (1, 2)]
        third = [vs._confirmed(face(a), now, vs.get_settings(self.s)) for a in (2, 1)]
        self.assertEqual((first, second, third), ([False, False], [False, False], [True, True]))

    def test_side_face_never_starts_a_codename(self):
        self.assertIsNone(self.see(face(1), bbox=(0, 0, 200, 250), frontal=False))
        self.assertEqual(self.rows(Visitor), [])

    def test_place_alone_never_joins_two_people(self):
        here = (100, 100, 300, 350)
        first = self.see(face(1), bbox=here)
        # a clear look at somebody else standing in the same place
        second = self.see(face(2), at=1, bbox=here)
        self.assertNotEqual(second, first)
        # a side face somewhere else, or long after, or on another camera
        self.assertIsNone(self.see(face(3), at=1, bbox=(600, 100, 800, 350), frontal=False))
        self.assertIsNone(self.see(face(3), at=60, bbox=here, frontal=False))
        self.assertIsNone(self.see(face(3), at=1, bbox=here, frontal=False, camera="cam2"))

    def test_merge_folds_one_codename_into_another(self):
        a = self.see(face(1))
        b = self.see(face(2), at=600, camera="cam2")
        rows = {v.codename: v for v in self.rows(Visitor)}
        vs.merge(self.s, rows[b], rows[a])
        self.assertEqual([v.codename for v in self.rows(Visitor)], [a])
        self.assertEqual(len(self.rows(VisitorVisit)), 2)
        self.assertEqual(self.see(face(2), at=700), a)  # both looks are known now
        for sample in self.rows(VisitorSample):
            self.assertTrue((vs.STORAGE_PATH / sample.image_path).exists())

    def folders(self):
        """Folder of every kept picture; each file must really be there."""
        paths = [s.image_path for s in self.rows(VisitorSample)]
        for path in paths:
            self.assertTrue((vs.STORAGE_PATH / path).is_file(), path)
        return {path.rsplit("/", 1)[0] for path in paths}

    def test_pictures_are_filed_by_registration(self):
        name = self.see(face(1))
        self.assertEqual(self.folders(), {f"visitors/codename/{name}"})
        vs.link_person(self.s, self.person(face(1)))
        self.assertEqual(self.folders(), {"visitors/registered/P1_Som_Chai"})
        self.assertFalse((vs.STORAGE_PATH / f"visitors/codename/{name}").exists())
        visitor, = self.rows(Visitor)
        visitor.person_id, visitor.staff_only = None, True
        self.s.add(visitor)
        self.s.commit()
        vs.file_samples(self.s, visitor)
        self.assertEqual(self.folders(), {f"visitors/codename/{name}"})

    def test_a_name_cannot_leave_the_pictures_folder(self):
        self.see(face(1))
        pid = self.person(face(1))
        person = self.s.get(Person, pid)
        person.participant_id, person.first_name, person.last_name = "..", "a/b\\c", ".."
        self.s.add(person)
        self.s.commit()
        vs.link_person(self.s, pid)
        folder, = self.folders()
        self.assertEqual(folder.split("/")[:2], ["visitors", "registered"])
        self.assertEqual(len(folder.split("/")), 3)

    def test_merge_refuses_two_different_participants(self):
        a, b = self.see(face(1)), self.see(face(2), at=600)
        rows = {v.codename: v for v in self.rows(Visitor)}
        rows[a].person_id, rows[b].person_id = "p1", "p2"
        with self.assertRaises(ValueError):
            vs.merge(self.s, rows[a], rows[b])
        with self.assertRaises(ValueError):
            vs.merge(self.s, rows[a], rows[a])

    def test_two_codenames_of_one_person_become_one(self):
        first, second = self.see(face(1)), self.see(face(2), at=600)
        pid = self.person(face(1))
        for v in self.rows(Visitor):
            v.person_id = pid
        self.s.commit()
        self.assertEqual(self.see(face(2), at=601), first)
        self.assertEqual([v.codename for v in self.rows(Visitor)], [first])
        self.assertEqual(vs.names(self.s, [first, second, None]), {first: "Som Chai"})

    def test_a_new_view_is_learned_and_can_be_forgotten(self):
        name = self.see(face(1))
        for at in range(1, 7):
            self.see(face(1), at=at)  # the same picture again teaches nothing
        self.assertEqual(len(self.rows(VisitorSample)), 1)
        self.assertEqual(self.see(face(1, 0.4), at=8), name)  # similarity 0.6: another view
        self.assertEqual(len(self.rows(VisitorSample)), 2)
        self.assertEqual(vs.forget_samples(self.s, self.rows(Visitor)[0]), 1)
        self.assertEqual(len(self.rows(VisitorSample)), 1)

    def test_a_view_close_to_another_codename_is_not_learned(self):
        self.see(face(1))
        other = np.zeros(512, dtype=np.float32)
        other[500] = 1
        self.see(other, at=600)
        self.see(face(1, 0.3), at=601)  # 0.7 to one, 0.71 to the other
        self.assertEqual(len(self.rows(VisitorSample)), 2)

    def test_landmarks_tell_front_from_side(self):
        box = (0, 0, 200, 250)
        front = [(60, 100), (140, 100), (100, 145), (70, 185), (130, 185)]
        side = [(150, 100), (158, 100), (185, 145), (150, 185), (158, 185)]
        self.assertTrue(vs.is_frontal(np.array(front), box))
        self.assertFalse(vs.is_frontal(np.array(side), box))
        self.assertTrue(vs.is_frontal(None, box))

    def test_off_by_default_setting(self):
        self.assertFalse(vs.DEFAULTS["enabled"])

    def test_same_face_keeps_codename_and_one_visit(self):
        first = self.see(face(1))
        self.assertEqual(first, self.see(face(1), at=10))
        self.assertEqual(len(self.rows(VisitorVisit)), 1)
        self.assertEqual(len(self.rows(VisitorSample)), 1)

    def test_return_after_gap_is_new_visit(self):
        self.see(face(1))
        self.see(face(1), at=1000)
        self.assertEqual(len(self.rows(Visitor)), 1)
        self.assertEqual(len(self.rows(VisitorVisit)), 2)

    def test_zone_joins_cameras(self):
        vs.save_settings(self.s, {"zones": {"cam1": "hall", "cam2": "hall"}})
        self.see(face(1))
        self.see(face(1), at=5, camera="cam2")
        visit, = self.rows(VisitorVisit)
        self.assertEqual(visit.cameras, ["cam1", "cam2"])

    def test_different_face_and_unsure_face(self):
        self.see(face(1))
        self.see(face(2))
        self.assertEqual(len(self.rows(Visitor)), 2)
        self.assertIsNone(self.see(face(1, mix=0.6)))  # 0.40: unsure
        self.assertEqual(len(self.rows(Visitor)), 2)

    def test_new_face_needs_several_frames(self):
        vs.save_settings(self.s, {"new_frames": 3})
        self.assertIsNone(self.see(face(1)))
        self.assertIsNone(self.see(face(2), at=1))  # a one-off bad frame
        self.assertIsNone(self.see(face(1), at=2))
        self.assertIsNotNone(self.see(face(1), at=3))
        self.assertEqual(len(self.rows(Visitor)), 1)

    def test_a_still_photo_needs_no_second_frame(self):
        vs.save_settings(self.s, {"new_frames": 3})
        self.assertIsNotNone(vs.observe(self.s, camera="photobooth", embedding=face(1), det_score=0.9,
                                        face_px=200.0, person_id=None, now=T0, still=True))

    def test_old_frames_do_not_count(self):
        vs.save_settings(self.s, {"new_frames": 2})
        self.assertIsNone(self.see(face(1)))
        self.assertIsNone(self.see(face(1), at=60))
        self.assertIsNotNone(self.see(face(1), at=61))

    def test_new_codename_learns_several_pictures_at_once(self):
        for at in range(8):
            self.see(face(1, mix=0.0 if at % 2 == 0 else 0.3), at=at)
        self.assertEqual(len(self.rows(VisitorSample)), 2)  # near-copies are skipped

    def test_small_face_does_not_create(self):
        self.assertIsNone(self.see(face(1), px=20))

    def test_registration_links_history(self):
        name = self.see(face(1))
        pid = self.person(face(1))
        self.assertEqual(vs.link_person(self.s, pid), [name])
        self.assertEqual(name, self.see(face(1), at=20, person_id=pid))

    def test_weak_match_never_names_a_codename(self):
        self.see(face(1))
        pid = self.person(face(3))
        for at in range(1, 8):
            self.see(face(1, mix=0.5), at=at, person_id=pid)  # their index says pid
        self.assertEqual([v.person_id for v in self.rows(Visitor)], [None])

    def test_name_waits_for_several_frames(self):
        pid = self.person(face(1))
        name = self.see(face(1), person_id=pid)  # codename at once
        visitor, = self.rows(Visitor)
        self.assertIsNone(visitor.person_id)
        for at in range(1, 5):
            self.assertEqual(name, self.see(face(1), at=at, person_id=pid))
        self.assertEqual(self.rows(Visitor)[0].person_id, pid)

    def test_two_close_registrations_are_nobody(self):
        one = face(1)
        two = face(1, mix=0.05)  # 0.95 alike: the same face registered twice
        pid = self.person(one)
        self.s.add(Person(participant_id="P2", first_name="Som", last_name="Ying", image_path="x",
                          embedding=two.tobytes()))
        self.s.commit()
        for at in range(12):
            self.see(one, at=at, person_id=pid)
        visitor, = self.rows(Visitor)
        self.assertIsNone(visitor.person_id)
        near = vs.candidates(self.s, [visitor])[visitor.id]
        self.assertEqual(len(near), 2)  # staff choose

    def test_staff_unlink_stays_unlinked(self):
        pid = self.person(face(1))
        for at in range(6):
            self.see(face(1), at=at)
        visitor, = self.rows(Visitor)
        self.assertEqual(visitor.person_id, pid)
        visitor.person_id, visitor.staff_only = None, True
        self.s.add(visitor)
        self.s.commit()
        for at in range(6, 18):
            self.see(face(1), at=at, person_id=pid)
        self.assertIsNone(self.rows(Visitor)[0].person_id)

    def test_declined_is_not_stored(self):
        pid = self.person(face(1))
        self.s.add(ConsentRecord(person_id=pid, choice="declined", source="kiosk"))
        self.s.commit()
        self.assertIsNone(self.see(face(1), person_id=pid))
        self.assertEqual(self.rows(Visitor), [])

    def answer(self, person_id, choice, at):
        self.s.add(ConsentRecord(person_id=person_id, choice=choice, source="admin",
                                 recorded_at=T0 + timedelta(seconds=at)))
        self.s.commit()
        vs.consent_changed(self.s, person_id)

    def test_saying_no_keeps_history_and_moves_the_pictures_both_ways(self):
        codename = self.see(face(1))
        pid = self.person(face(1))
        self.answer(pid, "declined", 1)
        sample, = self.rows(VisitorSample)
        self.assertEqual(self.rows(Visitor)[0].person_id, pid)  # their history, under their name
        self.assertEqual(len(self.rows(VisitorVisit)), 1)
        self.assertIn("visitors/declined/", sample.image_path)
        self.assertTrue((vs.STORAGE_PATH / sample.image_path).is_file())
        self.assertEqual(vs._scores(self.s, face(1)), {})  # not used to recognize
        self.assertIsNone(self.see(face(1), at=2, person_id=pid))
        self.answer(pid, "consented", 3)
        sample, = self.rows(VisitorSample)
        self.assertIn("visitors/registered/", sample.image_path)
        self.assertEqual(self.see(face(1), at=4, person_id=pid), codename)

    def test_declined_pictures_are_deleted_only_when_a_time_is_set(self):
        self.see(face(1))
        pid = self.person(face(1))
        self.answer(pid, "declined", 0)
        later = T0 + timedelta(days=40)
        vs.purge(self.s, now=later)
        self.assertEqual(len(self.rows(VisitorSample)), 1)
        vs.save_settings(self.s, {"declined_retention_days": 30})
        vs.purge(self.s, now=later)
        self.assertEqual(self.rows(VisitorSample), [])
        self.assertEqual(len(self.rows(VisitorVisit)), 1)

    def test_names_can_be_switched_to_codenames_without_unlinking(self):
        codename = self.see(face(1))
        pid = self.person(face(1))
        vs.link_person(self.s, pid)
        self.assertEqual(vs.names(self.s, [codename]), {codename: "Som Chai"})
        vs.save_settings(self.s, {"show_names": False})
        self.assertEqual(vs.names(self.s, [codename]), {})
        self.assertEqual(self.rows(Visitor)[0].person_id, pid)

    def test_counts_each_person_once(self):
        self.see(face(1))
        self.see(face(1), at=3600)
        self.see(face(2))
        pid = self.person(face(1))
        vs.link_person(self.s, pid)
        day = T0.date()
        got = vs.counts(self.s, day, day)
        self.assertEqual((got["registered"], got["codename_only"], got["total"]), (1, 1, 2))
        self.answer(pid, "declined", 7200)
        got = vs.counts(self.s, day, day)
        self.assertEqual((got["registered"], got["total"], got["declined_approx"]), (0, 1, 1))
        self.assertEqual(vs.counts(self.s, day + timedelta(days=1), day + timedelta(days=1))["total"], 0)

    def test_reward_policies(self):
        self.see(face(1))
        visitor, = self.rows(Visitor)
        self.assertFalse(vs.claim_reward(self.s, visitor, "prize")["warn"])
        self.assertTrue(vs.claim_reward(self.s, visitor, "prize")["warn"])
        vs.save_settings(self.s, {"reward_policy": "block", "reward_limit": 3})
        self.assertTrue(vs.claim_reward(self.s, visitor, "prize")["allowed"])
        self.assertFalse(vs.claim_reward(self.s, visitor, "prize")["allowed"])

    def test_purge_only_when_set(self):
        self.see(face(1))
        later = T0 + timedelta(days=40)
        self.assertEqual(vs.purge(self.s, now=later), 0)
        vs.save_settings(self.s, {"retention_days": 30})
        self.assertEqual(vs.purge(self.s, now=later), 1)
        self.assertEqual(self.rows(VisitorSample), [])

    def test_bad_settings_refused(self):
        for bad in ({"new_threshold": 0.9}, {"reward_policy": "x"}, {"nope": 1}):
            with self.assertRaises(ValueError):
                vs.save_settings(self.s, bad)


if __name__ == "__main__":
    unittest.main()
