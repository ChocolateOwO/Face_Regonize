"""Realtime Google Sheet sync, over ASGI on a temporary database. Detection is faked."""
from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlmodel import Session, select

from app.models.models import ConsentRecord, ImportJob, Person
from app.api import imports as imports_api
from app.face_recognition.engine import DetectedFace
from app.face_recognition.index import RecognitionIndex
from app.services import import_service, sheet_autosync, storage_service
from test_robot_contract import STATION_PASSWORD, ContractCase, jpeg, unit

SHEET = "https://docs.google.com/spreadsheets/d/abc123/edit"


class SheetAutoSyncTests(ContractCase):
    def setUp(self):
        super().setUp()
        face = DetectedFace(unit(9), (10.0, 10.0, 200.0, 220.0), 0.95)
        self.sheet_csv = b""
        for target, name, value in (
            (import_service, "engine", self.engine),
            (import_service, "detect_faces", lambda img, **kw: [face]),
            (import_service, "_download_image_bytes", lambda url: jpeg()),
            (import_service, "recognition_index", RecognitionIndex()),
            (storage_service, "PEOPLE_DIR", self.storage / "people"),
            (imports_api, "fetch_sheet_csv", lambda url: self.sheet_csv),
            (sheet_autosync, "engine", self.engine),
            (sheet_autosync, "fetch_sheet_csv", lambda url: self.sheet_csv),
        ):
            p = patch.object(target, name, value)
            p.start()
            self.addCleanup(p.stop)
        self.station = self.login("station", STATION_PASSWORD)

    def turn(self, on=True):
        body = {"on": on, "url": SHEET, "name_column": "Name", "photo_column": "Photo"}
        status, out = self.call("PUT", "/api/import/sheet/auto", self.station,
                                json.dumps(body).encode(), "application/json")
        self.assertEqual(status, 200, out)
        return out

    def names(self):
        with Session(self.engine) as s:
            return sorted(p.first_name for p in s.exec(select(Person)).all() if p.first_name.startswith("Zz"))

    def jobs(self):
        with Session(self.engine) as s:
            return len(s.exec(select(ImportJob)).all())

    def test_off_reads_nothing(self):
        self.sheet_csv = b"Name,Photo\nZzAnn,http://x/a.jpg\n"
        self.assertEqual(sheet_autosync.check_once(), "off")
        self.assertEqual(self.names(), [])

    def test_imports_new_rows_once_and_stops(self):
        self.turn()
        self.sheet_csv = b"Name,Photo\nZzAnn,http://x/a.jpg\n"
        self.assertEqual(sheet_autosync.check_once(), "imported")
        self.assertEqual(sheet_autosync.check_once(), "unchanged")
        self.assertEqual(self.jobs(), 1)
        self.sheet_csv += b"ZzBob,http://x/b.jpg\n"
        self.assertEqual(sheet_autosync.check_once(), "imported")
        self.assertEqual(self.names(), ["ZzAnn", "ZzBob"])
        self.turn(on=False)
        self.sheet_csv += b"ZzCat,http://x/c.jpg\n"
        self.assertEqual(sheet_autosync.check_once(), "off")
        self.assertEqual(self.names(), ["ZzAnn", "ZzBob"])

    def test_bad_column_is_reported_and_imports_nothing(self):
        self.turn()
        self.sheet_csv = b"Who,Photo\nZzAnn,http://x/a.jpg\n"
        self.assertEqual(sheet_autosync.check_once(), "error")
        with Session(self.engine) as s:
            self.assertIn("Name", sheet_autosync.status(s)["last_error"])
        self.assertEqual(self.names(), [])

    def test_kiosk_answer_is_not_overwritten(self):
        self.turn()
        self.sheet_csv = b"Name,Photo,PDPA consent\nZzAnn,http://x/a.jpg,Yes\n"
        sheet_autosync.check_once()
        with Session(self.engine) as s:
            person = s.exec(select(Person).where(Person.first_name == "ZzAnn")).one()
            person_id = person.id
            s.add(ConsentRecord(person_id=person_id, choice="declined", source="kiosk"))
            s.commit()
        self.sheet_csv = b"Name,Photo,PDPA consent\nZzAnn,http://x/a2.jpg,No\n"
        sheet_autosync.check_once()
        self.sheet_csv = b"Name,Photo,PDPA consent\nZzAnn,http://x/a3.jpg,Yes\n"
        sheet_autosync.check_once()
        with Session(self.engine) as s:
            records = s.exec(select(ConsentRecord).where(ConsentRecord.person_id == person_id).order_by(ConsentRecord.recorded_at)).all()
        self.assertEqual([(r.source, r.choice) for r in records],
                         [("registration", "consented"), ("kiosk", "declined")])

    def test_two_previews_never_overwrite_each_other(self):
        def job(csv):
            df, _ = import_service.parse_spreadsheet(csv, "sheet.csv")
            with Session(self.engine) as s:
                rows = import_service.sheet_preview_rows(s, df, "Name", "Photo")
                return import_service.create_sheet_job(s, rows, "t", None).id

        first = job(b"Name,Photo\nZzAnn,http://x/a.jpg\n")
        second = job(b"Name,Photo\nZzBob,http://x/b.jpg\n")  # same id picked
        import_service.run_import_job(first, "update")
        import_service.run_import_job(second, "update")
        self.assertEqual(self.names(), ["ZzAnn", "ZzBob"])


if __name__ == "__main__":
    unittest.main()
