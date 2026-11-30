"""The research pipeline must compute what the deployed application computes.

The application code is loaded read-only from backend/ (never modified).
"""
import ast
import base64
import importlib.util
from pathlib import Path

import numpy as np
import pytest

from conftest import requires_data

REPO = Path(__file__).resolve().parents[2]


def _load_app_face_model():
    spec = importlib.util.spec_from_file_location(
        "app_face_verification", REPO / "backend" / "ml_models" / "face_verification.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod.FaceVerificationModel()


def _app_functions(*names):
    """Extract pure helper functions from backend/app.py without importing it."""
    tree = ast.parse((REPO / "backend" / "app.py").read_text())
    ns = {}
    for node in tree.body:
        if isinstance(node, ast.FunctionDef) and node.name in names:
            exec(compile(ast.Module([node], []), "app.py", "exec"), ns)
    missing = set(names) - set(ns)
    assert not missing, missing
    return ns


def test_app_threshold_matches_config(cfg):
    model = _load_app_face_model()
    assert model.LOGIN_THRESHOLD == cfg["face"]["fixed_thresholds"]["app_login_similarity_0.55"]


@requires_data
def test_face_similarity_equals_app_compare_faces():
    from rfx.datasets import LFW_IMG, lfw_pairs
    from rfx.face_lfw import encode_image
    model = _load_app_face_model()
    pairs = lfw_pairs()
    checked = 0
    for p in pairs[:15] + pairs[300:315]:
        r1, r2 = encode_image(p["img1"]), encode_image(p["img2"])
        if r1["enc_first"] is None or r2["enc_first"] is None:
            continue
        b64 = base64.b64encode((LFW_IMG / p["img2"]).read_bytes()).decode()
        sim_app, match_app = model.compare_faces(r1["enc_first"].tolist(), "data:image/jpeg;base64," + b64)
        ours = 1 - np.linalg.norm(r1["enc_first"] - r2["enc_first"])
        assert sim_app == pytest.approx(ours, abs=1e-9)
        assert match_app == (ours >= model.LOGIN_THRESHOLD)
        checked += 1
    assert checked >= 25


@requires_data
def test_keystroke_app_similarity_equivalence(cfg):
    """AppDerived reproduces app.py calculate_keystroke_similarity on CMU timings."""
    from rfx.datasets import cmu_feature_groups, cmu_load
    from rfx.keystroke_cmu import AppDerived
    ns = _app_functions("extract_keystroke_features", "calculate_keystroke_similarity")
    d = cmu_load()
    g = cmu_feature_groups(d["features"])
    keys = [f.split(".", 1)[1] for f in np.array(d["features"])[g["H"]]]

    def events(row):
        H, DD = row[g["H"]], row[g["DD"]]
        t, ev = 0.0, []
        for i, k in enumerate(keys):
            ev.append({"key": k, "type": "keydown", "timestamp": t * 1000})
            ev.append({"key": k, "type": "keyup", "timestamp": (t + H[i]) * 1000})
            if i < len(DD):
                t += DD[i]
        return sorted(ev, key=lambda e: e["timestamp"])

    rows = np.arange(0, 20400, 997)
    enrol = d["X"][:200]
    model = AppDerived(g["H"], g["DD"]).fit(enrol)
    stored = {"typing_speed": model.wpm, "avg_dwell_time": model.dwell}
    ours = model.score(d["X"][rows])
    for j, r in enumerate(rows):
        app = ns["calculate_keystroke_similarity"](events(d["X"][r]), stored)
        assert app == pytest.approx(ours[j], abs=1e-9)
