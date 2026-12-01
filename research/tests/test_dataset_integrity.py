from conftest import requires_data


@requires_data
def test_archive_hashes_match_pinned(cfg):
    from rfx.datasets import verify_archives
    rep = verify_archives(cfg)
    assert all(v["match"] for ds in rep.values() for v in ds.values())


def test_lfw_pins_equal_scikit_learn_independent_checksums(cfg):
    """LFW archive hashes are pinned to values published independently in scikit-learn."""
    import sklearn.datasets._lfw as L
    pins = cfg["datasets"]["lfw"]["sha256"]
    assert L.ARCHIVE.checksum == pins["lfw.tgz"]
    pairs = [t for t in L.TARGETS if t.filename == "pairs.txt"][0]
    assert pairs.checksum == pins["pairs.txt"]


@requires_data
def test_dataset_contents_match_expected_counts(cfg):
    from rfx import datasets as D
    man = {"lfw": D.lfw_manifest(), "cmu_keystroke": D.cmu_manifest(), "nuaa": D.nuaa_manifest()}
    assert D.check_expected(man, cfg) == []
    assert man["cmu_keystroke"]["nan_values"] == 0
    assert man["cmu_keystroke"]["samples_per_subject_min"] == 400 == man["cmu_keystroke"]["samples_per_subject_max"]
    assert man["nuaa"]["subject_overlap_train_test"], "documented: official NUAA split is subject-overlapping"


@requires_data
def test_cmu_feature_algebra_ud_equals_dd_minus_h():
    """Sanity check of the raw file: UD = DD - H for each digraph."""
    import numpy as np
    from rfx.datasets import cmu_feature_groups, cmu_load
    d = cmu_load()
    g = cmu_feature_groups(d["features"])
    H, DD, UD = d["X"][:, g["H"][:-1]], d["X"][:, g["DD"]], d["X"][:, g["UD"]]
    assert np.allclose(UD, DD - H, atol=1e-3)


def test_evidence_zip_excludes_restricted_data(latest_run):
    import zipfile
    z = latest_run.parents[1] / "EXPERIMENT_EVIDENCE_V2.zip"
    if not z.exists():
        import pytest
        pytest.skip("evidence zip not built yet")
    names = zipfile.ZipFile(z).namelist()
    bad_ext = (".jpg", ".bmp", ".png.raw", ".tgz", ".zip", ".npz", ".env")
    assert not [n for n in names if n.lower().endswith(bad_ext)]
    assert not [n for n in names if "/data/" in n or "DSL-StrongPasswordData" in n
                or n.rsplit("/", 1)[-1] in ("public_labels.csv", "pairs.txt")
                or "training_files/" in n or "test_files/" in n]
    assert not [n for n in names if "consent_registry" in n or "/sessions/" in n]
    assert not [n for n in names if n.endswith(".env") or "secret" in n.lower()]
