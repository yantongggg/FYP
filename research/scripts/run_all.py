"""Single entry point: executes the full experimental protocol into a new run dir.

Usage (from research/):
    .venv/bin/python -I scripts/run_all.py [--workers 10] [--backend-python .venv-backend/bin/python]

Every stage's status (ok / failed / blocked) is recorded in run_status.json.
A failed stage is never silently skipped: its traceback is stored and the
manuscript metrics file marks the corresponding results as unavailable.
"""
from __future__ import annotations

import argparse
import os
import subprocess
import sys
import time
import traceback
from pathlib import Path

HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HERE))

from rfx import datasets, face_lfw, keystroke_cmu, mouse_balabit, pad_nuaa  # noqa: E402
from rfx import figures as figs  # noqa: E402
from rfx.manuscript import build_manuscript_metrics  # noqa: E402
from rfx.provenance import (REPO_DIR, code_fingerprint, environment, get_logger,  # noqa: E402
                            git_state, read_json, utc_now, write_json)

BLOCKED = [
    {
        "id": "dynamic_challenge_response_bona_fide_side",
        "status": "blocked",
        "reason": ("BPCER, bona fide challenge completion rate and bona fide timeout rate require prompted live "
                   "participants responding to the server-issued randomised challenge. No public dataset provides "
                   "prompt-aligned recordings (linked_session/DATASET_SURVEY.md). The attack side WAS measured "
                   "(experiment D, dynamic_pad/)."),
        "resolved_prerequisite": ("The login-mode defect (ValueError 'Invalid action counts' on every login frame, "
                                  "measured in the V2 evidence, commit c609419) was fixed in commit 82f9836; "
                                  "login-mode attacks in this run go through the real challenge."),
        "unblock": "Follow collection/COLLECTION_GUIDE.md.",
    },
    {
        "id": "linked_session_fusion_ablation",
        "status": "blocked",
        "reason": ("Fusion of face + liveness + behaviour requires the SAME person/session to contribute all "
                   "modalities. LFW, CMU, NUAA and Balabit are unrelated populations; pairing their records would "
                   "create chimeric identities and is explicitly not done. No suitable public multimodal dataset "
                   "exists (linked_session/DATASET_SURVEY.md)."),
        "what_was_done_instead": ("Seven-combination evaluator with participant-disjoint calibration, participant "
                                  "bootstrap CIs and McNemar tests (linked_session/evaluate_linked.py, unit-tested), "
                                  "and a consent-gated collection interface integrated with the prototype "
                                  "(collection/, src/pages/ResearchSession.tsx)."),
        "unblock": "Collect consented linked sessions per collection/COLLECTION_GUIDE.md.",
    },
    {
        "id": "real_camera_end_to_end_latency",
        "status": "blocked",
        "reason": ("Browser camera capture, encoding and human response time need real-camera sessions. Automated local "
                   "server latency over HTTP WAS measured (experiment E, server_latency/); Supabase/network time is "
                   "excluded there (no credentials)."),
        "unblock": "The collection server records server_timing.csv and per-stage browser timings for every session.",
    },
]



def run_backend_tests(python, out_dir, log):
    tests = sorted((REPO_DIR / "backend" / "tests").glob("test_*.py"))
    results = []
    for t in tests:
        cmd = [python, "-m", "unittest", "discover", "-s", "backend/tests", "-p", t.name, "-v"]
        t0 = time.time()
        p = subprocess.run(cmd, cwd=REPO_DIR, capture_output=True, text=True, timeout=900,
                           env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"})
        txt = p.stdout + p.stderr
        (out_dir / f"{t.stem}.log").write_text(txt)
        ran = None
        for line in txt.splitlines():
            if line.startswith("Ran "):
                ran = int(line.split()[1])
        status = "passed" if p.returncode == 0 else "failed"
        if p.returncode != 0 and ("ModuleNotFoundError" in txt or "ImportError" in txt):
            status = "error_import"
        results.append({"test_file": t.name, "returncode": p.returncode, "tests_ran": ran,
                        "status": status, "seconds": round(time.time() - t0, 2),
                        "summary": txt.strip().splitlines()[-1] if txt.strip() else ""})
        log.info("backend %s: %s (%s tests)", t.name, status, ran)
    return results


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--workers", type=int, default=10)
    ap.add_argument("--backend-python", default=str(HERE / ".venv-backend" / "bin" / "python"))
    ap.add_argument("--run-id", default=None)
    args = ap.parse_args()

    cfg = read_json(HERE / "configs" / "experiment.json")
    fp = code_fingerprint()
    run_id = args.run_id or time.strftime("%Y%m%dT%H%M%SZ", time.gmtime()) + "_" + fp["combined"][:8]
    run = HERE / "results" / "runs" / run_id
    for sub in ("face", "keystroke", "pad", "mouse", "backend_tests", "logs", "manifests"):
        (run / sub).mkdir(parents=True, exist_ok=True)
    log = get_logger("run", run / "logs" / "run.log")
    log.info("run %s started", run_id)
    status = {"run_id": run_id, "started_utc": utc_now(), "stages": {}}

    write_json(run / "config_used.json", cfg)
    write_json(run / "environment.json", environment())
    write_json(run / "git_state.json", git_state())
    write_json(run / "code_fingerprint.json", fp)
    write_json(run / "seeds.json", {"master_seed": cfg["master_seed"],
                                    "keystroke_seeds": cfg["keystroke"]["seeds"],
                                    "keystroke_primary_seed": cfg["keystroke"]["primary_seed"],
                                    "pad_cv_seeds": cfg["pad"]["subject_disjoint_cv"]["seeds"],
                                    "mouse_seeds": cfg["mouse"]["seeds"],
                                    "PYTHONHASHSEED": os.environ.get("PYTHONHASHSEED")})

    def stage(name, fn):
        t0 = time.time()
        log.info("=== stage %s", name)
        try:
            fn()
            status["stages"][name] = {"status": "ok", "seconds": round(time.time() - t0, 1)}
        except Exception as exc:  # recorded, never hidden
            status["stages"][name] = {"status": "failed", "seconds": round(time.time() - t0, 1),
                                      "error": repr(exc), "traceback": traceback.format_exc()}
            log.error("stage %s FAILED: %r", name, exc)
        write_json(run / "run_status.json", status)

    def s_data():
        integ = datasets.verify_archives(cfg)
        man = {"lfw": datasets.lfw_manifest(), "cmu_keystroke": datasets.cmu_manifest(),
               "nuaa": datasets.nuaa_manifest(), "balabit": datasets.balabit_manifest()}
        bad = datasets.check_expected(man, cfg)
        prov = {k: {kk: v for kk, v in cfg["datasets"][k].items()} for k in cfg["datasets"]}
        write_json(run / "manifests" / "dataset_manifest.json",
                   {"archive_integrity": integ, "content": man, "provenance": prov,
                    "expected_mismatches": bad,
                    "download_log": (datasets.DATA_DIR / "download_log.txt").read_text()
                    if (datasets.DATA_DIR / "download_log.txt").exists() else None})
        if bad:
            raise datasets.IntegrityError(f"dataset content mismatches: {bad}")

    stage("dataset_integrity", s_data)
    if status["stages"]["dataset_integrity"]["status"] != "ok":
        log.error("aborting: dataset integrity failed")
        sys.exit(2)

    stage("face_lfw", lambda: face_lfw.run(cfg["face"], run / "face", HERE / "results" / "cache",
                                           args.workers, cfg["master_seed"], log))
    stage("keystroke_cmu", lambda: keystroke_cmu.run(cfg["keystroke"], run / "keystroke",
                                                     args.workers, log))
    stage("pad_nuaa", lambda: pad_nuaa.run(cfg["pad"], run / "pad", args.workers,
                                           cfg["master_seed"], log))
    stage("mouse_balabit", lambda: mouse_balabit.run(cfg["mouse"], run / "mouse", args.workers, log))

    def backend_script(script, outdir, extra):
        py = args.backend_python
        if not Path(py).exists():
            raise RuntimeError(f"backend interpreter missing: {py}")
        (run / outdir).mkdir(exist_ok=True)
        cmd = [py, "-I", "-B", str(HERE / "rfx" / script), "--out", str(run / outdir), *extra]
        p = subprocess.run(cmd, cwd=REPO_DIR, capture_output=True, text=True, timeout=7200)
        (run / "logs" / f"{outdir}.log").write_text(p.stdout + p.stderr)
        if p.returncode != 0:
            raise RuntimeError(f"{script} exited {p.returncode}; see logs/{outdir}.log")

    stage("dynamic_pad", lambda: backend_script("dynamic_pad.py", "dynamic_pad",
                                                ["--workers", str(args.workers), "--n-lfw", "60",
                                                 "--seed", str(cfg["master_seed"])]))
    stage("server_latency", lambda: backend_script("server_latency.py", "server_latency",
                                                   ["--n-frames", "300", "--n-pairs", "100", "--warmup", "5"]))

    def s_repo():
        out = subprocess.run(["git", "status", "--porcelain", "--", "backend"], cwd=REPO_DIR,
                             capture_output=True, text=True).stdout.strip()
        write_json(run / "logs" / "backend_untouched.json", {"git_status_backend": out.splitlines()})
        if out:
            raise RuntimeError(f"backend/ changed during the run: {out}")

    def s_backend():
        py = args.backend_python
        if not Path(py).exists():
            raise RuntimeError(f"backend interpreter missing: {py}")
        res = run_backend_tests(py, run / "backend_tests", log)
        ver = subprocess.run([py, "-c", "import sys,flask,numpy,cv2;print(sys.version.split()[0],flask.__version__,numpy.__version__,cv2.__version__)"],
                             capture_output=True, text=True)
        write_json(run / "backend_tests" / "backend_test_results.json",
                   {"interpreter": py, "versions": ver.stdout.strip() or ver.stderr.strip(),
                    "results": res,
                    "scope": "software regression of the existing liveness/challenge-response code; "
                             "NOT a PAD performance measurement"})
        if any(r["status"] != "passed" for r in res):
            raise RuntimeError("one or more backend regression test files did not pass")

    stage("backend_regression_tests", s_backend)
    stage("backend_untouched", s_repo)
    stage("figures", lambda: figs.make_all(run))
    write_json(run / "blocked_experiments.json", BLOCKED)
    stage("manuscript_metrics", lambda: build_manuscript_metrics(run))
    status["finished_utc"] = utc_now()
    write_json(run / "run_status.json", status)
    (HERE / "results" / "LATEST_RUN").write_text(run_id + "\n")
    log.info("run %s finished: %s", run_id, {k: v["status"] for k, v in status["stages"].items()})


if __name__ == "__main__":
    main()
