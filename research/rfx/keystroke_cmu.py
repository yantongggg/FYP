"""Experiment B: CMU keystroke dynamics, genuine-only statistics vs Random Forest.

Partition for target subject u and seed s (identical for EVERY method):
  enrol      = u's first 200 repetitions (sessions 1-4)
  test_gen   = u's last 200 repetitions (sessions 5-8)
  other 50 subjects are permuted with rng(s, u) and split into
    test_impostor_subjects (25): their first 5 repetitions form test_imp (125)
    background_subjects    (25): used ONLY as RF negative training data
Hence test impostors are never seen by any model (subject-disjoint), and all
methods are scored on exactly the same 325 held-out samples.

Training supervision:
  * scaled_manhattan, app_derived(_single): genuine-only (one-class).  They see
    only u's enrolment samples; no impostor data of any kind.
  * random_forest: supervised two-class.  Positives = u's enrolment samples,
    negatives = samples of the 25 background subjects.
  * random_forest_seen_impostors (sensitivity only, NOT a fair comparison):
    negatives drawn from the test-impostor subjects' repetitions 6..400, i.e.
    attackers are known at training time although the exact test samples are not.
"""
from __future__ import annotations

import csv
import gzip
import time
from pathlib import Path

import numpy as np
from joblib import Parallel, delayed
from scipy.stats import wilcoxon
from sklearn.ensemble import RandomForestClassifier

from . import metrics as M
from .datasets import cmu_feature_groups, cmu_load
from .provenance import write_json

GENUINE_ONLY = ("scaled_manhattan", "app_derived", "app_derived_single")
SUPERVISED = ("random_forest",)
SENSITIVITY = ("random_forest_seen_impostors",)


# ------------------------------------------------------------------ partitions
def subject_rng(seed, subject_index):
    return np.random.default_rng([int(seed), int(subject_index), 7919])


def make_partition(data, u_idx, subjects, seed, cfg):
    subj = data["subject"]
    u = subjects[u_idx]
    gen_idx = np.where(subj == u)[0]  # CSV order = session, rep
    enrol = gen_idx[: cfg["enrol_reps"]]
    test_gen = gen_idx[cfg["enrol_reps"]: cfg["enrol_reps"] + cfg["test_genuine_reps"]]
    others = [s for s in subjects if s != u]
    rng = subject_rng(seed, u_idx)
    perm = list(rng.permutation(len(others)))
    n_t = cfg["test_impostor_subjects"]
    test_subj = [others[i] for i in perm[:n_t]]
    bg_subj = [others[i] for i in perm[n_t: n_t + cfg["background_impostor_subjects"]]]
    k = cfg["impostor_reps_per_subject"]
    test_imp = np.concatenate([np.where(subj == s)[0][:k] for s in test_subj])
    neg = []
    for s in bg_subj:
        idx = np.where(subj == s)[0]
        neg.append(rng.choice(idx, size=cfg["rf_negatives_per_background_subject"], replace=False))
    neg = np.concatenate(neg)
    seen = []
    for s in test_subj:
        idx = np.where(subj == s)[0][k:]
        seen.append(rng.choice(idx, size=cfg["rf_negatives_per_background_subject"], replace=False))
    seen = np.concatenate(seen)
    return {"subject": u, "enrol": enrol, "test_gen": test_gen, "test_imp": test_imp,
            "test_imp_subjects": test_subj, "background_subjects": bg_subj,
            "rf_negatives": neg, "rf_negatives_seen": seen}


# ------------------------------------------------------------------ detectors
class ScaledManhattan:
    """Araujo et al. / Killourhy & Maxion scaled Manhattan detector."""
    def fit(self, X):
        self.mu = X.mean(0)
        self.mad = np.mean(np.abs(X - self.mu), axis=0)
        self.mad[self.mad == 0] = 1e-12
        return self

    def score(self, X):
        return -np.sum(np.abs(X - self.mu) / self.mad, axis=1)


class AppDerived:
    """Keystroke component of the deployed app (backend/app.py
    calculate_keystroke_similarity): typing speed in WPM and mean dwell (ms)."""
    def __init__(self, h_idx, dd_idx):
        self.h_idx, self.dd_idx = h_idx, dd_idx

    def feats(self, X):
        H = X[:, self.h_idx]
        DD = X[:, self.dd_idx]
        # keydown times t_0=0, t_{i+1}=t_i+DD_i; keyup_i = t_i+H_i.  The app's
        # duration is last event - first event = max(keyup) - t_0.
        down = np.concatenate([np.zeros((len(X), 1)), np.cumsum(DD, axis=1)], axis=1)
        total_s = (down + H).max(axis=1)
        n_keydown = len(self.h_idx)
        wpm = (n_keydown / 5.0) / (total_s / 60.0)
        dwell_ms = H.mean(1) * 1000.0
        return wpm, dwell_ms

    def fit(self, X):
        w, d = self.feats(X)
        self.wpm, self.dwell = w.mean(), d.mean()
        return self

    def score(self, X):
        w, d = self.feats(X)
        s1 = np.maximum(0, 1 - np.abs(self.wpm - w) / 100.0)
        s2 = np.maximum(0, 1 - np.abs(self.dwell - d) / 200.0)
        return (s1 + s2) / 2.0


def rf_model(cfg, seed):
    p = dict(cfg["random_forest"])
    p["n_jobs"] = 1  # parallelism is across subjects
    return RandomForestClassifier(random_state=int(seed), **p)


# ------------------------------------------------------------------ per subject
def evaluate_subject(data, u_idx, subjects, seed, cfg, feat_idx, groups, deployable=True,
                     methods=GENUINE_ONLY + SUPERVISED + SENSITIVITY):
    X = data["X"][:, feat_idx]
    part = make_partition(data, u_idx, subjects, seed, cfg)
    test = np.concatenate([part["test_gen"], part["test_imp"]])
    y = np.concatenate([np.ones(len(part["test_gen"]), int), np.zeros(len(part["test_imp"]), int)])
    out = {"subject": part["subject"], "partition": {
        "enrol": part["enrol"].tolist(), "test_gen": part["test_gen"].tolist(),
        "test_imp": part["test_imp"].tolist(), "rf_negatives": part["rf_negatives"].tolist(),
        "rf_negatives_seen": part["rf_negatives_seen"].tolist(),
        "test_imp_subjects": part["test_imp_subjects"],
        "background_subjects": part["background_subjects"]},
        "test_index": test.tolist(), "y": y.tolist(), "methods": {}}
    enrol = part["enrol"]
    nv = cfg["validation_genuine_tail"]
    enrol_fit, enrol_val = enrol[:-nv], enrol[-nv:]
    neg = part["rf_negatives"]
    # negatives split for the deployable RF threshold: SUBJECT-disjoint, so the
    # validation impostors are unseen people, like the test impostors.
    per = cfg["rf_negatives_per_background_subject"]
    nb = len(part["background_subjects"])
    nvs = cfg["rf_validation_background_subjects"]
    neg_m = neg.reshape(nb, per)
    neg_fit, neg_val = neg_m[: nb - nvs].ravel(), neg_m[nb - nvs:].ravel()

    h_full = groups["H"]
    dd_full = groups["DD"]
    for m in methods:
        rec = {}
        t0 = time.perf_counter()
        if m == "scaled_manhattan":
            mdl = ScaledManhattan().fit(X[enrol])
            sc = mdl.score(X[test])
            supervision = "genuine-only"
        elif m in ("app_derived", "app_derived_single"):
            Xa = data["X"]  # app features are defined on H and DD regardless of ablation
            fit_rows = enrol if m == "app_derived" else enrol[:1]
            mdl = AppDerived(h_full, dd_full).fit(Xa[fit_rows])
            sc = mdl.score(Xa[test])
            supervision = "genuine-only"
        elif m == "random_forest":
            Xtr = np.concatenate([X[enrol], X[neg]])
            ytr = np.concatenate([np.ones(len(enrol)), np.zeros(len(neg))])
            mdl = rf_model(cfg, seed * 1000 + u_idx).fit(Xtr, ytr)
            sc = mdl.predict_proba(X[test])[:, 1]
            supervision = "supervised two-class (target vs 25 disjoint background subjects)"
        elif m == "random_forest_seen_impostors":
            seen = part["rf_negatives_seen"]
            Xtr = np.concatenate([X[enrol], X[seen]])
            ytr = np.concatenate([np.ones(len(enrol)), np.zeros(len(seen))])
            mdl = rf_model(cfg, seed * 1000 + u_idx).fit(Xtr, ytr)
            sc = mdl.predict_proba(X[test])[:, 1]
            supervision = "supervised; impostor SUBJECTS seen in training (sensitivity only)"
        else:
            raise ValueError(m)
        rec["fit_score_seconds"] = time.perf_counter() - t0
        rec["supervision"] = supervision
        rec["scores"] = sc.tolist()
        e, et = M.eer(sc, y)
        rec["eer"] = e
        rec["eer_threshold"] = et
        rec["auc"] = M.roc_auc(sc, y)
        rec["far_at_zero_frr"] = float(np.mean(sc[y == 0] >= sc[y == 1].min()))

        if deployable and m in ("scaled_manhattan", "app_derived", "random_forest"):
            # thresholds chosen on enrolment-derived validation data only
            if m == "scaled_manhattan":
                dm = ScaledManhattan().fit(X[enrol_fit])
                val_s = dm.score(X[enrol_val])
                thr = float(np.quantile(val_s, 0.05))
                tsc = dm.score(X[test])
            elif m == "app_derived":
                dm = AppDerived(h_full, dd_full).fit(data["X"][enrol_fit])
                val_s = dm.score(data["X"][enrol_val])
                thr = float(np.quantile(val_s, 0.05))
                tsc = dm.score(data["X"][test])
            else:
                Xtr = np.concatenate([X[enrol_fit], X[neg_fit]])
                ytr = np.concatenate([np.ones(len(enrol_fit)), np.zeros(len(neg_fit))])
                dm = rf_model(cfg, seed * 1000 + u_idx).fit(Xtr, ytr)
                vX = np.concatenate([X[enrol_val], X[neg_val]])
                vy = np.concatenate([np.ones(len(enrol_val), int), np.zeros(len(neg_val), int)])
                thr = M.eer_threshold(dm.predict_proba(vX)[:, 1], vy)
                tsc = dm.predict_proba(X[test])[:, 1]
            far, frr = M.far_frr_at(tsc, y, thr)
            rec["deployable"] = {"threshold": thr, "far": far, "frr": frr,
                                 "confusion": M.confusion(tsc, y, thr),
                                 "scores": tsc.tolist()}
            if m == "app_derived":
                t_app = cfg["app_threshold_keystroke_only"]
                far2, frr2 = M.far_frr_at(sc, y, t_app)
                rec["app_fixed_threshold"] = {"threshold": t_app, "far": far2, "frr": frr2,
                                              "confusion": M.confusion(sc, y, t_app)}
        out["methods"][m] = rec
    return out


def latency(data, cfg, groups, n=2000):
    """Per-probe scoring latency (single sample, single thread)."""
    X = data["X"]
    subjects = sorted(set(data["subject"].tolist()))
    part = make_partition(data, 0, subjects, 0, cfg)
    enrol, neg = part["enrol"], part["rf_negatives"]
    probes = X[part["test_gen"]]
    res = {}
    sm = ScaledManhattan().fit(X[enrol])
    ad = AppDerived(groups["H"], groups["DD"]).fit(X[enrol])
    rf = rf_model(cfg, 0)
    t0 = time.perf_counter()
    rf.fit(np.concatenate([X[enrol], X[neg]]),
           np.concatenate([np.ones(len(enrol)), np.zeros(len(neg))]))
    rf_train = time.perf_counter() - t0
    t0 = time.perf_counter()
    ScaledManhattan().fit(X[enrol])
    sm_train = time.perf_counter() - t0
    for name, fn in (("scaled_manhattan", lambda x: sm.score(x)),
                     ("app_derived", lambda x: ad.score(x)),
                     ("random_forest", lambda x: rf.predict_proba(x)[:, 1])):
        fn(probes[:1])
        times = []
        for i in range(min(n, 200) if name == "random_forest" else n):
            x = probes[i % len(probes)][None, :]
            t = time.perf_counter()
            fn(x)
            times.append((time.perf_counter() - t) * 1e3)
        res[name] = {"n": len(times), "median_ms": float(np.median(times)),
                     "p95_ms": float(np.percentile(times, 95))}
    res["train_seconds"] = {"random_forest_500_trees_n_jobs1": rf_train,
                            "scaled_manhattan": sm_train}
    return res


# ------------------------------------------------------------------ driver
def _agg(vals):
    v = np.asarray(vals, float)
    return {"mean": float(v.mean()), "std": float(v.std(ddof=1)), "median": float(np.median(v)),
            "min": float(v.min()), "max": float(v.max()), "n": int(v.size)}


def run(cfg, outdir, workers, log):
    outdir = Path(outdir)
    data = cmu_load()
    subjects = sorted(set(data["subject"].tolist()))
    groups = cmu_feature_groups(data["features"])
    all_idx = groups["H"] + groups["DD"] + groups["UD"]
    seeds = cfg["seeds"]
    results = {"experiment": "B_cmu_keystroke", "n_subjects": len(subjects),
               "partition_rule": __doc__.strip(), "seeds": seeds}

    # ---- main: all features, all seeds
    main = {}
    score_path = outdir / "cmu_scores_all_features.csv.gz"
    part_path = outdir / "cmu_partitions.json"
    partitions = {}
    with gzip.open(score_path, "wt", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["seed", "subject", "method", "row_index", "label", "score",
                    "deployable_score", "deployable_threshold"])
        for seed in seeds:
            t0 = time.time()
            res = Parallel(n_jobs=workers)(delayed(evaluate_subject)(
                data, i, subjects, seed, cfg, all_idx, groups) for i in range(len(subjects)))
            log.info("seed %d: %d subjects evaluated in %.1fs", seed, len(res), time.time() - t0)
            main[seed] = res
            partitions[str(seed)] = {r["subject"]: r["partition"] for r in res}
            for r in res:
                for m, rec in r["methods"].items():
                    dep = rec.get("deployable")
                    for j, (ri, yy) in enumerate(zip(r["test_index"], r["y"])):
                        w.writerow([seed, r["subject"], m, ri, yy, f"{rec['scores'][j]:.8g}",
                                    "" if dep is None else f"{dep['scores'][j]:.8g}",
                                    "" if dep is None else f"{dep['threshold']:.8g}"])
    write_json(part_path, partitions)

    methods = list(main[seeds[0]][0]["methods"].keys())
    per_seed = {}
    for m in methods:
        per_seed[m] = []
        for seed in seeds:
            eers = [r["methods"][m]["eer"] for r in main[seed]]
            per_seed[m].append(float(np.mean(eers)))
    p0 = cfg["primary_seed"]
    primary = {}
    for m in methods:
        recs = [r["methods"][m] for r in main[p0]]
        d = {"supervision": recs[0]["supervision"],
             "eer_per_subject": {r["subject"]: r["methods"][m]["eer"] for r in main[p0]},
             "eer": _agg([x["eer"] for x in recs]),
             "auc": _agg([x["auc"] for x in recs]),
             "far_at_zero_frr": _agg([x["far_at_zero_frr"] for x in recs])}
        # pooled scores (global threshold) for curves
        sc = np.concatenate([x["scores"] for x in recs])
        yy = np.concatenate([r["y"] for r in main[p0]])
        d["pooled_global"] = M.summarize_verification(sc, yy)
        if "deployable" in recs[0]:
            d["deployable"] = {
                "far": _agg([x["deployable"]["far"] for x in recs]),
                "frr": _agg([x["deployable"]["frr"] for x in recs]),
                "confusion_total": {k: int(sum(x["deployable"]["confusion"][k] for x in recs))
                                    for k in ("tp", "fn", "fp", "tn")},
            }
        if "app_fixed_threshold" in recs[0]:
            d["app_fixed_threshold"] = {
                "threshold": cfg["app_threshold_keystroke_only"],
                "far": _agg([x["app_fixed_threshold"]["far"] for x in recs]),
                "frr": _agg([x["app_fixed_threshold"]["frr"] for x in recs]),
                "confusion_total": {k: int(sum(x["app_fixed_threshold"]["confusion"][k] for x in recs))
                                    for k in ("tp", "fn", "fp", "tn")},
            }
        primary[m] = d
    results["primary_seed"] = p0
    results["primary"] = primary
    results["seed_sensitivity"] = {m: {"mean_eer_by_seed": dict(zip(map(str, seeds), per_seed[m])),
                                       "across_seeds": _agg(per_seed[m])} for m in methods}
    a = [primary["random_forest"]["eer_per_subject"][s] for s in subjects]
    b = [primary["scaled_manhattan"]["eer_per_subject"][s] for s in subjects]
    stat = wilcoxon(a, b, zero_method="wilcox", alternative="two-sided")
    results["paired_test_rf_vs_scaled_manhattan_primary_seed"] = {
        "test": "Wilcoxon signed-rank, two-sided, per-subject EER (n=51)",
        "statistic": float(stat.statistic), "p_value": float(stat.pvalue),
        "median_difference_rf_minus_sm": float(np.median(np.subtract(a, b))),
    }

    # ---- ablation: feature groups x seeds for SM and RF
    abl = {}
    with gzip.open(outdir / "cmu_scores_ablation.csv.gz", "wt", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["feature_set", "seed", "subject", "method", "row_index", "label", "score"])
        for g in cfg["ablation_groups"]:
            idx = sum((groups[k] for k in g.split("+")), [])
            abl[g] = {"n_features": len(idx), "scaled_manhattan": [], "random_forest": []}
            for seed in seeds:
                res = Parallel(n_jobs=workers)(delayed(evaluate_subject)(
                    data, i, subjects, seed, cfg, idx, groups, deployable=False,
                    methods=("scaled_manhattan", "random_forest")) for i in range(len(subjects)))
                for m in ("scaled_manhattan", "random_forest"):
                    abl[g][m].append(float(np.mean([r["methods"][m]["eer"] for r in res])))
                    for r in res:
                        for j, (ri, yy) in enumerate(zip(r["test_index"], r["y"])):
                            w.writerow([g, seed, r["subject"], m, ri, yy,
                                        f"{r['methods'][m]['scores'][j]:.8g}"])
            log.info("ablation %s done: SM %.4f RF %.4f", g,
                     np.mean(abl[g]["scaled_manhattan"]), np.mean(abl[g]["random_forest"]))
    results["ablation"] = {g: {"n_features": v["n_features"],
                               "scaled_manhattan": {"mean_eer_by_seed": v["scaled_manhattan"],
                                                    "across_seeds": _agg(v["scaled_manhattan"])},
                               "random_forest": {"mean_eer_by_seed": v["random_forest"],
                                                 "across_seeds": _agg(v["random_forest"])}}
                           for g, v in abl.items()}
    results["latency"] = latency(data, cfg, groups)
    write_json(outdir / "cmu_metrics.json", results)
    return results
