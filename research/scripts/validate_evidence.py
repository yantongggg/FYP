"""Validate a run directory before any number may be used in the manuscript.

Independently recomputes headline metrics from the raw score files, checks
counts (nothing silently dropped), hashes, figures and the test suite.
Writes validation_report.json; exit status 0 only if every check passes.
"""
from __future__ import annotations

import csv
import gzip
import subprocess
import sys
from collections import defaultdict
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HERE))
from rfx import metrics as M  # noqa: E402
from rfx.provenance import read_json, sha256_file, utc_now, write_json  # noqa: E402


def main(run):
    run = Path(run)
    checks = []

    def check(name, ok, detail=""):
        checks.append({"check": name, "pass": bool(ok), "detail": detail})

    st = read_json(run / "run_status.json")
    for k, v in st["stages"].items():
        check(f"stage:{k}", v["status"] == "ok", v.get("error", ""))
    cfg = read_json(run / "config_used.json")
    man = read_json(run / "manifests" / "dataset_manifest.json")
    check("dataset_hashes", all(x["match"] for d in man["archive_integrity"].values() for x in d.values()))
    check("dataset_counts", man["expected_mismatches"] == [], str(man["expected_mismatches"]))

    # ---------------- face: recompute from raw CSV
    rows = list(csv.DictReader(open(run / "face" / "lfw_pair_scores.csv")))
    check("lfw_no_pairs_dropped", len(rows) == 6000, f"{len(rows)} rows")
    s = np.array([float(r["similarity"]) for r in rows])
    y = np.array([int(r["label"]) for r in rows])
    f = read_json(run / "face" / "lfw_metrics.json")
    p = f["primary_app_first_face"]
    e, _ = M.eer(s, y)
    check("lfw_eer_recomputed", abs(e - p["pooled"]["eer"]) < 1e-12, f"{e} vs {p['pooled']['eer']}")
    fx = p["fixed"]["app_login_similarity_0.55"]
    far, frr = M.far_frr_at(s, y, 0.55)
    check("lfw_fixed_far_frr_recomputed", abs(far - fx["pooled"]["far"]) < 1e-12 and abs(frr - fx["pooled"]["frr"]) < 1e-12)
    pred_cv = np.array([int(r["pred_cv"]) for r in rows])
    acc_cv = np.mean([np.mean(pred_cv[[int(r["fold"]) == k for r in rows]] == y[[int(r["fold"]) == k for r in rows]])
                      for k in range(10)])
    check("lfw_cv_accuracy_recomputed", abs(acc_cv - p["cv"]["max_accuracy"]["accuracy_mean"]) < 1e-12,
          f"{acc_cv} vs {p['cv']['max_accuracy']['accuracy_mean']}")
    n_fta = sum(1 for r in rows if r["fta"] == "1")
    check("lfw_fta_retained_and_counted", n_fta == f["fta_pairs"] and all(
        r["similarity"] == "-inf" for r in rows if r["fta"] == "1"))

    # ---------------- keystroke
    k = read_json(run / "keystroke" / "cmu_metrics.json")
    seeds = k["seeds"]
    by = defaultdict(lambda: ([], []))
    n = 0
    with gzip.open(run / "keystroke" / "cmu_scores_all_features.csv.gz", "rt") as fh:
        for r in csv.DictReader(fh):
            n += 1
            if int(r["seed"]) == k["primary_seed"]:
                b = by[(r["method"], r["subject"])]
                b[0].append(float(r["score"]))
                b[1].append(int(r["label"]))
    methods = list(k["primary"].keys())
    check("cmu_no_rows_dropped", n == len(seeds) * 51 * 325 * len(methods), f"{n} rows")
    worst = 0.0
    for m in methods:
        eers = []
        for subj, v in k["primary"][m]["eer_per_subject"].items():
            sc, yy = by[(m, subj)]
            e2, _ = M.eer(np.array(sc), np.array(yy))
            worst = max(worst, abs(e2 - v))
            eers.append(e2)
        check(f"cmu_mean_eer_recomputed:{m}", abs(np.mean(eers) - k["primary"][m]["eer"]["mean"]) < 1e-12)
    check("cmu_per_subject_eer_recomputed", worst < 1e-12, f"max abs diff {worst}")
    a = k["ablation"]["H+DD+UD"]
    check("cmu_ablation_full_set_equals_main",
          abs(a["random_forest"]["mean_eer_by_seed"][0] - k["seed_sensitivity"]["random_forest"]["mean_eer_by_seed"][str(seeds[0])]) < 1e-12
          and abs(a["scaled_manhattan"]["mean_eer_by_seed"][0] - k["seed_sensitivity"]["scaled_manhattan"]["mean_eer_by_seed"][str(seeds[0])]) < 1e-12)

    # ---------------- PAD
    pr = [r for r in csv.DictReader(open(run / "pad" / "nuaa_scores_official.csv")) if r["role"] == "test"]
    exp = cfg["datasets"]["nuaa"]["expected"]
    check("nuaa_no_test_images_dropped", len(pr) == exp["client_test"] + exp["imposter_test"], f"{len(pr)}")
    ps = np.array([float(r["score"]) for r in pr])
    py = np.array([int(r["label"]) for r in pr])
    thr = float(pr[0]["threshold"])
    pm = read_json(run / "pad" / "nuaa_metrics.json")["primary_official_split"]
    rates = M.pad_rates(ps, py, thr)
    check("nuaa_apcer_bpcer_recomputed", abs(rates["apcer"] - pm["apcer"]) < 1e-12 and abs(rates["bpcer"] - pm["bpcer"]) < 1e-12)
    devr = [r for r in csv.DictReader(open(run / "pad" / "nuaa_scores_official.csv")) if r["role"] == "dev"]
    dt = M.eer_threshold(np.array([float(r["score"]) for r in devr]), np.array([int(r["label"]) for r in devr]))
    check("nuaa_threshold_reproduced_from_dev_scores_only", abs(dt - thr) < 1e-6, f"{dt} vs {thr}")
    check("nuaa_dev_test_disjoint", not ({r["path"] for r in devr} & {r["path"] for r in pr}))

    # ---------------- mouse
    mm_ = read_json(run / "mouse" / "mouse_metrics.json")
    byu = defaultdict(lambda: ([], []))
    nrows = 0
    with gzip.open(run / "mouse" / "mouse_scores_protocolA.csv.gz", "rt") as fh:
        for r in csv.DictReader(fh):
            nrows += 1
            if int(r["seed"]) == mm_["primary_seed"]:
                b_ = byu[(r["method"], r["target"])]
                b_[0].append(float(r["score"]))
                b_[1].append(int(r["label"]))
    exp_rows = sum(len(mm_["seeds"]) * n * len(mm_["primary"]) for n in mm_["n_test_windows_per_target"].values())
    check("mouse_no_rows_dropped", nrows == exp_rows, f"{nrows} vs {exp_rows} (assumes equal windows per seed)")
    worst = 0.0
    for m, v in mm_["primary"].items():
        for u, e_ in v["eer_per_user"].items():
            sc_, yy_ = byu[(m, u)]
            worst = max(worst, abs(M.eer(np.array(sc_), np.array(yy_))[0] - e_))
    check("mouse_per_user_eer_recomputed", worst < 1e-12, f"max abs diff {worst}")
    app = np.concatenate([byu[("app_as_deployed", u)][0] for u in mm_["users"]])
    check("mouse_app_unit_analysis_recomputed",
          abs(float(np.mean(app < 0.01)) - mm_["app_deployed_unit_analysis"]["fraction_scores_below_0.01"]) < 1e-12)

    # ---------------- dynamic PAD
    dp = read_json(run / "dynamic_pad" / "dynamic_pad_metrics.json")
    ar = list(csv.DictReader(open(run / "dynamic_pad" / "dynamic_pad_attempts.csv")))
    check("dynamic_pad_no_attempts_dropped", len(ar) == dp["n_attempts"], f"{len(ar)}")
    ok_ = True
    for key, v in dp["by_mode_species"].items():
        mode, sp = key.split("/")
        rs = [r for r in ar if r["mode"] == mode and r["species"] == sp]
        ok_ &= len(rs) == v["n_attempts"] and abs(sum(r["passed"] == "1" for r in rs) / len(rs) - v["apcer"]) < 1e-12
    check("dynamic_pad_apcer_recomputed", ok_)
    check("dynamic_pad_no_bona_fide_claimed", dp["bona_fide_attempts"] == 0)

    # ---------------- server latency
    sl = read_json(run / "server_latency" / "server_latency_metrics.json")
    lr = [r for r in csv.DictReader(open(run / "server_latency" / "server_latency_requests.csv")) if r["ms"]]
    ok_ = True
    for ep, v in sl["endpoints"].items():
        if "latency_ms" not in v:
            continue
        x = np.array([float(r["ms"]) for r in lr if r["endpoint"] == ep])
        ok_ &= abs(np.median(x) - v["latency_ms"]["median"]) < 1e-9 and abs(np.percentile(x, 99) - v["latency_ms"]["p99"]) < 1e-9
    check("server_latency_recomputed", ok_)

    # ---------------- manuscript metrics and figures
    mm = read_json(run / "manuscript_metrics.json")
    ok = True
    for blk in mm["results"].values():
        for key in ("source", "raw_scores", "partitions"):
            if key in blk:
                ok &= sha256_file(run / blk[key]["file"]) == blk[key]["sha256"]
    check("manuscript_source_hashes", ok)
    check("blocked_experiments_reported", len(mm["blocked_experiments"]) >= 3)
    fm = read_json(run / "figures" / "figures_manifest.json")
    from PIL import Image
    fig_ok, low_dpi = True, []
    for fig in fm:
        for ext in ("png", "svg"):
            fig_ok &= (run / "figures" / fig["files"][ext]).exists()
        with Image.open(run / "figures" / fig["files"]["png"]) as im:
            dpi = im.info.get("dpi", (0, 0))[0]
            if dpi < 299:
                low_dpi.append(fig["figure"])
        for src, h in fig["sources"].items():
            fig_ok &= sha256_file(run / src) == h
    check("figures_exist_png_svg_and_sources_unchanged", fig_ok, f"{len(fm)} figures")
    check("figures_png_at_least_300dpi", not low_dpi, str(low_dpi))
    bt = read_json(run / "backend_tests" / "backend_test_results.json")
    check("backend_regression_tests_pass", all(r["status"] == "passed" for r in bt["results"]),
          f"{sum(r['tests_ran'] or 0 for r in bt['results'])} tests")

    # ---------------- research test suite
    junit = run / "logs" / "pytest_junit.xml"
    t = subprocess.run([sys.executable, "-I", "-m", "pytest", "-q", "-p", "no:cacheprovider",
                        f"--junitxml={junit}", str(HERE / "tests")], cwd=HERE,
                       capture_output=True, text=True)
    (run / "logs" / "pytest_output.txt").write_text(t.stdout + t.stderr)
    tail = (t.stdout.strip().splitlines() or [""])[-1]
    check("research_test_suite", t.returncode == 0, tail)

    report = {"run_id": st["run_id"], "validated_utc": utc_now(),
              "overall": "PASS" if all(c["pass"] for c in checks) else "FAIL", "checks": checks}
    write_json(run / "validation_report.json", report)
    for c in checks:
        print(("PASS " if c["pass"] else "FAIL ") + c["check"], c["detail"])
    print("OVERALL", report["overall"])
    return 0 if report["overall"] == "PASS" else 1


if __name__ == "__main__":
    latest = (HERE / "results" / "LATEST_RUN").read_text().strip()
    sys.exit(main(sys.argv[1] if len(sys.argv) > 1 else HERE / "results" / "runs" / latest))
