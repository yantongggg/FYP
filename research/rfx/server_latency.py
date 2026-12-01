"""Experiment E: automated local end-to-end SERVER latency of the real Flask app.

Runs in the BACKEND virtualenv.  A child process imports backend/app.py
unchanged and serves it with werkzeug on 127.0.0.1; the parent process is an
HTTP client that sends the same JSON the React frontend sends (base64 data-URL
JPEG frames) and measures wall-clock round-trip time per request.

Real components: HTTP + JSON, base64 decode, OpenCV decode, MTCNN, dlib
landmarks, challenge logic, dlib 128-D face encoding and matching.
Replaced (no credentials / no external service): Supabase reads are answered by
an in-memory table holding an enrolment embedding computed from a real LFW
image of the same identity; audit/storage writes are no-ops.  Database and
internet latency are therefore NOT included.
Harness-only route /__harness/issue (added at runtime in the child, not in the
app source) issues a login challenge and, for the face-verification benchmark,
marks liveness complete, because completing the randomised challenge needs a
live, prompted person.  Login-mode frames are timed with fresh challenges
(each request starts a new liveness session).
Browser capture/encoding and camera latency are NOT measured here.
Every registration-mode frame is sent with reset_counters=True so that each request runs the
full detection pipeline instead of short-circuiting on a terminated session.
"""
from __future__ import annotations

import argparse
import base64
import json
import os
import socket
import subprocess
import sys
import time
from pathlib import Path

# never rewrite the repository's tracked backend __pycache__/*.pyc files
sys.dont_write_bytecode = True

HERE = Path(__file__).resolve().parents[1]
REPO = HERE.parent


def _pairs(n):
    lines = (HERE / "data" / "raw" / "lfw" / "pairs.txt").read_text().splitlines()[1:]
    out = []
    for ln in lines[:300]:
        name, a, b = ln.split("\t")
        out.append((f"{name}/{name}_{int(a):04d}.jpg", f"{name}/{name}_{int(b):04d}.jpg"))
        if len(out) == n:
            break
    return out


def serve(port, n_pairs):
    os.chdir(REPO / "backend")
    sys.path.insert(0, str(REPO / "backend"))
    import logging
    logging.disable(logging.CRITICAL)
    from types import SimpleNamespace
    import app as backend_app
    from flask import jsonify, request
    from ml_models.face_verification import FaceVerificationModel
    lfw = HERE / "data" / "extracted" / "lfw" / "lfw"
    fv = FaceVerificationModel()
    enrolled = {}
    for i, (a, _) in enumerate(_pairs(n_pairs)):
        b64 = base64.b64encode((lfw / a).read_bytes()).decode()
        enc, _msg = fv.extract_face_encoding_from_base64(b64)
        if enc is not None:
            enrolled[f"user{i}"] = enc

    class Q:
        def __init__(self, data):
            self.data = data

        def select(self, *a, **k):
            return self

        def eq(self, col, val):
            if col in ("user_id", "id"):
                self.uid = val
            return self

        def single(self, *a, **k):
            return self

        def order(self, *a, **k):
            return self

        def limit(self, *a, **k):
            return self

        def execute(self):
            return SimpleNamespace(data=self.data(self))

    class DB:
        def table(self, name):
            if name == "users":
                return Q(lambda q: {"email": "participant@example.invalid"})
            if name == "biometric_data":
                return Q(lambda q: [{"face_embedding": enrolled.get(q.uid)}] if q.uid in enrolled else [])
            raise RuntimeError("unexpected table " + name)

    backend_app.supabase_manager.client = DB()
    backend_app.supabase_manager.save_login_audit = lambda *a, **k: True
    backend_app.supabase_manager.upload_debug_face_file = lambda *a, **k: ""
    if backend_app.face_verifier is None:
        backend_app.face_verifier = fv
    backend_app.initialize_detector()  # the app's own start-up initialisation (MTCNN)

    @backend_app.app.route("/__harness/issue", methods=["POST"])
    def _issue():
        d = request.get_json()
        cid = backend_app.LOGIN_LIVENESS_CHALLENGES.issue(d["user_id"])
        if d.get("mark_liveness_completed"):
            backend_app.LOGIN_LIVENESS_CHALLENGES.mark_liveness_completed(cid, d["user_id"])
        return jsonify({"challenge": cid, "enrolled": d["user_id"] in enrolled})

    from werkzeug.serving import make_server
    srv = make_server("127.0.0.1", port, backend_app.app, threaded=True)
    print("READY", flush=True)
    srv.serve_forever()


def _free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


def stats(v):
    import numpy as np
    a = np.asarray(v, float)
    return {"n": int(a.size), "median": float(np.median(a)), "mean": float(a.mean()),
            "std": float(a.std(ddof=1)), "p95": float(np.percentile(a, 95)),
            "p99": float(np.percentile(a, 99)), "min": float(a.min()), "max": float(a.max())}


def client(out, n_frames, n_pairs, warmup):
    import requests
    port = _free_port()
    child = subprocess.Popen([sys.executable, "-I", "-B", __file__, "--serve", str(port), "--n-pairs", str(n_pairs)],
                             stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
    try:
        assert child.stdout.readline().strip() == "READY"
        base = f"http://127.0.0.1:{port}"
        sess = requests.Session()
        raw = HERE / "data" / "extracted" / "nuaa" / "NUAA_raw" / "raw" / "ClientRaw"
        frames = sorted(raw.rglob("*.jpg"))[:: max(1, len(list(raw.rglob('*.jpg'))) // (n_frames + warmup))][: n_frames + warmup]
        rows = []

        def post(path, payload, kind, i):
            body = json.dumps(payload)
            t0 = time.perf_counter()
            r = sess.post(base + path, data=body, headers={"Content-Type": "application/json"}, timeout=120)
            dt = (time.perf_counter() - t0) * 1000
            j = r.json()
            if i >= warmup:
                rows.append({"endpoint": kind, "i": i - warmup, "status": r.status_code, "ms": dt,
                             "request_bytes": len(body), "success": j.get("success"),
                             "error": j.get("error")})
            return j

        for i, f in enumerate(frames):
            img = "data:image/jpeg;base64," + base64.b64encode(f.read_bytes()).decode()
            post("/api/sequential-liveness-detect",
                 {"user_id": "lat_reg", "mode": "registration", "face_image": img, "reset_counters": True},
                 "liveness_frame_registration", i)
        for i, f in enumerate(frames[: max(warmup + 50, warmup)]):
            ch = sess.post(base + "/__harness/issue", json={"user_id": "lat_login"}).json()["challenge"]
            img = "data:image/jpeg;base64," + base64.b64encode(f.read_bytes()).decode()
            post("/api/sequential-liveness-detect",
                 {"user_id": "lat_login", "mode": "login", "login_challenge_id": ch, "face_image": img},
                 "liveness_frame_login", i)
        lfw = HERE / "data" / "extracted" / "lfw" / "lfw"
        for i, (_, probe) in enumerate(_pairs(n_pairs)):
            uid = f"user{i}"
            iss = sess.post(base + "/__harness/issue", json={"user_id": uid, "mark_liveness_completed": True}).json()
            if not iss["enrolled"]:
                rows.append({"endpoint": "face_verify_skipped_no_enrolment", "i": i, "status": None, "ms": None})
                continue
            img = "data:image/jpeg;base64," + base64.b64encode((lfw / probe).read_bytes()).decode()
            post("/api/biometric-login-verify",
                 {"user_id": uid, "face_image": img, "login_challenge_id": iss["challenge"]},
                 "biometric_login_verify", i + warmup)
    finally:
        child.terminate()
        child.wait(10)
    out.mkdir(parents=True, exist_ok=True)
    import csv
    with open(out / "server_latency_requests.csv", "w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=["endpoint", "i", "status", "ms", "request_bytes", "success", "error"])
        w.writeheader()
        for r in rows:
            w.writerow({k: r.get(k) for k in w.fieldnames})
    summ = {"experiment": "E_server_end_to_end_latency_local", "protocol_doc": __doc__.strip(),
            "warmup_requests_excluded_per_endpoint": warmup, "endpoints": {}}
    for ep in sorted({r["endpoint"] for r in rows}):
        rs = [r for r in rows if r["endpoint"] == ep and r["ms"] is not None]
        if rs:
            summ["endpoints"][ep] = {"latency_ms": stats([r["ms"] for r in rs]),
                                     "http_status_counts": {str(s): sum(1 for r in rs if r["status"] == s)
                                                            for s in sorted({r["status"] for r in rs})},
                                     "errors": sorted({str(r["error"]) for r in rs if r["error"]})[:5]}
        else:
            summ["endpoints"][ep] = {"count": sum(1 for r in rows if r["endpoint"] == ep)}
    (out / "server_latency_metrics.json").write_text(json.dumps(summ, indent=2, sort_keys=True) + "\n")
    print(json.dumps({k: v.get("latency_ms", v) for k, v in summ["endpoints"].items()}, indent=1))


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--serve", type=int)
    ap.add_argument("--out")
    ap.add_argument("--n-frames", type=int, default=300)
    ap.add_argument("--n-pairs", type=int, default=100)
    ap.add_argument("--warmup", type=int, default=5)
    a = ap.parse_args()
    if a.serve:
        serve(a.serve, a.n_pairs)
    else:
        client(Path(a.out), a.n_frames, a.n_pairs, a.warmup)
