"""Collection server (protocol v2): consent/role/partition enforcement at
collection time, side-effect-free counterfactual scoring that fails closed,
server-side (client-proof) records, and schema/evaluator consistency.
The Flask app here is a test double; behaviour scoring uses the REAL app.py
functions.  No participant data are produced."""
import json
import sys
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

flask = pytest.importorskip("flask")

HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HERE / "collection"))
sys.path.insert(0, str(HERE / "linked_session"))
import collection_server as CS  # noqa: E402
import evaluate_linked as E  # noqa: E402
from partition import assign  # noqa: E402

SALT = "fedcba9876543210fedcba9876543210"
PEOPLE = [f"P{i:03d}" for i in range(1, 13)]


def _app_funcs():
    from rfx.mouse_balabit import _extract
    return _extract(HERE.parent / "backend" / "app.py",
                    ["validate_enhanced_behavioral_data", "extract_basic_behavioral_features",
                     "calculate_enhanced_similarity_safe"])


class Q:
    def __init__(self, rows):
        self.rows, self.filters = rows, {}

    def select(self, *a, **k):
        return self

    def eq(self, col, val):
        self.filters[col] = val
        return self

    def order(self, *a, **k):
        return self

    def limit(self, *a, **k):
        return self

    def execute(self):
        return SimpleNamespace(data=[r for r in self.rows if all(r.get(c) == v for c, v in self.filters.items())])


class DB:
    def __init__(self):
        self.tables = {"biometric_data": [], "behavioral_patterns": []}
        self.writes = 0

    def table(self, name):
        return Q(self.tables[name])


def make(tmp_path, with_salt=True):
    reg = {"consents": [{"consent_id": f"C{p[1:]}", "participant": p} for p in PEOPLE], "researchers": ["R01"]}
    (tmp_path / "consent_registry.json").write_text(json.dumps(reg))
    if with_salt:
        (tmp_path / "partition_salt.txt").write_text(SALT)
    rec = CS.Recorder(tmp_path, "FIXTURE-ETHICS", commit="82f9836abc")
    db = DB()
    vec = [0.1] * 128
    db.tables["biometric_data"].append({"user_id": "u1", "biometric_type": "face", "face_embedding": vec})
    db.tables["behavioral_patterns"].append({"user_id": "u1", "is_active": True, "pattern_data": {
        "keystroke_features": {"typing_speed": 200.0, "avg_dwell_time": 120.0}, "mouse_features": {"avg_velocity": 300.0}}})
    fv = SimpleNamespace(extract_face_encoding_from_base64=lambda img: ((vec, "ok") if img == "SAMEFACE"
                                                                       else (None, "No face detected")))
    f = _app_funcs()
    backend = SimpleNamespace(supabase_manager=SimpleNamespace(client=db), face_verifier=fv, **f)
    app = flask.Flask("t")

    @app.route("/api/sequential-liveness-detect", methods=["POST"])
    def live():
        return flask.jsonify({"success": True, "all_completed": bool((flask.request.get_json() or {}).get("pass")),
                              "sequential_state": {"screen_replay_challenge": {"status": "active"}}})

    @app.route("/api/biometric-login-verify", methods=["POST"])
    def verify():
        return flask.jsonify({"success": True, "similarity_score": 0.9})
    CS.attach(app, rec, backend)
    return app.test_client(), rec, db


def pair_same_and_cross():
    part = {p: assign(p, SALT) for p in PEOPLE}
    dev = [p for p in PEOPLE if part[p] == "dev"]
    test = [p for p in PEOPLE if part[p] == "test"]
    return part, dev, test


def start(c, **body):
    return c.post("/api/research/session/start", json=body)


# ------------------------------------------------------------------ start rules
def test_refuses_cross_partition_zero_effort_and_accepts_same_partition(tmp_path):
    c, rec, _ = make(tmp_path)
    part, dev, test = pair_same_and_cross()
    r = start(c, session_type="zero_effort_impostor", claimed_identity=test[0], acting_identity=dev[0])
    assert r.status_code == 403 and "cross-partition" in r.get_json()["error"]
    r = start(c, session_type="zero_effort_impostor", claimed_identity=test[0], acting_identity=test[1])
    assert r.status_code == 200 and r.get_json()["partition"] == "test"


@pytest.mark.parametrize("body,needle", [
    ({"session_type": "genuine", "claimed_identity": "P999"}, "no single active consent"),
    ({"session_type": "zero_effort_impostor", "claimed_identity": "P001", "acting_identity": "P001"}, "different acting"),
    ({"session_type": "zero_effort_impostor", "claimed_identity": "P001", "acting_identity": "P998"}, "no single active consent"),
    ({"session_type": "attack_print", "claimed_identity": "P001", "presenter_id": "R99"}, "registered researcher"),
    ({"session_type": "enrolment", "claimed_identity": "P001"}, "invalid session_type"),
])
def test_start_rules(tmp_path, body, needle):
    c, _, _ = make(tmp_path)
    r = start(c, **body)
    assert r.status_code == 403 and needle in r.get_json()["error"]


def test_withdrawn_consent_blocks_start(tmp_path):
    c, rec, _ = make(tmp_path)
    reg = json.loads(rec.registry_path.read_text())
    reg["consents"][0]["withdrawn"] = True
    rec.registry_path.write_text(json.dumps(reg))
    assert start(c, session_type="genuine", claimed_identity="P001").status_code == 403


def test_salt_is_created_once_and_never_replaced(tmp_path):
    (tmp_path / "consent_registry.json").write_text(json.dumps({"consents": [], "researchers": []}))
    r1 = CS.Recorder(tmp_path, "E", commit="x" * 7)
    salt = (tmp_path / "partition_salt.txt").read_text().strip()
    assert len(salt) == 32 and CS.Recorder(tmp_path, "E", commit="x" * 7).salt == salt == r1.salt
    (tmp_path / "sessions" / "S1.json").write_text("{}")
    (tmp_path / "partition_salt.txt").unlink()
    with pytest.raises(SystemExit):
        CS.Recorder(tmp_path, "E", commit="x" * 7)


# ------------------------------------------------------------------ counterfactual scoring
def _genuine_session(c):
    sid = start(c, session_type="genuine", claimed_identity="P001").get_json()["session_id"]
    assert c.post("/api/research/session/bind", json={"session_id": sid, "app_user_id": "u1"}).get_json()["success"]
    return sid


def test_face_score_measured_and_fail_closed(tmp_path):
    c, _, db = make(tmp_path)
    sid = _genuine_session(c)
    j = c.post("/api/research/score/face", json={"session_id": sid, "app_user_id": "u1", "face_image": "SAMEFACE"}).get_json()
    assert j["measured"] and j["similarity"] == pytest.approx(1.0)
    again = c.post("/api/research/score/face", json={"session_id": sid, "app_user_id": "u1", "face_image": "SAMEFACE"})
    assert again.status_code == 409
    sid2 = _genuine_session(c)
    j = c.post("/api/research/score/face", json={"session_id": sid2, "app_user_id": "u1", "face_image": "NOFACE"}).get_json()
    assert j["measured"] is False and j["similarity"] is None and "failure_to_acquire" in j["missing_reason"]
    db.tables["biometric_data"].clear()
    sid3 = _genuine_session(c)
    j = c.post("/api/research/score/face", json={"session_id": sid3, "app_user_id": "u1", "face_image": "SAMEFACE"}).get_json()
    assert j["measured"] is False and j["missing_reason"] == "no_enrolled_face"


def test_behaviour_score_uses_app_functions_and_never_defaults(tmp_path):
    c, _, db = make(tmp_path)
    keys = [{"key": "a", "timestamp": 1000.0 + 150 * i, "type": "keydown"} for i in range(10)]
    sid = _genuine_session(c)
    j = c.post("/api/research/score/behaviour", json={"session_id": sid, "app_user_id": "u1",
                                                      "behavioralData": {"keystrokes": keys, "mouseMovements": []}}).get_json()
    assert j["measured"] and 0.0 <= j["overall_similarity"] <= 1.0
    db.tables["behavioral_patterns"].clear()   # the production helper would silently use a DEFAULT template here
    sid2 = _genuine_session(c)
    j = c.post("/api/research/score/behaviour", json={"session_id": sid2, "app_user_id": "u1",
                                                      "behavioralData": {"keystrokes": keys}}).get_json()
    assert j["measured"] is False and j["missing_reason"] == "no_enrolled_behaviour_pattern"


def test_scoring_requires_bound_session_and_matching_user(tmp_path):
    c, _, _ = make(tmp_path)
    sid = start(c, session_type="genuine", claimed_identity="P001").get_json()["session_id"]
    r = c.post("/api/research/score/face", json={"session_id": sid, "app_user_id": "u1", "face_image": "SAMEFACE"})
    assert r.status_code == 404                      # not bound yet
    c.post("/api/research/session/bind", json={"session_id": sid, "app_user_id": "u1"})
    r = c.post("/api/research/score/face", json={"session_id": sid, "app_user_id": "u2", "face_image": "SAMEFACE"})
    assert r.status_code == 404                      # another user


# ------------------------------------------------------------------ records
def test_record_uses_server_side_scores_not_client_claims(tmp_path):
    c, rec, _ = make(tmp_path)
    sid = _genuine_session(c)
    c.post("/api/sequential-liveness-detect", json={"user_id": "u1", "pass": False})
    r = c.post("/api/research/session/finish", json={
        "session_id": sid, "attempt_status": "completed",
        "face": {"measured": True, "similarity": 0.99},                 # forged by a client
        "behaviour": {"measured": True, "overall_similarity": 0.99},
        "face_production": {"reached": True, "decision": True}})
    assert r.status_code == 200
    s = json.loads((tmp_path / "sessions" / f"{sid}.json").read_text())
    assert s["face"]["measured"] is False and s["face"]["similarity"] is None
    assert s["behaviour"]["measured"] is False
    assert s["face_production"]["reached"] is False
    assert s["liveness"]["measured"] is True and s["liveness"]["passed"] is False


def test_bind_clears_stale_liveness_state(tmp_path):
    c, rec, _ = make(tmp_path)
    c.post("/api/sequential-liveness-detect", json={"user_id": "u1", "pass": True})   # left over from elsewhere
    sid = _genuine_session(c)
    c.post("/api/research/session/finish", json={"session_id": sid, "attempt_status": "aborted_by_user"})
    s = json.loads((tmp_path / "sessions" / f"{sid}.json").read_text())
    assert s["liveness"]["measured"] is False and s["liveness"]["passed"] is None


def test_written_records_and_manifest_satisfy_the_evaluator(tmp_path):
    c, rec, _ = make(tmp_path)
    part, dev, test = pair_same_and_cross()
    sid = _genuine_session(c)
    c.post("/api/research/score/face", json={"session_id": sid, "app_user_id": "u1", "face_image": "SAMEFACE"})
    c.post("/api/sequential-liveness-detect", json={"user_id": "u1", "pass": True})
    c.post("/api/biometric-login-verify", json={"user_id": "u1"})
    c.post("/api/research/session/finish", json={"session_id": sid, "attempt_status": "completed"})
    sid_a = start(c, session_type="attack_replay", claimed_identity=test[0], presenter_id="R01").get_json()["session_id"]
    c.post("/api/research/session/finish", json={"session_id": sid_a, "attempt_status": "timeout"})
    sid_z = start(c, session_type="zero_effort_impostor", claimed_identity=dev[0], acting_identity=dev[1]).get_json()["session_id"]
    c.post("/api/research/session/finish", json={"session_id": sid_z, "attempt_status": "completed"})
    man = json.loads((tmp_path / "manifest.json").read_text())
    assert E.validate_manifest(man) == []
    assert man["partition_plan"] == {p: assign(p, SALT) for p in PEOPLE}
    for p in (tmp_path / "sessions").glob("*.json"):
        s = json.loads(p.read_text())
        assert E.validate_session(s, man) == [], s["session_id"]
        assert set(E.SCHEMA["required"]) <= set(s)
    g = json.loads((tmp_path / "sessions" / f"{sid}.json").read_text())
    assert g["face"]["measured"] and g["face_production"]["decision"] is True and g["liveness"]["passed"] is True


def test_session_types_and_statuses_consistent_everywhere():
    sch = E.SCHEMA["properties"]
    assert sorted(sch["session_type"]["enum"]) == sorted(CS.SESSION_TYPES) == sorted(E.TYPES)
    assert sorted(sch["attempt_status"]["enum"]) == sorted(CS.STATUSES)
    guide = (HERE / "collection" / "COLLECTION_GUIDE.md").read_text()
    proto = (HERE / "linked_session" / "PROTOCOL.md").read_text()
    m = E.MIN
    for doc in (guide, proto):
        assert E.CONFIG["protocol_version"] in doc
        assert str(m["participants_total"]) in doc and "enrolment" in doc.lower()
    for k in ("genuine_per_participant", "attack_attempts_per_species_per_claimed_identity",
              "zero_effort_distinct_targets_per_acting_participant"):
        assert f"`{k}`" in proto, k
    tsx = (HERE.parent / "src" / "pages" / "ResearchSession.tsx").read_text()
    for t in E.TYPES:
        assert f'value="{t}"' in tsx
    for ep in ("/api/research/session/bind", "/api/research/score/face", "/api/research/score/behaviour"):
        assert ep in tsx
