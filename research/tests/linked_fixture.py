"""TEST FIXTURE ONLY.  Builds an in-memory protocol-compliant study so that the
validator and the analysis arithmetic can be regression-tested.  The values are
arbitrary constants chosen to make expected outcomes obvious; they are never
written to research results and are not evidence of any kind."""
import copy
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HERE / "linked_session"))
from partition import CONFIG, assign  # noqa: E402

SALT = "0123456789abcdef0123456789abcdef"
MIN = CONFIG["minimums"]


def people(n=36):
    ps = [f"P{i:03d}" for i in range(1, n + 1)]
    return ps, {p: assign(p, SALT) for p in ps}


def manifest(ps):
    return {"ethics_approval_id": "FIXTURE-ETHICS", "protocol_version": CONFIG["protocol_version"],
            "partition_salt": SALT, "researchers": ["R01"],
            "consents": {f"C{p[1:]}": {"participant": p, "withdrawn": False} for p in ps}}


def _session(sid, typ, claimed, acting, part, day, face=0.8, beh=0.7, live=True, presenter=None):
    return {"schema_version": 2, "session_id": sid, "timestamp_utc": f"2027-01-{day:02d}T10:00:00+00:00",
            "session_type": typ, "claimed_identity": claimed, "acting_identity": acting, "presenter_id": presenter,
            "consent": {"claimed": f"C{claimed[1:]}", "acting": f"C{acting[1:]}" if acting else None},
            "partition": part, "backend_commit": "82f9836", "device": {}, "attempt_status": "completed",
            "liveness": {"measured": True, "passed": live},
            "face": {"measured": face is not None, "similarity": face},
            "face_production": {"reached": bool(live)},
            "behaviour": {"measured": beh is not None, "overall_similarity": beh},
            "latency_ms": {}}


def study(n=36):
    """Every participant: 10 genuine over 2 days, 3 zero-effort attempts against
    3 same-partition accounts (and receives 3), 3 print + 3 replay attacks."""
    ps, part = people(n)
    sessions = []
    k = 0
    for p in ps:
        for j in range(MIN["genuine_per_participant"]):
            k += 1
            sessions.append(_session(f"G{k}", "genuine", p, p, part[p], 1 + j % 2, face=0.80 + 0.001 * j, beh=0.70))
        ring = [q for q in ps if part[q] == part[p]]          # same-partition ring: each account
        i = ring.index(p)                                     # receives exactly as many attempts
        n_t = MIN["zero_effort_distinct_targets_per_acting_participant"]
        for q in [ring[(i + m) % len(ring)] for m in range(1, n_t + 1)]:
            k += 1
            sessions.append(_session(f"Z{k}", "zero_effort_impostor", q, p, part[p], 3, face=0.20, beh=0.30))
        for sp in CONFIG["attack_species"]:
            for _ in range(MIN["attack_attempts_per_species_per_claimed_identity"]):
                k += 1
                sessions.append(_session(f"A{k}", sp, p, None, part[p], 4, face=0.85, beh=0.25, live=False,
                                         presenter="R01"))
    return manifest(ps), sessions, part


def write(tmp, man, sessions):
    import json
    (tmp / "sessions").mkdir(parents=True, exist_ok=True)
    (tmp / "manifest.json").write_text(json.dumps(man))
    for s in sessions:
        (tmp / "sessions" / f"{s['session_id']}.json").write_text(json.dumps(s))


def clone(x):
    return copy.deepcopy(x)
