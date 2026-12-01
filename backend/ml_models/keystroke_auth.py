"""Keystroke authentication v2 (fixed reference text, scaled Manhattan).

Replaces the legacy similarity (typing speed + mean dwell, and in
/api/behavioral-check a CONSTANT 120 ms dwell) with the scaled Manhattan
detector that was benchmarked on the CMU keystroke dataset.

Features of one typing of the reference text: for every character, the hold
time H; for every adjacent pair, keydown-keydown DD and keyup-keydown UD
(milliseconds).  Samples containing corrections, a different text or missing
key releases are rejected rather than guessed.

Enrolment needs >= min_enrolment_samples valid samples.  The user-specific
threshold is fixed a priori: mean - k * sd of leave-one-out enrolment scores.
Templates are plain JSON (no pickles).
"""
from __future__ import annotations

import numpy as np

MODIFIERS = {"Shift", "Control", "Alt", "Meta", "CapsLock", "AltGraph", "Fn", "Tab"}
CORRECTIONS = {"Backspace", "Delete"}
KEY_ALIASES = {"Enter": "\n", "Return": "\n", "Spacebar": " "}


def _char(key):
    if key in KEY_ALIASES:
        return KEY_ALIASES[key]
    return key if isinstance(key, str) and len(key) == 1 else None


def extract_fixed_text_features(events, reference_text, reject_corrections=True):
    """Return (feature vector, None) or (None, reason)."""
    if not events:
        return None, "no_events"
    ev = sorted((e for e in events if e.get("type") in ("keydown", "keyup")),
                key=lambda e: float(e.get("timestamp", 0)))
    if reject_corrections and any(e.get("key") in CORRECTIONS for e in ev if e["type"] == "keydown"):
        return None, "corrections"
    downs, open_by_id = [], {}
    for e in ev:
        key = e.get("key")
        if key in MODIFIERS:
            continue
        ident = e.get("code") or (key.lower() if isinstance(key, str) else key)
        t = float(e["timestamp"])
        if e["type"] == "keydown":
            if ident in open_by_id:          # auto-repeat while held: ignore
                continue
            c = _char(key)
            if c is None:
                return None, f"unexpected_key:{key}"
            rec = {"char": c, "down": t, "up": None}
            downs.append(rec)
            open_by_id[ident] = rec
        else:
            rec = open_by_id.pop(ident, None)
            if rec is not None:
                rec["up"] = t
    typed = "".join(r["char"] for r in downs)
    if typed != reference_text:
        return None, "text_mismatch"
    if any(r["up"] is None for r in downs):
        return None, "missing_keyup"
    d = np.array([r["down"] for r in downs])
    u = np.array([r["up"] for r in downs])
    H = u - d
    if np.any(H <= 0) or np.any(H > 2000):
        return None, "implausible_hold"
    DD = np.diff(d)
    UD = d[1:] - u[:-1]
    return np.concatenate([H, DD, UD]).astype(float), None


def _fit(X):
    mu = X.mean(0)
    mad = np.mean(np.abs(X - mu), axis=0)
    mad = np.maximum(mad, 1e-3)
    return mu, mad


def _score(mu, mad, x):
    return float(-np.sum(np.abs(np.asarray(x) - mu) / mad))


def enrol(feature_samples, cfg):
    """feature_samples: list of vectors from extract_fixed_text_features."""
    kc = cfg["keystroke"]
    X = [np.asarray(f, float) for f in feature_samples if f is not None]
    if len(X) < kc["min_enrolment_samples"]:
        return {"status": "insufficient_data", "n": len(X), "required": kc["min_enrolment_samples"]}
    if len({x.size for x in X}) != 1:
        return {"status": "invalid", "reason": "inconsistent feature length"}
    X = np.vstack(X[-kc["max_enrolment_samples"]:])
    loo = []
    for i in range(len(X)):
        mu, mad = _fit(np.delete(X, i, axis=0))
        loo.append(_score(mu, mad, X[i]))
    loo = np.asarray(loo)
    mu, mad = _fit(X)
    k = float(kc["threshold_sd_multiplier"])
    return {"status": "ready", "version": 2, "n": int(len(X)), "reference_text": kc["reference_text"],
            "mu": mu.tolist(), "mad": mad.tolist(),
            "loo_mean": float(loo.mean()), "loo_sd": float(loo.std(ddof=1)),
            "threshold": float(loo.mean() - k * loo.std(ddof=1))}


def enrol_from_events(event_samples, cfg):
    kc = cfg["keystroke"]
    feats, reasons = [], []
    for ev in event_samples:
        f, why = extract_fixed_text_features(ev, kc["reference_text"], kc["reject_samples_with_corrections"])
        feats.append(f)
        if why:
            reasons.append(why)
    t = enrol([f for f in feats if f is not None], cfg)
    t["rejected_samples"] = reasons
    return t


def verify(template, features):
    if not template or template.get("status") != "ready":
        return {"status": "not_enrolled", "accepted": False, "score": None}
    if features is None:
        return {"status": "insufficient_data", "accepted": False, "score": None}
    mu, mad = np.asarray(template["mu"]), np.asarray(template["mad"])
    if np.asarray(features).size != mu.size:
        return {"status": "invalid", "accepted": False, "score": None}
    s = _score(mu, mad, features)
    return {"status": "scored", "score": s, "threshold": template["threshold"], "accepted": s >= template["threshold"]}


# ---------------------------------------------------------------- free text (advisory)
def digraph_latencies(events):
    """DD latencies (ms) of adjacent printable letters in free text."""
    ev = sorted((e for e in events or [] if e.get("type") == "keydown" and _char(e.get("key")) and
                 _char(e.get("key")).isalpha()), key=lambda e: float(e["timestamp"]))
    out = {}
    for a, b in zip(ev, ev[1:]):
        dt = float(b["timestamp"]) - float(a["timestamp"])
        if 0 < dt < 1500:
            out.setdefault((a["key"].lower() + b["key"].lower()), []).append(dt)
    return out


def free_text_template(event_samples):
    pooled = {}
    for ev in event_samples:
        for k, v in digraph_latencies(ev).items():
            pooled.setdefault(k, []).extend(v)
    return {k: [float(np.mean(v)), float(max(np.mean(np.abs(np.asarray(v) - np.mean(v))), 5.0))]
            for k, v in pooled.items() if len(v) >= 2}


def free_text_score(template, events, min_shared):
    lat = digraph_latencies(events)
    terms = [abs(x - template[k][0]) / template[k][1] for k, xs in lat.items() if k in template for x in xs]
    if len(terms) < min_shared:
        return {"status": "insufficient_data", "shared_digraphs": len(terms), "score": None}
    return {"status": "scored", "shared_digraphs": len(terms), "score": float(-np.mean(terms))}


def free_text_enrol(event_samples, cfg):
    """Advisory free-text template from the enrolment typings (digraph DD latencies).
    Threshold fixed a priori: mean - k*sd of leave-one-sample-out scores."""
    kc = cfg["keystroke"]
    if len(event_samples) < kc["min_enrolment_samples"]:
        return None
    loo = []
    for i in range(len(event_samples)):
        tpl = free_text_template(event_samples[:i] + event_samples[i + 1:])
        r = free_text_score(tpl, event_samples[i], 1)
        if r["score"] is not None:
            loo.append(r["score"])
    if len(loo) < 2:
        return None
    k = float(kc["threshold_sd_multiplier"])
    return {"digraphs": free_text_template(event_samples), "threshold": float(np.mean(loo) - k * np.std(loo, ddof=1)),
            "role": "advisory"}
