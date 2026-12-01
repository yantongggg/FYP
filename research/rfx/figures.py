"""Manuscript figures, generated ONLY from files recorded in a run directory.

Every figure reads the raw score CSVs / metric JSONs written by the experiment
modules; nothing is recomputed from data or typed in by hand.  Each figure is
written as PNG (600 dpi) and SVG, and listed in figures_manifest.json with the
SHA-256 of the source files it was drawn from.
"""
from __future__ import annotations

import csv
import gzip
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402
from scipy.stats import norm  # noqa: E402

from . import metrics as M  # noqa: E402
from .provenance import read_json, sha256_file, write_json  # noqa: E402

# reference categorical palette (fixed order, validated) - light mode for print
C = ["#2a78d6", "#eb6834", "#1baf7a", "#eda100", "#e87ba4", "#008300", "#6250d6", "#e34948"]
INK, INK2, GRID = "#0b0b0b", "#52514e", "#d9d8d4"
GEN, IMP = C[0], C[1]
METHOD_COLOR = {"scaled_manhattan": C[0], "random_forest": C[1], "app_derived": C[2],
                "random_forest_seen_impostors": C[3], "app_derived_single": C[4]}
METHOD_LABEL = {"scaled_manhattan": "Scaled Manhattan (genuine-only)",
                "random_forest": "Random Forest (supervised)",
                "app_derived": "App keystroke similarity (genuine-only)",
                "app_derived_single": "App similarity, 1-sample template",
                "random_forest_seen_impostors": "RF, impostor subjects seen (sensitivity)"}

plt.rcParams.update({
    "font.family": "DejaVu Sans", "font.size": 9, "axes.titlesize": 10,
    "axes.labelsize": 9, "legend.fontsize": 8, "axes.edgecolor": INK2,
    "axes.labelcolor": INK, "xtick.color": INK2, "ytick.color": INK2,
    "axes.grid": True, "grid.color": GRID, "grid.linewidth": 0.6,
    "axes.spines.top": False, "axes.spines.right": False, "lines.linewidth": 2,
    "svg.fonttype": "none", "savefig.bbox": "tight", "figure.dpi": 100,
})


class FigureWriter:
    def __init__(self, run_dir):
        self.run = Path(run_dir)
        self.out = self.run / "figures"
        self.out.mkdir(parents=True, exist_ok=True)
        self.manifest = []

    def save(self, fig, name, sources, caption):
        files = {}
        for ext, kw in (("png", {"dpi": 600}), ("svg", {})):
            p = self.out / f"{name}.{ext}"
            fig.savefig(p, **kw)
            files[ext] = p.name
        plt.close(fig)
        self.manifest.append({
            "figure": name, "files": files, "caption": caption,
            "sources": {str(Path(s).relative_to(self.run)): sha256_file(s) for s in sources},
        })

    def finish(self):
        write_json(self.out / "figures_manifest.json", self.manifest)


# ------------------------------------------------------------------ helpers
def _probit_axes(ax, lo=1e-4, hi=0.6):
    ticks = [0.0001, 0.001, 0.01, 0.05, 0.2, 0.5]
    ticks = [t for t in ticks if lo <= t <= hi]
    ax.set_xticks(norm.ppf(ticks))
    ax.set_xticklabels([f"{t*100:g}%" for t in ticks])
    ax.set_yticks(norm.ppf(ticks))
    ax.set_yticklabels([f"{t*100:g}%" for t in ticks])
    ax.set_xlim(norm.ppf(lo), norm.ppf(hi))
    ax.set_ylim(norm.ppf(lo), norm.ppf(hi))


def _det(ax, scores, labels, color, label, lo=1e-4):
    _, far, frr = M.error_curves(scores, labels)
    far = np.clip(far, lo, 1 - 1e-9)
    frr = np.clip(frr, lo, 1 - 1e-9)
    ax.plot(norm.ppf(far), norm.ppf(frr), color=color, label=label)


def _roc(ax, scores, labels, color, label):
    _, far, frr = M.error_curves(scores, labels)
    ax.plot(far, 1 - frr, color=color, label=label)


def _confusion(ax, c, title, pos="Genuine", neg="Impostor"):
    mat = np.array([[c["tp"], c["fn"]], [c["fp"], c["tn"]]])
    rates = mat / mat.sum(1, keepdims=True)
    ax.imshow(rates, cmap="Blues", vmin=0, vmax=1)
    ax.grid(False)
    for i in range(2):
        for j in range(2):
            ax.text(j, i, f"{mat[i, j]}\n({rates[i, j]*100:.2f}%)", ha="center", va="center",
                    color="white" if rates[i, j] > 0.6 else INK, fontsize=9)
    ax.set_xticks([0, 1], [f"Pred. {pos.lower()}", f"Pred. {neg.lower()}"])
    ax.set_yticks([0, 1], [f"True {pos.lower()}", f"True {neg.lower()}"])
    ax.set_title(title)


def _hist(ax, gen, imp, gl="Genuine", il="Impostor", bins=60, central=None):
    """central=q draws only the central q-fraction range (counts of clipped
    samples are returned so the caption can state them)."""
    allv = np.concatenate([gen, imp])
    allv = allv[np.isfinite(allv)]
    lo, hi = allv.min(), allv.max()
    if central is not None:
        lo, hi = np.quantile(allv, [(1 - central) / 2, 1 - (1 - central) / 2])
    b = np.linspace(lo, hi, bins)
    ax.hist(gen[np.isfinite(gen)], bins=b, density=True, alpha=0.55, color=GEN, label=gl)
    ax.hist(imp[np.isfinite(imp)], bins=b, density=True, alpha=0.55, color=IMP, label=il)
    return int(np.sum((allv < lo) | (allv > hi)))


# ------------------------------------------------------------------ face
def face_figures(fw):
    src = fw.run / "face" / "lfw_pair_scores.csv"
    mjs = fw.run / "face" / "lfw_metrics.json"
    rows = list(csv.DictReader(open(src)))
    s = np.array([float(r["similarity"]) for r in rows])
    y = np.array([int(r["label"]) for r in rows])
    folds = np.array([int(r["fold"]) for r in rows])
    met = read_json(mjs)
    prim = met["primary_app_first_face"]
    t_app = prim["fixed"]["app_login_similarity_0.55"]["similarity_threshold"]
    t_cv = prim["cv"]["max_accuracy"]["threshold_mean"]

    fig, ax = plt.subplots(figsize=(3.4, 3.2))
    _roc(ax, s, y, C[0], f"dlib 128-D (AUC={prim['pooled']['auc']:.4f})")
    far, frr = M.far_frr_at(s, y, t_app)
    ax.plot([far], [1 - frr], "o", ms=7, color=C[1], mec="white", mew=1.5,
            label=f"App threshold sim≥{t_app}")
    ax.set_xscale("log")
    ax.set_xlim(1e-3, 1)
    ax.set_xlabel("False accept rate")
    ax.set_ylabel("True accept rate")
    ax.set_title("LFW View 2 ROC (6000 pairs)")
    ax.legend(loc="lower right")
    fw.save(fig, "face_lfw_roc", [src, mjs], "ROC of LFW View 2 pooled over 10 folds; FTA pairs scored -inf.")

    fig, ax = plt.subplots(figsize=(3.4, 3.2))
    _det(ax, s, y, C[0], "dlib 128-D", lo=1e-3)
    _probit_axes(ax, 1e-3, 0.6)
    ax.plot(norm.ppf([1e-3, 0.6]), norm.ppf([1e-3, 0.6]), color=GRID, lw=1, ls="--")
    e = prim["pooled"]["eer"]
    ax.plot(norm.ppf(e), norm.ppf(e), "o", color=C[1], ms=7, mec="white", mew=1.5,
            label=f"EER={e*100:.2f}%")
    ax.set_xlabel("False accept rate")
    ax.set_ylabel("False reject rate")
    ax.set_title("LFW View 2 DET")
    ax.legend(loc="upper right")
    fw.save(fig, "face_lfw_det", [src, mjs], "DET curve (probit axes) of LFW View 2.")

    fig, ax = plt.subplots(figsize=(5.0, 3.0))
    thr, far_c, frr_c = M.error_curves(s, y)
    m = np.isfinite(thr)
    ax.plot(thr[m], far_c[m], color=IMP, label="FAR")
    ax.plot(thr[m], frr_c[m], color=GEN, label="FRR")
    ax.axvline(t_app, color=INK2, ls="--", lw=1)
    ax.text(t_app + 0.01, 0.15, f"app {t_app}", color=INK2, va="center", ha="left", fontsize=8)
    ax.axvline(t_cv, color=INK2, ls=":", lw=1)
    ax.text(t_cv - 0.01, 0.75, f"CV mean {t_cv:.3f}", color=INK2, va="center", ha="right", fontsize=8)
    ax.set_xlim(0, 1)
    ax.set_xlabel("Similarity threshold (1 − distance)")
    ax.set_ylabel("Error rate")
    ax.set_title("LFW FAR / FRR vs threshold")
    ax.legend(loc="center right")
    fw.save(fig, "face_lfw_far_frr", [src, mjs], "FAR and FRR versus similarity threshold.")

    fig, ax = plt.subplots(figsize=(5.0, 3.0))
    _hist(ax, s[y == 1], s[y == 0], "Genuine pairs", "Impostor pairs")
    ax.axvline(t_app, color=INK2, ls="--", lw=1)
    ax.set_xlabel("Similarity (1 − Euclidean distance)")
    ax.set_ylabel("Density")
    n_fta = int(np.sum(~np.isfinite(s)))
    ax.set_title(f"LFW score distributions ({n_fta} FTA pairs not drawn, scored −∞)")
    ax.legend()
    fw.save(fig, "face_lfw_score_distribution", [src, mjs], "Genuine and impostor similarity distributions.")

    fig, axes = plt.subplots(1, 2, figsize=(6.6, 3.0))
    _confusion(axes[0], prim["fixed"]["app_login_similarity_0.55"]["pooled"]["confusion"],
               f"Fixed app threshold ({t_app})")
    _confusion(axes[1], prim["cv"]["max_accuracy"]["confusion_total"], "Train-fold-calibrated (10-fold)")
    fig.tight_layout()
    fw.save(fig, "face_lfw_confusion", [src, mjs], "Confusion matrices for fixed and train-fold-calibrated thresholds.")

    fig, ax = plt.subplots(figsize=(4.2, 3.0))
    data = [[p["accuracy"] for p in prim["fixed"]["app_login_similarity_0.55"]["per_fold"]],
            [p["accuracy"] for p in prim["cv"]["max_accuracy"]["per_fold"]],
            [p["accuracy"] for p in prim["cv"]["eer"]["per_fold"]]]
    ax.boxplot(data, widths=0.5, medianprops={"color": C[1]})
    for i, d in enumerate(data):
        ax.plot(np.full(len(d), i + 1) + np.linspace(-0.12, 0.12, len(d)), d, "o", ms=4, color=C[0], alpha=0.8)
    ax.set_xticks([1, 2, 3], ["Fixed 0.55", "CV max-acc.", "CV EER-thr."])
    ax.set_ylabel("Per-fold accuracy")
    ax.set_title("LFW per-fold accuracy (10 folds)")
    fw.save(fig, "face_lfw_fold_boxplot", [src, mjs], "Per-fold accuracy distribution.")


# ------------------------------------------------------------------ keystroke
def _read_cmu_scores(path, seed):
    out = {}
    with gzip.open(path, "rt") as fh:
        for r in csv.DictReader(fh):
            if int(r["seed"]) != seed:
                continue
            d = out.setdefault(r["method"], {"s": [], "y": [], "subj": [], "dep": [], "dthr": []})
            d["s"].append(float(r["score"]))
            d["y"].append(int(r["label"]))
            d["subj"].append(r["subject"])
            d["dep"].append(float(r["deployable_score"]) if r["deployable_score"] else np.nan)
            d["dthr"].append(float(r["deployable_threshold"]) if r["deployable_threshold"] else np.nan)
    return {k: {kk: np.array(vv) for kk, vv in v.items()} for k, v in out.items()}


def keystroke_figures(fw):
    src = fw.run / "keystroke" / "cmu_scores_all_features.csv.gz"
    mjs = fw.run / "keystroke" / "cmu_metrics.json"
    met = read_json(mjs)
    seed = met["primary_seed"]
    sc = _read_cmu_scores(src, seed)
    main_methods = ["scaled_manhattan", "random_forest", "app_derived"]

    # per-subject (threshold-free) ROC averaged is ill-defined; show pooled global-threshold ROC
    fig, ax = plt.subplots(figsize=(3.6, 3.3))
    for m in main_methods + ["random_forest_seen_impostors"]:
        d = sc[m]
        _roc(ax, d["s"], d["y"], METHOD_COLOR[m], METHOD_LABEL[m])
    ax.set_xscale("log")
    ax.set_xlim(1e-3, 1)
    ax.set_xlabel("False accept rate")
    ax.set_ylabel("True accept rate")
    ax.set_title("CMU keystroke ROC (pooled, global thr.)")
    ax.legend(loc="upper left", fontsize=6.5)
    fw.save(fig, "keystroke_cmu_roc", [src, mjs],
            "ROC from scores pooled over 51 subjects (single global threshold), primary seed.")

    fig, ax = plt.subplots(figsize=(3.6, 3.3))
    for m in main_methods:
        _det(ax, sc[m]["s"], sc[m]["y"], METHOD_COLOR[m], METHOD_LABEL[m], lo=1e-3)
    _probit_axes(ax, 1e-3, 0.6)
    ax.set_xlabel("False accept rate")
    ax.set_ylabel("False reject rate")
    ax.set_title("CMU keystroke DET (pooled)")
    ax.legend(loc="lower left", fontsize=6.5)
    fw.save(fig, "keystroke_cmu_det", [src, mjs], "DET from pooled scores, primary seed.")

    # per-subject EER boxplot
    fig, ax = plt.subplots(figsize=(5.2, 3.2))
    order = main_methods + ["app_derived_single", "random_forest_seen_impostors"]
    data = [list(met["primary"][m]["eer_per_subject"].values()) for m in order]
    bp = ax.boxplot(data, widths=0.55, patch_artist=True, medianprops={"color": INK})
    for patch, m in zip(bp["boxes"], order):
        patch.set_facecolor(METHOD_COLOR[m])
        patch.set_alpha(0.6)
    ax.set_xticks(range(1, len(order) + 1),
                  ["Scaled\nManhattan", "Random\nForest", "App\nsimilarity", "App sim.\n1-sample", "RF seen\nimpostors*"],
                  fontsize=7.5)
    ax.set_ylabel("Per-subject EER")
    ax.set_title("CMU per-subject EER (n=51, primary seed)")
    ax.text(0.01, 0.98, "*sensitivity condition, not a fair comparison", transform=ax.transAxes,
            ha="left", va="top", fontsize=7, color=INK2)
    fw.save(fig, "keystroke_cmu_eer_boxplot", [mjs], "Distribution of per-subject EER by method.")

    # seed sensitivity
    fig, ax = plt.subplots(figsize=(4.6, 3.0))
    for i, m in enumerate(main_methods + ["random_forest_seen_impostors"]):
        vals = list(met["seed_sensitivity"][m]["mean_eer_by_seed"].values())
        ax.plot(np.full(len(vals), i) + np.linspace(-0.15, 0.15, len(vals)), vals, "o",
                color=METHOD_COLOR[m], ms=5)
        ax.hlines(np.mean(vals), i - 0.25, i + 0.25, color=INK, lw=1.5)
    ax.set_xticks(range(4), ["Scaled\nManhattan", "Random\nForest", "App\nsimilarity", "RF seen\nimpostors*"])
    ax.set_ylabel("Mean EER over 51 subjects")
    ax.set_title(f"Repeated-seed sensitivity ({len(vals)} seeds)")
    fw.save(fig, "keystroke_cmu_seed_sensitivity", [mjs],
            "Mean per-subject EER for each seed (points) and the across-seed mean (bar).")

    # ablation
    order = ["H", "DD", "UD", "H+DD", "H+UD", "DD+UD", "H+DD+UD"]
    groups = [g for g in order if g in met["ablation"]] + [g for g in met["ablation"] if g not in order]
    fig, ax = plt.subplots(figsize=(5.6, 3.0))
    w = 0.38
    x = np.arange(len(groups))
    for k, m in enumerate(("scaled_manhattan", "random_forest")):
        mean = [met["ablation"][g][m]["across_seeds"]["mean"] for g in groups]
        std = [met["ablation"][g][m]["across_seeds"]["std"] for g in groups]
        ax.bar(x + (k - 0.5) * w, mean, w * 0.92, yerr=std, color=METHOD_COLOR[m],
               label=METHOD_LABEL[m], capsize=2, error_kw={"lw": 1, "ecolor": INK2})
    ax.set_xticks(x, [f"{g}\n({met['ablation'][g]['n_features']})" for g in groups], fontsize=7.5)
    ax.set_ylabel("Mean EER (± SD over seeds)")
    ax.set_title("Timing-feature ablation (H=hold, DD=down-down, UD=up-down)")
    ax.set_ylim(0, max(met["ablation"][g][m]["across_seeds"]["mean"] for g in groups
                       for m in ("scaled_manhattan", "random_forest")) * 1.35)
    ax.legend(fontsize=7, loc="upper center", ncol=2)
    fw.save(fig, "keystroke_cmu_ablation", [mjs], "Feature-group ablation, mean over 51 subjects, SD over seeds.")

    # score distributions
    fig, axes = plt.subplots(1, 3, figsize=(9.0, 2.8))
    for ax, m in zip(axes, main_methods):
        d = sc[m]
        n_out = _hist(ax, d["s"][d["y"] == 1], d["s"][d["y"] == 0], central=0.99)
        ax.set_title(f"{METHOD_LABEL[m]}\n(central 99% of scores; {n_out} outside view)", fontsize=8)
        ax.set_xlabel("Score (higher = genuine)")
    axes[0].set_ylabel("Density")
    axes[0].legend(fontsize=7)
    fig.tight_layout()
    fw.save(fig, "keystroke_cmu_score_distribution", [src, mjs], "Pooled score distributions, primary seed.")

    # FAR/FRR for app similarity with fixed 0.5
    d = sc["app_derived"]
    fig, ax = plt.subplots(figsize=(4.6, 3.0))
    thr, far_c, frr_c = M.error_curves(d["s"], d["y"])
    m = np.isfinite(thr)
    ax.plot(thr[m], far_c[m], color=IMP, label="FAR")
    ax.plot(thr[m], frr_c[m], color=GEN, label="FRR")
    ax.axvline(0.5, color=INK2, ls="--", lw=1)
    ax.text(0.505, 0.8, "app threshold 0.5", color=INK2, va="center", ha="left", fontsize=8)
    ax.set_xlabel("App keystroke similarity threshold")
    ax.set_ylabel("Error rate")
    ax.set_title("App keystroke similarity: FAR/FRR (pooled)")
    ax.legend(loc="center left", bbox_to_anchor=(0.1, 0.45))
    fw.save(fig, "keystroke_cmu_app_far_frr", [src, mjs], "FAR/FRR of the deployed keystroke similarity.")

    fig, axes = plt.subplots(1, 3, figsize=(9.6, 3.0))
    _confusion(axes[0], met["primary"]["scaled_manhattan"]["deployable"]["confusion_total"],
               "Scaled Manhattan\n(validation thr., FRR target 5%)")
    _confusion(axes[1], met["primary"]["random_forest"]["deployable"]["confusion_total"],
               "Random Forest\n(validation EER thr.)")
    _confusion(axes[2], met["primary"]["app_derived"]["app_fixed_threshold"]["confusion_total"],
               "App similarity\n(fixed 0.5)")
    fig.tight_layout()
    fw.save(fig, "keystroke_cmu_confusion", [mjs], "Pooled confusion matrices at non-oracle thresholds.")


# ------------------------------------------------------------------ PAD
def pad_figures(fw):
    src = fw.run / "pad" / "nuaa_scores_official.csv"
    srcv = fw.run / "pad" / "nuaa_scores_subject_disjoint_cv.csv"
    mjs = fw.run / "pad" / "nuaa_metrics.json"
    met = read_json(mjs)
    rows = [r for r in csv.DictReader(open(src)) if r["role"] == "test"]
    s = np.array([float(r["score"]) for r in rows])
    y = np.array([int(r["label"]) for r in rows])
    thr = float(rows[0]["threshold"])
    prim = met["primary_official_split"]

    fig, ax = plt.subplots(figsize=(5.0, 3.0))
    t, apcer, bpcer = M.error_curves(s, y)
    m = np.isfinite(t)
    ax.plot(t[m], apcer[m], color=IMP, label="APCER")
    ax.plot(t[m], bpcer[m], color=GEN, label="BPCER")
    ax.axvline(thr, color=INK2, ls="--", lw=1)
    ax.text(thr, 0.95, " dev-EER threshold", color=INK2, va="top", fontsize=8)
    ax.set_xlabel("SVM decision threshold (bona fide ≥ t)")
    ax.set_ylabel("Error rate")
    ax.set_title("NUAA official test: APCER / BPCER vs threshold")
    ax.legend(loc="center right")
    fw.save(fig, "pad_nuaa_apcer_bpcer", [src, mjs], "APCER/BPCER on the official test set with the dev-selected threshold.")

    fig, ax = plt.subplots(figsize=(3.4, 3.2))
    _det(ax, s, y, C[0], "LBP+SVM (official test)", lo=1e-3)
    sv = list(csv.DictReader(open(srcv)))
    for k, seed in enumerate(sorted({r["seed"] for r in sv})):
        ss = np.array([float(r["score"]) for r in sv if r["seed"] == seed])
        yy = np.array([int(r["label"]) for r in sv if r["seed"] == seed])
        _det(ax, ss, yy, C[2 + k], f"subject-disjoint CV, seed {seed}", lo=1e-3)
    _probit_axes(ax, 1e-3, 0.6)
    ax.plot([norm.ppf(prim["apcer"])], [norm.ppf(max(prim["bpcer"], 1e-3))], "o", color=C[1], ms=7,
            mec="white", mew=1.5, label="dev threshold")
    ax.set_xlabel("APCER")
    ax.set_ylabel("BPCER")
    ax.set_title("NUAA PAD DET")
    ax.legend(fontsize=6.5, loc="lower left")
    fw.save(fig, "pad_nuaa_det", [src, srcv, mjs], "DET of the static PAD baseline (official split and subject-disjoint CV pooled within seed).")

    fig, ax = plt.subplots(figsize=(5.0, 3.0))
    _hist(ax, s[y == 1], s[y == 0], "Bona fide (client)", "Attack (printed photo)")
    ax.axvline(thr, color=INK2, ls="--", lw=1)
    ax.set_xlabel("SVM decision score")
    ax.set_ylabel("Density")
    ax.set_title("NUAA official test score distributions")
    ax.legend()
    fw.save(fig, "pad_nuaa_score_distribution", [src, mjs], "Score distributions on the official test set.")

    fig, ax = plt.subplots(figsize=(3.4, 3.0))
    _confusion(ax, prim["confusion"], "NUAA official test\n(dev-EER threshold)", "Bona fide", "Attack")
    fw.save(fig, "pad_nuaa_confusion", [src, mjs], "Confusion matrix on the official test set.")

    cv = met["sensitivity_subject_disjoint_cv"]
    fig, ax = plt.subplots(figsize=(4.6, 3.0))
    vals = {"APCER": [], "BPCER": []}
    for run in cv["runs"]:
        for f in run["folds"]:
            if "apcer" in f:
                vals["APCER"].append(f["apcer"])
            if "bpcer" in f:
                vals["BPCER"].append(f["bpcer"])
    ax.boxplot([vals["APCER"], vals["BPCER"]], widths=0.5, medianprops={"color": INK})
    for i, (k, v) in enumerate(vals.items()):
        ax.plot(np.full(len(v), i + 1) + np.linspace(-0.15, 0.15, len(v)), v, "o", ms=4,
                color=[IMP, GEN][i], alpha=0.85)
    ax.axhline(prim["apcer"], color=IMP, ls=":", lw=1)
    ax.axhline(prim["bpcer"], color=GEN, ls=":", lw=1)
    ax.set_xticks([1, 2], ["APCER", "BPCER"])
    ax.set_ylabel("Per-fold error rate")
    ax.set_title("Subject-disjoint CV folds (dotted: official split)")
    fw.save(fig, "pad_nuaa_subject_disjoint_boxplot", [srcv, mjs], "Per-fold APCER/BPCER in subject-disjoint CV.")


# ------------------------------------------------------------------ latency
def latency_figure(fw):
    lf = fw.run / "face" / "lfw_latency.csv"
    face = list(csv.DictReader(open(lf)))
    fmet = read_json(fw.run / "face" / "lfw_metrics.json")
    kmet = read_json(fw.run / "keystroke" / "cmu_metrics.json")
    pmet = read_json(fw.run / "pad" / "nuaa_metrics.json")
    det = [float(r["detect_ms"]) for r in face]
    enc = [float(r["encode_ms"]) for r in face if r["encode_ms"]]
    items = [
        ("Face detect (HOG)", np.median(det), np.percentile(det, 95)),
        ("Face 128-D encode", np.median(enc), np.percentile(enc, 95)),
        ("Static PAD (LBP+SVM)", pmet["latency"]["median_ms"], pmet["latency"]["p95_ms"]),
        ("Keystroke RF score", kmet["latency"]["random_forest"]["median_ms"], kmet["latency"]["random_forest"]["p95_ms"]),
        ("Keystroke Sc. Manhattan", kmet["latency"]["scaled_manhattan"]["median_ms"], kmet["latency"]["scaled_manhattan"]["p95_ms"]),
        ("Face match (distance)", fmet["latency"]["match_us_per_comparison"] / 1000, np.nan),
    ]
    fig, ax = plt.subplots(figsize=(5.6, 3.0))
    yy = np.arange(len(items))[::-1]
    ax.barh(yy, [i[1] for i in items], height=0.55, color=C[0], label="median")
    ax.plot([i[2] for i in items], yy, "|", ms=12, mew=2, color=C[1], label="p95")
    for yv, it in zip(yy, items):
        right = it[1] if not np.isfinite(it[2]) else max(it[1], it[2])
        ax.text(right * 1.35, yv, f"{it[1]:.3g} ms", va="center", fontsize=7.5, color=INK)
    ax.set_xscale("log")
    ax.set_xlim(right=max(max(i[1], i[2] if np.isfinite(i[2]) else 0) for i in items) * 8)
    ax.set_yticks(yy, [i[0] for i in items])
    ax.set_xlabel("Latency per probe (ms, log scale)")
    ax.set_title("Component latency (CPU, single process)")
    ax.legend(loc="lower right", fontsize=7)
    fw.save(fig, "latency_components", [lf, fw.run / "face" / "lfw_metrics.json",
                                        fw.run / "keystroke" / "cmu_metrics.json",
                                        fw.run / "pad" / "nuaa_metrics.json"],
            "Measured per-probe latency of each component.")


MOUSE_LABEL = {"app_as_deployed": "App mouse similarity (as deployed)",
               "app_unit_consistent": "App formula, unit-consistent (hypothetical)",
               "scaled_manhattan": "Scaled Manhattan (genuine-only)",
               "one_class_svm": "One-class SVM (genuine-only)",
               "random_forest": "Random Forest (supervised)",
               "random_forest_seen_impostors": "RF, impostors seen (sensitivity)",
               "app_single_window": "App, 1-window template"}
MOUSE_COLOR = {"app_as_deployed": C[2], "app_unit_consistent": C[4], "scaled_manhattan": C[0],
               "one_class_svm": C[6], "random_forest": C[1], "random_forest_seen_impostors": C[3],
               "app_single_window": C[7]}


def _read_mouse(path, seed):
    out = {}
    with gzip.open(path, "rt") as fh:
        for r in csv.DictReader(fh):
            if int(r["seed"]) != seed:
                continue
            d = out.setdefault(r["method"], {"s": [], "y": []})
            d["s"].append(float(r["score"]))
            d["y"].append(int(r["label"]))
    return {k: {kk: np.array(vv) for kk, vv in v.items()} for k, v in out.items()}


def mouse_figures(fw):
    src = fw.run / "mouse" / "mouse_scores_protocolA.csv.gz"
    mjs = fw.run / "mouse" / "mouse_metrics.json"
    met = read_json(mjs)
    sc = _read_mouse(src, met["primary_seed"])
    main = ["app_as_deployed", "scaled_manhattan", "one_class_svm", "random_forest"]
    fig, ax = plt.subplots(figsize=(3.8, 3.4))
    for m in main + ["app_unit_consistent"]:
        _roc(ax, sc[m]["s"], sc[m]["y"], MOUSE_COLOR[m], MOUSE_LABEL[m])
    ax.plot([0, 1], [0, 1], color=GRID, lw=1, ls="--")
    ax.set_xlabel("False accept rate")
    ax.set_ylabel("True accept rate")
    ax.set_title("Balabit mouse ROC (100-event windows, pooled)")
    ax.legend(loc="lower right", fontsize=6.2)
    fw.save(fig, "mouse_balabit_roc", [src, mjs], "ROC of mouse verification, protocol A, primary seed, scores pooled over 10 users.")

    fig, ax = plt.subplots(figsize=(3.6, 3.3))
    for m in main:
        _det(ax, sc[m]["s"], sc[m]["y"], MOUSE_COLOR[m], MOUSE_LABEL[m], lo=1e-2)
    _probit_axes(ax, 1e-2, 0.9)
    ax.set_xlabel("False accept rate")
    ax.set_ylabel("False reject rate")
    ax.set_title("Balabit mouse DET (pooled)")
    ax.legend(loc="upper center", bbox_to_anchor=(0.5, -0.2), fontsize=6.2, ncol=2)
    fw.save(fig, "mouse_balabit_det", [src, mjs], "DET of mouse verification, protocol A, primary seed.")

    order = main + ["app_unit_consistent", "random_forest_seen_impostors"]
    fig, ax = plt.subplots(figsize=(5.6, 3.2))
    data = [list(met["primary"][m]["eer_per_user"].values()) for m in order]
    bp = ax.boxplot(data, widths=0.55, patch_artist=True, medianprops={"color": INK})
    for patch, m in zip(bp["boxes"], order):
        patch.set_facecolor(MOUSE_COLOR[m])
        patch.set_alpha(0.6)
    for i, d in enumerate(data):
        ax.plot(np.full(len(d), i + 1) + np.linspace(-0.12, 0.12, len(d)), d, "o", ms=3, color=INK2)
    ax.set_xticks(range(1, len(order) + 1), ["App\n(deployed)", "Scaled\nManhattan", "One-class\nSVM", "Random\nForest",
                                             "App unit-\nconsistent*", "RF seen\nimpostors*"], fontsize=7.5)
    ax.axhline(0.5, color=INK2, ls=":", lw=1)
    ax.set_ylabel("Per-user EER")
    ax.set_title("Balabit per-user EER (n=10 users, primary seed; *sensitivity conditions)", fontsize=9)
    fw.save(fig, "mouse_balabit_eer_boxplot", [mjs], "Per-user EER by method; dotted line = chance.")

    fig, axes = plt.subplots(1, 4, figsize=(11.0, 2.8))
    for ax, m in zip(axes, main):
        d = sc[m]
        n_out = _hist(ax, d["s"][d["y"] == 1], d["s"][d["y"] == 0], central=0.99)
        ax.set_title(f"{MOUSE_LABEL[m]}\n({n_out} outside view)", fontsize=7.5)
        ax.set_xlabel("Score (higher = genuine)")
    axes[0].set_ylabel("Density")
    axes[0].legend(fontsize=7)
    fig.tight_layout()
    fw.save(fig, "mouse_balabit_score_distribution", [src, mjs], "Score distributions, central 99% of scores shown.")

    fig, axes = plt.subplots(1, 2, figsize=(8.6, 3.0))
    for ax, m in zip(axes, ("app_as_deployed", "scaled_manhattan")):
        d = sc[m]
        t, far, frr = M.error_curves(d["s"], d["y"])
        k = np.isfinite(t)
        ax.plot(t[k], far[k], color=IMP, label="FAR")
        ax.plot(t[k], frr[k], color=GEN, label="FRR")
        ax.set_title(MOUSE_LABEL[m], fontsize=8.5)
        ax.set_xlabel("Threshold")
        if m == "app_as_deployed":
            ax.set_xscale("symlog", linthresh=1e-3)
    axes[0].set_ylabel("Error rate")
    axes[0].legend(loc="center right", fontsize=7)
    fig.tight_layout()
    fw.save(fig, "mouse_balabit_far_frr", [src, mjs], "FAR/FRR versus threshold for the deployed app score and scaled Manhattan.")

    fig, axes = plt.subplots(1, 4, figsize=(12.4, 3.0))
    for ax, m in zip(axes, main):
        _confusion(ax, met["primary"][m]["deployable"]["confusion_total"], f"{MOUSE_LABEL[m]}\n(validation threshold)")
    fig.tight_layout()
    fw.save(fig, "mouse_balabit_confusion", [mjs], "Pooled confusion matrices at enrolment-validation thresholds.")

    fig, ax = plt.subplots(figsize=(5.0, 3.0))
    ms = main + ["app_unit_consistent", "random_forest_seen_impostors"]
    for i, m in enumerate(ms):
        v = met["seed_sensitivity"][m]["mean_eer_by_seed"]
        ax.plot(np.full(len(v), i) + np.linspace(-0.15, 0.15, len(v)), v, "o", ms=4, color=MOUSE_COLOR[m])
        ax.hlines(np.mean(v), i - 0.25, i + 0.25, color=INK, lw=1.5)
    ax.set_xticks(range(len(ms)), ["App\n(deployed)", "Sc.\nManh.", "OC-SVM", "RF", "App unit-\nconsist.*", "RF\nseen*"], fontsize=7.5)
    ax.set_ylabel("Mean EER over 10 users")
    ax.set_title(f"Mouse repeated-seed sensitivity ({len(v)} seeds)")
    fw.save(fig, "mouse_balabit_seed_sensitivity", [mjs], "Mean per-user EER per seed.")


def dynamic_pad_figures(fw):
    src = fw.run / "dynamic_pad" / "dynamic_pad_attempts.csv"
    lat = fw.run / "dynamic_pad" / "dynamic_pad_frame_latency.csv"
    mjs = fw.run / "dynamic_pad" / "dynamic_pad_metrics.json"
    rows = list(csv.DictReader(open(src)))
    keys = sorted({(r["mode"], r["species"]) for r in rows}, key=lambda k: (k[0] != "registration", k[1]))
    cats = ["passed", "challenge_expired", "challenge_rejected_multiple_faces", "client_timeout", "other"]
    cat_lab = {"passed": "Passed (attack accepted)", "challenge_expired": "Challenge expired",
               "challenge_rejected_multiple_faces": "Rejected: multiple faces",
               "client_timeout": "Client gave up (240 frames)", "other": "Other termination"}
    colors = {"passed": C[7], "challenge_expired": C[0], "challenge_rejected_multiple_faces": C[6],
              "client_timeout": C[3], "other": INK2}
    fig, ax = plt.subplots(figsize=(6.4, 3.2))
    left = np.zeros(len(keys))
    for c in cats:
        v = []
        for k in keys:
            rs = [r for r in rows if (r["mode"], r["species"]) == k]
            n = sum(1 for r in rs if (r["outcome"] if r["outcome"] in cats[:-1] else "other") == c)
            v.append(n / len(rs))
        v = np.array(v)
        if v.sum() > 0:
            ax.barh(range(len(keys)), v, left=left, color=colors[c], label=cat_lab[c], height=0.6,
                    edgecolor="white", linewidth=1)
        left += v
    ax.set_yticks(range(len(keys)), [f"{m}: {s} (n={sum(1 for r in rows if (r['mode'], r['species']) == (m, s))})"
                                    for m, s in keys], fontsize=7.5)
    ax.invert_yaxis()
    ax.set_xlabel("Fraction of attack attempts")
    ax.set_title("Real challenge-response under automated attacks: outcomes")
    ax.legend(fontsize=6.5, loc="upper center", bbox_to_anchor=(0.5, -0.2), ncol=2)
    fw.save(fig, "dynamic_pad_attack_outcomes", [src, mjs],
            "Termination outcome of every attack attempt against the deployed challenge-response (no attempt passed).")

    fig, ax = plt.subplots(figsize=(5.4, 3.0))
    reg = [k for k in keys if k[0] == "registration"]
    x = np.arange(len(reg))
    for j, (lab, fn) in enumerate((("reached action stage", lambda r: "perform" in r["stages_seen"]),
                                   ("≥1 action credited", lambda r: int(r["blinks"] or 0) + int(r["mouth"] or 0) + int(r["head"] or 0) > 0),
                                   ("challenge completed", lambda r: r["passed"] == "1"))):
        v = [np.mean([fn(r) for r in rows if (r["mode"], r["species"]) == k]) for k in reg]
        ax.bar(x + (j - 1) * 0.27, v, 0.25, color=[C[0], C[1], C[7]][j], label=lab)
    ax.set_xticks(x, [k[1] for k in reg], fontsize=8)
    n_done = sum(r["passed"] == "1" for r in rows if r["mode"] == "registration")
    n_all = sum(1 for r in rows if r["mode"] == "registration")
    ax.set_ylim(0, 0.62)
    ax.text(0.99, 0.97, f"challenge completed: {n_done}/{n_all} attempts", transform=ax.transAxes, ha="right",
            va="top", fontsize=8, color=INK)
    ax.set_ylabel("Fraction of attempts")
    ax.set_title("How far attacks progressed (registration mode)")
    ax.legend(fontsize=7, loc="upper left")
    fw.save(fig, "dynamic_pad_attack_progress", [src, mjs], "Progress of attack attempts through the challenge stages.")

    lr = list(csv.DictReader(open(lat)))
    fig, ax = plt.subplots(figsize=(5.4, 3.0))
    data = [[float(r["proc_ms"]) for r in lr if (r["mode"], r["species"]) == k] for k in keys]
    ax.boxplot(data, vert=False, widths=0.5, showfliers=False, medianprops={"color": C[1]})
    ax.set_yticks(range(1, len(keys) + 1), [f"{m}: {s}" + (" (error path)" if m == "login" else "")
                                            for m, s in keys], fontsize=7.5)
    ax.invert_yaxis()
    ax.set_xlabel("Server processing time per frame (ms)")
    ax.set_title("process_frame_api latency per frame (outliers hidden)")
    fw.save(fig, "dynamic_pad_frame_latency", [lat, mjs], "Per-frame server processing latency of the real liveness pipeline.")


def server_latency_figure(fw):
    src = fw.run / "server_latency" / "server_latency_requests.csv"
    mjs = fw.run / "server_latency" / "server_latency_metrics.json"
    rows = [r for r in csv.DictReader(open(src)) if r["ms"]]
    eps = sorted({r["endpoint"] for r in rows})
    fig, ax = plt.subplots(figsize=(5.6, 2.8))
    data = [[float(r["ms"]) for r in rows if r["endpoint"] == e] for e in eps]
    ax.boxplot(data, vert=False, widths=0.5, medianprops={"color": C[1]}, flierprops={"markersize": 3})
    met = read_json(mjs)["endpoints"]
    for i, e in enumerate(eps):
        L = met[e]["latency_ms"]
        ax.text(max(map(max, data)) * 1.12, i + 1, f"med {L['median']:.1f} / p95 {L['p95']:.1f} / p99 {L['p99']:.1f} ms",
                va="center", fontsize=7, color=INK)
    ax.set_xlim(0, max(map(max, data)) * 2.1)
    ax.set_yticks(range(1, len(eps) + 1), [e + (" (error path)" if e == "liveness_frame_login" else "") for e in eps],
                  fontsize=7.5)
    ax.set_xlabel("HTTP round-trip time on 127.0.0.1 (ms)")
    ax.set_title("Automated local server latency (DB mocked, no browser)")
    fw.save(fig, "server_latency_endpoints", [src, mjs], "Round-trip latency of the real Flask endpoints.")


def make_all(run_dir):
    fw = FigureWriter(run_dir)
    face_figures(fw)
    keystroke_figures(fw)
    pad_figures(fw)
    latency_figure(fw)
    mouse_figures(fw)
    dynamic_pad_figures(fw)
    server_latency_figure(fw)
    fw.finish()
    return fw.manifest
