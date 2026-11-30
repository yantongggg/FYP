import numpy as np
import pytest
from sklearn.metrics import roc_auc_score

from rfx import metrics as M


def test_perfect_separation_has_zero_eer():
    s = np.array([0.9, 0.8, 0.7, 0.1, 0.2, 0.3])
    y = np.array([1, 1, 1, 0, 0, 0])
    e, t = M.eer(s, y)
    assert e == 0.0
    far, frr = M.far_frr_at(s, y, t)
    assert far == 0 and frr == 0


def test_complete_inversion_has_eer_one():
    s = np.array([0.1, 0.2, 0.8, 0.9])
    y = np.array([1, 1, 0, 0])
    assert M.eer(s, y)[0] == pytest.approx(1.0)


def test_eer_hand_computed_example():
    # genuine 0.4,0.6,0.8,1.0 ; impostor 0.0,0.2,0.5,0.7
    s = np.array([0.4, 0.6, 0.8, 1.0, 0.0, 0.2, 0.5, 0.7])
    y = np.array([1, 1, 1, 1, 0, 0, 0, 0])
    # at t=0.6: FAR=1/4 (0.7), FRR=1/4 (0.4) -> crossing exactly
    e, t = M.eer(s, y)
    assert e == pytest.approx(0.25)
    assert M.far_frr_at(s, y, 0.6) == (0.25, 0.25)


def test_identical_distributions_eer_near_half():
    rng = np.random.default_rng(0)
    s = rng.normal(size=20000)
    y = rng.integers(0, 2, size=20000)
    assert M.eer(s, y)[0] == pytest.approx(0.5, abs=0.02)


def test_curves_monotone_and_bounded():
    rng = np.random.default_rng(1)
    s = np.concatenate([rng.normal(1, 1, 500), rng.normal(-1, 1, 700)])
    y = np.concatenate([np.ones(500), np.zeros(700)]).astype(int)
    thr, far, frr = M.error_curves(s, y)
    assert np.all(np.diff(thr) > 0)
    assert np.all(np.diff(far) <= 0) and np.all(np.diff(frr) >= 0)
    assert far[0] == 1 and frr[0] == 0 and far[-1] == 0 and frr[-1] == 1


def test_auc_matches_sklearn_with_ties():
    rng = np.random.default_rng(2)
    s = np.round(rng.normal(size=400), 1)
    y = rng.integers(0, 2, size=400)
    assert M.roc_auc(s, y) == pytest.approx(roc_auc_score(y, s))


def test_confusion_and_rates_consistent():
    rng = np.random.default_rng(3)
    s = rng.normal(size=300)
    y = rng.integers(0, 2, size=300)
    c = M.confusion(s, y, 0.1)
    far, frr = M.far_frr_at(s, y, 0.1)
    assert sum(c.values()) == 300
    assert c["fp"] / (c["fp"] + c["tn"]) == pytest.approx(far)
    assert c["fn"] / (c["fn"] + c["tp"]) == pytest.approx(frr)
    p = M.pad_rates(s, y, 0.1)
    assert p["apcer"] == pytest.approx(far) and p["bpcer"] == pytest.approx(frr)
    assert p["acer"] == pytest.approx((far + frr) / 2)


def test_minus_inf_scores_are_always_rejected():
    s = np.array([-np.inf, 0.9, 0.8, -np.inf, 0.1])
    y = np.array([1, 1, 1, 0, 0])
    far, frr = M.far_frr_at(s, y, 0.5)
    assert frr == pytest.approx(1 / 3) and far == 0
    e, _ = M.eer(s, y)
    assert 0 <= e <= 1


def test_nan_scores_rejected_loudly():
    with pytest.raises(ValueError):
        M.eer(np.array([0.1, np.nan]), np.array([1, 0]))


def test_single_class_rejected():
    with pytest.raises(ValueError):
        M.eer(np.array([0.1, 0.2]), np.array([1, 1]))


def test_tar_at_far_respects_target():
    rng = np.random.default_rng(4)
    s = np.concatenate([rng.normal(2, 1, 1000), rng.normal(0, 1, 1000)])
    y = np.concatenate([np.ones(1000), np.zeros(1000)]).astype(int)
    for target in (0.1, 0.01, 0.001):
        tar, far, t = M.tar_at_far(s, y, target)
        assert far <= target + 1e-12
