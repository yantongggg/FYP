"""Build the single authoritative manuscript_metrics.json from a run directory.

Values are copied programmatically from the experiment JSON files; nothing is
typed by hand.  Each block carries the SHA-256 of its source file so that the
validator can prove the manuscript numbers equal the recorded outputs.
"""
from __future__ import annotations

from pathlib import Path

from .provenance import read_json, sha256_file, utc_now, write_json


def _src(run, rel):
    p = Path(run) / rel
    return {"file": rel, "sha256": sha256_file(p)} if p.exists() else {"file": rel, "missing": True}


def build_manuscript_metrics(run):
    run = Path(run)
    st = read_json(run / "run_status.json")
    out = {"run_id": st["run_id"], "generated_utc": utc_now(),
           "protocol_version": read_json(run / "config_used.json")["protocol_version"],
           "git": read_json(run / "git_state.json"),
           "code_fingerprint": read_json(run / "code_fingerprint.json")["combined"],
           "stage_status": {k: v["status"] for k, v in st["stages"].items()},
           "results": {}, "blocked_experiments": read_json(run / "blocked_experiments.json")}
    R = out["results"]

    if st["stages"].get("face_lfw", {}).get("status") == "ok":
        f = read_json(run / "face" / "lfw_metrics.json")
        p = f["primary_app_first_face"]
        fx = p["fixed"]["app_login_similarity_0.55"]
        R["face_lfw_view2"] = {
            "source": _src(run, "face/lfw_metrics.json"),
            "raw_scores": _src(run, "face/lfw_pair_scores.csv"),
            "n_pairs": f["n_pairs"], "n_images": f["n_images"],
            "fta_images": f["image_status_counts"].get("no_face", 0),
            "fta_pairs": f["fta_pairs"], "fta_policy": "scored -inf (rejected), retained",
            "pooled_eer": p["pooled"]["eer"], "pooled_auc": p["pooled"]["auc"],
            "tar_at_far_1e-3": p["pooled"]["tar_at_far_0.001"],
            "tar_at_far_1e-2": p["pooled"]["tar_at_far_0.01"],
            "fixed_app_threshold": {
                "similarity": fx["similarity_threshold"], "distance": fx["distance_threshold"],
                "accuracy_mean": fx["accuracy_mean"], "accuracy_std": fx["accuracy_std"],
                "far": fx["pooled"]["far"], "frr": fx["pooled"]["frr"],
                "confusion": fx["pooled"]["confusion"]},
            "fixed_library_default_tolerance_0.6": {
                k: p["fixed"]["face_recognition_default_tolerance_0.6"][k]
                for k in ("accuracy_mean", "accuracy_std")},
            "train_fold_calibrated_max_accuracy": {
                k: p["cv"]["max_accuracy"][k] for k in
                ("accuracy_mean", "accuracy_std", "far_mean", "frr_mean", "threshold_mean",
                 "threshold_std", "confusion_total")},
            "train_fold_calibrated_eer_threshold": {
                k: p["cv"]["eer"][k] for k in ("accuracy_mean", "accuracy_std", "far_mean", "frr_mean")},
            "sensitivity_detected_both_subset": f["sensitivity_detected_both_subset"],
            "sensitivity_largest_face_cv_accuracy_mean": f["sensitivity_largest_face"]["cv"]["max_accuracy"]["accuracy_mean"],
            "latency": f["latency"],
        }
    if st["stages"].get("keystroke_cmu", {}).get("status") == "ok":
        k = read_json(run / "keystroke" / "cmu_metrics.json")
        prim = k["primary"]
        R["keystroke_cmu"] = {
            "source": _src(run, "keystroke/cmu_metrics.json"),
            "raw_scores": _src(run, "keystroke/cmu_scores_all_features.csv.gz"),
            "partitions": _src(run, "keystroke/cmu_partitions.json"),
            "primary_seed": k["primary_seed"], "seeds": k["seeds"],
            "methods": {m: {"supervision": v["supervision"],
                            "eer_mean": v["eer"]["mean"], "eer_std": v["eer"]["std"],
                            "eer_median": v["eer"]["median"], "auc_mean": v["auc"]["mean"],
                            "pooled_global_threshold_eer": v["pooled_global"]["eer"],
                            "deployable": v.get("deployable"),
                            "app_fixed_threshold": v.get("app_fixed_threshold"),
                            "across_seed_mean_eer": k["seed_sensitivity"][m]["across_seeds"]}
                        for m, v in prim.items()},
            "paired_test": k["paired_test_rf_vs_scaled_manhattan_primary_seed"],
            "ablation": {g: {"n_features": v["n_features"],
                             "scaled_manhattan_mean_eer": v["scaled_manhattan"]["across_seeds"]["mean"],
                             "scaled_manhattan_sd_over_seeds": v["scaled_manhattan"]["across_seeds"]["std"],
                             "random_forest_mean_eer": v["random_forest"]["across_seeds"]["mean"],
                             "random_forest_sd_over_seeds": v["random_forest"]["across_seeds"]["std"]}
                         for g, v in k["ablation"].items()},
            "latency": k["latency"],
            "comparison_note": "random_forest_seen_impostors is a leakage-prone sensitivity condition and must not be presented as the RF result",
        }
    if st["stages"].get("pad_nuaa", {}).get("status") == "ok":
        p = read_json(run / "pad" / "nuaa_metrics.json")
        o = p["primary_official_split"]
        cv = p["sensitivity_subject_disjoint_cv"]
        R["static_photo_pad_nuaa"] = {
            "source": _src(run, "pad/nuaa_metrics.json"),
            "raw_scores": _src(run, "pad/nuaa_scores_official.csv"),
            "method": "multi-scale uniform LBP + RBF-SVM (research baseline; not deployed in the app)",
            "official_split": {kk: o[kk] for kk in ("apcer", "bpcer", "acer", "test_eer_oracle", "auc",
                                                    "n_bona_fide", "n_attack", "confusion")},
            "threshold_selection": o["threshold_selection"],
            "subject_disjoint_cv": {"acer_mean": cv["acer_across_seeds"]["mean"],
                                    "acer_sd_over_seeds": cv["acer_across_seeds"]["std"],
                                    "apcer_by_seed": cv["apcer_across_seeds"],
                                    "bpcer_by_seed": cv["bpcer_across_seeds"]},
            "latency": p["latency"],
        }
    if (run / "backend_tests" / "backend_test_results.json").exists():
        b = read_json(run / "backend_tests" / "backend_test_results.json")
        R["dynamic_challenge_response_regression"] = {
            "source": _src(run, "backend_tests/backend_test_results.json"),
            "scope": b["scope"],
            "files": {r["test_file"]: {"status": r["status"], "tests_ran": r["tests_ran"]}
                      for r in b["results"]},
            "total_tests_ran": sum((r["tests_ran"] or 0) for r in b["results"]),
        }
    if st["stages"].get("mouse_balabit", {}).get("status") == "ok":
        m = read_json(run / "mouse" / "mouse_metrics.json")
        R["mouse_balabit"] = {
            "source": _src(run, "mouse/mouse_metrics.json"),
            "raw_scores": _src(run, "mouse/mouse_scores_protocolA.csv.gz"),
            "partitions": _src(run, "mouse/mouse_partitions.json"),
            "primary_seed": m["primary_seed"], "seeds": m["seeds"],
            "methods": {k: {"supervision": v["supervision"], "eer_mean": v["eer"]["mean"], "eer_std": v["eer"]["std"],
                            "eer_median": v["eer"]["median"], "auc_mean": v["auc"]["mean"],
                            "pooled_global_threshold_eer": v["pooled_global"]["eer"],
                            "distinct_score_values": v["distinct_score_values"],
                            "deployable": v.get("deployable"),
                            "across_seed_mean_eer": m["seed_sensitivity"][k]["across_seeds"]}
                        for k, v in m["primary"].items()},
            "paired_test": m["paired_test_rf_vs_scaled_manhattan"],
            "app_deployed_unit_analysis": m["app_deployed_unit_analysis"],
            "official_public_label_protocol": m["official_public_label_protocol"],
            "latency": m["latency"],
            "comparison_note": "app_unit_consistent is a hypothetical fix and random_forest_seen_impostors leaks impostor identities; neither is a deployed or fair result",
        }
    if st["stages"].get("dynamic_pad", {}).get("status") == "ok":
        d = read_json(run / "dynamic_pad" / "dynamic_pad_metrics.json")
        R["dynamic_challenge_response_attacks"] = {
            "source": _src(run, "dynamic_pad/dynamic_pad_metrics.json"),
            "raw_scores": _src(run, "dynamic_pad/dynamic_pad_attempts.csv"),
            "n_attempts": d["n_attempts"], "bona_fide_attempts": d["bona_fide_attempts"],
            "bona_fide_note": d["bona_fide_note"], "by_mode_species": d["by_mode_species"],
            "client_delay_s": d["client_delay_s"], "client_max_frames": d["client_max_frames"],
        }
    if st["stages"].get("server_latency", {}).get("status") == "ok":
        e = read_json(run / "server_latency" / "server_latency_metrics.json")
        R["server_latency_local"] = {
            "source": _src(run, "server_latency/server_latency_metrics.json"),
            "raw_scores": _src(run, "server_latency/server_latency_requests.csv"),
            "endpoints": e["endpoints"],
            "scope": "automated local HTTP round trip to the real Flask app; DB mocked; no browser/camera",
        }
    if (run / "figures" / "figures_manifest.json").exists():
        out["figures"] = _src(run, "figures/figures_manifest.json")
    out["dataset_manifest"] = _src(run, "manifests/dataset_manifest.json")
    write_json(run / "manuscript_metrics.json", out)
    return out
