"""The before/after harness must evaluate the REAL app modules on the SAME data
as V3: identical feature content, identical window features, comparable
detector at equal enrolment size."""
import sys
from pathlib import Path

import numpy as np
import pytest

from conftest import requires_data

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "backend"))
sys.path.insert(0, str(REPO / "research" / "improvement"))


@requires_data
def test_cmu_events_reproduce_v3_timings():
    import evaluate_improvements as EI
    from ml_models import keystroke_auth as K
    from rfx.datasets import cmu_feature_groups, cmu_load
    d = cmu_load()
    g = cmu_feature_groups(d["features"])
    for i in (0, 4321, 20399):
        f, why = K.extract_fixed_text_features(EI.cmu_events(d["X"][i], g), EI.CMU_TEXT)
        assert why is None
        n = len(EI.CMU_KEYS)
        assert np.allclose(f[:n], d["X"][i, g["H"]] * 1000, atol=1e-6)
        assert np.allclose(f[n:2 * n - 1], d["X"][i, g["DD"]] * 1000, atol=1e-6)
        assert np.allclose(f[2 * n - 1:], d["X"][i, g["UD"]] * 1000, atol=1e-3)


@requires_data
def test_backend_mouse_features_equal_v3_research_features():
    import logging
    from ml_models import mouse_auth as MA
    from rfx import mouse_balabit as MB
    users, corpus = MB.build_corpus(logging.getLogger("t"))
    for u in users[:3]:
        s = sorted(corpus[u])[0]
        for w in corpus[u][s]["mon_windows"][:5]:
            assert np.allclose(MA.window_features(w), MB.window_features(w), rtol=1e-12, atol=1e-9)
    assert MA.FEATURES == MB.FEATURES


@requires_data
def test_v2_keystroke_matches_v3_detector_at_equal_enrolment(cfg):
    import json
    import evaluate_improvements as EI
    from ml_models import keystroke_auth as K
    from ml_models.auth_config import load_config
    from rfx import keystroke_cmu as KC
    from rfx import metrics as M
    from rfx.datasets import cmu_feature_groups, cmu_load
    d = cmu_load()
    subs = sorted(set(d["subject"].tolist()))
    g = cmu_feature_groups(d["features"])
    kcfg = json.loads(json.dumps(load_config()))
    kcfg["keystroke"]["reference_text"] = EI.CMU_TEXT
    p = KC.make_partition(d, 5, subs, 0, cfg["keystroke"])
    test = np.concatenate([p["test_gen"], p["test_imp"]])
    y = np.r_[np.ones(len(p["test_gen"])), np.zeros(len(p["test_imp"]))].astype(int)
    f = {i: K.extract_fixed_text_features(EI.cmu_events(d["X"][i], g), EI.CMU_TEXT)[0] for i in np.r_[p["enrol"], test]}
    t = K.enrol([f[i] for i in p["enrol"]], kcfg)
    e_v2 = M.eer(np.array([K.verify(t, f[i])["score"] for i in test]), y)[0]
    sm = KC.ScaledManhattan().fit(d["X"][p["enrol"]][:, g["H"] + g["DD"] + g["UD"]])
    e_v3 = M.eer(sm.score(d["X"][test][:, g["H"] + g["DD"] + g["UD"]]), y)[0]
    assert abs(e_v2 - e_v3) < 0.02
