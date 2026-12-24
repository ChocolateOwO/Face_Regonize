import unittest
from types import SimpleNamespace
from unittest.mock import patch

from app.face_recognition import engine
from app.services import face_device


def fake_app():
    det, rec = SimpleNamespace(session="start-det"), SimpleNamespace(session="start-rec")
    return SimpleNamespace(det_model=det, models={"recognition": rec})


class FaceDeviceTest(unittest.TestCase):
    def setUp(self):
        self.app = fake_app()
        face_device._original.clear()
        face_device._built.clear()
        for target, value in (("get_face_app", lambda: self.app), ("is_dual", lambda: False)):
            patcher = patch.object(engine, target, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        patcher = patch.object(face_device, "available", lambda: ["cuda", "cpu"])
        patcher.start()
        self.addCleanup(patcher.stop)
        patcher = patch.object(face_device, "info", lambda: {"choice": face_device._choice})
        patcher.start()
        self.addCleanup(patcher.stop)

    def sessions(self):
        return self.app.det_model.session, self.app.models["recognition"].session

    def test_switch_and_back_to_auto(self):
        with patch.object(face_device, "_build", lambda device, kind, model: f"{device}-{kind}"):
            self.assertEqual(face_device.select("cpu"), {"choice": "cpu"})
            self.assertEqual(self.sessions(), ("cpu-det", "cpu-recognition"))
            face_device.select("auto")
        self.assertEqual(self.sessions(), ("start-det", "start-rec"))

    def test_a_combo_puts_each_model_on_its_own_chip(self):
        with patch.object(face_device, "available", lambda: ["cuda_npu"]), \
             patch.object(face_device, "_build", lambda chip, kind, model: f"{chip}-{kind}"):
            face_device.select("cuda_npu")
        self.assertEqual(self.sessions(), ("cuda-det", "npu-recognition"))

    def test_a_chip_that_fails_leaves_the_running_one(self):
        def build(device, kind, model):
            if kind == "recognition":
                raise RuntimeError("no driver")
            return "new"

        with patch.object(face_device, "_build", build), self.assertRaises(RuntimeError):
            face_device.select("cuda")
        self.assertEqual(self.sessions(), ("start-det", "start-rec"))

    def test_a_chip_this_pc_lacks_is_refused(self):
        with self.assertRaises(ValueError):
            face_device.select("npu")


if __name__ == "__main__":
    unittest.main()
