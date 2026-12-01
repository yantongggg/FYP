"""Face-threshold calibration workflow (deployment-domain data only).

Input: a CSV of verification scores collected in the deployment setting
(e.g. the dev partition of the linked-session study), columns
    label      1 = genuine attempt, 0 = impostor attempt
    similarity the app's face similarity (1 - euclidean distance)
Output: the smallest threshold whose empirical FAR <= --target-far, with the
Wilson 95% upper bound on FAR, the FRR at that threshold and the sample sizes.

Refuses to recommend a threshold when the impostor sample cannot support the
target (fewer than 3/target impostor attempts, the "rule of three").
--write records the value AND its provenance in backend/config/auth_config.json;
without --write nothing is changed.  Never calibrate on the test partition.

    python backend/tools/calibrate_face_threshold.py scores.csv --target-far 0.001 --source "linked dev partition"
"""
import argparse
import csv
import json
import math
import sys
from datetime import datetime, timezone
from pathlib import Path

CONFIG = Path(__file__).resolve().parents[1] / "config" / "auth_config.json"


def wilson_upper(k, n, z=1.959963984540054):
    if n == 0:
        return 1.0
    p = k / n
    d = 1 + z * z / n
    c = (p + z * z / (2 * n)) / d
    h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return min(1.0, c + h)


def calibrate(rows, target_far):
    gen = sorted(s for y, s in rows if y == 1)
    imp = sorted(s for y, s in rows if y == 0)
    if not gen or not imp:
        raise ValueError("need both genuine and impostor scores")
    needed = math.ceil(3 / target_far)
    report = {"n_genuine": len(gen), "n_impostor": len(imp), "target_far": target_far,
              "impostors_needed_for_target": needed}
    if len(imp) < needed:
        report["status"] = "insufficient_impostor_data"
        return report
    best = None
    for t in sorted(set(gen + imp + [max(imp) + 1e-9])):
        far = sum(s >= t for s in imp) / len(imp)
        if far <= target_far:
            best = t
            break
    k = sum(s >= best for s in imp)
    report.update({"status": "ok", "threshold": best, "achieved_far": k / len(imp),
                   "far_upper95_wilson": wilson_upper(k, len(imp)),
                   "frr": sum(s < best for s in gen) / len(gen)})
    return report


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("scores_csv")
    ap.add_argument("--target-far", type=float, default=0.001)
    ap.add_argument("--source", required=True, help="description of the deployment-domain calibration data")
    ap.add_argument("--write", action="store_true")
    ap.add_argument("--config", default=str(CONFIG))
    a = ap.parse_args(argv)
    rows = [(int(r["label"]), float(r["similarity"])) for r in csv.DictReader(open(a.scores_csv))]
    rep = calibrate(rows, a.target_far)
    rep.update(source=a.source, calibrated_utc=datetime.now(timezone.utc).isoformat())
    print(json.dumps(rep, indent=2))
    if rep["status"] != "ok":
        print("NOT CALIBRATED: collect more impostor attempts", file=sys.stderr)
        return 2
    if a.write:
        cfg = json.loads(Path(a.config).read_text())
        cfg["face"]["login_similarity_threshold"] = rep["threshold"]
        cfg["face"]["threshold_status"] = f"calibrated on {a.source}"
        cfg["face"]["calibration"] = rep
        Path(a.config).write_text(json.dumps(cfg, indent=2) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
