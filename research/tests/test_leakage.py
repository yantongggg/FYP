"""Data-leakage guards for every partition used in the study."""
import numpy as np

from conftest import requires_data


@requires_data
def test_cmu_partitions_disjoint_and_identical_across_methods(cfg):
    from rfx import keystroke_cmu as K
    from rfx.datasets import cmu_load
    d = cmu_load()
    subs = sorted(set(d["subject"].tolist()))
    kc = cfg["keystroke"]
    for seed in kc["seeds"][:3]:
        for u in range(len(subs)):
            p = K.make_partition(d, u, subs, seed, kc)
            target = subs[u]
            enrol, tg, ti = set(p["enrol"]), set(p["test_gen"]), set(p["test_imp"])
            neg, seen = set(p["rf_negatives"]), set(p["rf_negatives_seen"])
            assert not enrol & tg and not enrol & ti and not tg & ti
            assert not (neg | seen) & (tg | ti), "training rows overlap test rows"
            assert target not in p["test_imp_subjects"] + p["background_subjects"]
            assert not set(p["test_imp_subjects"]) & set(p["background_subjects"])
            assert set(d["subject"][list(neg)]) <= set(p["background_subjects"])
            assert set(d["subject"][list(ti)]) == set(p["test_imp_subjects"])
            assert all(d["subject"][i] == target for i in enrol | tg)
            assert max(d["session"][list(enrol)]) < min(d["session"][list(tg)])
            assert len(tg) == 200 and len(ti) == 125 and len(enrol) == 200


@requires_data
def test_cmu_all_methods_scored_on_same_rows(cfg):
    from rfx import keystroke_cmu as K
    from rfx.datasets import cmu_feature_groups, cmu_load
    d = cmu_load()
    subs = sorted(set(d["subject"].tolist()))
    g = cmu_feature_groups(d["features"])
    r = K.evaluate_subject(d, 7, subs, 1, cfg["keystroke"], g["H"] + g["DD"] + g["UD"], g)
    n = len(r["test_index"])
    assert all(len(v["scores"]) == n for v in r["methods"].values())
    ra = K.evaluate_subject(d, 7, subs, 1, cfg["keystroke"], g["H"], g, deployable=False,
                            methods=("scaled_manhattan",))
    assert ra["test_index"] == r["test_index"]


@requires_data
def test_lfw_folds_partition_pairs():
    from rfx.datasets import lfw_pairs
    pairs = lfw_pairs()
    assert len({p["pair_id"] for p in pairs}) == 6000
    for f in range(10):
        fp = [p for p in pairs if p["fold"] == f]
        assert len(fp) == 600 and sum(p["label"] for p in fp) == 300
    # genuine pairs share identity, impostor pairs do not
    for p in pairs:
        same = p["img1"].split("/")[0] == p["img2"].split("/")[0]
        assert same == bool(p["label"])


@requires_data
def test_nuaa_official_dev_and_cv_subject_disjoint(cfg):
    from rfx import pad_nuaa as P
    from rfx.datasets import nuaa_index
    rows = nuaa_index()
    subj = np.array([r["subject"] for r in rows])
    split = np.array([r["official_split"] for r in rows])
    sess = np.array([r["session"] for r in rows])
    assert set(sess[split == "train"]) == {1, 2} and set(sess[split == "test"]) == {3}
    rng = np.random.default_rng([cfg["master_seed"], 31])
    tr_rows = [r for r in rows if r["official_split"] == "train"]
    dev = P.pick_dev_subjects(tr_rows, set(subj[split == "train"].tolist()), 2, rng)
    assert set(dev) <= set(subj[split == "train"].tolist())
    # grouped CV: no subject on both sides
    sd = cfg["pad"]["subject_disjoint_cv"]
    allsub = sorted(set(subj.tolist()))
    for seed in sd["seeds"]:
        r2 = np.random.default_rng([cfg["master_seed"], 97, seed])
        folds = np.array_split(r2.permutation(allsub), sd["n_folds"])
        assert sorted(np.concatenate(folds).tolist()) == allsub
        for f in folds:
            assert not set(f) & (set(allsub) - set(f)) - set(allsub)
            te = np.isin(subj, f)
            assert not set(subj[te]) & set(subj[~te])


def test_figures_only_read_recorded_files():
    """figures.py must not import experiment modules that recompute results."""
    import ast
    from pathlib import Path
    tree = ast.parse((Path(__file__).resolve().parents[1] / "rfx" / "figures.py").read_text())
    imported = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported |= {a.name for a in node.names}
        elif isinstance(node, ast.ImportFrom):
            imported |= {node.module or ""} | {a.name for a in node.names}
    for forbidden in ("face_lfw", "keystroke_cmu", "pad_nuaa", "face_recognition", "sklearn",
                      "datasets"):
        assert not any(forbidden in i for i in imported), forbidden
