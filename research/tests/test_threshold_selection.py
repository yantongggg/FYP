"""Thresholds must be chosen without looking at the data they are evaluated on."""
import numpy as np
import pytest

from conftest import requires_data
from rfx import face_lfw
from rfx import metrics as M


def _toy_folds(seed=0):
    rng = np.random.default_rng(seed)
    n = 6000
    folds = np.repeat(np.arange(10), 600)
    y = np.tile(np.r_[np.ones(300), np.zeros(300)], 10).astype(int)
    s = np.where(y == 1, rng.normal(0.6, 0.1, n), rng.normal(0.3, 0.1, n))
    return s, y, folds


def test_cv_threshold_independent_of_test_fold():
    s, y, folds = _toy_folds()
    base = face_lfw.cv_thresholds(s, y, folds)
    for f in range(10):
        s2 = s.copy()
        s2[folds == f] = np.random.default_rng(f).uniform(-5, 5, (folds == f).sum())
        assert face_lfw.cv_thresholds(s2, y, folds)[f] == base[f]


def test_cv_threshold_changes_when_training_folds_change():
    s, y, folds = _toy_folds()
    base = face_lfw.cv_thresholds(s, y, folds)
    s2 = s.copy()
    s2[folds == 1] += 0.2
    assert face_lfw.cv_thresholds(s2, y, folds)[0] != base[0]


def test_max_accuracy_threshold_separates_separable_data():
    s = np.array([0.1, 0.2, 0.3, 0.7, 0.8, 0.9])
    y = np.array([0, 0, 0, 1, 1, 1])
    t = M.threshold_max_accuracy(s, y)
    assert 0.3 < t <= 0.7
    assert M.far_frr_at(s, y, t) == (0.0, 0.0)


def test_eer_threshold_is_attainable_operating_point():
    rng = np.random.default_rng(5)
    s = np.concatenate([rng.normal(1, 1, 300), rng.normal(0, 1, 300)])
    y = np.r_[np.ones(300), np.zeros(300)].astype(int)
    t = M.eer_threshold(s, y)
    far, frr = M.far_frr_at(s, y, t)
    assert abs(far - frr) <= 2 / 300 + 1e-12


@requires_data
def test_keystroke_deployable_threshold_ignores_test_samples(cfg):
    from rfx import keystroke_cmu as K
    from rfx.datasets import cmu_feature_groups, cmu_load
    d = cmu_load()
    subs = sorted(set(d["subject"].tolist()))
    g = cmu_feature_groups(d["features"])
    idx = g["H"] + g["DD"] + g["UD"]
    r1 = K.evaluate_subject(d, 3, subs, 0, cfg["keystroke"], idx, g)
    d2 = dict(d)
    X2 = d["X"].copy()
    test = r1["test_index"]
    X2[test] = X2[test] * 3.0 + 1.0  # corrupt only held-out test samples
    d2["X"] = X2
    r2 = K.evaluate_subject(d2, 3, subs, 0, cfg["keystroke"], idx, g)
    for m in ("scaled_manhattan", "app_derived", "random_forest"):
        assert r1["methods"][m]["deployable"]["threshold"] == r2["methods"][m]["deployable"]["threshold"]


@requires_data
def test_pad_threshold_from_dev_only(cfg):
    from rfx import pad_nuaa as P
    from rfx.datasets import nuaa_index
    rows = nuaa_index()
    rng = np.random.default_rng(0)
    # cheap synthetic features keyed to label + subject: we only test the bookkeeping
    F = rng.normal(size=(len(rows), 8)) + np.array([r["label"] for r in rows])[:, None]
    split = np.array([r["official_split"] for r in rows])
    train = split == "train"
    clf, thr, info = P.fit_and_threshold(F, rows, train, [4, 6])
    F2 = F.copy()
    F2[split == "test"] = rng.normal(size=((split == "test").sum(), 8)) * 50
    clf2, thr2, _ = P.fit_and_threshold(F2, rows, train, [4, 6])
    assert thr == pytest.approx(thr2)
    assert not set(info["fit_subjects"]) & set(info["dev_subjects"])
