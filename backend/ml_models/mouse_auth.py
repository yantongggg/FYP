"""Mouse dynamics v2.

Fixes the legacy unit inconsistency (enrolment velocity in px/s, monitoring
probe in px/ms, compared as if equal) by computing every feature from one
function in px/s.  A 100-event window (the frontend sends the last 100
monitoring events) is described by 24 features: velocity statistics,
acceleration, turning angle (trajectory curvature), straightness (trajectory
deviation), step lengths, inter-event timing and pauses, axis velocities,
click and scroll counts, duration and click rate.

Model: one-class SVM (RBF) per user, trained ONLY on that user's windows.  It
is stored as JSON (scaler + support vectors) and evaluated with numpy, so no
pickles are kept in the database.  The user threshold is fixed a priori (5th
percentile of the enrolment decision values).  Decisions use the mean of the
last `aggregate_windows` window scores.
"""
from __future__ import annotations

import numpy as np

FEATURES = ["v_mean", "v_std", "v_median", "v_p90", "v_max", "a_mean_abs", "a_std",
            "turn_mean", "turn_std", "straightness", "step_mean", "step_std", "dt_mean",
            "dt_median", "dt_std", "pause_frac", "zero_step_frac", "vx_mean_abs", "vy_mean_abs",
            "n_moves", "n_clicks", "n_scroll", "duration_s", "click_rate"]


def window_features(events):
    """24 features of one window of browser mouse events (timestamps in ms)."""
    ev = sorted(events, key=lambda e: float(e["timestamp"]))
    mv = [e for e in ev if e.get("type") == "mousemove"]
    n_c = sum(e.get("type") == "click" for e in ev)
    n_s = sum(e.get("type") == "scroll" for e in ev)
    dur = (float(ev[-1]["timestamp"]) - float(ev[0]["timestamp"])) / 1000.0 if len(ev) > 1 else 0.0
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
            v = step / dt * 1000.0                      # px/s
            a = np.diff(v) / (dt[1:] / 1000.0)          # px/s^2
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


def fit(window_feature_list, cfg):
    mc = cfg["mouse"]
    X = np.vstack(window_feature_list[-mc["max_enrolment_windows"]:]) if window_feature_list else np.empty((0, 24))
    if len(X) < mc["min_enrolment_windows"]:
        return {"status": "enrolling", "n": int(len(X)), "required": mc["min_enrolment_windows"]}
    from sklearn.svm import OneClassSVM
    mean, scale = X.mean(0), X.std(0)
    scale[scale == 0] = 1.0
    Z = (X - mean) / scale
    gamma = 1.0 / (Z.shape[1] * Z.var()) if Z.var() > 0 else 1.0     # sklearn gamma="scale"
    oc = OneClassSVM(nu=0.1, kernel="rbf", gamma=gamma).fit(Z)
    model = {"status": "ready", "version": 2, "n": int(len(X)), "mean": mean.tolist(), "scale": scale.tolist(),
             "gamma": float(gamma), "support_vectors": oc.support_vectors_.tolist(),
             "dual_coef": oc.dual_coef_.ravel().tolist(), "intercept": float(oc.intercept_[0])}
    enrol_scores = decision(model, X)
    model["threshold"] = float(np.quantile(enrol_scores, mc["threshold_quantile"]))
    return model


def decision(model, X):
    """RBF one-class SVM decision function from the JSON model (numpy only)."""
    X = np.atleast_2d(np.asarray(X, float))
    Z = (X - np.asarray(model["mean"])) / np.asarray(model["scale"])
    sv = np.asarray(model["support_vectors"])
    d2 = (Z ** 2).sum(1)[:, None] + (sv ** 2).sum(1)[None, :] - 2 * Z @ sv.T
    K = np.exp(-model["gamma"] * np.maximum(d2, 0.0))
    return K @ np.asarray(model["dual_coef"]) + model["intercept"]


def aggregate(scores, k):
    s = list(scores)[-k:]
    return float(np.mean(s)) if len(s) >= k else None
