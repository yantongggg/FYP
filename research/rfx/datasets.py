"""Dataset loading, integrity verification and manifests."""
from __future__ import annotations

import csv
import re
from pathlib import Path

import numpy as np

from .provenance import DATA_DIR, sha256_file, sha256_json

RAW = DATA_DIR / "raw"
EXT = DATA_DIR / "extracted"
LFW_IMG = EXT / "lfw" / "lfw"
CMU_CSV = RAW / "cmu" / "DSL-StrongPasswordData.csv"
NUAA_NORM = EXT / "nuaa" / "NUAA_normalized" / "NormalizedFace"

ARCHIVES = {
    "lfw": {"lfw.tgz": RAW / "lfw" / "lfw.tgz", "pairs.txt": RAW / "lfw" / "pairs.txt"},
    "cmu_keystroke": {"DSL-StrongPasswordData.csv": CMU_CSV},
    "nuaa": {n: RAW / "nuaa" / n for n in
             ("NUAA_raw.zip", "NUAA_detectedface.zip", "NUAA_normalized.zip")},
}


class IntegrityError(RuntimeError):
    pass


def verify_archives(config):
    """Recompute SHA-256 of every acquired file and compare to the config."""
    report = {}
    for ds, files in ARCHIVES.items():
        pinned = config["datasets"][ds]["sha256"]
        report[ds] = {}
        for name, path in files.items():
            if not path.exists():
                raise IntegrityError(f"missing {path}")
            got = sha256_file(path)
            ok = got == pinned[name]
            report[ds][name] = {"sha256": got, "expected": pinned[name], "match": ok,
                                "bytes": path.stat().st_size}
            if not ok:
                raise IntegrityError(f"hash mismatch for {name}: {got} != {pinned[name]}")
    if "balabit" in config["datasets"]:
        got = balabit_tree_hash()
        exp = config["datasets"]["balabit"]["sha256"]["tree"]
        report["balabit"] = {"tree": {"sha256": got, "expected": exp, "match": got == exp}}
        if got != exp:
            raise IntegrityError(f"balabit tree hash mismatch: {got} != {exp}")
    return report


# ---------------------------------------------------------------- LFW
def lfw_pairs(pairs_path=RAW / "lfw" / "pairs.txt"):
    """Parse View 2 pairs.txt -> list of dicts (fold, label, img1, img2)."""
    lines = Path(pairs_path).read_text().strip().splitlines()
    n_folds, n_per = map(int, lines[0].split())
    rows, i = [], 1
    for fold in range(n_folds):
        for label in (1, 0):
            for _ in range(n_per):
                parts = lines[i].split("\t")
                i += 1
                if label == 1:
                    name, a, b = parts
                    p1, p2 = (name, int(a)), (name, int(b))
                else:
                    n1, a, n2, b = parts
                    p1, p2 = (n1, int(a)), (n2, int(b))
                rows.append({"pair_id": len(rows), "fold": fold, "label": label,
                             "img1": f"{p1[0]}/{p1[0]}_{p1[1]:04d}.jpg",
                             "img2": f"{p2[0]}/{p2[0]}_{p2[1]:04d}.jpg"})
    if i != len(lines):
        raise IntegrityError("unexpected trailing lines in pairs.txt")
    return rows


def lfw_manifest():
    pairs = lfw_pairs()
    imgs = sorted({p["img1"] for p in pairs} | {p["img2"] for p in pairs})
    missing = [m for m in imgs if not (LFW_IMG / m).exists()]
    all_imgs = sorted(str(p.relative_to(LFW_IMG)) for p in LFW_IMG.rglob("*.jpg"))
    return {
        "n_pairs": len(pairs),
        "n_folds": len({p["fold"] for p in pairs}),
        "pairs_per_fold": {int(f): sum(1 for p in pairs if p["fold"] == f) for f in range(10)},
        "genuine_pairs": sum(p["label"] for p in pairs),
        "impostor_pairs": sum(1 - p["label"] for p in pairs),
        "n_images_total": len(all_imgs),
        "n_identities_total": len({m.split("/")[0] for m in all_imgs}),
        "n_images_used_by_view2": len(imgs),
        "missing_images": missing,
        "image_list_sha256": sha256_json(all_imgs),
    }


# ---------------------------------------------------------------- CMU
def cmu_load(path=CMU_CSV):
    with open(path, newline="") as fh:
        reader = csv.reader(fh)
        header = next(reader)
        rows = list(reader)
    subj = np.array([r[0] for r in rows])
    session = np.array([int(r[1]) for r in rows])
    rep = np.array([int(r[2]) for r in rows])
    X = np.array([[float(v) for v in r[3:]] for r in rows])
    feats = header[3:]
    return {"subject": subj, "session": session, "rep": rep, "X": X, "features": feats}


def cmu_feature_groups(features):
    groups = {"H": [], "DD": [], "UD": []}
    for i, f in enumerate(features):
        groups[f.split(".")[0]].append(i)
    return groups


def cmu_manifest():
    d = cmu_load()
    subjects = sorted(set(d["subject"].tolist()))
    per = {s: int(np.sum(d["subject"] == s)) for s in subjects}
    return {
        "rows": int(len(d["subject"])),
        "subjects": len(subjects),
        "samples_per_subject_min": min(per.values()),
        "samples_per_subject_max": max(per.values()),
        "sessions": sorted(set(d["session"].tolist())),
        "n_features": len(d["features"]),
        "feature_groups": {k: len(v) for k, v in cmu_feature_groups(d["features"]).items()},
        "nan_values": int(np.isnan(d["X"]).sum()),
        "negative_H_values": int(np.sum(d["X"][:, cmu_feature_groups(d["features"])["H"]] < 0)),
        "negative_UD_values": int(np.sum(d["X"][:, cmu_feature_groups(d["features"])["UD"]] < 0)),
    }


# ---------------------------------------------------------------- NUAA
_NUAA_RE = re.compile(r"^(\d{4})_(\d{2})_(\d{2})_(\d{2})_(\d+)\.bmp$")


def nuaa_index(root=NUAA_NORM):
    """All officially indexed normalised images with labels and split."""
    lists = {
        ("client", "train"): "client_train_normalized.txt",
        ("client", "test"): "client_test_normalized.txt",
        ("imposter", "train"): "imposter_train_normalized.txt",
        ("imposter", "test"): "imposter_test_normalized.txt",
    }
    folder = {"client": "ClientNormalized", "imposter": "ImposterNormalized"}
    rows = []
    for (kind, split), fname in lists.items():
        for line in (root / fname).read_text(errors="replace").splitlines():
            line = line.strip()
            if not line:
                continue
            rel = line.replace("\\", "/")
            base = rel.split("/")[-1]
            m = _NUAA_RE.match(base)
            if not m:
                raise IntegrityError(f"unparseable NUAA filename {line!r}")
            sid, glasses, pos, sess, pic = m.groups()
            rows.append({
                "path": str(Path(folder[kind]) / rel),
                "label": 1 if kind == "client" else 0,
                "kind": kind, "official_split": split,
                "subject": int(sid), "glasses": int(glasses), "pos": int(pos),
                "session": int(sess), "pic": int(pic),
            })
    return rows


def nuaa_manifest():
    rows = nuaa_index()
    missing = [r["path"] for r in rows if not (NUAA_NORM / r["path"]).exists()]
    dup = len(rows) - len({r["path"] for r in rows})
    def cnt(kind, split):
        return sum(1 for r in rows if r["kind"] == kind and r["official_split"] == split)
    def subj(split):
        return sorted({r["subject"] for r in rows if r["official_split"] == split})
    def sess(split):
        return sorted({r["session"] for r in rows if r["official_split"] == split})
    return {
        "client_train": cnt("client", "train"), "imposter_train": cnt("imposter", "train"),
        "client_test": cnt("client", "test"), "imposter_test": cnt("imposter", "test"),
        "total": len(rows), "missing_files": missing, "duplicate_entries": dup,
        "train_subjects": subj("train"), "test_subjects": subj("test"),
        "subject_overlap_train_test": sorted(set(subj("train")) & set(subj("test"))),
        "train_sessions": sess("train"), "test_sessions": sess("test"),
        "index_sha256": sha256_json([r["path"] for r in rows]),
    }


def check_expected(manifests, config):
    """Return list of (dataset, key, expected, observed) mismatches."""
    bad = []
    lfw, cmu, nuaa = manifests["lfw"], manifests["cmu_keystroke"], manifests["nuaa"]
    e = config["datasets"]["lfw"]["expected"]
    for k, v in (("pairs", lfw["n_pairs"]), ("folds", lfw["n_folds"]),
                 ("images", lfw["n_images_total"]), ("identities", lfw["n_identities_total"])):
        if e[k] != v:
            bad.append(("lfw", k, e[k], v))
    if lfw["missing_images"]:
        bad.append(("lfw", "missing_images", 0, len(lfw["missing_images"])))
    if set(lfw["pairs_per_fold"].values()) != {e["pairs_per_fold"]}:
        bad.append(("lfw", "pairs_per_fold", e["pairs_per_fold"], lfw["pairs_per_fold"]))
    e = config["datasets"]["cmu_keystroke"]["expected"]
    for k, v in (("rows", cmu["rows"]), ("subjects", cmu["subjects"]),
                 ("timing_features", cmu["n_features"]), ("sessions", len(cmu["sessions"]))):
        if e[k] != v:
            bad.append(("cmu_keystroke", k, e[k], v))
    e = config["datasets"]["nuaa"]["expected"]
    for k in ("client_train", "imposter_train", "client_test", "imposter_test", "total"):
        if e[k] != nuaa[k]:
            bad.append(("nuaa", k, e[k], nuaa[k]))
    if nuaa["missing_files"] or nuaa["duplicate_entries"]:
        bad.append(("nuaa", "missing_or_duplicate", 0,
                    len(nuaa["missing_files"]) + nuaa["duplicate_entries"]))
    if "balabit" in manifests:
        e = config["datasets"]["balabit"]["expected"]
        for k in ("users", "training_sessions", "public_labels"):
            if e[k] != manifests["balabit"][k]:
                bad.append(("balabit", k, e[k], manifests["balabit"][k]))
        if manifests["balabit"]["git_commit"] != config["datasets"]["balabit"]["git_commit"]:
            bad.append(("balabit", "git_commit", config["datasets"]["balabit"]["git_commit"],
                        manifests["balabit"]["git_commit"]))
    return bad


# ---------------------------------------------------------------- Balabit
BALABIT_REPO = RAW / "balabit" / "repo"


def balabit_tree_hash(root=BALABIT_REPO):
    files = sorted(p for p in root.rglob("*") if p.is_file() and ".git" not in p.parts)
    return sha256_json([[str(p.relative_to(root)), sha256_file(p)] for p in files])


def balabit_manifest(root=BALABIT_REPO):
    import subprocess
    tr = root / "training_files"
    users = sorted(p.name for p in tr.iterdir() if p.is_dir())
    n_train = sum(len(list((tr / u).iterdir())) for u in users)
    n_test = sum(len(list((root / "test_files" / u).iterdir())) for u in users)
    labels = (root / "public_labels.csv").read_text().strip().splitlines()[1:]
    try:
        commit = subprocess.check_output(["git", "-C", str(root), "rev-parse", "HEAD"], text=True).strip()
    except Exception:
        commit = None
    return {"users": len(users), "training_sessions": n_train, "test_sessions": n_test,
            "public_labels": len(labels), "git_commit": commit, "tree_sha256": balabit_tree_hash(root)}
