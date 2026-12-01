"""Research collection server: the REAL FYP backend plus a consent-gated
recording layer, attached at runtime (backend source files are not edited).

Start (see COLLECTION_GUIDE.md):
    RESEARCH_ETHICS_ID=<approval id> \
    RESEARCH_DATA_DIR=<encrypted folder> \
    research/.venv-backend/bin/python -I -B research/collection/collection_server.py

What it adds:
  * server-side instrumentation: wall time of every API request
    (after_request hook) written to <data>/server_timing.csv;
  * capture of the server's own liveness outcome per user (last
    /api/sequential-liveness-detect response: challenge status, failure reason,
    action counts) so the session record does not rely on the browser;
  * /api/research/* endpoints used by src/pages/ResearchSession.tsx to open
    and close a session record.  Records hold derived values only (scores,
    decisions, timings, challenge metadata), never images or raw keystrokes
    of anything except the reference sentence timings.
Refuses to start without RESEARCH_ETHICS_ID and a consent registry.
"""
from __future__ import annotations

import csv
import json
import os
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
SESSION_TYPES = {"genuine", "zero_effort_impostor", "attack_print", "attack_replay"}
STATUSES = {"completed", "aborted_by_user", "system_error", "timeout"}


def _commit():
    try:
        return subprocess.check_output(["git", "-C", str(REPO), "rev-parse", "HEAD"], text=True).strip()
    except Exception:
        return "unknown"


class Recorder:
    def __init__(self, data_dir: Path, ethics_id: str):
        self.dir = data_dir
        self.ethics_id = ethics_id
        (self.dir / "sessions").mkdir(parents=True, exist_ok=True)
        self.registry_path = self.dir / "consent_registry.json"
        if not self.registry_path.exists():
            raise SystemExit(f"consent registry missing: {self.registry_path} (see COLLECTION_GUIDE.md section 3)")
        self.lock = threading.Lock()
        self.open = {}
        self.last_liveness = {}
        self.commit = _commit()
        self.timing = open(self.dir / "server_timing.csv", "a", newline="")
        self.tw = csv.writer(self.timing)
        if self.timing.tell() == 0:
            self.tw.writerow(["utc", "path", "method", "status", "server_ms", "research_session"])

    def registry(self):
        reg = json.loads(self.registry_path.read_text())
        return {c["consent_id"]: c for c in reg.get("consents", []) if not c.get("withdrawn")}

    def write_manifest(self):
        reg = self.registry()
        man = {"ethics_approval_id": self.ethics_id, "consent_ids": sorted(reg),
               "updated_utc": datetime.now(timezone.utc).isoformat(), "backend_commit": self.commit,
               "collected_with": "research/collection/collection_server.py"}
        (self.dir / "manifest.json").write_text(json.dumps(man, indent=2) + "\n")


def attach(app, rec: Recorder):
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
                        "error": data.get("error"),
                        "challenge": seq.get("screen_replay_challenge"),
                        "counts": {"blinks": data.get("blink_count"), "mouth": data.get("mouth_open_count"),
                                   "head": data.get("head_movement_count")},
                    }
        except Exception:
            pass
        return resp

    @app.route("/api/research/config", methods=["GET"])
    def research_config():
        return jsonify({"enabled": True, "ethics_id_configured": bool(rec.ethics_id),
                        "backend_commit": rec.commit, "session_types": sorted(SESSION_TYPES)})

    @app.route("/api/research/session/start", methods=["POST"])
    def research_start():
        d = request.get_json() or {}
        reg = rec.registry()
        if d.get("consent_id") not in reg:
            return jsonify({"success": False, "error": "unknown or withdrawn consent_id"}), 403
        if reg[d["consent_id"]]["participant"] != d.get("participant"):
            return jsonify({"success": False, "error": "participant does not match consent record"}), 403
        if d.get("session_type") not in SESSION_TYPES:
            return jsonify({"success": False, "error": "invalid session_type"}), 400
        sid = f"S{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S')}_{uuid.uuid4().hex[:8]}"
        with rec.lock:
            rec.open[sid] = {"start": d, "t_start": time.time()}
        return jsonify({"success": True, "session_id": sid})

    @app.route("/api/research/session/finish", methods=["POST"])
    def research_finish():
        d = request.get_json() or {}
        sid = d.get("session_id")
        with rec.lock:
            opened = rec.open.pop(sid, None)
        if not opened:
            return jsonify({"success": False, "error": "unknown session"}), 404
        st = opened["start"]
        if d.get("attempt_status") not in STATUSES:
            return jsonify({"success": False, "error": "invalid attempt_status"}), 400
        live_srv = rec.last_liveness.pop(d.get("app_user_id"), None)
        record = {
            "session_id": sid, "participant": st["participant"], "consent_id": st["consent_id"],
            "timestamp_utc": datetime.now(timezone.utc).isoformat(), "session_type": st["session_type"],
            "claimed_identity": st["claimed_identity"], "true_identity": st["participant"],
            "backend_commit": rec.commit, "frontend_build": d.get("frontend_build", ""),
            "device": d.get("device", {}),
            "liveness": {"challenge": (live_srv or {}).get("challenge"),
                         "passed": bool((live_srv or {}).get("all_completed")),
                         "failure_reason": (live_srv or {}).get("error"),
                         "server_counts": (live_srv or {}).get("counts"),
                         "client_reported_passed": d.get("liveness_client_passed"),
                         "diag_trace_file": ""},
            "face": {"similarity": d.get("face_similarity"), "fta": d.get("face_similarity") is None,
                     "decision": d.get("face_decision"), "http_status": d.get("face_http_status")},
            "behaviour": {"keystroke_similarity": d.get("keystroke_similarity"),
                          "mouse_similarity": d.get("mouse_similarity"),
                          "overall_similarity": d.get("behaviour_overall_similarity"),
                          "is_anomaly": d.get("behaviour_is_anomaly"),
                          "timings_file": ""},
            "latency_ms": d.get("latency_ms", {}),
            "attempt_status": d["attempt_status"], "notes": str(d.get("notes", ""))[:500],
            "researcher_session_duration_s": round(time.time() - opened["t_start"], 3),
        }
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
    attach(backend_app.app, rec)
    backend_app.app.run(host="127.0.0.1", port=int(os.environ.get("PORT", "5000")), debug=False, threaded=True)


if __name__ == "__main__":
    main()
