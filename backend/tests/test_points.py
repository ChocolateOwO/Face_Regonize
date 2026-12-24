"""Activity points: the player picker, start/end signals, counts, and the one consent question."""
import importlib
import sqlite3
import unittest
from datetime import timedelta

import test_visitors as base
from test_visitors import T0, face

from app.models.models import ConsentRecord, PointPlay, Visitor
from app.services import import_service, point_service as ps


class PointTest(unittest.TestCase):
    setUp, see, rows = base.VisitorTest.setUp, base.VisitorTest.see, base.VisitorTest.rows

    def at(self, seconds):
        return T0 + timedelta(seconds=seconds)

    def stay(self, emb, seconds, zone="Game", px=200.0):
        for t in range(0, seconds + 1, 2):
            self.see(emb, at=t, camera=zone, px=px)

    def counts(self, at=0):
        return {r["zone"]: r for r in ps.counts(self.s, T0.date(), T0.date(), now=self.at(at))}

    def test_picker_is_off_until_an_admin_turns_it_on(self):
        self.stay(face(1), 2)
        self.assertEqual(ps.players(self.s, "Game", now=self.at(2))["people"], [])
        ps.save_setup(self.s, "Game", {"pick": True})
        people = ps.players(self.s, "Game", now=self.at(2))["people"]
        self.assertEqual(len(people), 1)
        self.assertTrue(people[0]["closest"])
        self.assertTrue(people[0]["photo"].startswith("data:image/jpeg;base64,"))

    def test_nearest_face_first_and_gone_faces_leave(self):
        ps.save_setup(self.s, "Game", {"pick": True})
        self.stay(face(1), 2, px=100.0)
        self.stay(face(2), 2, px=300.0)
        people = ps.players(self.s, "Game", now=self.at(2))["people"]
        self.assertEqual(people[0]["id"], ps.visitor_service.live_faces("Game", 10, self.at(2))[1][0])
        self.assertEqual([p["closest"] for p in people], [True, False])
        self.assertEqual(ps.players(self.s, "Game", now=self.at(60))["people"], [])

    def test_play_signals_are_idempotent_and_players_may_come_at_the_end(self):
        self.stay(face(1), 2)
        who = self.rows(Visitor)[0].id
        for _ in range(2):
            ps.record_play(self.s, "Game", "quiz", "r1", "start", [], now=self.at(0))
        for _ in range(2):
            ps.record_play(self.s, "Game", "quiz", "r1", "end", [who], now=self.at(30))
        rows = self.rows(PointPlay)
        self.assertEqual([(r.visitor_id, r.ended_at is not None) for r in rows], [(who, True)])
        played = self.counts(30)["Game"]["played"]
        self.assertEqual((played["total"], played["rounds"], played["seconds"], played["estimate"]), (1, 1, 30, False))

    def test_end_without_start_is_ignored_and_bad_input_refused(self):
        ps.record_play(self.s, "Game", "quiz", "r9", "end", [])
        self.assertEqual(self.rows(PointPlay), [])
        with self.assertRaises(ValueError):
            ps.record_play(self.s, "Game", "quiz", "", "start", [])
        with self.assertRaises(ValueError):
            ps.save_setup(self.s, "Game", {"mode": "slow"})

    def test_a_play_that_never_ends_counts_but_adds_no_time(self):
        ps.record_play(self.s, "Game", "quiz", "r1", "start", [], now=self.at(0))
        played = self.counts(ps.MAX_PLAY_SECONDS + 1)["Game"]["played"]
        self.assertEqual((played["rounds"], played["now"], played["seconds"]), (1, 0, 0))

    def test_passed_interested_and_estimate_are_separate_and_recomputed(self):
        self.stay(face(1), 2)    # walked past
        self.stay(face(2), 20)   # stayed
        row = self.counts(20)["Game"]
        self.assertEqual((row["passed"]["total"], row["interested"]["total"]), (2, 2))  # quick: seen is enough
        ps.save_setup(self.s, "Game", {"mode": "interest", "stay_seconds": 10})
        row = self.counts(20)["Game"]
        self.assertEqual((row["passed"]["total"], row["interested"]["total"], row["interested"]["now"]), (2, 1, 1))
        self.assertEqual((row["played"]["total"], row["played"]["estimate"]), (1, True))
        ps.save_setup(self.s, "Game", {"min_face_px": 500})
        self.assertEqual(self.counts(20)["Game"]["interested"]["total"], 0)


class OneConsentQuestionTest(unittest.TestCase):
    def test_a_plain_no_means_do_not_publish(self):
        for text in ("no", "ไม่ยินยอม", "ไม่ให้เผยแพร่", "decline"):
            self.assertEqual(import_service.parse_consent_value(text), "no_publish", text)
        self.assertEqual(import_service.parse_consent_value("ไม่ให้จำหน้า"), "declined")
        self.assertEqual(import_service.parse_consent_value("yes"), "consented")

    def test_old_no_answers_get_a_new_no_publish_record_but_staff_choices_stay(self):
        migration = importlib.import_module("app.migrations.018_old_no_means_no_publish")
        conn = sqlite3.connect(":memory:")
        self.addCleanup(conn.close)
        conn.execute(f"CREATE TABLE {ConsentRecord.__tablename__} "
                     "(id TEXT PRIMARY KEY, person_id TEXT, choice TEXT, source TEXT, recorded_at TEXT)")
        conn.executemany("INSERT INTO consentrecord VALUES (?, ?, ?, ?, ?)", [
            ("1", "a", "declined", "kiosk", "2026-01-01"), ("2", "b", "declined", "admin", "2026-01-01"),
            ("3", "c", "consented", "kiosk", "2026-01-01")])
        migration.upgrade(conn)
        migration.upgrade(conn)
        added = conn.execute("SELECT person_id, choice FROM consentrecord WHERE id LIKE 'm018-%'").fetchall()
        self.assertEqual(added, [("a", "no_publish")])
        self.assertEqual(conn.execute("SELECT COUNT(*) FROM consentrecord").fetchone()[0], 4)


if __name__ == "__main__":
    unittest.main()
