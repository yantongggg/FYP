"""Verification and PAD metrics used by every experiment in this study.

Score convention (enforced everywhere): a HIGHER score means MORE likely
genuine / bona fide.  A sample is ACCEPTED when ``score >= threshold``.

Verification (ISO/IEC 19795-1 style):
    FAR(t) = P(impostor score >= t)      FRR(t) = P(genuine score < t)
PAD (ISO/IEC 30107-3):
    APCER(t) = P(attack classified bona fide) = P(attack score >= t)
    BPCER(t) = P(bona fide classified attack)  = P(bona fide score < t)
    ACER     = (APCER + BPCER) / 2   (reported for comparability only; the
               standard discourages it as a sole figure of merit)
"""
from __future__ import annotations

import numpy as np

__all__ = [
    "error_curves", "far_frr_at", "eer", "eer_threshold", "roc_auc",
    "tar_at_far", "threshold_for_far", "threshold_max_accuracy",
    "confusion", "pad_rates", "summarize_verification",
]


def _split(scores, labels):
    scores = np.asarray(scores, dtype=float)
    labels = np.asarray(labels).astype(int)
    if scores.shape != labels.shape:
        raise ValueError("scores and labels must have the same shape")
    if not set(np.unique(labels)).issubset({0, 1}):
        raise ValueError("labels must be 0 (impostor/attack) or 1 (genuine/bona fide)")
    gen, imp = scores[labels == 1], scores[labels == 0]
    if gen.size == 0 or imp.size == 0:
        raise ValueError("both classes are required")
    if np.isnan(scores).any():
        raise ValueError("NaN scores are not allowed; encode failures explicitly")
    return gen, imp


def far_frr_at(scores, labels, threshold):
    gen, imp = _split(scores, labels)
    far = float(np.mean(imp >= threshold))
    frr = float(np.mean(gen < threshold))
    return far, frr


def error_curves(scores, labels):
    """FAR/FRR evaluated at every distinct score plus +/- infinity.

    Returns (thresholds ascending, far, frr).  FAR is non-increasing and FRR
    non-decreasing in the threshold.
    """
    gen, imp = _split(scores, labels)
    finite = np.asarray(scores, dtype=float)
    uniq = np.unique(finite[np.isfinite(finite)])
    thr = np.concatenate(([-np.inf], uniq, [np.inf]))
    gen_s, imp_s = np.sort(gen), np.sort(imp)
    # P(imp >= t) = 1 - P(imp < t)
    far = 1.0 - np.searchsorted(imp_s, thr, side="left") / imp_s.size
    frr = np.searchsorted(gen_s, thr, side="left") / gen_s.size
    return thr, far, frr


def eer(scores, labels):
    """Equal error rate by linear interpolation at the FAR/FRR crossing.

    Returns (eer, threshold).  The threshold is the score at which the
    (step) curves cross; when the crossing is between two thresholds the
    lower of the two is returned (so that it is an actually attainable
    operating point) and the EER value is linearly interpolated.
    """
    thr, far, frr = error_curves(scores, labels)
    diff = far - frr  # decreasing from +1 to -1
    idx = np.where(diff <= 0)[0][0]
    if diff[idx] == 0 or idx == 0:
        return float((far[idx] + frr[idx]) / 2), float(thr[idx])
    i0, i1 = idx - 1, idx
    d0, d1 = diff[i0], diff[i1]
    w = d0 / (d0 - d1)
    e0 = (far[i0] + frr[i0]) / 2
    e1 = (far[i1] + frr[i1]) / 2
    # interpolate each curve; at the crossing far == frr
    far_x = far[i0] + w * (far[i1] - far[i0])
    frr_x = frr[i0] + w * (frr[i1] - frr[i0])
    value = float((far_x + frr_x) / 2)
    assert min(e0, e1) - 1e-12 <= value <= max(e0, e1) + 1e-12
    return value, float(thr[i0] if np.isfinite(thr[i0]) else thr[i1])


def eer_threshold(scores, labels):
    """Threshold minimising |FAR-FRR| (ties -> smallest HTER)."""
    thr, far, frr = error_curves(scores, labels)
    gap = np.abs(far - frr)
    cand = np.where(gap == gap.min())[0]
    best = cand[np.argmin((far[cand] + frr[cand]))]
    t = thr[best]
    if not np.isfinite(t):
        finite = np.asarray(scores, float)
        t = finite[np.isfinite(finite)].min() if t < 0 else finite[np.isfinite(finite)].max() + 1e-9
    return float(t)


def threshold_for_far(scores, labels, target_far):
    """Smallest threshold whose FAR <= target_far (maximises TAR)."""
    thr, far, frr = error_curves(scores, labels)
    ok = np.where(far <= target_far + 1e-15)[0]
    return float(thr[ok[0]])


def tar_at_far(scores, labels, target_far):
    t = threshold_for_far(scores, labels, target_far)
    far, frr = far_frr_at(scores, labels, t)
    return 1.0 - frr, far, t


def threshold_max_accuracy(scores, labels):
    """Threshold maximising balanced accuracy on the given (training) data.

    Ties are broken by the midpoint rule over the tied range of distinct
    scores, which is the conventional LFW protocol choice.
    """
    thr, far, frr = error_curves(scores, labels)
    acc = 1.0 - (far + frr) / 2
    best = np.where(acc == acc.max())[0]
    lo, hi = thr[best[0]], thr[best[-1]]
    if np.isfinite(lo) and np.isfinite(hi):
        return float((lo + hi) / 2)
    finite = thr[best][np.isfinite(thr[best])]
    return float(finite[0]) if finite.size else 0.0


def roc_auc(scores, labels):
    """AUC = P(genuine score > impostor score) + 0.5 P(tie) (Mann-Whitney)."""
    gen, imp = _split(scores, labels)
    allv = np.concatenate([gen, imp])
    from scipy.stats import rankdata
    ranks = rankdata(allv)
    r_gen = ranks[: gen.size].sum()
    return float((r_gen - gen.size * (gen.size + 1) / 2) / (gen.size * imp.size))


def confusion(scores, labels, threshold):
    """Confusion counts with positive = genuine/bona fide."""
    s = np.asarray(scores, float)
    y = np.asarray(labels).astype(int)
    pred = (s >= threshold).astype(int)
    tp = int(np.sum((pred == 1) & (y == 1)))
    fn = int(np.sum((pred == 0) & (y == 1)))
    fp = int(np.sum((pred == 1) & (y == 0)))
    tn = int(np.sum((pred == 0) & (y == 0)))
    return {"tp": tp, "fn": fn, "fp": fp, "tn": tn}


def pad_rates(scores, labels, threshold):
    """labels: 1 bona fide, 0 attack.  Returns APCER, BPCER, ACER."""
    apcer, bpcer = far_frr_at(scores, labels, threshold)
    return {"apcer": apcer, "bpcer": bpcer, "acer": (apcer + bpcer) / 2}


def summarize_verification(scores, labels, threshold=None, far_targets=(0.01, 0.001)):
    out = {}
    e, et = eer(scores, labels)
    out["eer"] = e
    out["eer_threshold"] = et
    out["auc"] = roc_auc(scores, labels)
    for f in far_targets:
        tar, far, t = tar_at_far(scores, labels, f)
        out[f"tar_at_far_{f:g}"] = tar
        out[f"threshold_at_far_{f:g}"] = t
    if threshold is not None:
        far, frr = far_frr_at(scores, labels, threshold)
        c = confusion(scores, labels, threshold)
        out.update({
            "threshold": float(threshold), "far": far, "frr": frr,
            "accuracy": (c["tp"] + c["tn"]) / max(1, sum(c.values())),
            "hter": (far + frr) / 2, "confusion": c,
        })
    _, imp = _split(scores, labels)
    out["n_genuine"] = int(np.sum(np.asarray(labels) == 1))
    out["n_impostor"] = int(imp.size)
    return out
