"""Matched before/after evaluation of the behavioural-authentication improvements.

Runs in the BACKEND virtualenv (production pins, scikit-learn 1.3.0) and calls
the revised APPLICATION modules directly:
    backend/ml_models/keystroke_auth.py, mouse_auth.py
    backend/tools/calibrate_face_threshold.py
"Before" scores are READ from the frozen V3 run (never recomputed), and every
"after" score is computed on the identical V3 partitions (same subjects/users,
same enrolment and test rows/windows, same seeds).  The frozen V3 directory is
only read.

Usage (from the repository root):
    research/.venv-backend/bin/python -I -B research/improvement/evaluate_improvements.py
"""
from __future__ import annotations

import csv
import gzip
import json
import platform
import subprocess
import sys
import time
from collections import defaultdict
from pathlib import Path

import numpy as np

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
RESEARCH = HERE.parent
REPO = RESEARCH.parent
sys.path.insert(0, str(RESEARCH))
sys.path.insert(0, str(REPO / "backend"))
sys.path.insert(0, str(REPO / "backend" / "tools"))

from rfx import metrics as M  # noqa: E402
from rfx.datasets import cmu_feature_groups, cmu_load  # noqa: E402
from rfx import keystroke_cmu as KC  # noqa: E402
from rfx import mouse_balabit as MB  # noqa: E402
from ml_models import keystroke_auth as K  # noqa: E402
from ml_models import mouse_auth as MA  # noqa: E402
from ml_models.auth_config import load_config  # noqa: E402
import calibrate_face_threshold as CAL  # noqa: E402

V3 = RESEARCH / "results" / "runs" / "20261201T005525Z_f4865358"
CMU_KEYS = [".", "t", "i", "e", "5", "R", "o", "a", "n", "l", "Enter"]
CMU_TEXT = ".tie5Roanl\n"
ENROL_SIZES_KS = [5, 10, 50, 200]
ENROL_SIZES_MOUSE = [20, 50, 300]


def write_json(p, obj):
    p.write_text(json.dumps(obj, indent=2, sort_keys=True, default=float) + "\n")


def _agg(v):
    v = np.asarray(v, float)
    return {"mean": float(v.mean()), "std": float(v.std(ddof=1)) if v.size > 1 else 0.0,
            "median": float(np.median(v)), "n": int(v.size)}


# ======================================================================= keystroke
def cmu_events(row, g):
    """Browser-style key events from one CMU row (seconds -> ms)."""
    H = row[g["H"]] * 1000.0
    DD = row[g["DD"]] * 1000.0
    t, ev = 1000.0, []
    for i, k in enumerate(CMU_KEYS):
        ev.append({"key": k, "code": f"K{i}", "timestamp": t, "type": "keydown"})
        ev.append({"key": k, "code": f"K{i}", "timestamp": t + H[i], "type": "keyup"})
        if i < len(DD):
            t += DD[i]
    return ev


def keystroke(cfg, log):
    data = cmu_load()
    subjects = sorted(set(data["subject"].tolist()))
    g = cmu_feature_groups(data["features"])
    v3cfg = json.loads((V3 / "config_used.json").read_text())["keystroke"]
    kcfg = json.loads(json.dumps(cfg))
    kcfg["keystroke"]["reference_text"] = CMU_TEXT
    feats, rejected = {}, {}
    for i in range(len(data["subject"])):
        f, why = K.extract_fixed_text_features(cmu_events(data["X"][i], g), CMU_TEXT)
        feats[i] = f                      # None = rejected by the app's validity rules (fail-closed)
        if why:
            rejected[i] = why
    # "before": V3 recorded scores (identical rows)
    before = defaultdict(dict)
    with gzip.open(V3 / "keystroke" / "cmu_scores_all_features.csv.gz", "rt") as fh:
        for r in csv.DictReader(fh):
            if r["method"] in ("app_derived", "scaled_manhattan"):
                before[(int(r["seed"]), r["subject"], r["method"])][int(r["row_index"])] = (float(r["score"]), int(r["label"]))
    # deployed continuous path (/api/behavioral-check): template from ONE registration typing
    # (supabase_manager._process_keystrokes), probe via app.py extract_basic_behavioral_features
    # (dwell hard-coded to 120 ms), similarity via calculate_enhanced_similarity_safe.
    app_f = MB._extract(REPO / "backend" / "app.py", ["extract_basic_behavioral_features",
                                                       "calculate_enhanced_similarity_safe"])
    sm_f = MB._extract(REPO / "backend" / "utils" / "supabase_manager.py", ["_process_keystrokes"],
                       class_name="SupabaseManager")

    def deployed_ks(enrol_row, probe_row):
        stored = sm_f["_process_keystrokes"](None, cmu_events(data["X"][enrol_row], g))
        cur = app_f["extract_basic_behavioral_features"]({"keystrokes": cmu_events(data["X"][probe_row], g)})
        return float(app_f["calculate_enhanced_similarity_safe"](cur, {"keystroke_features": stored})["keystroke_similarity"])

    rows_out = []
    res = {"seeds": v3cfg["seeds"], "enrol_sizes": ENROL_SIZES_KS, "per_seed": {},
           "deployed_path_note": ("before_deployed_continuous: keystroke_similarity of /api/behavioral-check with a "
                                  "single-typing registration template; decision threshold 0.25 = the anomaly rule "
                                  "0.6*k + 0.4*0.5 < 0.35 when mouse data are absent"),
           "rows_rejected_by_app_validity_rules": {str(i): {"why": w, "subject": data["subject"][i]} for i, w in rejected.items()},
           "rejected_policy": "rejected enrolment rows are excluded from the template; rejected test rows are scored -inf and count as rejections"}
    for seed in v3cfg["seeds"]:
        per = defaultdict(list)
        dep = defaultdict(lambda: {"tp": 0, "fn": 0, "fp": 0, "tn": 0})
        for ui, u in enumerate(subjects):
            p = KC.make_partition(data, ui, subjects, seed, v3cfg)
            test = np.concatenate([p["test_gen"], p["test_imp"]])
            y = np.r_[np.ones(len(p["test_gen"]), int), np.zeros(len(p["test_imp"]), int)]
            b = before[(seed, u, "app_derived")]
            assert sorted(b) == sorted(test.tolist()), "V3 partition mismatch"
            sb = np.array([b[i][0] for i in test])
            assert np.array_equal(np.array([b[i][1] for i in test]), y)
            per["before_app_derived"].append(M.eer(sb, y)[0])
            fa, fr = M.far_frr_at(sb, y, 0.5)
            per["before_app_far_at_0.5"].append(fa)
            per["before_app_frr_at_0.5"].append(fr)
            sd = np.array([deployed_ks(int(p["enrol"][0]), int(i)) for i in test])
            per["before_deployed_continuous_eer"].append(M.eer(sd, y)[0])
            fa, fr = M.far_frr_at(sd, y, 0.25)
            per["before_deployed_continuous_far_at_0.25"].append(fa)
            per["before_deployed_continuous_frr_at_0.25"].append(fr)
            sm = before[(seed, u, "scaled_manhattan")]
            per["v3_scaled_manhattan_200"].append(M.eer(np.array([sm[i][0] for i in test]), y)[0])
            for n in ENROL_SIZES_KS:
                t = K.enrol([feats[i] for i in p["enrol"][:n] if feats[i] is not None], kcfg)
                out = [K.verify(t, feats[i]) for i in test]
                s = np.array([o["score"] if o["score"] is not None else -np.inf for o in out])
                acc = np.array([o["accepted"] for o in out])
                per[f"after_v2_n{n}_eer"].append(M.eer(s, y)[0])
                per[f"after_v2_n{n}_far"].append(float(acc[y == 0].mean()))
                per[f"after_v2_n{n}_frr"].append(float((~acc[y == 1]).mean()))
                c = dep[n]
                c["tp"] += int((acc & (y == 1)).sum()); c["fn"] += int((~acc & (y == 1)).sum())
                c["fp"] += int((acc & (y == 0)).sum()); c["tn"] += int((~acc & (y == 0)).sum())
                if seed == v3cfg["primary_seed"]:
                    for i, sc, a, yy in zip(test, s, acc, y):
                        rows_out.append([seed, u, n, int(i), int(yy), f"{sc:.8g}", int(a)])
        res["per_seed"][str(seed)] = {k: float(np.mean(v)) for k, v in per.items()}
        if seed == v3cfg["primary_seed"]:
            res["primary"] = {k: _agg(v) for k, v in per.items()}
            res["primary_per_subject"] = {k: dict(zip(subjects, map(float, v))) for k, v in per.items()}
            res["primary_confusion_deployed_rule"] = {str(n): dep[n] for n in ENROL_SIZES_KS}
        log(f"keystroke seed {seed} done")
    res["across_seeds"] = {k: _agg([res["per_seed"][str(s)][k] for s in v3cfg["seeds"]])
                           for k in res["per_seed"][str(v3cfg["seeds"][0])]}
    from scipy.stats import wilcoxon
    pp = res["primary_per_subject"]
    res["paired_tests_primary_seed"] = {
        f"v2_n{n}_vs_before_app": {"wilcoxon_p": float(wilcoxon([pp[f"after_v2_n{n}_eer"][s] for s in subjects],
                                                                [pp["before_app_derived"][s] for s in subjects]).pvalue),
                                   "median_diff": float(np.median([pp[f"after_v2_n{n}_eer"][s] - pp["before_app_derived"][s]
                                                                   for s in subjects]))}
        for n in ENROL_SIZES_KS}
    for n in ENROL_SIZES_KS:
        res["paired_tests_primary_seed"][f"v2_n{n}_vs_before_deployed_continuous"] = {
            "wilcoxon_p": float(wilcoxon([pp[f"after_v2_n{n}_eer"][s] for s in subjects],
                                         [pp["before_deployed_continuous_eer"][s] for s in subjects]).pvalue),
            "median_diff": float(np.median([pp[f"after_v2_n{n}_eer"][s] - pp["before_deployed_continuous_eer"][s]
                                            for s in subjects]))}
    return res, rows_out


# ======================================================================= mouse
def mouse(cfg, log):
    v3m = json.loads((V3 / "config_used.json").read_text())["mouse"]
    users, corpus = MB.build_corpus(type("L", (), {"info": staticmethod(lambda *a, **k: None)})())
    before = defaultdict(dict)
    with gzip.open(V3 / "mouse" / "mouse_scores_protocolA.csv.gz", "rt") as fh:
        for r in csv.DictReader(fh):
            if r["method"] in ("app_as_deployed", "one_class_svm"):
                key = (r["window_user"], r["window_session"], int(r["window_index"]))
                before[(int(r["seed"]), r["target"], r["method"])][key] = (float(r["score"]), int(r["label"]))
    feat = {}

    def F(k):
        if k not in feat:
            feat[k] = MA.window_features(corpus[k[0]][k[1]]["mon_windows"][k[2]])
        return feat[k]

    kagg = cfg["mouse"]["aggregate_windows"]
    res = {"seeds": v3m["seeds"], "enrol_sizes": ENROL_SIZES_MOUSE, "aggregate_windows": kagg, "per_seed": {}}
    rows_out = []
    for seed in v3m["seeds"]:
        per = defaultdict(list)
        dep = defaultdict(lambda: {"tp": 0, "fn": 0, "fp": 0, "tn": 0})
        for ui, u in enumerate(users):
            p = MB.make_partition(users, corpus, ui, seed, v3m)
            test = [tuple(k) for k in p["test_gen"]] + [tuple(k) for k in p["test_imp"]]
            y = np.r_[np.ones(len(p["test_gen"]), int), np.zeros(len(p["test_imp"]), int)]
            b = before[(seed, u, "app_as_deployed")]
            assert set(b) == set(test), "V3 partition mismatch"
            per["before_app_as_deployed"].append(M.eer(np.array([b[k][0] for k in test]), y)[0])
            oc = before[(seed, u, "one_class_svm")]
            per["v3_one_class_svm_300"].append(M.eer(np.array([oc[k][0] for k in test]), y)[0])
            enrol_keys = [tuple(k) for k in p["enrol_mon"]]
            Xt = np.vstack([F(k) for k in test])
            # aggregated trials: consecutive windows from the same partition sessions
            gen_blocks = _blocks(corpus, u, p["test_sessions"], kagg, 40)
            imp_blocks = sum((_blocks(corpus, o, _half(corpus, o, "test"), kagg, 8) for o in p["test_impostor_users"]), [])
            ya = np.r_[np.ones(len(gen_blocks), int), np.zeros(len(imp_blocks), int)]
            for n in ENROL_SIZES_MOUSE:
                m = MA.fit([F(k) for k in enrol_keys[:n]], cfg)
                if m["status"] != "ready":
                    raise RuntimeError(f"mouse enrolment failed for {u} n={n}")
                s = MA.decision(m, Xt)
                acc = s >= m["threshold"]
                per[f"after_v2_n{n}_window_eer"].append(M.eer(s, y)[0])
                per[f"after_v2_n{n}_window_far"].append(float(acc[y == 0].mean()))
                per[f"after_v2_n{n}_window_frr"].append(float((~acc[y == 1]).mean()))
                sa = np.array([float(np.mean(MA.decision(m, np.vstack([F(k) for k in blk])))) for blk in gen_blocks + imp_blocks])
                acc_a = sa >= m["threshold"]
                per[f"after_v2_n{n}_agg{kagg}_eer"].append(M.eer(sa, ya)[0])
                per[f"after_v2_n{n}_agg{kagg}_false_step_up_rate"].append(float((~acc_a[ya == 1]).mean()))
                per[f"after_v2_n{n}_agg{kagg}_missed_impostor_rate"].append(float(acc_a[ya == 0].mean()))
                c = dep[n]
                c["tp"] += int((acc_a & (ya == 1)).sum()); c["fn"] += int((~acc_a & (ya == 1)).sum())
                c["fp"] += int((acc_a & (ya == 0)).sum()); c["tn"] += int((~acc_a & (ya == 0)).sum())
                if seed == v3m["primary_seed"]:
                    for k, sc, a, yy in zip(test, s, acc, y):
                        rows_out.append([seed, u, n, "window", "|".join(map(str, k)), int(yy), f"{sc:.8g}", int(a)])
                    for j, (sc, a, yy) in enumerate(zip(sa, acc_a, ya)):
                        rows_out.append([seed, u, n, f"agg{kagg}", f"block{j}", int(yy), f"{sc:.8g}", int(a)])
        res["per_seed"][str(seed)] = {k: float(np.mean(v)) for k, v in per.items()}
        if seed == v3m["primary_seed"]:
            res["primary"] = {k: _agg(v) for k, v in per.items()}
            res["primary_per_user"] = {k: dict(zip(users, map(float, v))) for k, v in per.items()}
            res["primary_confusion_aggregated_deployed_rule"] = {str(n): dep[n] for n in ENROL_SIZES_MOUSE}
        log(f"mouse seed {seed} done")
    res["across_seeds"] = {k: _agg([res["per_seed"][str(s)][k] for s in v3m["seeds"]])
                           for k in res["per_seed"][str(v3m["seeds"][0])]}
    res["aggregation_note"] = ("aggregated trials use consecutive monitoring windows from the same partitioned "
                               "sessions (genuine: target's test sessions, <=40 blocks; impostor: each test-impostor "
                               "user's test-half sessions, <=8 blocks); single-window results use the exact V3 windows")
    return res, rows_out


def _half(corpus, user, which):
    ss = sorted(corpus[user])
    k = int(np.ceil(len(ss) / 2))
    return ss[:k] if which == "enrol" else ss[k:]


def _blocks(corpus, user, sessions, k, cap):
    out = []
    for s in sorted(sessions):
        n = len(corpus[user][s]["mon_windows"])
        out += [[(user, s, i + j) for j in range(k)] for i in range(0, n - k + 1, k)]
    if len(out) > cap:
        idx = np.linspace(0, len(out) - 1, cap).round().astype(int)
        out = [out[i] for i in idx]
    return out


# ======================================================================= face
def face(log):
    rows = list(csv.DictReader(open(V3 / "face" / "lfw_pair_scores.csv")))
    s = np.array([float(r["similarity"]) for r in rows])
    y = np.array([int(r["label"]) for r in rows])
    folds = np.array([int(r["fold"]) for r in rows])
    res = {"note": "LFW is NOT the deployment domain; this only exercises the calibration workflow and its "
                   "refusal rule. The shipped default threshold stays 0.55 (uncalibrated).", "targets": {}}
    for target in (0.01, 0.001):
        per = []
        for f in range(10):
            tr = folds != f
            rep = CAL.calibrate(list(zip(y[tr].tolist(), np.where(np.isfinite(s[tr]), s[tr], -1e9).tolist())), target)
            if rep["status"] != "ok":
                per.append({"fold": f, "status": rep["status"], "impostors": rep["n_impostor"],
                            "needed": rep["impostors_needed_for_target"]})
                continue
            far, frr = M.far_frr_at(s[~tr], y[~tr], rep["threshold"])
            per.append({"fold": f, "status": "ok", "threshold": rep["threshold"], "test_far": far, "test_frr": frr})
        ok = [p for p in per if p["status"] == "ok"]
        res["targets"][str(target)] = {
            "folds": per, "n_folds_calibrated": len(ok),
            "test_far_mean": float(np.mean([p["test_far"] for p in ok])) if ok else None,
            "test_frr_mean": float(np.mean([p["test_frr"] for p in ok])) if ok else None,
            "threshold_mean": float(np.mean([p["threshold"] for p in ok])) if ok else None}
    far, frr = M.far_frr_at(s, y, 0.55)
    res["legacy_fixed_0.55"] = {"far": far, "frr": frr}
    log("face calibration done")
    return res


# ======================================================================= figures
def figures(out, ks, ms):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    C = ["#2a78d6", "#eb6834", "#1baf7a", "#eda100"]
    plt.rcParams.update({"font.size": 9, "axes.spines.top": False, "axes.spines.right": False,
                         "axes.grid": True, "grid.color": "#d9d8d4", "svg.fonttype": "none"})
    made = []
    fig, ax = plt.subplots(figsize=(7.2, 3.4))
    labels = ["Before:\ndeployed\ncontinuous", "Before:\napp verify\nformula"] + [f"After v2\nn={n}" for n in ENROL_SIZES_KS] + ["V3 Sc. Manh.\nn=200"]
    keys = ["before_deployed_continuous_eer", "before_app_derived"] + [f"after_v2_n{n}_eer" for n in ENROL_SIZES_KS] + ["v3_scaled_manhattan_200"]
    vals = [ks["across_seeds"][k]["mean"] for k in keys]
    err = [ks["across_seeds"][k]["std"] for k in keys]
    ax.bar(range(len(keys)), vals, yerr=err, color=[C[1], C[1]] + [C[0]] * len(ENROL_SIZES_KS) + [C[2]], capsize=2)
    for i, (v, e) in enumerate(zip(vals, err)):
        ax.text(i, v + e + 0.012, f"{v*100:.1f}%", ha="center", fontsize=7.5)
    ax.set_xticks(range(len(keys)), labels, fontsize=7.5)
    ax.set_ylabel("Mean per-subject EER (± SD over 10 seeds)")
    ax.set_title("Keystroke: before vs after on identical V3 partitions (CMU)")
    made.append(_save(fig, out, "improvement_keystroke_eer"))
    fig, ax = plt.subplots(figsize=(7.2, 3.4))
    keys = ["before_app_as_deployed"] + [f"after_v2_n{n}_window_eer" for n in ENROL_SIZES_MOUSE] + \
           [f"after_v2_n{n}_agg{ms['aggregate_windows']}_eer" for n in ENROL_SIZES_MOUSE]
    labels = ["Before:\napp"] + [f"v2 n={n}\n1 window" for n in ENROL_SIZES_MOUSE] + \
             [f"v2 n={n}\n{ms['aggregate_windows']} windows" for n in ENROL_SIZES_MOUSE]
    vals = [ms["across_seeds"][k]["mean"] for k in keys]
    err = [ms["across_seeds"][k]["std"] for k in keys]
    ax.bar(range(len(keys)), vals, yerr=err, color=[C[1]] + [C[0]] * 3 + [C[2]] * 3, capsize=2)
    for i, (v, e) in enumerate(zip(vals, err)):
        ax.text(i, v + e + 0.012, f"{v*100:.1f}%", ha="center", fontsize=7.5)
    ax.axhline(0.5, color="#52514e", ls=":", lw=1)
    ax.set_xticks(range(len(keys)), labels, fontsize=7)
    ax.set_ylabel("Mean per-user EER (± SD over 10 seeds)")
    ax.set_title("Mouse: before vs after on identical V3 partitions (Balabit)")
    made.append(_save(fig, out, "improvement_mouse_eer"))
    return made


def _save(fig, out, name):
    fig.savefig(out / f"{name}.png", dpi=600, bbox_inches="tight")
    fig.savefig(out / f"{name}.svg", bbox_inches="tight")
    plt_close(fig)
    return name


def plt_close(fig):
    import matplotlib.pyplot as plt
    plt.close(fig)


def main():
    cfg = load_config()
    # record the code state BEFORE writing any output
    git = subprocess.run(["git", "-C", str(REPO), "rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip()
    dirty = subprocess.run(["git", "-C", str(REPO), "status", "--porcelain"], capture_output=True, text=True).stdout.splitlines()
    rid = time.strftime("%Y%m%dT%H%M%SZ", time.gmtime())
    out = RESEARCH / "results" / "improvement" / rid
    out.mkdir(parents=True, exist_ok=True)
    logf = open(out / "run.log", "w")

    def log(msg):
        line = f"{time.strftime('%H:%M:%S')} {msg}"
        print(line, flush=True)
        logf.write(line + "\n")
    log(f"improvement evaluation {rid}; V3 read-only: {V3.name}")
    ks, ks_rows = keystroke(cfg, log)
    ms, ms_rows = mouse(cfg, log)
    fc = face(log)
    with gzip.open(out / "keystroke_after_scores.csv.gz", "wt", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["seed", "subject", "enrol_n", "row_index", "label", "score", "accepted"])
        w.writerows(ks_rows)
    with gzip.open(out / "mouse_after_scores.csv.gz", "wt", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["seed", "target", "enrol_n", "trial_type", "trial", "label", "score", "accepted"])
        w.writerows(ms_rows)
    import sklearn
    write_json(out / "improvement_metrics.json", {
        "run_id": rid, "v3_baseline_run": V3.name, "git_commit": git, "git_dirty": dirty,
        "python": platform.python_version(), "numpy": np.__version__, "sklearn": sklearn.__version__,
        "auth_config": cfg, "keystroke": ks, "mouse": ms, "face_calibration": fc})
    made = figures(out, ks, ms)
    log(f"figures: {made}")
    (RESEARCH / "results" / "improvement" / "LATEST").write_text(rid + "\n")
    log("done")


if __name__ == "__main__":
    main()
