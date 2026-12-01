"""Compare two complete runs: raw scores byte-for-byte (gzip decompressed) and
metric JSONs with the measured-latency blocks removed.  Exit 0 iff identical."""
import gzip
import hashlib
import json
import sys
from pathlib import Path

SCORES = ["face/lfw_pair_scores.csv", "pad/nuaa_scores_official.csv",
          "pad/nuaa_scores_subject_disjoint_cv.csv", "keystroke/cmu_scores_all_features.csv.gz",
          "keystroke/cmu_scores_ablation.csv.gz", "keystroke/cmu_partitions.json",
          "mouse/mouse_scores_protocolA.csv.gz", "mouse/mouse_scores_official_public_labels.csv",
          "mouse/mouse_partitions.json"]
# timing columns differ between runs by nature; everything else must match
TIMED_CSV = {"dynamic_pad/dynamic_pad_attempts.csv": ("proc_ms_median", "proc_ms_max")}
METRICS = ["face/lfw_metrics.json", "keystroke/cmu_metrics.json", "pad/nuaa_metrics.json", "mouse/mouse_metrics.json"]


def digest(p):
    data = gzip.decompress(p.read_bytes()) if p.suffix == ".gz" else p.read_bytes()
    return hashlib.sha256(data).hexdigest()


def strip(o):
    if isinstance(o, dict):
        return {k: strip(v) for k, v in o.items() if k not in ("latency", "fit_score_seconds")}
    if isinstance(o, list):
        return [strip(v) for v in o]
    return o


def main(a, b, out=None):
    a, b = Path(a), Path(b)
    res = {"run_a": a.name, "run_b": b.name, "scores": {}, "metrics_excluding_latency": {}}
    res["not_in_both_runs"] = []
    for f in SCORES:
        if not ((a / f).exists() and (b / f).exists()):
            res["not_in_both_runs"].append(f)
            continue
        da, db = digest(a / f), digest(b / f)
        res["scores"][f] = {"sha256": da, "identical": da == db}
    for f in METRICS:
        if not ((a / f).exists() and (b / f).exists()):
            res["not_in_both_runs"].append(f)
            continue
        res["metrics_excluding_latency"][f] = strip(json.loads((a / f).read_text())) == strip(json.loads((b / f).read_text()))
    import csv as _csv
    res["timed_csv_excluding_timing_columns"] = {}
    for f, cols in TIMED_CSV.items():
        if (a / f).exists() and (b / f).exists():
            ra = [{k: v for k, v in r.items() if k not in cols} for r in _csv.DictReader(open(a / f))]
            rb = [{k: v for k, v in r.items() if k not in cols} for r in _csv.DictReader(open(b / f))]
            res["timed_csv_excluding_timing_columns"][f] = ra == rb
    res["all_identical"] = all(res["timed_csv_excluding_timing_columns"].values()) and  all(v["identical"] for v in res["scores"].values()) and all(res["metrics_excluding_latency"].values())
    if out:
        Path(out).write_text(json.dumps(res, indent=2) + "\n")
    print(json.dumps(res, indent=2))
    return 0 if res["all_identical"] else 1


if __name__ == "__main__":
    sys.exit(main(*sys.argv[1:4]))
