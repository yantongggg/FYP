"""Mouse experiment: app-code fidelity, capture rules, leakage and reproducibility."""
import csv
import gzip

import numpy as np
import pytest

from conftest import requires_data


def _have_balabit():
    from rfx.mouse_balabit import BALABIT
    return (BALABIT / "public_labels.csv").exists()


needs_balabit = pytest.mark.skipif(not _have_balabit(), reason="Balabit data not present")


def test_app_functions_come_from_app_source():
    from rfx.mouse_balabit import app_functions
    A = app_functions()
    ev = [{"x": 0, "y": 0, "timestamp": 0.0, "type": "mousemove"},
          {"x": 30, "y": 40, "timestamp": 100.0, "type": "mousemove"}]  # 50 px in 100 ms
    assert A["enrol"](ev)["avg_velocity"] == pytest.approx(500.0)          # px/s (supabase_manager)
    assert A["probe"]({"mouseMovements": ev})["mouse_features"]["avg_velocity"] == pytest.approx(0.5)  # px/ms (app.py)
    sim = A["sim"]({"mouse_features": {"avg_velocity": 0.5}}, {"mouse_features": {"avg_velocity": 500.0}})
    assert sim["mouse_similarity"] == pytest.approx(0.001)  # identical movement scores ~0 as deployed


def test_capture_rules_match_frontend():
    from rfx.mouse_balabit import capture
    t = np.array([0, 100, 250, 260, 500, 900], float)
    typ = np.array(["mousemove", "mousemove", "mousemove", "click", "mousemove", "scroll"], object)
    x = np.array([1, 14, 26, 26, 35, 35])
    y = np.array([4, 5, 6, 6, 15, 15])
    mon = capture((t, typ, x, y), 200, round10=True, with_scroll=True)
    assert [e["timestamp"] for e in mon] == [0, 250, 260, 500, 900]
    assert all(e["x"] % 10 == 0 and e["y"] % 10 == 0 for e in mon)
    enr = capture((t, typ, x, y), 50, round10=False, with_scroll=False)
    assert [e["type"] for e in enr].count("scroll") == 0
    assert [e["timestamp"] for e in enr] == [0, 100, 250, 260, 500]


@needs_balabit
def test_mouse_partitions_are_leakage_free(cfg):
    from rfx.mouse_balabit import build_corpus, make_partition
    import logging
    users, corpus = build_corpus(logging.getLogger("t"))
    for seed in cfg["mouse"]["seeds"][:3]:
        for u in range(len(users)):
            p = make_partition(users, corpus, u, seed, cfg["mouse"])
            tgt = users[u]
            assert tgt not in p["test_impostor_users"] + p["background_users"] + p["validation_background_user"]
            assert not set(p["test_impostor_users"]) & set(p["background_users"] + p["validation_background_user"])
            assert not set(p["enrol_sessions"]) & set(p["test_sessions"])
            assert all(k[0] == tgt and k[1] in p["test_sessions"] for k in p["test_gen"])
            assert all(k[0] == tgt and k[1] in p["enrol_sessions"] for k in p["enrol_mon"] + p["val_gen"] + p["fit_gen"])
            assert {k[0] for k in p["test_imp"]} == set(p["test_impostor_users"])
            assert {k[0] for k in p["rf_neg"]} <= set(p["background_users"])
            assert {k[0] for k in p["rf_val_neg"]} <= set(p["validation_background_user"])
            assert not {tuple(k) for k in p["rf_neg"]} & {tuple(k) for k in p["test_imp"]}
            assert not set(map(tuple, p["val_gen"])) & set(map(tuple, p["fit_gen"]))


@needs_balabit
def test_recorded_mouse_scores_reproduce(cfg, latest_run):
    import logging
    from rfx.mouse_balabit import build_corpus, evaluate_target, window_features
    users, corpus = build_corpus(logging.getLogger("t"))
    feats = {(u, s, i): window_features(w) for u in users for s, d in corpus[u].items()
             for i, w in enumerate(d["mon_windows"])}
    u = 3
    fresh = evaluate_target(users, corpus, feats, u, 0, cfg["mouse"])
    rec = {}
    with gzip.open(latest_run / "mouse" / "mouse_scores_protocolA.csv.gz", "rt") as fh:
        for r in csv.DictReader(fh):
            if r["seed"] == "0" and r["target"] == users[u]:
                rec.setdefault(r["method"], []).append(float(r["score"]))
    for m, v in fresh["methods"].items():
        assert np.allclose(rec[m], v["scores"], rtol=1e-8, atol=1e-12), m
