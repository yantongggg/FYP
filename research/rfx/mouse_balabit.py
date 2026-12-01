"""Experiment M: mouse dynamics on the Balabit Mouse Dynamics Challenge data.

Capture simulation (what the deployed prototype would receive)
--------------------------------------------------------------
Balabit rows (client timestamp s, button, state, x, y) are mapped to browser
events: Move/Drag -> 'mousemove', Released(Left|Right) -> 'click',
Scroll(Up|Down) -> 'scroll'.  Then the two capture paths of the app are
replayed exactly:
  * enrolment (src/pages/Register.tsx): mousemove kept only if >50 ms after the
    previous recorded mouse event; clicks always; no scroll; raw coordinates.
  * monitoring (src/components/GlobalBehavioralWrapper.tsx): mousemove kept only
    if >200 ms after the previous recorded event; clicks and scrolls always;
    coordinates rounded to 10 px; each check sends the last 100 events.
A "window" is one block of 100 consecutive recorded events.

App algorithm (executed from the app's own source, not re-implemented)
-----------------------------------------------------------------------
  template = backend/utils/supabase_manager.py::_process_mouse_movements
             (velocity in px/SECOND)
  probe    = backend/app.py::extract_basic_behavioral_features
             (velocity in px/MILLISECOND)
  score    = backend/app.py::calculate_enhanced_similarity_safe -> mouse_similarity
This is the /api/behavioral-check path called by GlobalBehavioralWrapper.

Protocol A (primary, leakage-free): ownership is known only for training_files,
so verification trials are built from them.  For target u and seed s:
  sessions of u sorted by id; first ceil(n/2) = enrolment, rest = genuine test;
  the other 9 users are permuted with rng(s,u): 5 test-impostor users (their
  test-half windows), 3 RF background users and 1 RF validation user (both from
  their enrolment-half windows).  All methods are scored on identical windows.
Protocol B (secondary): the official public test labels.  Impostor identities
are drawn from the other 9 accounts, so any supervised model trained on other
accounts has SEEN the impostors; only genuine-only methods are leakage-free here.
"""
from __future__ import annotations

import ast
import csv
import gzip
import math
import time
from pathlib import Path

import numpy as np
import pandas as pd
from joblib import Parallel, delayed
from sklearn.ensemble import RandomForestClassifier
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler
from sklearn.svm import OneClassSVM

from . import metrics as M
from .provenance import DATA_DIR, REPO_DIR, write_json

BALABIT = DATA_DIR / "raw" / "balabit" / "repo"
WINDOW = 100
ENROL_THROTTLE_MS = 50
MONITOR_THROTTLE_MS = 200
GENUINE_ONLY = ("app_as_deployed", "app_single_window", "scaled_manhattan", "one_class_svm")
SUPERVISED = ("random_forest",)
SENSITIVITY = ("app_unit_consistent", "random_forest_seen_impostors")


# ------------------------------------------------------------------ app code
def _extract(path, names, class_name=None):
    tree = ast.parse(Path(path).read_text())
    body = tree.body
    if class_name:
        body = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == class_name).body
    import logging
    ns = {"math": math, "np": np, "Dict": dict, "List": list, "logger": logging.getLogger("app_extract")}
    for node in body:
        if isinstance(node, ast.FunctionDef) and node.name in names:
            exec(compile(ast.Module([node], []), str(path), "exec"), ns)
    missing = set(names) - set(ns)
    if missing:
        raise RuntimeError(f"app functions not found: {missing}")
    return ns


_APP = None


def app_functions():
    global _APP
    if _APP is None:
        a = _extract(REPO_DIR / "backend" / "app.py",
                     ["extract_basic_behavioral_features", "calculate_enhanced_similarity_safe"])
        s = _extract(REPO_DIR / "backend" / "utils" / "supabase_manager.py",
                     ["_process_mouse_movements"], class_name="SupabaseManager")
        _APP = {"probe": a["extract_basic_behavioral_features"],
                "sim": a["calculate_enhanced_similarity_safe"],
                "enrol": lambda ev: s["_process_mouse_movements"](None, ev)}
    return _APP


# ------------------------------------------------------------------ capture
def load_session(path):
    df = pd.read_csv(path)
    df = df[df["button"] != "button"]
    t = (df["client timestamp"].astype(float).to_numpy() * 1000.0)
    st, bt = df["state"].to_numpy(), df["button"].to_numpy()
    x, y = df["x"].astype(int).to_numpy(), df["y"].astype(int).to_numpy()
    typ = np.full(len(df), "", dtype=object)
    typ[(st == "Move") | (st == "Drag")] = "mousemove"
    typ[(st == "Released") & ((bt == "Left") | (bt == "Right"))] = "click"
    typ[bt == "Scroll"] = "scroll"
    keep = typ != ""
    return t[keep], typ[keep], x[keep], y[keep]


def capture(session, throttle_ms, round10, with_scroll):
    t, typ, x, y = session
    out = []
    last_t = None
    for ti, ty, xi, yi in zip(t, typ, x, y):
        if ty == "scroll" and not with_scroll:
            continue
        if ty == "mousemove" and last_t is not None and not (ti - last_t > throttle_ms):
            continue
        if round10:
            xi, yi = int(math.floor(xi / 10 + 0.5) * 10), int(math.floor(yi / 10 + 0.5) * 10)
        out.append({"x": int(xi), "y": int(yi), "timestamp": float(ti), "type": ty})
        last_t = ti
    return out


def windows(events, size=WINDOW, allow_short=False):
    w = [events[i:i + size] for i in range(0, len(events) - size + 1, size)]
    if not w and allow_short and events:
        w = [events]
    return w


def evenly(seq, k):
    if len(seq) <= k:
        return list(seq)
    idx = np.linspace(0, len(seq) - 1, k).round().astype(int)
    return [seq[i] for i in idx]


# ------------------------------------------------------------------ features
FEATURES = ["v_mean", "v_std", "v_median", "v_p90", "v_max", "a_mean_abs", "a_std",
            "turn_mean", "turn_std", "straightness", "step_mean", "step_std", "dt_mean",
            "dt_median", "dt_std", "pause_frac", "zero_step_frac", "vx_mean_abs", "vy_mean_abs",
            "n_moves", "n_clicks", "n_scroll", "duration_s", "click_rate"]


def window_features(ev):
    mv = [e for e in ev if e["type"] == "mousemove"]
    n_c = sum(e["type"] == "click" for e in ev)
    n_s = sum(e["type"] == "scroll" for e in ev)
    dur = (ev[-1]["timestamp"] - ev[0]["timestamp"]) / 1000.0 if len(ev) > 1 else 0.0
    f = dict.fromkeys(FEATURES, 0.0)
    f.update({"n_moves": len(mv), "n_clicks": n_c, "n_scroll": n_s, "duration_s": dur,
              "click_rate": n_c / dur if dur > 0 else 0.0})
    if len(mv) >= 3:
        x = np.array([e["x"] for e in mv], float)
        y = np.array([e["y"] for e in mv], float)
        t = np.array([e["timestamp"] for e in mv], float)
        dx, dy, dt = np.diff(x), np.diff(y), np.diff(t)
        ok = dt > 0
        dx, dy, dt = dx[ok], dy[ok], dt[ok]
        if dt.size >= 2:
            step = np.hypot(dx, dy)
            v = step / dt * 1000.0
            a = np.diff(v) / (dt[1:] / 1000.0)
            ang = np.arctan2(dy, dx)
            turn = np.abs(np.angle(np.exp(1j * np.diff(ang))))
            path = step.sum()
            f.update({
                "v_mean": v.mean(), "v_std": v.std(), "v_median": np.median(v),
                "v_p90": np.percentile(v, 90), "v_max": v.max(),
                "a_mean_abs": np.abs(a).mean(), "a_std": a.std(),
                "turn_mean": turn.mean(), "turn_std": turn.std(),
                "straightness": np.hypot(x[-1] - x[0], y[-1] - y[0]) / path if path > 0 else 0.0,
                "step_mean": step.mean(), "step_std": step.std(),
                "dt_mean": dt.mean(), "dt_median": np.median(dt), "dt_std": dt.std(),
                "pause_frac": float(np.mean(dt > 1000)), "zero_step_frac": float(np.mean(step == 0)),
                "vx_mean_abs": np.abs(dx / dt).mean() * 1000, "vy_mean_abs": np.abs(dy / dt).mean() * 1000,
            })
    return np.array([float(f[k]) for k in FEATURES])


# ------------------------------------------------------------------ data model
def build_corpus(log):
    """Per user and session: enrolment-style and monitoring-style windows."""
    users = sorted(p.name for p in (BALABIT / "training_files").iterdir() if p.is_dir())
    corpus = {}
    for u in users:
        corpus[u] = {}
        for sp in sorted((BALABIT / "training_files" / u).iterdir()):
            s = load_session(sp)
            enrol_ev = capture(s, ENROL_THROTTLE_MS, round10=False, with_scroll=False)
            mon_ev = capture(s, MONITOR_THROTTLE_MS, round10=True, with_scroll=True)
            corpus[u][sp.name] = {"enrol_windows": windows(enrol_ev), "mon_windows": windows(mon_ev),
                                  "raw_rows": int(len(s[0]))}
        log.info("balabit %s: %d sessions, %d monitoring windows", u, len(corpus[u]),
                 sum(len(v["mon_windows"]) for v in corpus[u].values()))
    return users, corpus


def make_partition(users, corpus, u_idx, seed, cfg):
    u = users[u_idx]
    sess = sorted(corpus[u])
    ne = math.ceil(len(sess) / 2)
    enrol_s, test_s = sess[:ne], sess[ne:]
    others = [x for x in users if x != u]
    rng = np.random.default_rng([int(seed), int(u_idx), 4242])
    perm = [others[i] for i in rng.permutation(len(others))]
    nt, nb = cfg["test_impostor_users"], cfg["background_users"]
    test_imp, bg, bg_val = perm[:nt], perm[nt:nt + nb], perm[nt + nb:nt + nb + 1]

    def wins(user, sessions, kind):
        return [(user, s, i) for s in sessions for i in range(len(corpus[user][s][kind]))]

    def half(user, which):
        ss = sorted(corpus[user])
        k = math.ceil(len(ss) / 2)
        return ss[:k] if which == "enrol" else ss[k:]

    part = {
        "target": u, "enrol_sessions": enrol_s, "test_sessions": test_s,
        "test_impostor_users": test_imp, "background_users": bg, "validation_background_user": bg_val,
        "enrol_mon": evenly(wins(u, enrol_s, "mon_windows"), cfg["max_enrol_windows"]),
        "enrol_app": evenly(wins(u, enrol_s, "enrol_windows"), cfg["max_enrol_windows"]),
        "val_gen": wins(u, enrol_s[-1:], "mon_windows"),
        "fit_gen": evenly(wins(u, enrol_s[:-1], "mon_windows"), cfg["max_enrol_windows"]),
        "fit_app": evenly(wins(u, enrol_s[:-1], "enrol_windows"), cfg["max_enrol_windows"]),
        "test_gen": evenly(wins(u, test_s, "mon_windows"), cfg["max_genuine_test_windows"]),
        "test_imp": sum((evenly(wins(o, half(o, "test"), "mon_windows"), cfg["impostor_windows_per_user"])
                         for o in test_imp), []),
        "rf_neg": sum((evenly(wins(o, half(o, "enrol"), "mon_windows"), cfg["rf_windows_per_background_user"])
                       for o in bg), []),
        "rf_val_neg": evenly(wins(bg_val[0], half(bg_val[0], "enrol"), "mon_windows"),
                             cfg["rf_windows_per_background_user"]),
        "rf_neg_seen": sum((evenly(wins(o, half(o, "enrol"), "mon_windows"), cfg["rf_windows_per_background_user"])
                            for o in test_imp), []),
    }
    return part


# ------------------------------------------------------------------ scoring
class ScaledManhattan:
    def fit(self, X):
        self.mu = X.mean(0)
        self.mad = np.mean(np.abs(X - self.mu), 0)
        self.mad[self.mad == 0] = 1e-12
        return self

    def score(self, X):
        return -np.sum(np.abs(X - self.mu) / self.mad, 1)


def app_template(enrol_windows, mode):
    """mode 'deployed': px/s template (enrolment code); 'unit_consistent': px/ms."""
    A = app_functions()
    vals = []
    for w in enrol_windows:
        if mode == "deployed":
            v = A["enrol"](w).get("avg_velocity")
        else:
            v = A["probe"]({"mouseMovements": w}).get("mouse_features", {}).get("avg_velocity")
        if v is not None:
            vals.append(float(v))
    return {"avg_velocity": float(np.mean(vals))} if vals else {}


def app_score(template, window):
    A = app_functions()
    cur = A["probe"]({"mouseMovements": window, "keystrokes": []})
    sim = A["sim"]({"mouse_features": cur["mouse_features"]}, {"mouse_features": template})
    return float(sim["mouse_similarity"])


def rf(cfg, seed):
    p = dict(cfg["random_forest"])
    p["n_jobs"] = 1
    return RandomForestClassifier(random_state=int(seed), **p)


def ocsvm():
    return make_pipeline(StandardScaler(), OneClassSVM(nu=0.1, gamma="scale"))


def evaluate_target(users, corpus, feats, u_idx, seed, cfg):
    part = make_partition(users, corpus, u_idx, seed, cfg)
    test = part["test_gen"] + part["test_imp"]
    y = np.array([1] * len(part["test_gen"]) + [0] * len(part["test_imp"]))
    W = lambda keys, kind="mon_windows": [corpus[a][b][kind][c] for a, b, c in keys]  # noqa: E731
    Fx = lambda keys: np.vstack([feats[k] for k in keys])  # noqa: E731
    Xt = Fx(test)
    out = {"target": part["target"], "y": y.tolist(),
           "test_keys": [list(k) for k in test], "partition": {k: v for k, v in part.items()
                                                                if isinstance(v, list) and v and isinstance(v[0], str)},
           "methods": {}}
    test_w = W(test)
    rs = seed * 1000 + u_idx

    def rec(name, sup, sc, dep=None):
        e, et = M.eer(sc, y)
        r = {"supervision": sup, "scores": np.asarray(sc, float).tolist(), "eer": e, "eer_threshold": et,
             "auc": M.roc_auc(sc, y)}
        if dep is not None:
            thr, tsc = dep
            far, frr = M.far_frr_at(tsc, y, thr)
            r["deployable"] = {"threshold": float(thr), "far": far, "frr": frr,
                               "confusion": M.confusion(tsc, y, thr), "scores": np.asarray(tsc, float).tolist()}
        out["methods"][name] = r

    # app as deployed
    tpl = app_template(W(part["enrol_app"], "enrol_windows"), "deployed")
    sc = np.array([app_score(tpl, w) for w in test_w])
    tpl_fit = app_template(W(part["fit_app"], "enrol_windows"), "deployed")
    v = np.array([app_score(tpl_fit, w) for w in W(part["val_gen"])])
    rec("app_as_deployed", "genuine-only (deployed code path, px/s template vs px/ms probe)", sc,
        (float(np.quantile(v, 0.05)), np.array([app_score(tpl_fit, w) for w in test_w])))
    # single registration window
    tpl1 = app_template(W(part["enrol_app"][:1], "enrol_windows"), "deployed")
    rec("app_single_window", "genuine-only (one registration window)", np.array([app_score(tpl1, w) for w in test_w]))
    # hypothetical unit-consistent variant (NOT deployed)
    tplu = app_template(W(part["enrol_mon"]), "unit_consistent")
    rec("app_unit_consistent", "genuine-only (hypothetical unit fix; not the deployed code)",
        np.array([app_score(tplu, w) for w in test_w]))
    # scaled Manhattan
    Xe, Xf, Xv = Fx(part["enrol_mon"]), Fx(part["fit_gen"]), Fx(part["val_gen"])
    sm = ScaledManhattan().fit(Xe)
    smf = ScaledManhattan().fit(Xf)
    rec("scaled_manhattan", "genuine-only", sm.score(Xt),
        (float(np.quantile(smf.score(Xv), 0.05)), smf.score(Xt)))
    # one-class SVM
    oc = ocsvm().fit(Xe)
    ocf = ocsvm().fit(Xf)
    rec("one_class_svm", "genuine-only (ML, one-class)", oc.decision_function(Xt),
        (float(np.quantile(ocf.decision_function(Xv), 0.05)), ocf.decision_function(Xt)))
    # RF, subject-disjoint negatives
    Xn = Fx(part["rf_neg"])
    m = rf(cfg, rs).fit(np.vstack([Xe, Xn]), np.r_[np.ones(len(Xe)), np.zeros(len(Xn))])
    mf = rf(cfg, rs).fit(np.vstack([Xf, Xn]), np.r_[np.ones(len(Xf)), np.zeros(len(Xn))])
    Xvn = Fx(part["rf_val_neg"])
    vs = mf.predict_proba(np.vstack([Xv, Xvn]))[:, 1]
    vy = np.r_[np.ones(len(Xv), int), np.zeros(len(Xvn), int)]
    rec("random_forest", "supervised two-class (target vs 3 disjoint background users)",
        m.predict_proba(Xt)[:, 1], (M.eer_threshold(vs, vy), mf.predict_proba(Xt)[:, 1]))
    # RF with impostor users seen (sensitivity)
    Xs = Fx(part["rf_neg_seen"])
    ms = rf(cfg, rs).fit(np.vstack([Xe, Xs]), np.r_[np.ones(len(Xe)), np.zeros(len(Xs))])
    rec("random_forest_seen_impostors", "supervised; impostor USERS seen in training (sensitivity only)",
        ms.predict_proba(Xt)[:, 1])
    return out


# ------------------------------------------------------------------ official labels
def official_protocol(users, corpus, feats, cfg, log):
    labels = {r["filename"]: int(r["is_illegal"]) for r in csv.DictReader(open(BALABIT / "public_labels.csv"))}
    rows = []
    for u in users:
        enrol_keys = evenly([(u, s, i) for s in sorted(corpus[u]) for i in range(len(corpus[u][s]["mon_windows"]))],
                            cfg["max_enrol_windows"])
        enrol_app = evenly([(u, s, i) for s in sorted(corpus[u]) for i in range(len(corpus[u][s]["enrol_windows"]))],
                           cfg["max_enrol_windows"])
        Xe = np.vstack([feats[k] for k in enrol_keys])
        sm = ScaledManhattan().fit(Xe)
        oc = ocsvm().fit(Xe)
        tpl = app_template([corpus[a][b]["enrol_windows"][c] for a, b, c in enrol_app], "deployed")
        others = [o for o in users if o != u]
        neg = sum((evenly([(o, s, i) for s in sorted(corpus[o]) for i in range(len(corpus[o][s]["mon_windows"]))],
                          cfg["rf_windows_per_background_user"]) for o in others), [])
        Xn = np.vstack([feats[k] for k in neg])
        rfm = rf(cfg, 77).fit(np.vstack([Xe, Xn]), np.r_[np.ones(len(Xe)), np.zeros(len(Xn))])
        for sp in sorted((BALABIT / "test_files" / u).iterdir()):
            if sp.name not in labels:
                continue
            ev = capture(load_session(sp), MONITOR_THROTTLE_MS, round10=True, with_scroll=True)
            ws = windows(ev, allow_short=True)
            if not ws:
                rows.append({"account": u, "session": sp.name, "label": 1 - labels[sp.name], "n_windows": 0,
                             "status": "no_events"})
                continue
            X = np.vstack([window_features(w) for w in ws])
            rows.append({"account": u, "session": sp.name, "label": 1 - labels[sp.name], "n_windows": len(ws),
                         "n_events": len(ev), "status": "ok",
                         "app_as_deployed": float(np.mean([app_score(tpl, w) for w in ws])),
                         "scaled_manhattan": float(sm.score(X).mean()),
                         "one_class_svm": float(oc.decision_function(X).mean()),
                         "random_forest_seen_impostors": float(rfm.predict_proba(X)[:, 1].mean())})
    ok = [r for r in rows if r["status"] == "ok"]
    y = np.array([r["label"] for r in ok])
    res = {"n_labelled_sessions": len(rows), "n_scored": len(ok),
           "n_no_events": len(rows) - len(ok), "n_genuine": int(y.sum()), "n_impostor": int((1 - y).sum()),
           "no_event_policy": "sessions with no capturable events are listed and excluded from scoring (count reported)",
           "methods": {}}
    for m in ("app_as_deployed", "scaled_manhattan", "one_class_svm", "random_forest_seen_impostors"):
        s = np.array([r[m] for r in ok])
        e, _ = M.eer(s, y)
        res["methods"][m] = {"auc_global": M.roc_auc(s, y), "eer_global": e,
                             "leakage_free": m != "random_forest_seen_impostors"}
    log.info("official public-label protocol: %d sessions scored", len(ok))
    return res, rows


# ------------------------------------------------------------------ driver
def _agg(v):
    v = np.asarray(v, float)
    return {"mean": float(v.mean()), "std": float(v.std(ddof=1)) if v.size > 1 else 0.0,
            "median": float(np.median(v)), "min": float(v.min()), "max": float(v.max()), "n": int(v.size)}


def run(cfg, outdir, workers, log):
    outdir = Path(outdir)
    outdir.mkdir(parents=True, exist_ok=True)
    t0 = time.time()
    users, corpus = build_corpus(log)
    feats = {}
    for u in users:
        for s, d in corpus[u].items():
            for i, w in enumerate(d["mon_windows"]):
                feats[(u, s, i)] = window_features(w)
    log.info("balabit corpus built in %.1fs (%d monitoring windows)", time.time() - t0, len(feats))
    corpus_summary = {u: {s: {"raw_rows": d["raw_rows"], "enrol_windows": len(d["enrol_windows"]),
                              "monitoring_windows": len(d["mon_windows"])} for s, d in corpus[u].items()}
                      for u in users}
    seeds = cfg["seeds"]
    allres = {}
    with gzip.open(outdir / "mouse_scores_protocolA.csv.gz", "wt", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["seed", "target", "method", "window_user", "window_session", "window_index", "label",
                    "score", "deployable_score", "deployable_threshold"])
        for seed in seeds:
            res = Parallel(n_jobs=workers, backend="loky")(delayed(evaluate_target)(
                users, corpus, feats, i, seed, cfg) for i in range(len(users)))
            allres[seed] = res
            for r in res:
                for m, rec in r["methods"].items():
                    dep = rec.get("deployable")
                    for j, (k, yy) in enumerate(zip(r["test_keys"], r["y"])):
                        w.writerow([seed, r["target"], m, k[0], k[1], k[2], yy, f"{rec['scores'][j]:.10g}",
                                    "" if dep is None else f"{dep['scores'][j]:.10g}",
                                    "" if dep is None else f"{dep['threshold']:.10g}"])
            log.info("mouse seed %d done (%.1fs)", seed, time.time() - t0)
    write_json(outdir / "mouse_partitions.json",
               {str(s): {r["target"]: r["partition"] for r in allres[s]} for s in seeds})
    p0 = cfg["primary_seed"]
    methods = list(allres[p0][0]["methods"].keys())
    primary = {}
    for m in methods:
        recs = [r["methods"][m] for r in allres[p0]]
        sc = np.concatenate([x["scores"] for x in recs])
        yy = np.concatenate([r["y"] for r in allres[p0]])
        d = {"supervision": recs[0]["supervision"],
             "eer_per_user": {r["target"]: r["methods"][m]["eer"] for r in allres[p0]},
             "eer": _agg([x["eer"] for x in recs]), "auc": _agg([x["auc"] for x in recs]),
             "pooled_global": M.summarize_verification(sc, yy),
             "score_range": [float(sc.min()), float(sc.max())],
             "distinct_score_values": int(np.unique(np.round(sc, 12)).size)}
        if "deployable" in recs[0]:
            d["deployable"] = {"far": _agg([x["deployable"]["far"] for x in recs]),
                               "frr": _agg([x["deployable"]["frr"] for x in recs]),
                               "confusion_total": {k: int(sum(x["deployable"]["confusion"][k] for x in recs))
                                                   for k in ("tp", "fn", "fp", "tn")}}
        primary[m] = d
    # app deployed decision context: overall = 0.6*ks + 0.4*mouse, anomaly if overall < 0.35
    app_sc = np.concatenate([r["methods"]["app_as_deployed"]["scores"] for r in allres[p0]])
    yy = np.concatenate([r["y"] for r in allres[p0]])
    ks_needed = (0.35 - 0.4 * app_sc) / 0.6
    seed_sens = {m: _agg([float(np.mean([r["methods"][m]["eer"] for r in allres[s]])) for s in seeds])
                 for m in methods}
    from scipy.stats import wilcoxon
    a = [primary["random_forest"]["eer_per_user"][u] for u in users]
    b = [primary["scaled_manhattan"]["eer_per_user"][u] for u in users]
    try:
        st = wilcoxon(a, b)
        test = {"statistic": float(st.statistic), "p_value": float(st.pvalue)}
    except ValueError as exc:
        test = {"error": repr(exc)}
    test.update({"test": "Wilcoxon signed-rank, per-user EER, primary seed (n=10 users; low power)"})
    off, off_rows = official_protocol(users, corpus, feats, cfg, log)
    with open(outdir / "mouse_scores_official_public_labels.csv", "w", newline="") as fh:
        keys = ["account", "session", "label", "status", "n_windows", "n_events", "app_as_deployed",
                "scaled_manhattan", "one_class_svm", "random_forest_seen_impostors"]
        wr = csv.DictWriter(fh, fieldnames=keys)
        wr.writeheader()
        for r in off_rows:
            wr.writerow({k: r.get(k, "") for k in keys})
    # latency
    some = [corpus[users[0]][s]["mon_windows"][0] for s in sorted(corpus[users[0]])]
    tpl = app_template([corpus[users[0]][s]["enrol_windows"][0] for s in sorted(corpus[users[0]])], "deployed")
    X = np.vstack([window_features(wi) for wi in some * 20])
    sm = ScaledManhattan().fit(X)
    lat = {}
    for name, fn in (("app_as_deployed", lambda wi: app_score(tpl, wi)),
                     ("features_plus_scaled_manhattan", lambda wi: sm.score(window_features(wi)[None])),):
        ts = []
        for wi in some * 30:
            t1 = time.perf_counter()
            fn(wi)
            ts.append((time.perf_counter() - t1) * 1000)
        lat[name] = {"n": len(ts), "median_ms": float(np.median(ts)), "p95_ms": float(np.percentile(ts, 95))}
    result = {
        "experiment": "M_balabit_mouse_dynamics", "protocol_doc": __doc__.strip(),
        "users": users, "seeds": seeds, "primary_seed": p0, "corpus": corpus_summary,
        "n_test_windows_per_target": {r["target"]: len(r["y"]) for r in allres[p0]},
        "primary": primary,
        "seed_sensitivity": {m: {"mean_eer_by_seed": [float(np.mean([r["methods"][m]["eer"] for r in allres[s]]))
                                                      for s in seeds], "across_seeds": seed_sens[m]}
                             for m in methods},
        "paired_test_rf_vs_scaled_manhattan": test,
        "app_deployed_unit_analysis": {
            "mouse_similarity_genuine_mean": float(app_sc[yy == 1].mean()),
            "mouse_similarity_impostor_mean": float(app_sc[yy == 0].mean()),
            "mouse_similarity_max": float(app_sc.max()),
            "fraction_scores_below_0.01": float(np.mean(app_sc < 0.01)),
            "keystroke_similarity_needed_to_avoid_anomaly_median": float(np.median(ks_needed)),
            "rule": "/api/behavioral-check: overall = 0.6*keystroke + 0.4*mouse; anomaly if overall < 0.35",
        },
        "official_public_label_protocol": off,
        "latency": lat,
    }
    write_json(outdir / "mouse_metrics.json", result)
    return result
