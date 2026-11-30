"""Compare two complete runs: raw scores byte-for-byte (gzip decompressed) and
metric JSONs with the measured-latency blocks removed.  Exit 0 iff identical."""
import gzip
import hashlib
import json
import sys
from pathlib import Path

SCORES = ["face/lfw_pair_scores.csv", "pad/nuaa_scores_official.csv",
          "pad/nuaa_scores_subject_disjoint_cv.csv", "keystroke/cmu_scores_all_features.csv.gz",
          "keystroke/cmu_scores_ablation.csv.gz", "keystroke/cmu_partitions.json"]
METRICS = ["face/lfw_metrics.json", "keystroke/cmu_metrics.json", "pad/nuaa_metrics.json"]


def digest(p):
    data = gzip.decompress(p.read_bytes()) if p.suffix == ".gz" else p.read_bytes()
    return hashlib.sha256(data).hexdigest()


def strip(o):
    if isinstance(o, dict):
        return {k: strip(v) for k, v in o.items() if k != "latency"}
    if isinstance(o, list):
        return [strip(v) for v in o]
    return o


def main(a, b, out=None):
    a, b = Path(a), Path(b)
    res = {"run_a": a.name, "run_b": b.name, "scores": {}, "metrics_excluding_latency": {}}
    for f in SCORES:
        da, db = digest(a / f), digest(b / f)
        res["scores"][f] = {"sha256": da, "identical": da == db}
    for f in METRICS:
        res["metrics_excluding_latency"][f] = strip(json.loads((a / f).read_text())) == strip(json.loads((b / f).read_text()))
    res["all_identical"] = all(v["identical"] for v in res["scores"].values()) and all(res["metrics_excluding_latency"].values())
    if out:
        Path(out).write_text(json.dumps(res, indent=2) + "\n")
    print(json.dumps(res, indent=2))
    return 0 if res["all_identical"] else 1


if __name__ == "__main__":
    sys.exit(main(*sys.argv[1:4]))
