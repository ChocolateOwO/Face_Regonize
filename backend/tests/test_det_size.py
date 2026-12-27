"""Reading RECONIZE_DET_SIZE: the default stays 320 and bad values cannot reach the detector."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.face_recognition import engine


class DetSizeTest(unittest.TestCase):
    def test_empty_keeps_the_default(self):
        for text in (None, "", "  "):
            self.assertEqual(engine.read_det_size(text), (320, 320))

    def test_a_multiple_of_32_is_used(self):
        self.assertEqual(engine.read_det_size(" 384 "), (384, 384))

    def test_bad_values_keep_the_default_and_say_so(self):
        for text in ("big", "400", "0", "-320", "4096"):
            with self.subTest(text), self.assertLogs(engine.logger, "WARNING"):
                self.assertEqual(engine.read_det_size(text), (320, 320))


if __name__ == "__main__":
    unittest.main()
