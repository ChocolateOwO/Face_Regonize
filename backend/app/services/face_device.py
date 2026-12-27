"""Choose which chip runs face recognition while the server is running.

"auto" keeps the sessions the server started with. The other choices swap the
det / recognition sessions inside the already loaded apps, under both inference
locks, so no call sees half a swap. The choice is server-wide and is not saved:
a restart is "auto" again. NPU is offered only when MICE_FACE_OV names the folder
holding ov_session.py and OpenVINO sees an NPU on this PC.
Each choice is a (detect chip, recognize chip) pair.
"""
from __future__ import annotations

import logging
import os
import sys
import threading

from app.face_recognition import engine

logger = logging.getLogger(__name__)

# choice -> (detect chip, recognize chip)
PAIRS = {"npu": ("igpu", "npu"), "cuda_npu": ("cuda", "npu"), "cuda": ("cuda", "cuda"),
         "igpu_cuda": ("igpu", "cuda"), "cpu": ("cpu", "cpu")}
LABELS = {"npu": "NPU + iGPU", "cuda_npu": "NVIDIA + NPU", "cuda": "NVIDIA", "igpu_cuda": "iGPU + NVIDIA", "cpu": "CPU"}
_PROVIDERS = {"cuda": "CUDAExecutionProvider", "cpu": "CPUExecutionProvider"}
_lock = threading.Lock()
_original: dict = {}  # (app id, "det" | "recognition") -> the session loaded at startup
_built: dict = {}  # (device, model) -> session
_choice = "auto"


def _openvino_devices() -> dict:
    """{"npu": .., "igpu": ..} OpenVINO device names this PC has."""
    folder = os.environ.get("MICE_FACE_OV", "").strip()
    if not folder:
        return {}
    try:
        if folder not in sys.path:
            sys.path.insert(0, folder)
        import openvino

        found = openvino.Core().available_devices
    except Exception:  # noqa: BLE001 - no OpenVINO means no NPU or iGPU choice
        return {}
    gpu = next((d for d in ("GPU.0", "GPU") if d in found), None)
    return {k: v for k, v in (("npu", "NPU" if "NPU" in found else None), ("igpu", gpu)) if v}


def available() -> list[str]:
    from app.services.hardware_info_service import verified_providers

    usable = verified_providers()
    chips = set(_openvino_devices()) | {d for d, provider in _PROVIDERS.items() if provider in usable}
    return [choice for choice, pair in PAIRS.items() if chips.issuperset(pair)]


def _models(app) -> dict:
    return {"det": app.det_model, "recognition": app.models["recognition"]}


def _chip(model) -> str:
    """The chip one model's session is on now."""
    name = model.session.get_providers()[0]
    if name.startswith("OpenVINO:"):
        return "npu" if name.endswith("NPU") else "igpu" if "GPU" in name else name
    return {v: k for k, v in _PROVIDERS.items()}.get(name, name)


def info() -> dict:
    pair = tuple(_chip(m) for m in _models(engine.get_face_app()).values())
    running = next((LABELS[c] for c, p in PAIRS.items() if p == pair), " + ".join(pair))
    return {"choice": _choice, "running": running,
            "options": [{"id": d, "label": LABELS[d]} for d in available()]}


def _build(chip: str, kind: str, model):
    key = (chip, kind)
    if key not in _built:
        if chip in ("npu", "igpu"):
            import ov_session

            size = engine.DET_SIZE if kind == "det" else tuple(model.input_size)
            cache = ov_session.ROOT / ".local" / "face" / "cache"
            _built[key] = ov_session.OVSession(model.model_file, _openvino_devices()[chip], cache, size=size)
        else:
            import onnxruntime

            provider = _PROVIDERS[chip]
            providers = [provider] if chip == "cpu" else [provider, "CPUExecutionProvider"]
            session = onnxruntime.InferenceSession(model.model_file, providers=providers)
            if session.get_providers()[0] != provider:
                raise RuntimeError(f"{LABELS[chip]} did not start")
            _built[key] = session
    return _built[key]


def select(device: str) -> dict:
    """Raises ValueError for a choice this PC does not have; a chip that fails
    to load leaves the running sessions untouched."""
    global _choice
    if device != "auto" and device not in available():
        raise ValueError("This computer cannot run face recognition on that choice.")
    with _lock:
        apps = [engine.get_face_app()]
        if engine.is_dual():
            apps.append(engine._app_for(engine.LIVE))
        for app in apps:
            for kind, model in _models(app).items():
                _original.setdefault((id(app), kind), model.session)
        # build everything first: a failure must not leave a mixed pair
        plan = [(model, _original[(id(app), kind)] if device == "auto"
                 else _build(PAIRS[device][kind == "recognition"], kind, model))
                for app in apps for kind, model in _models(app).items()]
        with engine.inference_lock, engine._live_lock:
            for model, session in plan:
                model.session = session
        _choice = device
    logger.info("Face recognition device set to %s", device)
    return info()
