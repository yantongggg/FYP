"""Experiment F: LFW View 2 face verification with the application's pipeline.

The embedding/detection calls replicate backend/ml_models/face_verification.py
exactly (HOG detector, upsample=1, first detected face, num_jitters=1,
similarity = 1 - Euclidean distance).  Nothing in the application is imported
or modified; the equivalence is asserted by tests/test_app_equivalence.py.
"""
from __future__ import annotations

import csv
import time
from multiprocessing import get_context
from pathlib import Path

import numpy as np

from . import metrics as M
from .datasets import LFW_IMG, lfw_pairs
from .provenance import write_json

_FR = None


def _fr():
    global _FR
    if _FR is None:
        import warnings
        warnings.filterwarnings("ignore", category=UserWarning)
        import face_recognition
        _FR = face_recognition
    return _FR


def load_rgb(path):
    """Decode like the app: cv2.imdecode (BGR) -> cv2.cvtColor to RGB."""
    import cv2
    buf = np.frombuffer(Path(path).read_bytes(), np.uint8)
    bgr = cv2.imdecode(buf, cv2.IMREAD_COLOR)
    if bgr is None:
        return None
    return cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB)


def encode_image(rel):
    """Return dict with app-faithful (first face) and largest-face encodings."""
    fr = _fr()
    rgb = load_rgb(LFW_IMG / rel)
    out = {"image": rel, "n_faces": 0, "status": "ok", "detect_ms": None,
           "encode_ms": None, "enc_first": None, "enc_largest": None}
    if rgb is None:
        out["status"] = "decode_failed"
        return out
    t0 = time.perf_counter()
    locs = fr.face_locations(rgb, number_of_times_to_upsample=1, model="hog")
    t1 = time.perf_counter()
    out["detect_ms"] = (t1 - t0) * 1000
    out["n_faces"] = len(locs)
    if not locs:
        out["status"] = "no_face"
        return out
    t2 = time.perf_counter()
    enc = fr.face_encodings(rgb, [locs[0]], num_jitters=1)
    t3 = time.perf_counter()
    out["encode_ms"] = (t3 - t2) * 1000
    if not enc:
        out["status"] = "encode_failed"
        return out
    out["enc_first"] = enc[0].astype(np.float64)
    if len(locs) > 1:
        areas = [(b - t) * (r - l) for (t, r, b, l) in locs]
        big = locs[int(np.argmax(areas))]
        if big == locs[0]:
            out["enc_largest"] = out["enc_first"]
        else:
            e2 = fr.face_encodings(rgb, [big], num_jitters=1)
            out["enc_largest"] = e2[0].astype(np.float64) if e2 else None
    else:
        out["enc_largest"] = out["enc_first"]
    return out


def compute_embeddings(images, cache_dir, workers, log):
    cache_dir = Path(cache_dir)
    cache_dir.mkdir(parents=True, exist_ok=True)
    cache = cache_dir / "lfw_view2_embeddings.npz"
    if cache.exists():
        z = np.load(cache, allow_pickle=True)
        recs = list(z["records"])
        if [r["image"] for r in recs] == list(images):
            log.info("loaded %d cached embeddings from %s", len(recs), cache)
            return recs
    log.info("encoding %d LFW images with %d workers", len(images), workers)
    t0 = time.time()
    ctx = get_context("spawn")
    with ctx.Pool(workers) as pool:
        recs = []
        for i, r in enumerate(pool.imap(encode_image, images, chunksize=16)):
            recs.append(r)
            if (i + 1) % 1000 == 0:
                log.info("  %d/%d encoded (%.0fs)", i + 1, len(images), time.time() - t0)
    np.savez_compressed(cache, records=np.array(recs, dtype=object))
    log.info("encoding finished in %.1fs", time.time() - t0)
    return recs


def measure_latency(images, n, seed, log):
    """Single-process, warm-model latency on a fixed random subset."""
    rng = np.random.default_rng(seed)
    pick = rng.choice(len(images), size=min(n, len(images)), replace=False)
    encode_image(images[pick[0]])  # warm-up, excluded
    rows = []
    for i in pick:
        t0 = time.perf_counter()
        r = encode_image(images[i])
        total = (time.perf_counter() - t0) * 1000
        rows.append({"image": r["image"], "status": r["status"], "detect_ms": r["detect_ms"],
                     "encode_ms": r["encode_ms"], "total_ms": total})
    # matching cost: one distance computation as in the app
    fr = _fr()
    a, b = np.random.default_rng(seed).normal(size=(2, 128))
    t0 = time.perf_counter()
    for _ in range(10000):
        fr.face_distance([a], b)
    match_us = (time.perf_counter() - t0) / 10000 * 1e6
    log.info("latency measured on %d images", len(rows))
    return rows, match_us


def _pair_scores(pairs, enc):
    sim = np.full(len(pairs), -np.inf)
    dist = np.full(len(pairs), np.nan)
    fta = np.zeros(len(pairs), dtype=bool)
    for k, p in enumerate(pairs):
        e1, e2 = enc.get(p["img1"]), enc.get(p["img2"])
        if e1 is None or e2 is None:
            fta[k] = True
            continue
        d = float(np.linalg.norm(e1 - e2))
        dist[k] = d
        sim[k] = 1.0 - d
    return sim, dist, fta


def cv_thresholds(scores, labels, folds, rule="max_accuracy"):
    """For each fold f, select a threshold using ONLY the other folds."""
    thr = {}
    for f in sorted(set(folds.tolist())):
        tr = folds != f
        if rule == "max_accuracy":
            thr[f] = M.threshold_max_accuracy(scores[tr], labels[tr])
        elif rule == "eer":
            thr[f] = M.eer_threshold(scores[tr], labels[tr])
        else:
            raise ValueError(rule)
    return thr


def evaluate(scores, labels, folds, cfg):
    res = {"pooled": M.summarize_verification(scores, labels)}
    fixed = {}
    for name, t in cfg["fixed_thresholds"].items():
        per_fold = []
        for f in range(10):
            m = folds == f
            far, frr = M.far_frr_at(scores[m], labels[m], t)
            per_fold.append({"fold": f, "far": far, "frr": frr, "accuracy": 1 - (far + frr) / 2})
        pooled = M.summarize_verification(scores, labels, threshold=t)
        fixed[name] = {
            "similarity_threshold": t, "distance_threshold": 1 - t, "pooled": pooled,
            "per_fold": per_fold,
            "accuracy_mean": float(np.mean([p["accuracy"] for p in per_fold])),
            "accuracy_std": float(np.std([p["accuracy"] for p in per_fold], ddof=1)),
        }
    res["fixed"] = fixed
    cv = {}
    for rule in ("max_accuracy", "eer"):
        thr = cv_thresholds(scores, labels, folds, rule)
        per_fold, pred = [], np.zeros(len(scores), dtype=int)
        for f, t in thr.items():
            m = folds == f
            far, frr = M.far_frr_at(scores[m], labels[m], t)
            c = M.confusion(scores[m], labels[m], t)
            pred[m] = (scores[m] >= t).astype(int)
            per_fold.append({"fold": int(f), "threshold": t, "far": far, "frr": frr,
                             "accuracy": (c["tp"] + c["tn"]) / m.sum(), "confusion": c})
        accs = [p["accuracy"] for p in per_fold]
        cv[rule] = {
            "per_fold": per_fold,
            "accuracy_mean": float(np.mean(accs)), "accuracy_std": float(np.std(accs, ddof=1)),
            "accuracy_sem": float(np.std(accs, ddof=1) / np.sqrt(len(accs))),
            "far_mean": float(np.mean([p["far"] for p in per_fold])),
            "frr_mean": float(np.mean([p["frr"] for p in per_fold])),
            "threshold_mean": float(np.mean(list(thr.values()))),
            "threshold_std": float(np.std(list(thr.values()), ddof=1)),
            "confusion_total": {k: int(sum(p["confusion"][k] for p in per_fold))
                                for k in ("tp", "fn", "fp", "tn")},
        }
        cv[rule]["_pred"] = pred
        cv[rule]["_thr_by_fold"] = thr
    res["cv"] = cv
    return res


def run(cfg, outdir, cache_dir, workers, seed, log):
    outdir = Path(outdir)
    pairs = lfw_pairs()
    images = sorted({p["img1"] for p in pairs} | {p["img2"] for p in pairs})
    recs = compute_embeddings(images, cache_dir, workers, log)
    by_img = {r["image"]: r for r in recs}
    status_counts = {}
    for r in recs:
        status_counts[r["status"]] = status_counts.get(r["status"], 0) + 1
    labels = np.array([p["label"] for p in pairs])
    folds = np.array([p["fold"] for p in pairs])

    variants = {}
    for var, key in (("app_first_face", "enc_first"), ("largest_face", "enc_largest")):
        enc = {k: r[key] for k, r in by_img.items()}
        sim, dist, fta = _pair_scores(pairs, enc)
        variants[var] = (sim, dist, fta)

    sim, dist, fta = variants["app_first_face"]
    primary = evaluate(sim, labels, folds, cfg)
    ok = ~fta
    detected_subset = {
        "n_pairs": int(ok.sum()), "n_excluded_fta": int(fta.sum()),
        "excluded_genuine": int((fta & (labels == 1)).sum()),
        "excluded_impostor": int((fta & (labels == 0)).sum()),
        "pooled": M.summarize_verification(sim[ok], labels[ok],
                                           threshold=cfg["fixed_thresholds"]["app_login_similarity_0.55"]),
    }
    largest = evaluate(variants["largest_face"][0], labels, folds, cfg)

    # raw per-pair output
    fixed_t = cfg["fixed_thresholds"]["app_login_similarity_0.55"]
    cvp = primary["cv"]["max_accuracy"]
    with open(outdir / "lfw_pair_scores.csv", "w", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["pair_id", "fold", "label", "img1", "img2", "img1_status", "img2_status",
                    "distance", "similarity", "fta", "pred_fixed_0.55", "cv_threshold",
                    "pred_cv", "similarity_largest_face"])
        for k, p in enumerate(pairs):
            w.writerow([p["pair_id"], p["fold"], p["label"], p["img1"], p["img2"],
                        by_img[p["img1"]]["status"], by_img[p["img2"]]["status"],
                        "" if np.isnan(dist[k]) else f"{dist[k]:.8f}",
                        f"{sim[k]:.8f}" if np.isfinite(sim[k]) else "-inf",
                        int(fta[k]), int(sim[k] >= fixed_t),
                        f"{cvp['_thr_by_fold'][p['fold']]:.8f}", int(cvp["_pred"][k]),
                        f"{variants['largest_face'][0][k]:.8f}" if np.isfinite(variants['largest_face'][0][k]) else "-inf"])
    with open(outdir / "lfw_image_status.csv", "w", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["image", "status", "n_faces", "detect_ms_batch", "encode_ms_batch"])
        for r in recs:
            w.writerow([r["image"], r["status"], r["n_faces"],
                        "" if r["detect_ms"] is None else f"{r['detect_ms']:.3f}",
                        "" if r["encode_ms"] is None else f"{r['encode_ms']:.3f}"])

    lat_rows, match_us = measure_latency(images, cfg["latency_images"], seed, log)
    with open(outdir / "lfw_latency.csv", "w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=list(lat_rows[0].keys()))
        w.writeheader()
        w.writerows(lat_rows)

    def strip(d):
        if isinstance(d, dict):
            return {k: strip(v) for k, v in d.items() if not k.startswith("_")}
        if isinstance(d, list):
            return [strip(v) for v in d]
        return d

    tot = [r["total_ms"] for r in lat_rows if r["status"] == "ok"]
    result = {
        "experiment": "F_lfw_view2_face_verification",
        "n_pairs": len(pairs), "n_images": len(images),
        "image_status_counts": status_counts,
        "multi_face_images": int(sum(1 for r in recs if r["n_faces"] > 1)),
        "fta_pairs": int(fta.sum()),
        "fta_pairs_genuine": int((fta & (labels == 1)).sum()),
        "fta_pairs_impostor": int((fta & (labels == 0)).sum()),
        "primary_app_first_face": strip(primary),
        "sensitivity_detected_both_subset": detected_subset,
        "sensitivity_largest_face": strip({"pooled": largest["pooled"], "cv": largest["cv"],
                                           "fixed_app": largest["fixed"]["app_login_similarity_0.55"]}),
        "latency": {
            "n_images": len(lat_rows), "n_ok": len(tot),
            "enrol_or_probe_ms_median": float(np.median(tot)),
            "enrol_or_probe_ms_p95": float(np.percentile(tot, 95)),
            "detect_ms_median": float(np.median([r["detect_ms"] for r in lat_rows])),
            "encode_ms_median": float(np.median([r["encode_ms"] for r in lat_rows if r["encode_ms"] is not None])),
            "match_us_per_comparison": match_us,
            "note": "single process, warm model, CPU only, image already in memory as JPEG bytes on disk; excludes network/base64",
        },
    }
    write_json(outdir / "lfw_metrics.json", result)
    return result
