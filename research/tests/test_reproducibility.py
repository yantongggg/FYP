"""Determinism and agreement between recorded outputs and fresh recomputation."""
import csv
import gzip

import numpy as np
import pytest

from conftest import requires_data


@requires_data
def test_keystroke_same_seed_identical_different_seed_differs(cfg):
    from rfx import keystroke_cmu as K
    from rfx.datasets import cmu_feature_groups, cmu_load
    d = cmu_load()
    subs = sorted(set(d["subject"].tolist()))
    g = cmu_feature_groups(d["features"])
    idx = g["H"] + g["DD"] + g["UD"]
    a = K.evaluate_subject(d, 11, subs, 2, cfg["keystroke"], idx, g)
    b = K.evaluate_subject(d, 11, subs, 2, cfg["keystroke"], idx, g)
    c = K.evaluate_subject(d, 11, subs, 3, cfg["keystroke"], idx, g)
    for m in a["methods"]:
        assert a["methods"][m]["scores"] == b["methods"][m]["scores"]
    assert a["partition"]["test_imp_subjects"] != c["partition"]["test_imp_subjects"]


@requires_data
def test_recorded_keystroke_scores_reproduce(cfg, latest_run):
    from rfx import keystroke_cmu as K
    from rfx.datasets import cmu_feature_groups, cmu_load
    d = cmu_load()
    subs = sorted(set(d["subject"].tolist()))
    g = cmu_feature_groups(d["features"])
    idx = g["H"] + g["DD"] + g["UD"]
    u = 4
    rec = {}
    with gzip.open(latest_run / "keystroke" / "cmu_scores_all_features.csv.gz", "rt") as fh:
        for r in csv.DictReader(fh):
            if r["seed"] == "0" and r["subject"] == subs[u]:
                rec.setdefault(r["method"], []).append(float(r["score"]))
    fresh = K.evaluate_subject(d, u, subs, 0, cfg["keystroke"], idx, g)
    for m, v in fresh["methods"].items():
        assert np.allclose(rec[m], v["scores"], rtol=1e-6, atol=1e-9), m


@requires_data
def test_recorded_lfw_scores_reproduce_from_fresh_encoding(latest_run):
    """Re-encode 40 pairs from the JPEGs (no cache) and compare to recorded scores."""
    from rfx.face_lfw import encode_image
    rows = list(csv.DictReader(open(latest_run / "face" / "lfw_pair_scores.csv")))
    rng = np.random.default_rng(123)
    for i in rng.choice(len(rows), 40, replace=False):
        r = rows[i]
        e1, e2 = encode_image(r["img1"])["enc_first"], encode_image(r["img2"])["enc_first"]
        if e1 is None or e2 is None:
            assert r["similarity"] == "-inf"
            continue
        assert 1 - np.linalg.norm(e1 - e2) == pytest.approx(float(r["similarity"]), abs=1e-6)


@requires_data
def test_lbp_features_deterministic():
    from rfx.datasets import nuaa_index
    from rfx.pad_nuaa import feature_of
    p = nuaa_index()[100]["path"]
    assert np.array_equal(feature_of(p), feature_of(p))


def test_manuscript_metrics_match_sources(latest_run):
    """Every manuscript block's source hash must equal the file on disk."""
    from rfx.provenance import read_json, sha256_file
    mm = read_json(latest_run / "manuscript_metrics.json")
    for block in mm["results"].values():
        for key in ("source", "raw_scores", "partitions"):
            if key in block:
                s = block[key]
                assert sha256_file(latest_run / s["file"]) == s["sha256"], s["file"]
    k = read_json(latest_run / "keystroke" / "cmu_metrics.json")
    for m, v in mm["results"]["keystroke_cmu"]["methods"].items():
        assert v["eer_mean"] == k["primary"][m]["eer"]["mean"]
