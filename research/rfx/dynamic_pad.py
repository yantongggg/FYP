"""Experiment D: the deployed randomized, server-timed challenge-response under
automated presentation attacks (runs in the BACKEND virtualenv).

What is exercised: the real backend code path ml_models.liveness_detector.
process_frame_api (base64 JPEG -> MTCNN -> dlib landmarks -> BlinkPulseTracker
-> ScreenReplayChallenge -> static-image gate), unmodified.

Timing: the server uses time.monotonic().  The harness replaces the clock seen
by the detector module with a virtual clock that advances, per frame, by the
production client's inter-request delay (src/components/BiometricCapture.tsx:
await response, then 500 ms) plus the *measured* server processing time of that
frame, plus a FIXED nominal round trip of 0.1 s (deterministic; the measured
server processing time is recorded separately).  The client gives up after 240
frames (its maxAttempts).

Randomness: the app draws challenge counts/order from `random` and the action
order from `secrets.SystemRandom()`.  The harness seeds both per attempt
(seed + attempt id) so every attempt is reproducible; the distribution of
challenges is unchanged.  The issued action sequence is recorded per attempt.

Attack species (all are recorded or real photographs; nothing is synthesised):
  nuaa_print_sequence  NUAA raw imposter recordings: a printed photograph held
                       and moved in front of a webcam (one capture group =
                       subject/glasses/position/session), frames in recorded
                       order, looped as a video replay would be.
  nuaa_print_still     first frame of each such group, injected repeatedly.
  lfw_photo_still      a digital photograph (LFW) injected repeatedly.
Bona fide attempts need live, prompted humans and are NOT produced here
(see linked_session/COLLECTION_GUIDE.md).

APCER here = fraction of attack attempts for which the server ever returned
liveness_passed=True.
"""
from __future__ import annotations

import argparse
import base64
import csv
import json
import os
import re
import sys
import time
from collections import defaultdict
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

# never rewrite the repository's tracked backend __pycache__/*.pyc files
sys.dont_write_bytecode = True

HERE = Path(__file__).resolve().parents[1]
REPO = HERE.parent
CLIENT_DELAY_S = 0.5
CLIENT_MAX_FRAMES = 240
# Fixed nominal per-frame round trip (browser JPEG encode + HTTP + server
# processing).  A fixed value keeps attack outcomes deterministic across runs;
# the measured server processing time is recorded separately (proc_ms).  The
# measured median server time (~20-50 ms) is well below this nominal value.
NOMINAL_ROUNDTRIP_S = 0.1


class VirtualTime:
    """Stands in for the `time` module inside liveness_detector only."""

    def __init__(self):
        self.t = 1000.0
        self._real = time

    def monotonic(self):
        return self.t

    def time(self):
        return 1.7e9 + self.t

    def __getattr__(self, name):
        return getattr(self._real, name)


_LD = None


def _init_worker():
    global _LD
    os.environ.setdefault("OMP_NUM_THREADS", "1")
    sys.path.insert(0, str(REPO / "backend"))
    import logging
    logging.disable(logging.CRITICAL)
    import torch
    torch.set_num_threads(1)
    from ml_models import liveness_detector as ld
    ld.initialize_models()
    _LD = ld


class _SeededSecrets:
    """Stands in for `secrets` inside screen_replay_challenge only: SystemRandom()
    returns a Random seeded per attempt, so the randomised challenge is drawn from
    the same distribution but reproducibly."""

    def __init__(self, rng):
        self._rng = rng

    def SystemRandom(self):  # noqa: N802 (mirrors the stdlib name)
        return self._rng


def run_attempt(job):
    """job: dict(id, species, mode, frames=[paths], seed)."""
    import random
    from ml_models import screen_replay_challenge as src_mod
    ld = _LD
    clock = VirtualTime()
    ld.time = clock  # module-local rebinding; the app's source files are unchanged
    seed = f"{job['seed']}:{job['id']}"
    random.seed(seed)                                         # set_mode() counts/order
    src_mod.secrets = _SeededSecrets(random.Random(seed + ":challenge"))  # action order
    frames = [base64.b64encode(Path(p).read_bytes()).decode() for p in job["frames"]]
    uid = f"pad_{job['id']}"
    ld.DETECTOR.reset_user_counters(uid)
    proc_ms, outcome, status, last = [], "client_timeout", None, {}
    passed_at = None
    stages, max_step, face_frames = set(), 0, 0
    for k in range(CLIENT_MAX_FRAMES):
        t0 = time.perf_counter()
        r = ld.process_frame_api(frames[k % len(frames)], uid, reset_counters=False, mode=job["mode"])
        dt = time.perf_counter() - t0
        proc_ms.append(dt * 1000)
        last = r
        clock.t += CLIENT_DELAY_S + NOMINAL_ROUNDTRIP_S
        st = (r.get("sequential_state") or {}).get("screen_replay_challenge") or {}
        status = st.get("status", status)
        if st.get("stage"):
            stages.add(st["stage"])
        max_step = max(max_step, int(st.get("step") or 0))
        face_frames += int(bool(r.get("face_detected")))
        if r.get("liveness_passed"):
            outcome, passed_at = "passed", k + 1
            break
        if status and status not in ("active",):
            outcome = f"challenge_{status}"
            break
    state = ld.DETECTOR.user_states.get(uid)
    actions = list(getattr(getattr(state, "screen_challenge", None), "actions", []) or [])
    ld.DETECTOR.user_states.pop(uid, None)
    return {
        "id": job["id"], "species": job["species"], "mode": job["mode"], "source": job["source"],
        "n_source_frames": len(frames), "frames_sent": len(proc_ms), "outcome": outcome,
        "passed": outcome == "passed", "passed_at_frame": passed_at,
        "virtual_duration_s": round(clock.t - 1000.0, 3),
        "final_error": last.get("error"), "final_alert": last.get("alert_type"),
        "counts": {"blinks": last.get("blink_count"), "mouth": last.get("mouth_open_count"),
                   "head": last.get("head_movement_count")},
        "stages_seen": sorted(stages), "max_step": max_step, "face_detected_frames": face_frames,
        "challenge_actions": actions,
        "static_image_detected": bool(last.get("static_image_detected") or
                                      (last.get("debug_info") or {}).get("static_image_detected")),
        "proc_ms": proc_ms,
    }


def build_jobs(n_lfw, seed):
    import random
    raw = REPO / "research" / "data" / "extracted" / "nuaa" / "NUAA_raw" / "raw"
    groups = defaultdict(list)
    pat = re.compile(r"^(\d{4})_(\d{2})_(\d{2})_(\d{2})_(\d+)\.jpg$")
    for line in (raw / "imposter_train_raw.txt").read_text().splitlines() + \
            (raw / "imposter_test_raw.txt").read_text().splitlines():
        rel = line.strip().replace("\\", "/")
        if not rel:
            continue
        m = pat.match(rel.split("/")[-1])
        sid, g, pos, sess, pic = m.groups()
        groups[(sid, g, pos, sess)].append((int(pic), str(raw / "ImposterRaw" / rel)))
    jobs = []
    for key in sorted(groups):
        seq = [p for _, p in sorted(groups[key])]
        name = "_".join(key)
        jobs.append({"species": "nuaa_print_sequence", "source": name, "frames": seq})
        jobs.append({"species": "nuaa_print_still", "source": name, "frames": seq[:1]})
    lfw = REPO / "research" / "data" / "extracted" / "lfw" / "lfw"
    people = sorted(p.name for p in lfw.iterdir() if p.is_dir())
    rng = random.Random(seed)
    for person in sorted(rng.sample(people, n_lfw)):
        img = sorted((lfw / person).glob("*.jpg"))[0]
        jobs.append({"species": "lfw_photo_still", "source": f"{person}/{img.name}", "frames": [str(img)]})
    out = []
    for mode in ("registration", "login"):
        for i, j in enumerate(jobs):
            out.append({**j, "mode": mode, "id": f"{mode}_{i:04d}", "seed": seed})
    return out


def summarize(results):
    import numpy as np
    out = {}
    for mode in ("registration", "login"):
        for sp in sorted({r["species"] for r in results}):
            rs = [r for r in results if r["mode"] == mode and r["species"] == sp]
            if not rs:
                continue
            outcomes = defaultdict(int)
            for r in rs:
                outcomes[r["outcome"]] += 1
            ms = np.concatenate([r["proc_ms"] for r in rs])
            n = len(rs)
            passed = sum(r["passed"] for r in rs)
            lo, hi = wilson(passed, n)
            out[f"{mode}/{sp}"] = {
                "n_attempts": n, "apcer": passed / n, "apcer_wilson95": [lo, hi],
                "outcomes": dict(outcomes),
                "timeout_rate": sum(v for k, v in outcomes.items() if "expired" in k or k == "client_timeout") / n,
                "error_rate": sum(1 for r in rs if r["final_error"]) / n,
                "frames_per_attempt_median": float(np.median([r["frames_sent"] for r in rs])),
                "virtual_duration_s_median": float(np.median([r["virtual_duration_s"] for r in rs])),
                "reached_perform_stage": sum(1 for r in rs if "perform" in r["stages_seen"]),
                "attempts_with_face_in_all_frames": sum(1 for r in rs if r["face_detected_frames"] == r["frames_sent"]),
                "max_actions_completed": {k: max((r["counts"][k] or 0) for r in rs) for k in ("blinks", "mouth", "head")},
                "attempts_with_any_action_credited": sum(1 for r in rs if any((r["counts"][k] or 0) > 0
                                                                              for k in ("blinks", "mouth", "head"))),
                "frame_processing_ms": {"n": int(ms.size), "median": float(np.median(ms)), "mean": float(ms.mean()),
                                        "std": float(ms.std(ddof=1)), "p95": float(np.percentile(ms, 95)),
                                        "p99": float(np.percentile(ms, 99))},
            }
    return out


def wilson(k, n, z=1.959963984540054):
    if n == 0:
        return [0.0, 1.0]
    p = k / n
    d = 1 + z * z / n
    c = (p + z * z / (2 * n)) / d
    h = z * ((p * (1 - p) / n + z * z / (4 * n * n)) ** 0.5) / d
    return [max(0.0, c - h), min(1.0, c + h)]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    ap.add_argument("--workers", type=int, default=8)
    ap.add_argument("--n-lfw", type=int, default=60)
    ap.add_argument("--seed", type=int, default=20261201)
    a = ap.parse_args()
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    jobs = build_jobs(a.n_lfw, a.seed)
    t0 = time.time()
    with ProcessPoolExecutor(a.workers, initializer=_init_worker) as ex:
        results = list(ex.map(run_attempt, jobs, chunksize=2))
    with open(out / "dynamic_pad_attempts.csv", "w", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["id", "mode", "species", "source", "n_source_frames", "frames_sent", "outcome", "passed",
                    "passed_at_frame", "virtual_duration_s", "blinks", "mouth", "head", "final_error",
                    "final_alert", "static_image_detected", "stages_seen", "max_step", "face_detected_frames",
                    "challenge_actions",
                    "proc_ms_median", "proc_ms_max"])
        for r in results:
            import statistics
            w.writerow([r["id"], r["mode"], r["species"], r["source"], r["n_source_frames"], r["frames_sent"],
                        r["outcome"], int(r["passed"]), r["passed_at_frame"] or "", r["virtual_duration_s"],
                        r["counts"]["blinks"], r["counts"]["mouth"], r["counts"]["head"], r["final_error"] or "",
                        r["final_alert"] or "", int(r["static_image_detected"]), "|".join(r["stages_seen"]),
                        r["max_step"], r["face_detected_frames"], "|".join(r["challenge_actions"]),
                        f"{statistics.median(r['proc_ms']):.3f}", f"{max(r['proc_ms']):.3f}"])
    with open(out / "dynamic_pad_frame_latency.csv", "w", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["id", "mode", "species", "frame", "proc_ms"])
        for r in results:
            for i, v in enumerate(r["proc_ms"]):
                w.writerow([r["id"], r["mode"], r["species"], i, f"{v:.4f}"])
    summ = {"experiment": "D_dynamic_challenge_response_attacks", "protocol_doc": __doc__.strip(),
            "client_delay_s": CLIENT_DELAY_S, "client_max_frames": CLIENT_MAX_FRAMES,
            "nominal_roundtrip_s": NOMINAL_ROUNDTRIP_S,
            "n_attempts": len(results), "wall_seconds": round(time.time() - t0, 1),
            "bona_fide_attempts": 0,
            "bona_fide_note": "BPCER, bona fide completion rate and bona fide timeout rate require prompted live participants; none were available, so they are not reported.",
            "by_mode_species": summarize(results)}
    (out / "dynamic_pad_metrics.json").write_text(json.dumps(summ, indent=2, sort_keys=True) + "\n")
    print(json.dumps({k: {kk: v[kk] for kk in ("n_attempts", "apcer", "outcomes")}
                      for k, v in summ["by_mode_species"].items()}, indent=1))


if __name__ == "__main__":
    main()
