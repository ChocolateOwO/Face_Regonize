"""A changed consent answer renders the published photos again from originals."""
import unittest
from types import SimpleNamespace
from unittest import mock

import numpy as np

from app.face_recognition.index import RecognitionIndex
from app.models.models import ConsentRecord
from app.services import consent_apply_service as cas
from app.services import publish_privacy, video_render_overlay as overlay, visitor_service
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


    def test_do_not_publish_blurs_but_is_still_recognized(self):
        self.assertEqual(self.answer("no_publish", unmask=False)["updated"], 1)
        self.assertTrue(self.declined_face.blurred)
        self.assertEqual(self.declined_face.consent_status_at_processing, "no_publish")
        self.assertFalse(visitor_service.declined(self.session, self.declined.id))
        self.assertIn(self.declined.id, publish_privacy.blurred_people(self.session))


class PublishPrivacyTest(unittest.TestCase):
    def test_a_face_that_may_be_a_blurred_person_is_blurred(self):
        index = RecognitionIndex()
        one = np.zeros(512, dtype=np.float32)
        one[0] = 1
        index.rebuild([SimpleNamespace(id="p", first_name="a", last_name="b", participant_id="1",
                                       embedding=one.tobytes())])
        rows = np.zeros((3, 512), dtype=np.float32)
        for row, score in zip(rows, (0.40, 0.30, 0.90)):
            row[0], row[1] = score, (1 - score * score) ** 0.5
        self.assertEqual(publish_privacy.may_be(index, rows, {"p"}, 0.45), [True, False, True])
        self.assertEqual(publish_privacy.may_be(index, rows, set(), 0.45), [False] * 3)
        self.assertTrue(publish_privacy.face_blurred(None, publish_privacy.UNSURE))
        self.assertFalse(publish_privacy.face_blurred(None, "no_match"))

    def test_video_blur_removes_detail_only_around_the_face(self):
        frame = np.random.default_rng(1).integers(0, 255, (120, 160, 3), dtype=np.uint8)
        before = frame.copy()
        overlay.blur(frame, (40, 30, 90, 90))
        self.assertLess(len(np.unique(frame[30:90, 40:90].reshape(-1, 3), axis=0)), 101)
        np.testing.assert_array_equal(frame[:, 120:], before[:, 120:])
        overlay.blur(frame, (-20, -20, 500, 500))  # off the edge must not raise


if __name__ == "__main__":
    unittest.main()
