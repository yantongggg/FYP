"""Research collection server (protocol v2): the REAL FYP backend plus a
consent-gated recording layer attached at runtime (backend source unchanged).

Start (see COLLECTION_GUIDE.md):
    RESEARCH_ETHICS_ID=<approval id> RESEARCH_DATA_DIR=<encrypted folder> \
    research/.venv-backend/bin/python -I -B research/collection/collection_server.py

Guarantees enforced at collection time
  * consent registry: every claimed and acting identity must hold an active
    consent that maps to that exact participant;
  * identity roles: genuine (acting == claimed), zero-effort impostor (acting is
    another participant), attacks (no live participant; a registered
    researcher presents an artefact of the claimed participant);
  * pre-registered partitions: a salt fixed at initialisation assigns each
    participant to dev/test; sessions whose acting and claimed identities fall
    in different partitions are REFUSED;
  * counterfactual measurement: face and behaviour are scored on every attempt
    by side-effect-free research endpoints (same app code paths, no login
    granted, no challenge consumed, no DB writes), independently of whether the
    liveness gate passed; missing measurements stay missing (fail-closed).
  * server-side timing of every API request and capture of the server's own
    liveness outcome per user.
"""
from __future__ import annotations

import csv
import json
import os
import secrets
import subprocess
import sys
import threading
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
sys.path.insert(0, str(HERE.parent / "linked_session"))
from partition import CONFIG, assign  # noqa: E402

ATTACKS = set(CONFIG["attack_species"])
SESSION_TYPES = set(CONFIG["session_types"])
STATUSES = set(CONFIG["attempt_statuses"])


def _commit():
    try:
        return subprocess.check_output(["git", "-C", str(REPO), "rev-parse", "HEAD"], text=True).strip()
    except Exception:
        return "unknown"


class Recorder:
    def __init__(self, data_dir: Path, ethics_id: str, commit: str | None = None):
        if not ethics_id:
            raise SystemExit("RESEARCH_ETHICS_ID is required")
        self.dir = Path(data_dir)
        self.ethics_id = ethics_id
        (self.dir / "sessions").mkdir(parents=True, exist_ok=True)
        self.registry_path = self.dir / "consent_registry.json"
        if not self.registry_path.exists():
            raise SystemExit(f"consent registry missing: {self.registry_path} (COLLECTION_GUIDE.md section 3)")
        salt_p = self.dir / "partition_salt.txt"
        if not salt_p.exists():
            if any((self.dir / "sessions").glob("*.json")):
                raise SystemExit("sessions exist but partition_salt.txt is missing; refusing to create a new salt")
            salt_p.write_text(secrets.token_hex(16) + "\n")
        self.salt = salt_p.read_text().strip()
        self.lock = threading.Lock()
        self.open = {}
        self.last_liveness = {}
        self.last_face_production = {}
        self.commit = commit or _commit()
        self.timing = open(self.dir / "server_timing.csv", "a", newline="")
        self.tw = csv.writer(self.timing)
        if self.timing.tell() == 0:
            self.tw.writerow(["utc", "path", "method", "status", "server_ms", "research_session"])

    def registry(self):
        reg = json.loads(self.registry_path.read_text())
        return reg

    def active_consents(self):
        return {c["consent_id"]: c for c in self.registry().get("consents", []) if not c.get("withdrawn")}

    def consent_of(self, participant):
        hits = [cid for cid, c in self.active_consents().items() if c["participant"] == participant]
        return hits[0] if len(hits) == 1 else None

    def partition_plan(self):
        return {c["participant"]: assign(c["participant"], self.salt) for c in self.active_consents().values()}

    def write_manifest(self):
        reg = self.registry()
        man = {"ethics_approval_id": self.ethics_id, "protocol_version": CONFIG["protocol_version"],
               "partition_salt": self.salt, "partition_plan": self.partition_plan(),
               "consents": {c["consent_id"]: {"participant": c["participant"], "withdrawn": bool(c.get("withdrawn"))}
                            for c in reg.get("consents", [])},
               "researchers": reg.get("researchers", []),
               "updated_utc": datetime.now(timezone.utc).isoformat(), "backend_commit": self.commit,
               "collected_with": "research/collection/collection_server.py"}
        (self.dir / "manifest.json").write_text(json.dumps(man, indent=2) + "\n")
        return man

    def check_start(self, d):
        """Return (error, normalised start dict).  Pure; unit-tested."""
        t = d.get("session_type")
        if t not in SESSION_TYPES:
            return "invalid session_type", None
        claimed = d.get("claimed_identity")
        c_claimed = self.consent_of(claimed)
        if not c_claimed:
            return f"claimed identity {claimed!r} has no single active consent", None
        acting, presenter, c_acting = None, None, None
        if t == "genuine":
            acting = claimed
            c_acting = c_claimed
        elif t == "zero_effort_impostor":
            acting = d.get("acting_identity")
            if not acting or acting == claimed:
                return "zero-effort impostor needs a different acting participant", None
            c_acting = self.consent_of(acting)
            if not c_acting:
                return f"acting identity {acting!r} has no single active consent", None
        else:
            presenter = d.get("presenter_id")
            if presenter not in self.registry().get("researchers", []):
                return "attack sessions need a registered researcher as presenter_id", None
        part = assign(claimed, self.salt)
        if acting and assign(acting, self.salt) != part:
            return (f"refused: cross-partition session ({acting} is in {assign(acting, self.salt)}, "
                    f"{claimed} is in {part})"), None
        return None, {"session_type": t, "claimed_identity": claimed, "acting_identity": acting,
                      "presenter_id": presenter, "consent": {"claimed": c_claimed, "acting": c_acting},
                      "partition": part}

    def build_record(self, sid, start, d, live_srv, t_open, server_scores=None, prod_srv=None):
        """Scores and gate outcomes come ONLY from server-side state; the client
        contributes timings, device, notes, status and the typed-text check."""
        server_scores = server_scores or {}
        face = server_scores.get("face") or {"measured": False, "similarity": None, "missing_reason": "not_scored"}
        beh = server_scores.get("behaviour") or {"measured": False, "overall_similarity": None,
                                                 "missing_reason": "not_scored"}
        prod = prod_srv or {"reached": False}
        return {
            "schema_version": 2, "session_id": sid, "timestamp_utc": datetime.now(timezone.utc).isoformat(),
            **start,
            "backend_commit": self.commit, "frontend_build": str(d.get("frontend_build", "")),
            "device": d.get("device", {}),
            "attempt_status": d["attempt_status"],
            "liveness": {"measured": live_srv is not None,
                         "passed": None if live_srv is None else bool(live_srv.get("all_completed")),
                         "challenge": (live_srv or {}).get("challenge"),
                         "failure_reason": (live_srv or {}).get("error"),
                         "server_counts": (live_srv or {}).get("counts")},
            "face": {"measured": bool(face.get("measured")), "similarity": face.get("similarity"),
                     "missing_reason": face.get("missing_reason")},
            "face_production": {"reached": bool(prod.get("reached")), "decision": prod.get("decision"),
                                "similarity": prod.get("similarity"), "http_status": prod.get("http_status")},
            "behaviour": {"measured": bool(beh.get("measured")), "overall_similarity": beh.get("overall_similarity"),
                          "keystroke_similarity": beh.get("keystroke_similarity"),
                          "mouse_similarity": beh.get("mouse_similarity"),
                          "reference_sentence_exact": d.get("reference_sentence_exact"),
                          "missing_reason": beh.get("missing_reason")},
            "latency_ms": d.get("latency_ms", {}),
            "notes": str(d.get("notes", ""))[:500],
            "researcher_session_duration_s": round(time.time() - t_open, 3),
        }


def research_face_score(backend_app, user_id, image_b64):
    """Counterfactual face similarity with the app's own model; no side effects.
    Fail-closed: missing enrolment or no detected face -> not measured."""
    fv = backend_app.face_verifier
    res = backend_app.supabase_manager.client.table("biometric_data").select("*").eq("user_id", user_id) \
        .eq("biometric_type", "face").order("created_at", desc=True).limit(1).execute()
    if not res.data or not res.data[0].get("face_embedding"):
        return {"measured": False, "similarity": None, "missing_reason": "no_enrolled_face"}
    enc, msg = fv.extract_face_encoding_from_base64(image_b64)
    if enc is None:
        return {"measured": False, "similarity": None, "missing_reason": f"failure_to_acquire: {msg}"}
    import numpy as np
    stored = np.asarray(res.data[0]["face_embedding"], dtype=float)
    if stored.shape != (128,):
        return {"measured": False, "similarity": None, "missing_reason": "invalid_enrolled_embedding"}
    sim = float(1.0 - np.linalg.norm(stored - np.asarray(enc, dtype=float)))
    return {"measured": True, "similarity": sim, "missing_reason": None}


def research_behaviour_score(backend_app, user_id, behavioral_data):
    """Counterfactual behaviour similarity with the app's own functions; no DB
    writes.  Fail-closed: unlike get_stored_pattern_safe (which silently falls
    back to a default template), a missing enrolment pattern is NOT measured."""
    res = backend_app.supabase_manager.client.table("behavioral_patterns").select("pattern_data") \
        .eq("user_id", user_id).eq("is_active", True).limit(1).execute()
    if not res.data:
        return {"measured": False, "overall_similarity": None, "missing_reason": "no_enrolled_behaviour_pattern"}
    validated = backend_app.validate_enhanced_behavioral_data(behavioral_data)
    if len(validated["keystrokes"]) < 5:
        return {"measured": False, "overall_similarity": None, "missing_reason": "fewer_than_5_keystrokes"}
    feats = backend_app.extract_basic_behavioral_features(validated)
    sims = backend_app.calculate_enhanced_similarity_safe(feats, res.data[0]["pattern_data"])
    return {"measured": True, "overall_similarity": float(sims["overall_similarity"]),
            "keystroke_similarity": float(sims["keystroke_similarity"]),
            "mouse_similarity": float(sims["mouse_similarity"]), "missing_reason": None}


def attach(app, rec: Recorder, backend_app=None):
    from flask import g, jsonify, request

    @app.before_request
    def _t0():
        g._research_t0 = time.perf_counter()

    @app.after_request
    def _t1(resp):
        try:
            ms = (time.perf_counter() - g._research_t0) * 1000
            sid = request.headers.get("X-Research-Session", "")
            with rec.lock:
                rec.tw.writerow([datetime.now(timezone.utc).isoformat(), request.path, request.method,
                                 resp.status_code, f"{ms:.3f}", sid])
                rec.timing.flush()
                if request.path == "/api/sequential-liveness-detect" and resp.is_json:
                    body = request.get_json(silent=True) or {}
                    data = resp.get_json(silent=True) or {}
                    seq = data.get("sequential_state") or {}
                    rec.last_liveness[body.get("user_id")] = {
                        "http_status": resp.status_code, "all_completed": bool(data.get("all_completed")),
                        "error": data.get("error"), "challenge": seq.get("screen_replay_challenge"),
                        "counts": {"blinks": data.get("blink_count"), "mouth": data.get("mouth_open_count"),
                                   "head": data.get("head_movement_count")}}
                if request.path == "/api/biometric-login-verify" and resp.is_json:
                    body = request.get_json(silent=True) or {}
                    data = resp.get_json(silent=True) or {}
                    rec.last_face_production[body.get("user_id")] = {
                        "reached": True, "decision": bool(data.get("success")),
                        "similarity": data.get("similarity_score"), "http_status": resp.status_code}
        except Exception:
            pass
        return resp

    @app.route("/api/research/config", methods=["GET"])
    def research_config():
        return jsonify({"enabled": True, "ethics_id_configured": bool(rec.ethics_id),
                        "protocol_version": CONFIG["protocol_version"], "backend_commit": rec.commit,
                        "session_types": sorted(SESSION_TYPES), "researchers": rec.registry().get("researchers", [])})

    @app.route("/api/research/session/start", methods=["POST"])
    def research_start():
        err, start = rec.check_start(request.get_json() or {})
        if err:
            return jsonify({"success": False, "error": err}), 403
        sid = f"S{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S')}_{uuid.uuid4().hex[:8]}"
        with rec.lock:
            rec.open[sid] = {"start": start, "t_open": time.time(), "app_user_id": None, "scores": {}}
        return jsonify({"success": True, "session_id": sid, "partition": start["partition"]})

    @app.route("/api/research/session/bind", methods=["POST"])
    def research_bind():
        """Bind the session to the app user returned by /api/login and clear any
        stale liveness / face-verification state left for that user."""
        d = request.get_json() or {}
        with rec.lock:
            s = rec.open.get(d.get("session_id"))
            if s is None or not d.get("app_user_id") or s["app_user_id"] not in (None, d["app_user_id"]):
                return jsonify({"success": False, "error": "unknown session or already bound"}), 404
            s["app_user_id"] = d["app_user_id"]
            rec.last_liveness.pop(d["app_user_id"], None)
            rec.last_face_production.pop(d["app_user_id"], None)
        return jsonify({"success": True})

    def _bound_session(sid, user_id):
        with rec.lock:
            s = rec.open.get(sid)
            return s if (s is not None and user_id and s["app_user_id"] == user_id) else None

    @app.route("/api/research/score/face", methods=["POST"])
    def research_score_face():
        d = request.get_json() or {}
        s = _bound_session(d.get("session_id"), d.get("app_user_id"))
        if not s:
            return jsonify({"success": False, "error": "unknown session or user mismatch"}), 404
        img = d.get("face_image") or ""
        if "," in img:
            img = img.split(",", 1)[1]
        out = (research_face_score(backend_app, d["app_user_id"], img) if img
               else {"measured": False, "similarity": None, "missing_reason": "no_image"})
        with rec.lock:
            if "face" in s["scores"]:
                return jsonify({"success": False, "error": "face already scored for this session"}), 409
            s["scores"]["face"] = out
        return jsonify({"success": True, **out})

    @app.route("/api/research/score/behaviour", methods=["POST"])
    def research_score_behaviour():
        d = request.get_json() or {}
        s = _bound_session(d.get("session_id"), d.get("app_user_id"))
        if not s:
            return jsonify({"success": False, "error": "unknown session or user mismatch"}), 404
        out = research_behaviour_score(backend_app, d["app_user_id"], d.get("behavioralData") or {})
        with rec.lock:
            if "behaviour" in s["scores"]:
                return jsonify({"success": False, "error": "behaviour already scored for this session"}), 409
            s["scores"]["behaviour"] = out
        return jsonify({"success": True, **out})

    @app.route("/api/research/session/finish", methods=["POST"])
    def research_finish():
        d = request.get_json() or {}
        sid = d.get("session_id")
        with rec.lock:
            opened = rec.open.pop(sid, None)
        if not opened:
            return jsonify({"success": False, "error": "unknown session"}), 404
        if d.get("attempt_status") not in STATUSES:
            with rec.lock:
                rec.open[sid] = opened
            return jsonify({"success": False, "error": "invalid attempt_status"}), 400
        uid = opened.get("app_user_id")
        live_srv = rec.last_liveness.pop(uid, None) if uid else None
        prod_srv = rec.last_face_production.pop(uid, None) if uid else None
        record = rec.build_record(sid, opened["start"], d, live_srv, opened["t_open"], opened["scores"], prod_srv)
        (rec.dir / "sessions" / f"{sid}.json").write_text(json.dumps(record, indent=2) + "\n")
        rec.write_manifest()
        return jsonify({"success": True, "session_id": sid, "liveness_server_outcome": live_srv})


def main():
    ethics = os.environ.get("RESEARCH_ETHICS_ID", "").strip()
    data_dir = os.environ.get("RESEARCH_DATA_DIR", "").strip()
    if not ethics or not data_dir:
        raise SystemExit("Set RESEARCH_ETHICS_ID and RESEARCH_DATA_DIR (see research/collection/COLLECTION_GUIDE.md)")
    rec = Recorder(Path(data_dir), ethics)
    rec.write_manifest()
    os.chdir(REPO / "backend")
    sys.path.insert(0, str(REPO / "backend"))
    import app as backend_app
    backend_app.initialize_detector()
    attach(backend_app.app, rec, backend_app)
    backend_app.app.run(host="127.0.0.1", port=int(os.environ.get("PORT", "5000")), debug=False, threaded=True)


if __name__ == "__main__":
    main()
