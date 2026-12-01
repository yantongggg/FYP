"""Evaluate consented linked sessions (see PROTOCOL.md).

This program only READS sessions collected under the protocol (for example by
the research collection interface).  It has no code path that generates,
simulates or borrows data.  Without a valid manifest it exits with status 3
and prints BLOCKED.

Analysis (fixed in advance):
  * participant-disjoint split: dev (1/3) / test (2/3) of claimed identities,
    seeded; every threshold, z-normalisation and fusion weight uses dev only;
  * modalities: F = face similarity, L = server liveness decision (a gate, it
    has no continuous score), B = behavioural similarity;
  * all seven combinations F, L, B, F+L, F+B, L+B, F+L+B.  Score-level fusion
    (z-normalised weighted sum, weight grid-searched on dev) is used for F+B;
    L is applied as an AND gate wherever it appears;
  * on test, per combination: FRR (genuine), FAR (zero-effort impostor),
    IAPMR per attack species (attack_print, attack_replay), HTER;
  * participant-level bootstrap (2000 resamples of claimed identities) 95% CIs;
  * paired comparison of every combination against face-only: exact McNemar
    test on paired per-attempt decisions, separately for genuine and
    impostor/attack attempts, plus a paired participant-bootstrap CI of the
    HTER difference;
  * every attempt counts: aborted / errored / timed-out attempts are
    rejections for genuine users and are reported separately.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

MIN_PARTICIPANTS = 30
MIN_GENUINE_PER_PARTICIPANT = 10
REQUIRED = json.loads((HERE / "session_schema.json").read_text())["required"]
BLOCKED_EXIT = 3
COMBOS = ["F", "L", "B", "F+L", "F+B", "L+B", "F+L+B"]
ATTACKS = ("attack_print", "attack_replay")


class Blocked(Exception):
    pass


def load_and_validate(sessions_dir: Path):
    man_p = sessions_dir / "manifest.json"
    if not sessions_dir.is_dir() or not man_p.exists():
        raise Blocked(f"no linked-session manifest at {man_p}")
    man = json.loads(man_p.read_text())
    if not man.get("ethics_approval_id"):
        raise Blocked("manifest lacks ethics_approval_id")
    consents = set(man.get("consent_ids", []))
    if not consents:
        raise Blocked("manifest lists no consent IDs")
    if man.get("synthetic") or man.get("simulated"):
        raise Blocked("synthetic/simulated sessions are not admissible")
    sessions = []
    for p in sorted((sessions_dir / "sessions").glob("*.json")):
        s = json.loads(p.read_text())
        missing = [k for k in REQUIRED if k not in s]
        if missing:
            raise Blocked(f"{p.name}: missing fields {missing}")
        if s["consent_id"] not in consents:
            raise Blocked(f"{p.name}: consent_id not in manifest")
        sessions.append(s)
    parts = {s["participant"] for s in sessions}
    if len(parts) < MIN_PARTICIPANTS:
        raise Blocked(f"{len(parts)} participants < pre-registered minimum {MIN_PARTICIPANTS}")
    for q in parts:
        n = sum(1 for s in sessions if s["participant"] == q and s["session_type"] == "genuine")
        if n < MIN_GENUINE_PER_PARTICIPANT:
            raise Blocked(f"participant {q}: {n} genuine sessions < {MIN_GENUINE_PER_PARTICIPANT}")
    return man, sessions


# ----------------------------------------------------------------- scoring
def _face(s):
    v = s["face"].get("similarity")
    ok = s["attempt_status"] == "completed" and not s["face"].get("fta") and v is not None
    return float(v) if ok else -np.inf


def _beh(s):
    v = s["behaviour"].get("overall_similarity", s["behaviour"].get("keystroke_similarity"))
    return float(v) if (s["attempt_status"] == "completed" and v is not None) else -np.inf


def _live(s):
    return bool(s["attempt_status"] == "completed" and s["liveness"].get("passed"))


def table(sessions):
    rows = [s for s in sessions if s["session_type"] != "enrolment"]
    return {
        "claimed": np.array([s["claimed_identity"] for s in rows]),
        "type": np.array([s["session_type"] for s in rows]),
        "F": np.array([_face(s) for s in rows]),
        "B": np.array([_beh(s) for s in rows]),
        "L": np.array([_live(s) for s in rows]),
        "status": np.array([s["attempt_status"] for s in rows]),
    }


def _sub(t, mask):
    return {k: v[mask] for k, v in t.items()}


def calibrate(dev, fixed_face=None, fixed_beh=None):
    """All operating points from dev only.  Genuine vs zero-effort impostor."""
    from rfx import metrics as M
    m = np.isin(dev["type"], ["genuine", "zero_effort_impostor"])
    y = (dev["type"][m] == "genuine").astype(int)
    F, B = dev["F"][m], dev["B"][m]
    cal = {"face_threshold": fixed_face if fixed_face is not None else M.eer_threshold(F, y),
           "behaviour_threshold": fixed_beh if fixed_beh is not None else M.eer_threshold(B, y)}
    fin = lambda a: a[np.isfinite(a)]  # noqa: E731
    gF, gB = fin(F[y == 1]), fin(B[y == 1])
    cal["z"] = {"F": [float(gF.mean()), float(gF.std() or 1.0)], "B": [float(gB.mean()), float(gB.std() or 1.0)]}
    best = None
    for w in np.linspace(0, 1, 21):
        s = fuse(F, B, w, cal["z"])
        e = M.eer(s, y)[0]
        if best is None or e < best[0] - 1e-12:
            best = (e, float(w))
    cal["fusion_weight_face"] = best[1]
    cal["fusion_threshold"] = M.eer_threshold(fuse(F, B, best[1], cal["z"]), y)
    return cal


def fuse(F, B, w, z):
    zf = np.where(np.isfinite(F), (F - z["F"][0]) / z["F"][1], -10.0)
    zb = np.where(np.isfinite(B), (B - z["B"][0]) / z["B"][1], -10.0)
    return w * zf + (1 - w) * zb


def decisions(t, cal):
    f = t["F"] >= cal["face_threshold"]
    b = t["B"] >= cal["behaviour_threshold"]
    fb = fuse(t["F"], t["B"], cal["fusion_weight_face"], cal["z"]) >= cal["fusion_threshold"]
    L = t["L"]
    return {"F": f, "L": L, "B": b, "F+L": f & L, "F+B": fb, "L+B": L & b, "F+L+B": fb & L}


def rates(t, d):
    g = t["type"] == "genuine"
    z = t["type"] == "zero_effort_impostor"
    out = {"frr": float(np.mean(~d[g])) if g.any() else None,
           "far_zero_effort": float(np.mean(d[z])) if z.any() else None}
    for a in ATTACKS:
        m = t["type"] == a
        out[f"iapmr_{a}"] = float(np.mean(d[m])) if m.any() else None
    if out["frr"] is not None and out["far_zero_effort"] is not None:
        out["hter"] = (out["frr"] + out["far_zero_effort"]) / 2
    return out


def bootstrap(t, cal, n_boot, rng):
    ids = np.unique(t["claimed"])
    idx_by = {i: np.where(t["claimed"] == i)[0] for i in ids}
    samples = {c: [] for c in COMBOS}
    diffs = {c: [] for c in COMBOS}
    for _ in range(n_boot):
        pick = rng.choice(ids, size=len(ids), replace=True)
        idx = np.concatenate([idx_by[i] for i in pick])
        tb = _sub(t, idx)
        d = decisions(tb, cal)
        base = rates(tb, d["F"])
        for c in COMBOS:
            r = rates(tb, d[c])
            samples[c].append(r)
            if r.get("hter") is not None and base.get("hter") is not None:
                diffs[c].append(r["hter"] - base["hter"])
    ci = {}
    for c in COMBOS:
        ci[c] = {}
        for k in samples[c][0]:
            v = np.array([s[k] for s in samples[c] if s[k] is not None])
            if v.size:
                ci[c][k] = [float(np.percentile(v, 2.5)), float(np.percentile(v, 97.5))]
        if diffs[c]:
            ci[c]["hter_minus_face_only"] = [float(np.percentile(diffs[c], 2.5)),
                                             float(np.percentile(diffs[c], 97.5))]
    return ci


def mcnemar_exact(a, b):
    """Exact two-sided McNemar on paired booleans a, b."""
    from scipy.stats import binomtest
    n01 = int(np.sum(~a & b))
    n10 = int(np.sum(a & ~b))
    n = n01 + n10
    p = 1.0 if n == 0 else float(binomtest(n01, n, 0.5).pvalue)
    return {"discordant_a_only": n10, "discordant_b_only": n01, "p_value": p}


def evaluate(man, sessions, out: Path, seed: int, n_boot: int = 2000):
    from rfx.provenance import write_json
    t_all = table(sessions)
    ids = np.unique(t_all["claimed"])
    rng = np.random.default_rng(seed)
    perm = rng.permutation(ids)
    dev_ids = set(perm[: len(perm) // 3].tolist())
    dev = _sub(t_all, np.isin(t_all["claimed"], list(dev_ids)))
    test = _sub(t_all, ~np.isin(t_all["claimed"], list(dev_ids)))
    res = {"n_sessions": len(sessions), "n_claimed_identities": len(ids),
           "dev_identities": sorted(dev_ids), "seed": seed, "n_bootstrap": n_boot,
           "attempt_status_counts_test": {s: int(np.sum(test["status"] == s)) for s in np.unique(test["status"])},
           "counts_test": {k: int(np.sum(test["type"] == k)) for k in
                           ("genuine", "zero_effort_impostor") + ATTACKS}}
    for name, cal in (("dev_calibrated", calibrate(dev)),
                      ("app_fixed_thresholds", calibrate(dev, fixed_face=0.55, fixed_beh=0.35))):
        d = decisions(test, cal)
        block = {"calibration": cal, "combinations": {}}
        ci = bootstrap(test, cal, n_boot, np.random.default_rng(seed + 1))
        g = test["type"] == "genuine"
        imp = ~g
        for c in COMBOS:
            block["combinations"][c] = {
                "test": rates(test, d[c]), "bootstrap_ci95": ci[c],
                "mcnemar_vs_face_only": None if c == "F" else {
                    "genuine_rejections": mcnemar_exact(~d["F"][g], ~d[c][g]),
                    "impostor_and_attack_acceptances": mcnemar_exact(d["F"][imp], d[c][imp])},
            }
        res[name] = block
    write_json(out / "linked_session_metrics.json", res)
    return res


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--sessions", required=True, type=Path)
    ap.add_argument("--out", type=Path, default=Path("results/linked_session"))
    ap.add_argument("--seed", type=int, default=20261201)
    ap.add_argument("--bootstrap", type=int, default=2000)
    a = ap.parse_args()
    try:
        man, sessions = load_and_validate(a.sessions)
    except Blocked as exc:
        print(f"BLOCKED: {exc}")
        sys.exit(BLOCKED_EXIT)
    a.out.mkdir(parents=True, exist_ok=True)
    print(json.dumps(evaluate(man, sessions, a.out, a.seed, a.bootstrap), indent=2))


if __name__ == "__main__":
    main()
