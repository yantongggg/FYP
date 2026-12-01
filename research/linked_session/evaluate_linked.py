"""Evaluate consented linked sessions (protocol v2, see PROTOCOL.md).

Reads only sessions recorded by research/collection/collection_server.py.  It
has no code path that generates, simulates or borrows data.  It refuses to run
(exit status 3, "BLOCKED", every violation listed) unless ALL of these hold:
  * manifest: ethics approval ID, partition salt, consent registry mapping
    consent IDs to participants, researcher IDs, matching protocol version;
  * every session: schema v2 fields and enums; consent IDs map to the recorded
    claimed/acting participants and are not withdrawn; identity roles match
    the session type; the stored partition equals the pre-registered
    assignment; acting and claimed identities are in the SAME partition;
  * minimum counts per participant, per claimed identity and per attack
    species, in every partition (protocol_config.json).

Analysis (fixed in advance):
  * dev/test = pre-registered participant partition (both identities of every
    session are in the same partition, so no person contributes to both);
  * F = counterfactual face similarity, B = counterfactual behaviour
    similarity (both measured on every attempt, independently of the liveness
    gate), L = server liveness decision;
  * fail-closed: a combination ACCEPTS only if every modality it uses was
    measured and passes; a missing score is a rejection, never imputed;
  * thresholds, z-normalisation and the F+B fusion weight come from dev only
    (genuine vs zero-effort impostor attempts with measured scores);
  * seven combinations F, L, B, F+L, F+B, L+B, F+L+B on test: FRR, FAR
    (zero-effort), IAPMR per attack species, HTER, pooled and macro-averaged
    over claimed identities;
  * repeated sessions per person: two-way participant cluster bootstrap 95%
    CIs and a cluster sign-flip permutation test versus face-only.
"""
from __future__ import annotations

import argparse
import json
import sys
from collections import Counter, defaultdict
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
sys.path.insert(0, str(HERE))
from partition import CONFIG, assign  # noqa: E402

BLOCKED_EXIT = 3
COMBOS = ["F", "L", "B", "F+L", "F+B", "L+B", "F+L+B"]
TYPES = CONFIG["session_types"]
ATTACKS = CONFIG["attack_species"]
MIN = CONFIG["minimums"]
SCHEMA = json.loads((HERE / "session_schema.json").read_text())


class Blocked(Exception):
    def __init__(self, violations):
        self.violations = list(violations)
        super().__init__("; ".join(self.violations[:20]) + (" ..." if len(self.violations) > 20 else ""))


# ======================================================================= validation
def validate_manifest(man):
    v = []
    if man.get("synthetic") or man.get("simulated"):
        v.append("synthetic/simulated sessions are not admissible")
    if not man.get("ethics_approval_id"):
        v.append("manifest lacks ethics_approval_id")
    if not man.get("partition_salt"):
        v.append("manifest lacks partition_salt")
    if man.get("protocol_version") != CONFIG["protocol_version"]:
        v.append(f"manifest protocol_version {man.get('protocol_version')} != {CONFIG['protocol_version']}")
    consents = man.get("consents")
    if not isinstance(consents, dict) or not consents:
        v.append("manifest lacks a consents mapping {consent_id: {participant, withdrawn}}")
    else:
        owners = Counter(c.get("participant") for c in consents.values() if not c.get("withdrawn"))
        dup = [p for p, n in owners.items() if n > 1]
        if dup:
            v.append(f"participants with more than one active consent: {sorted(dup)}")
    if not man.get("researchers"):
        v.append("manifest lacks researchers (attack presenters)")
    return v


def validate_session(s, man):
    v = []
    sid = s.get("session_id", "?")
    for k in SCHEMA["required"]:
        if k not in s:
            v.append(f"{sid}: missing field {k}")
    if v:
        return v
    if s["schema_version"] != 2:
        v.append(f"{sid}: schema_version {s['schema_version']} != 2")
    if s["session_type"] not in TYPES:
        v.append(f"{sid}: invalid session_type {s['session_type']}")
    if s["attempt_status"] not in CONFIG["attempt_statuses"]:
        v.append(f"{sid}: invalid attempt_status {s['attempt_status']}")
    for mod in ("liveness", "face", "behaviour"):
        for k in SCHEMA["properties"][mod]["required"]:
            if k not in s[mod]:
                v.append(f"{sid}: {mod}.{k} missing")
    consents = man.get("consents") or {}

    def check_consent(cid, who, role):
        c = consents.get(cid)
        if c is None:
            v.append(f"{sid}: {role} consent {cid} not in registry")
        elif c.get("withdrawn"):
            v.append(f"{sid}: {role} consent {cid} is withdrawn")
        elif c.get("participant") != who:
            v.append(f"{sid}: {role} consent {cid} belongs to {c.get('participant')}, not {who}")

    t, claimed, acting = s["session_type"], s["claimed_identity"], s["acting_identity"]
    check_consent(s["consent"].get("claimed"), claimed, "claimed")
    if t == "genuine":
        if acting != claimed:
            v.append(f"{sid}: genuine session must have acting_identity == claimed_identity")
    elif t == "zero_effort_impostor":
        if not acting or acting == claimed:
            v.append(f"{sid}: zero-effort impostor needs a different acting participant")
    elif t in ATTACKS:
        if acting is not None:
            v.append(f"{sid}: attack session must have acting_identity null (no live participant)")
        if s.get("presenter_id") not in (man.get("researchers") or []):
            v.append(f"{sid}: attack presenter {s.get('presenter_id')} is not a registered researcher")
    if acting:
        check_consent(s["consent"].get("acting"), acting, "acting")
    if man.get("partition_salt"):
        pc = assign(claimed, man["partition_salt"])
        if s["partition"] != pc:
            v.append(f"{sid}: stored partition {s['partition']} != pre-registered {pc} for {claimed}")
        if acting and assign(acting, man["partition_salt"]) != pc:
            v.append(f"{sid}: CROSS-PARTITION session (acting {acting} vs claimed {claimed})")
    return v


def validate_counts(sessions, man):
    v = []
    salt = man.get("partition_salt", "")
    people = sorted({c["participant"] for c in (man.get("consents") or {}).values() if not c.get("withdrawn")})
    if len(people) < MIN["participants_total"]:
        v.append(f"{len(people)} consented participants < {MIN['participants_total']}")
    if salt:
        per_part = Counter(assign(p, salt) for p in people)
        for part, need in MIN["participants_per_partition"].items():
            if per_part.get(part, 0) < need:
                v.append(f"partition {part}: {per_part.get(part, 0)} participants < {need}")
    gen = defaultdict(list)
    ze_targets = defaultdict(set)
    ze_claimed = Counter()
    att = Counter()
    for s in sessions:
        if s["session_type"] == "genuine":
            gen[s["claimed_identity"]].append(s["timestamp_utc"][:10])
        elif s["session_type"] == "zero_effort_impostor":
            ze_targets[s["acting_identity"]].add(s["claimed_identity"])
            ze_claimed[s["claimed_identity"]] += 1
        elif s["session_type"] in ATTACKS:
            att[(s["claimed_identity"], s["session_type"])] += 1
    for p in people:
        if len(gen[p]) < MIN["genuine_per_participant"]:
            v.append(f"{p}: {len(gen[p])} genuine sessions < {MIN['genuine_per_participant']}")
        if len(set(gen[p])) < MIN["genuine_distinct_utc_days_per_participant"]:
            v.append(f"{p}: genuine sessions on {len(set(gen[p]))} day(s) < "
                     f"{MIN['genuine_distinct_utc_days_per_participant']}")
        if len(ze_targets[p]) < MIN["zero_effort_distinct_targets_per_acting_participant"]:
            v.append(f"{p}: zero-effort attempts against {len(ze_targets[p])} accounts < "
                     f"{MIN['zero_effort_distinct_targets_per_acting_participant']}")
        if ze_claimed[p] < MIN["zero_effort_attempts_per_claimed_identity"]:
            v.append(f"{p}: account received {ze_claimed[p]} zero-effort attempts < "
                     f"{MIN['zero_effort_attempts_per_claimed_identity']}")
        for sp in ATTACKS:
            if att[(p, sp)] < MIN["attack_attempts_per_species_per_claimed_identity"]:
                v.append(f"{p}: {att[(p, sp)]} {sp} attempts < "
                         f"{MIN['attack_attempts_per_species_per_claimed_identity']}")
    return v


def load_and_validate(sessions_dir: Path):
    man_p = sessions_dir / "manifest.json"
    if not sessions_dir.is_dir() or not man_p.exists():
        raise Blocked([f"no linked-session manifest at {man_p}"])
    man = json.loads(man_p.read_text())
    violations = validate_manifest(man)
    sessions = []
    for p in sorted((sessions_dir / "sessions").glob("*.json")):
        s = json.loads(p.read_text())
        violations += validate_session(s, man)
        sessions.append(s)
    if not violations:
        violations += validate_counts(sessions, man)
    if violations:
        raise Blocked(violations)
    return man, sessions


# ======================================================================= analysis
def _score(block, key):
    if not block.get("measured"):
        return np.nan
    x = block.get(key)
    return float(x) if x is not None and np.isfinite(float(x)) else np.nan


def table(sessions):
    return {
        "claimed": np.array([s["claimed_identity"] for s in sessions]),
        "acting": np.array([s["acting_identity"] or "" for s in sessions]),
        "type": np.array([s["session_type"] for s in sessions]),
        "partition": np.array([s["partition"] for s in sessions]),
        "F": np.array([_score(s["face"], "similarity") for s in sessions]),
        "B": np.array([_score(s["behaviour"], "overall_similarity") for s in sessions]),
        "L": np.array([bool(s["liveness"].get("measured") and s["liveness"].get("passed")) for s in sessions]),
        "L_measured": np.array([bool(s["liveness"].get("measured")) for s in sessions]),
    }


def _sub(t, mask):
    return {k: v[mask] for k, v in t.items()}


def _eer_thr(s, y):
    from rfx import metrics as M
    return M.eer_threshold(s, y)


def calibrate(dev, fixed_face=None, fixed_beh=None):
    """Operating points from dev genuine vs zero-effort attempts with measured scores."""
    from rfx import metrics as M
    m = np.isin(dev["type"], ["genuine", "zero_effort_impostor"])
    y = (dev["type"][m] == "genuine").astype(int)
    F, B = dev["F"][m], dev["B"][m]
    okF, okB = np.isfinite(F), np.isfinite(B)
    cal = {"n_dev_calibration_attempts": int(m.sum()),
           "dev_missing": {"F": int((~okF).sum()), "B": int((~okB).sum())}}
    cal["face_threshold"] = float(fixed_face) if fixed_face is not None else _eer_thr(F[okF], y[okF])
    cal["behaviour_threshold"] = float(fixed_beh) if fixed_beh is not None else _eer_thr(B[okB], y[okB])
    gF, gB = F[okF & (y == 1)], B[okB & (y == 1)]
    cal["z"] = {"F": [float(gF.mean()), float(gF.std() or 1.0)], "B": [float(gB.mean()), float(gB.std() or 1.0)]}
    both = okF & okB
    best = None
    for w in np.linspace(0, 1, 21):
        s = fuse(F[both], B[both], float(w), cal["z"])
        e = M.eer(s, y[both])[0]
        if best is None or e < best[0] - 1e-12:
            best = (e, float(w))
    cal["fusion_weight_face"] = best[1]
    cal["fusion_threshold"] = _eer_thr(fuse(F[both], B[both], best[1], cal["z"]), y[both])
    return cal


def fuse(F, B, w, z):
    """z-normalised weighted sum; NaN (missing) propagates and is rejected downstream."""
    return w * (F - z["F"][0]) / z["F"][1] + (1 - w) * (B - z["B"][0]) / z["B"][1]


def decisions(t, cal):
    """Fail-closed accept decisions: a missing modality score is a rejection."""
    with np.errstate(invalid="ignore"):
        f = np.isfinite(t["F"]) & (t["F"] >= cal["face_threshold"])
        b = np.isfinite(t["B"]) & (t["B"] >= cal["behaviour_threshold"])
        fused = fuse(t["F"], t["B"], cal["fusion_weight_face"], cal["z"])
        fb = np.isfinite(fused) & (fused >= cal["fusion_threshold"])
    L = t["L"]
    return {"F": f, "L": L, "B": b, "F+L": f & L, "F+B": fb, "L+B": L & b, "F+L+B": fb & L}


def rates(t, d, w=None):
    w = np.ones(len(d)) if w is None else w
    out = {}

    def wmean(mask, x):
        sw = w[mask].sum()
        return float((w[mask] * x[mask]).sum() / sw) if sw > 0 else None

    out["frr"] = wmean(t["type"] == "genuine", (~d).astype(float))
    out["far_zero_effort"] = wmean(t["type"] == "zero_effort_impostor", d.astype(float))
    for a in ATTACKS:
        out[f"iapmr_{a}"] = wmean(t["type"] == a, d.astype(float))
    if out["frr"] is not None and out["far_zero_effort"] is not None:
        out["hter"] = (out["frr"] + out["far_zero_effort"]) / 2
    return out


def macro_rates(t, d):
    """Average over claimed identities of per-identity error rates."""
    out = {}
    for key, typ, err in (("frr", "genuine", lambda x: ~x), ("far_zero_effort", "zero_effort_impostor", lambda x: x),
                          *[(f"iapmr_{a}", a, lambda x: x) for a in ATTACKS]):
        vals = []
        for ident in np.unique(t["claimed"]):
            m = (t["claimed"] == ident) & (t["type"] == typ)
            if m.any():
                vals.append(float(np.mean(err(d[m]))))
        out[key] = float(np.mean(vals)) if vals else None
    return out


def cluster_weights(t, rng):
    """Two-way participant cluster bootstrap weights (claimed x acting)."""
    people = np.unique(np.concatenate([t["claimed"], t["acting"][t["acting"] != ""]]))
    draw = rng.choice(people, size=len(people), replace=True)
    cnt = Counter(draw.tolist())
    wc = np.array([cnt.get(c, 0) for c in t["claimed"]], float)
    wa = np.array([cnt.get(a, 0) if (a and a != c) else 1 for a, c in zip(t["acting"], t["claimed"])], float)
    return wc * wa


def bootstrap(t, d, n_boot, rng):
    samples = {c: defaultdict(list) for c in COMBOS}
    for _ in range(n_boot):
        w = cluster_weights(t, rng)
        base = rates(t, d["F"], w)
        for c in COMBOS:
            r = rates(t, d[c], w)
            for k, val in r.items():
                if val is not None:
                    samples[c][k].append(val)
            if r.get("hter") is not None and base.get("hter") is not None:
                samples[c]["hter_minus_face_only"].append(r["hter"] - base["hter"])
    return {c: {k: [float(np.percentile(v, 2.5)), float(np.percentile(v, 97.5))] for k, v in samples[c].items() if v}
            for c in COMBOS}


def cluster_permutation_test(errors_a, errors_b, clusters, n_perm, rng):
    """Paired test of two decision rules with sessions clustered by identity.

    Statistic: sum over clusters of (errors_a - errors_b).  Under H0 the labels
    a/b are exchangeable within a cluster, so each cluster's difference is
    sign-flipped independently.  Two-sided Monte Carlo p-value with +1 correction.
    """
    diffs = np.array([float(np.sum(errors_a[clusters == k]) - np.sum(errors_b[clusters == k]))
                      for k in np.unique(clusters)])
    obs = abs(diffs.sum())
    if not np.any(diffs):
        return {"statistic": 0.0, "p_value": 1.0, "n_clusters": int(diffs.size), "n_discordant_clusters": 0}
    signs = rng.choice([-1.0, 1.0], size=(n_perm, diffs.size))
    null = np.abs(signs @ diffs)
    p = (np.sum(null >= obs - 1e-12) + 1) / (n_perm + 1)
    return {"statistic": float(diffs.sum()), "p_value": float(p), "n_clusters": int(diffs.size),
            "n_discordant_clusters": int(np.count_nonzero(diffs))}


def missingness(t):
    out = {}
    for typ in TYPES:
        m = t["type"] == typ
        if m.any():
            out[typ] = {"n": int(m.sum()), "F_missing": int(np.sum(~np.isfinite(t["F"][m]))),
                        "B_missing": int(np.sum(~np.isfinite(t["B"][m]))),
                        "L_not_measured": int(np.sum(~t["L_measured"][m]))}
    return out


def evaluate(man, sessions, out: Path, seed: int, n_boot: int | None = None, n_perm: int | None = None):
    from rfx.provenance import write_json
    n_boot = n_boot or CONFIG["statistics"]["bootstrap_resamples"]
    n_perm = n_perm or CONFIG["statistics"]["permutations"]
    t_all = table(sessions)
    dev = _sub(t_all, t_all["partition"] == "dev")
    test = _sub(t_all, t_all["partition"] == "test")
    dev_people = set(dev["claimed"]) | set(dev["acting"][dev["acting"] != ""])
    test_people = set(test["claimed"]) | set(test["acting"][test["acting"] != ""])
    overlap = sorted(dev_people & test_people)
    if overlap:
        raise Blocked([f"identities present in both partitions: {overlap}"])
    res = {"protocol_version": CONFIG["protocol_version"], "n_sessions": len(sessions),
           "participants": {"dev": len(dev_people), "test": len(test_people)},
           "counts_test": {k: int(np.sum(test["type"] == k)) for k in TYPES},
           "missingness": {"dev": missingness(dev), "test": missingness(test)},
           "seed": seed, "n_bootstrap": n_boot, "n_permutations": n_perm,
           "statistics_note": CONFIG["statistics"]}
    fx = CONFIG["app_fixed_thresholds"]
    for name, cal in (("dev_calibrated", calibrate(dev)),
                      ("app_fixed_thresholds", calibrate(dev, fixed_face=fx["face_similarity"],
                                                       fixed_beh=fx["behaviour_overall_similarity_anomaly_below"]))):
        d = decisions(test, cal)
        ci = bootstrap(test, d, n_boot, np.random.default_rng(seed + 1))
        g = test["type"] == "genuine"
        block = {"calibration": cal, "combinations": {}}
        for c in COMBOS:
            entry = {"test_pooled": rates(test, d[c]), "test_macro_over_claimed_identities": macro_rates(test, d[c]),
                     "cluster_bootstrap_ci95": ci[c]}
            if c != "F":
                rng = np.random.default_rng(seed + 2)
                entry["paired_vs_face_only"] = {
                    "genuine_rejections": cluster_permutation_test((~d[c])[g], (~d["F"])[g], test["claimed"][g], n_perm, rng),
                    "impostor_and_attack_acceptances": cluster_permutation_test(d[c][~g], d["F"][~g], test["claimed"][~g], n_perm, rng),
                }
            block["combinations"][c] = entry
        res[name] = block
    write_json(out / "linked_session_metrics.json", res)
    return res


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--sessions", required=True, type=Path)
    ap.add_argument("--out", type=Path, default=Path("results/linked_session"))
    ap.add_argument("--seed", type=int, default=20261201)
    a = ap.parse_args()
    try:
        man, sessions = load_and_validate(a.sessions)
    except Blocked as exc:
        print("BLOCKED:")
        for v in exc.violations:
            print("  -", v)
        sys.exit(BLOCKED_EXIT)
    a.out.mkdir(parents=True, exist_ok=True)
    print(json.dumps(evaluate(man, sessions, a.out, a.seed), indent=2))


if __name__ == "__main__":
    main()
