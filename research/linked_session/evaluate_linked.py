"""Evaluate consented linked sessions (see PROTOCOL.md).

This program only READS sessions collected under the protocol.  It has no
code path that generates, simulates or borrows data.  Without a valid
manifest it exits with status 3 and prints BLOCKED.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

MIN_PARTICIPANTS = 30
MIN_GENUINE_PER_PARTICIPANT = 10
REQUIRED = json.loads((Path(__file__).with_name("session_schema.json")).read_text())["required"]
BLOCKED_EXIT = 3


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


def evaluate(man, sessions, out: Path, seed: int):
    """Participant-disjoint dev/test analysis per PROTOCOL.md section 5."""
    import numpy as np
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from rfx import metrics as M
    from rfx.provenance import write_json

    parts = sorted({s["participant"] for s in sessions})
    rng = np.random.default_rng(seed)
    perm = list(rng.permutation(parts))
    dev = set(perm[: len(perm) // 3])

    def rows(split):
        return [s for s in sessions if (s["claimed_identity"] in dev) == (split == "dev")
                and s["session_type"] != "enrolment"]

    def face(s):
        v = s["face"]["similarity"]
        return -np.inf if (s["face"]["fta"] or v is None or s["attempt_status"] != "completed") else v

    def beh(s):
        return -np.inf if s["attempt_status"] != "completed" else s["behaviour"]["keystroke_similarity"]

    res = {"n_sessions": len(sessions), "n_participants": len(parts), "dev_participants": len(dev)}
    for split in ("dev", "test"):
        R = rows(split)
        y = np.array([1 if s["session_type"] == "genuine" else 0 for s in R])
        res[f"{split}_counts"] = {t: sum(1 for s in R if s["session_type"] == t)
                                  for t in ("genuine", "zero_effort_impostor", "attack_print", "attack_replay")}
        res[f"_{split}"] = (R, y)
    Rd, yd = res.pop("_dev")
    Rt, yt = res.pop("_test")
    fd, bd = np.array([face(s) for s in Rd]), np.array([beh(s) for s in Rd])
    ft, bt = np.array([face(s) for s in Rt]), np.array([beh(s) for s in Rt])
    lt = np.array([s["liveness"]["passed"] for s in Rt])
    t_face, t_beh = M.eer_threshold(fd, yd), M.eer_threshold(bd, yd)
    best_w, best = 0.5, -1
    for w in np.linspace(0, 1, 21):
        sd = w * np.where(np.isfinite(fd), fd, -1) + (1 - w) * np.where(np.isfinite(bd), bd, -1)
        acc = 1 - M.eer(sd, yd)[0]
        if acc > best:
            best, best_w = acc, float(w)
    sd = best_w * np.where(np.isfinite(fd), fd, -1) + (1 - best_w) * np.where(np.isfinite(bd), bd, -1)
    t_fuse = M.eer_threshold(sd, yd)
    st = best_w * np.where(np.isfinite(ft), ft, -1) + (1 - best_w) * np.where(np.isfinite(bt), bt, -1)
    decisions = {
        "face_only": ft >= t_face,
        "face_and_liveness": (ft >= t_face) & lt,
        "face_plus_behaviour": st >= t_fuse,
        "face_plus_behaviour_and_liveness": (st >= t_fuse) & lt,
        "behaviour_only": bt >= t_beh,
        "app_fixed_face0.55_and_liveness": (ft >= 0.55) & lt,
    }
    types = np.array([s["session_type"] for s in Rt])
    res["thresholds_from_dev"] = {"face": t_face, "behaviour": t_beh, "fusion_weight_face": best_w,
                                  "fusion": t_fuse}
    res["ablation_test"] = {
        name: {"frr": float(np.mean(~d[types == "genuine"])),
               **{f"accept_rate_{t}": float(np.mean(d[types == t])) for t in
                  ("zero_effort_impostor", "attack_print", "attack_replay") if np.any(types == t)}}
        for name, d in decisions.items()}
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
        print(f"BLOCKED: {exc}")
        sys.exit(BLOCKED_EXIT)
    a.out.mkdir(parents=True, exist_ok=True)
    print(json.dumps(evaluate(man, sessions, a.out, a.seed), indent=2))


if __name__ == "__main__":
    main()
