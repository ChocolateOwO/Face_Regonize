"""A changed consent answer renders the published photos again from originals."""
import unittest
from unittest import mock

from app.models.models import ConsentRecord
from app.services import consent_apply_service as cas
from test_photo_regeneration import RegenerationTestCase


class ConsentApplyTest(RegenerationTestCase):
    def setUp(self):
        super().setUp()
        self.batch.status = "ready"
        self.session.add(self.batch)
        self.session.commit()
        for name, value in (("STORAGE_PATH", self.storage),
                            ("PHOTO_BATCHES_DIR", self.photo_batches_dir)):
            patcher = mock.patch.object(cas, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def answer(self, choice, unmask):
        self.session.add(ConsentRecord(person_id=self.declined.id, choice=choice, source="admin"))
        self.session.commit()
        result = cas.apply(self.session, self.declined.id, unmask=unmask)
        self.session.refresh(self.declined_face)
        return result

    def test_published_copy_follows_the_answer_both_ways(self):
        original = (self.storage / self.photo.original_path).read_bytes()
        self.assertEqual(self.answer("declined", unmask=False)["updated"], 1)
        self.assertTrue(self.declined_face.blurred)
        masked = self.media.read_bytes()

        # A consent that did not come from staff leaves the face blurred.
        self.assertEqual(self.answer("consented", unmask=False)["updated"], 0)
        self.assertEqual(self.media.read_bytes(), masked)

        self.assertEqual(self.answer("consented", unmask=True)["updated"], 1)
        self.assertFalse(self.declined_face.blurred)
        self.assertNotEqual(self.media.read_bytes(), masked)
        self.assertEqual((self.storage / self.photo.original_path).read_bytes(), original)


if __name__ == "__main__":
    unittest.main()
