"""One picture, one person per face: RecognitionIndex.match_batch(one_each=True)."""
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import numpy as np

from app.face_recognition.index import RecognitionIndex


def unit(*values):
    v = np.zeros(512, dtype=np.float32)
    v[:len(values)] = values
    return v / np.linalg.norm(v)


class Person:
    def __init__(self, pid, embedding):
        self.id = self.participant_id = self.first_name = pid
        self.last_name = ""
        self.embedding = embedding.tobytes()


def index_of(**people):
    index = RecognitionIndex()
    index.rebuild([Person(name, e) for name, e in people.items()])
    return index


def names(matches):
    return [m.person_id for m in matches]


class OneEachTest(unittest.TestCase):
    def test_two_faces_never_share_a_person(self):
        index = index_of(a=unit(1), b=unit(0, 1))
        faces = np.stack([unit(1, 0.8), unit(1, 0.1)])  # both closest to "a", the second more so
        self.assertEqual(names(index.match_batch(faces, 0.45)), ["a", "a"])
        self.assertEqual(names(index.match_batch(faces, 0.45, one_each=True)), [None, "a"])  # not "b", the next person
        self.assertGreaterEqual(index.match_batch(faces, 0.45, one_each=True)[0].score, 0.45)

    def test_different_people_keep_their_names(self):
        index = index_of(a=unit(1), b=unit(0, 1))
        self.assertEqual(names(index.match_batch(np.stack([unit(0.3, 1), unit(1)]), 0.45, one_each=True)), ["b", "a"])

    def test_more_faces_than_people_leaves_the_rest_unknown(self):
        faces = np.stack([unit(1, 0.2), unit(1), unit(1, 0.3)])
        self.assertEqual(names(index_of(a=unit(1)).match_batch(faces, 0.45, one_each=True)), [None, "a", None])


if __name__ == "__main__":
    unittest.main()
