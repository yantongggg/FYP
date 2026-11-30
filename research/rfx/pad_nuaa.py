"""Experiment P: static photograph PAD on NUAA (single image, no motion).

IMPORTANT SCOPE NOTE.  The deployed application has no single-image PAD
model: its liveness decision is a dynamic, server-timed challenge-response
(blink / mouth / head) plus a *temporal* static-media heuristic over many
frames.  NUAA contains single still images and its bona fide subjects were
instructed to stay still without blinking, so NUAA cannot evaluate the
application's dynamic challenge-response.  This module therefore evaluates a
documented classical single-image texture PAD baseline (multi-scale uniform
LBP + RBF-SVM, cf. Maatta et al., IJCB 2011) as the STATIC photograph PAD
component, separately from the dynamic challenge-response.
"""
from __future__ import annotations

import csv
import time
from pathlib import Path

import numpy as np
from joblib import Parallel, delayed
from PIL import Image
from skimage.feature import local_binary_pattern
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler
from sklearn.svm import SVC

from . import metrics as M
from .datasets import NUAA_NORM, nuaa_index
from .provenance import write_json

LBP_CFG = ((8, 1), (8, 2), (16, 2))


def _hist(codes, n_bins):
    h, _ = np.histogram(codes, bins=n_bins, range=(0, n_bins))
    h = h.astype(np.float64)
    return h / max(h.sum(), 1.0)


def lbp_features(gray):
    gray = np.asarray(gray, dtype=np.uint8)  # integer input, as skimage recommends
    feats = []
    for P, R in LBP_CFG:
        codes = local_binary_pattern(gray, P, R, method="nri_uniform")
        n_bins = P * (P - 1) + 3
        feats.append(_hist(codes, n_bins))
        if (P, R) == (8, 1):
            h, w = codes.shape
            for i in range(3):
                for j in range(3):
                    blk = codes[i * h // 3:(i + 1) * h // 3, j * w // 3:(j + 1) * w // 3]
                    feats.append(_hist(blk, n_bins))
    return np.concatenate(feats)


def load_gray(rel):
    with Image.open(NUAA_NORM / rel) as im:
        return np.asarray(im.convert("L"))


def feature_of(rel):
    return lbp_features(load_gray(rel))


def make_clf():
    return make_pipeline(StandardScaler(), SVC(kernel="rbf", C=10.0, gamma="scale"))


def pick_dev_subjects(rows, candidate_subjects, n_dev, rng):
    """Pick dev subjects that jointly contain both classes."""
    cands = sorted(candidate_subjects)
    for _ in range(1000):
        dev = sorted(rng.choice(cands, size=n_dev, replace=False).tolist())
        labs = {r["label"] for r in rows if r["subject"] in dev}
        if labs == {0, 1}:
            return dev
    raise RuntimeError("cannot find a dev subject set with both classes")


def fit_and_threshold(F, rows, train_mask, dev_subjects):
    subj = np.array([r["subject"] for r in rows])
    y = np.array([r["label"] for r in rows])
    dev_mask = train_mask & np.isin(subj, dev_subjects)
    fit_mask = train_mask & ~dev_mask
    clf = make_clf().fit(F[fit_mask], y[fit_mask])
    dev_scores = clf.decision_function(F[dev_mask])
    thr = M.eer_threshold(dev_scores, y[dev_mask])
    dev_eer, _ = M.eer(dev_scores, y[dev_mask])
    return clf, thr, {"dev_subjects": [int(s) for s in dev_subjects],
                      "n_fit": int(fit_mask.sum()), "n_dev": int(dev_mask.sum()),
                      "dev_eer": dev_eer, "threshold": thr,
                      "fit_subjects": sorted({int(s) for s in subj[fit_mask]})}


def pad_eval(scores, y, thr):
    out = {"n_bona_fide": int((y == 1).sum()), "n_attack": int((y == 0).sum())}
    if out["n_bona_fide"] and out["n_attack"]:
        out.update(M.pad_rates(scores, y, thr))
        e, et = M.eer(scores, y)
        out["test_eer_oracle"] = e
        out["auc"] = M.roc_auc(scores, y)
        out["confusion"] = M.confusion(scores, y, thr)
        for target in (0.01, 0.05, 0.10):
            # BPCER at fixed APCER computed on TEST (oracle, for comparability only)
            t = M.threshold_for_far(scores, y, target)
            out[f"bpcer_at_apcer_{target:g}_oracle"] = M.far_frr_at(scores, y, t)[1]
    else:
        pred = scores >= thr
        if out["n_attack"]:
            out["apcer"] = float(np.mean(pred[y == 0]))
        if out["n_bona_fide"]:
            out["bpcer"] = float(np.mean(~pred[y == 1]))
    return out


def run(cfg, outdir, workers, master_seed, log):
    outdir = Path(outdir)
    rows = nuaa_index()
    rels = [r["path"] for r in rows]
    t0 = time.time()
    F = np.vstack(Parallel(n_jobs=workers, batch_size=64)(delayed(feature_of)(p) for p in rels))
    log.info("LBP features %s computed in %.1fs", F.shape, time.time() - t0)
    y = np.array([r["label"] for r in rows])
    subj = np.array([r["subject"] for r in rows])
    split = np.array([r["official_split"] for r in rows])
    res = {"experiment": "P_nuaa_static_photo_pad", "scope_note": __doc__.strip(),
           "feature_dim": int(F.shape[1]), "n_images": len(rows)}

    # ---- primary: official split + subject-disjoint dev carved from official train
    rng = np.random.default_rng([master_seed, 31])
    train_mask = split == "train"
    dev_subj = pick_dev_subjects([r for r in rows if r["official_split"] == "train"],
                                 set(subj[train_mask].tolist()),
                                 cfg["subject_disjoint_cv"]["inner_dev_subjects"], rng)
    clf, thr, info = fit_and_threshold(F, rows, train_mask, dev_subj)
    test_mask = split == "test"
    st = clf.decision_function(F[test_mask])
    primary = pad_eval(st, y[test_mask], thr)
    primary["threshold_selection"] = info
    primary["protocol"] = ("official NUAA train (sessions 1-2) minus dev subjects -> fit; "
                           "dev subjects -> EER threshold; official test (session 3) -> report")
    # per-subject breakdown on test
    per_subject = {}
    for s in sorted(set(subj[test_mask].tolist())):
        m = subj[test_mask] == s
        per_subject[int(s)] = pad_eval(st[m], y[test_mask][m], thr)
    primary["per_test_subject"] = per_subject
    res["primary_official_split"] = primary
    all_scores = np.full(len(rows), np.nan)
    all_scores[test_mask] = st
    with open(outdir / "nuaa_scores_official.csv", "w", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["path", "label", "subject", "session", "official_split", "role", "score",
                    "threshold", "pred_bona_fide"])
        dev_scores = clf.decision_function(F[train_mask & np.isin(subj, dev_subj)])
        dev_rows = [r for r in rows if r["official_split"] == "train" and r["subject"] in dev_subj]
        for r, s in zip(dev_rows, dev_scores):
            w.writerow([r["path"], r["label"], r["subject"], r["session"], "train", "dev",
                        f"{s:.8f}", f"{thr:.8f}", int(s >= thr)])
        for r, s in zip([r for r in rows if r["official_split"] == "test"], st):
            w.writerow([r["path"], r["label"], r["subject"], r["session"], "test", "test",
                        f"{s:.8f}", f"{thr:.8f}", int(s >= thr)])

    # ---- sensitivity: subject-disjoint grouped CV over all images
    sd = cfg["subject_disjoint_cv"]
    all_subjects = sorted(set(subj.tolist()))
    cv_runs = []
    with open(outdir / "nuaa_scores_subject_disjoint_cv.csv", "w", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["seed", "fold", "path", "label", "subject", "score", "threshold", "pred_bona_fide"])
        for seed in sd["seeds"]:
            r2 = np.random.default_rng([master_seed, 97, seed])
            perm = r2.permutation(all_subjects)
            folds = np.array_split(perm, sd["n_folds"])
            pooled_s, pooled_y, pooled_p = [], [], []
            fold_out = []
            for k, test_subj in enumerate(folds):
                te = np.isin(subj, test_subj)
                tr = ~te
                dev = pick_dev_subjects([r for r, m in zip(rows, tr) if m],
                                        set(subj[tr].tolist()), sd["inner_dev_subjects"], r2)
                c2, t2, inf2 = fit_and_threshold(F, rows, tr, dev)
                s2 = c2.decision_function(F[te])
                ev = pad_eval(s2, y[te], t2)
                ev["test_subjects"] = [int(s) for s in test_subj]
                ev["threshold_selection"] = inf2
                fold_out.append(ev)
                pooled_s.append(s2)
                pooled_y.append(y[te])
                pooled_p.append(s2 >= t2)
                for idx, sc in zip(np.where(te)[0], s2):
                    w.writerow([seed, k, rows[idx]["path"], rows[idx]["label"], rows[idx]["subject"],
                                f"{sc:.8f}", f"{t2:.8f}", int(sc >= t2)])
            ps, py, pp = map(np.concatenate, (pooled_s, pooled_y, pooled_p))
            apcer = float(np.mean(pp[py == 0]))
            bpcer = float(np.mean(~pp[py == 1]))
            cv_runs.append({"seed": seed, "folds": fold_out,
                            "pooled_with_fold_thresholds": {"apcer": apcer, "bpcer": bpcer,
                                                            "acer": (apcer + bpcer) / 2,
                                                            "n_bona_fide": int((py == 1).sum()),
                                                            "n_attack": int((py == 0).sum())}})
            log.info("subject-disjoint CV seed %d: APCER %.4f BPCER %.4f", seed, apcer, bpcer)
    acers = [c["pooled_with_fold_thresholds"]["acer"] for c in cv_runs]
    res["sensitivity_subject_disjoint_cv"] = {
        "runs": cv_runs,
        "acer_across_seeds": {"mean": float(np.mean(acers)), "std": float(np.std(acers, ddof=1)),
                              "values": acers},
        "apcer_across_seeds": [c["pooled_with_fold_thresholds"]["apcer"] for c in cv_runs],
        "bpcer_across_seeds": [c["pooled_with_fold_thresholds"]["bpcer"] for c in cv_runs],
    }

    # ---- latency per image (load + LBP + SVM decision), single thread
    lat_rng = np.random.default_rng([master_seed, 5])
    pick = lat_rng.choice(len(rels), size=min(cfg["latency_images"], len(rels)), replace=False)
    clf.decision_function(feature_of(rels[pick[0]])[None, :])
    times = []
    for i in pick:
        t = time.perf_counter()
        clf.decision_function(feature_of(rels[i])[None, :])
        times.append((time.perf_counter() - t) * 1e3)
    res["latency"] = {"n": len(times), "median_ms": float(np.median(times)),
                      "p95_ms": float(np.percentile(times, 95)),
                      "note": "64x64 normalised image from disk -> LBP -> SVM decision; single process"}
    write_json(outdir / "nuaa_metrics.json", res)
    return res
