"""Linked-session evaluator (protocol v2): refusal rules, partitions, consent,
minimum counts, counterfactual scores, fail-closed fusion and clustered
statistics.  All study data here come from tests/linked_fixture.py (a test
fixture, never research evidence)."""
import subprocess
import sys
from pathlib import Path

import numpy as np
import pytest

import linked_fixture as LF

HERE = Path(__file__).resolve().parents[1]
EVAL = HERE / "linked_session" / "evaluate_linked.py"
sys.path.insert(0, str(HERE / "linked_session"))
import evaluate_linked as E  # noqa: E402
from partition import assign  # noqa: E402


def _violations(man, sessions):
    v = E.validate_manifest(man)
    for s in sessions:
        v += E.validate_session(s, man)
    if not v:
        v += E.validate_counts(sessions, man)
    return v


def _run_cli(d):
    return subprocess.run([sys.executable, "-I", str(EVAL), "--sessions", str(d), "--out", str(d / "out")],
                          capture_output=True, text=True)


# ------------------------------------------------------------------ refusal / CLI
def test_blocked_without_manifest(tmp_path):
    r = _run_cli(tmp_path)
    assert r.returncode == 3 and "BLOCKED" in r.stdout


def test_valid_fixture_study_passes_validation():
    man, sessions, _ = LF.study()
    assert _violations(man, sessions) == []


@pytest.mark.parametrize("mutate,needle", [
    (lambda m: m.pop("ethics_approval_id"), "ethics_approval_id"),
    (lambda m: m.pop("partition_salt"), "partition_salt"),
    (lambda m: m.update(synthetic=True), "synthetic"),
    (lambda m: m.update(protocol_version="1.0.0"), "protocol_version"),
    (lambda m: m["consents"].update({"CX": {"participant": "P001", "withdrawn": False}}), "more than one active consent"),
    (lambda m: m.update(researchers=[]), "researchers"),
])
def test_manifest_violations(mutate, needle):
    man, sessions, _ = LF.study()
    mutate(man)
    assert any(needle in v for v in _violations(man, sessions))


def test_cli_lists_violations_and_exits_3(tmp_path):
    man, sessions, _ = LF.study()
    man["synthetic"] = True
    LF.write(tmp_path, man, sessions)
    r = _run_cli(tmp_path)
    assert r.returncode == 3 and "synthetic" in r.stdout


# ------------------------------------------------------------------ partitions
def _cross_pair(part):
    dev = next(p for p, x in part.items() if x == "dev")
    test = next(p for p, x in part.items() if x == "test")
    return dev, test


def test_partition_assignment_is_deterministic_and_salt_dependent():
    assert assign("P001", "a" * 32) == assign("P001", "a" * 32)
    flips = sum(assign(f"P{i}", "a" * 32) != assign(f"P{i}", "b" * 32) for i in range(200))
    assert flips > 20
    frac = np.mean([assign(f"P{i}", "c" * 32) == "dev" for i in range(3000)])
    assert abs(frac - 1 / 3) < 0.03


def test_cross_partition_impostor_session_is_rejected():
    man, sessions, part = LF.study()
    dev, test = _cross_pair(part)
    s = LF.clone(next(x for x in sessions if x["session_type"] == "zero_effort_impostor"))
    s.update(session_id="XP", claimed_identity=test, acting_identity=dev, partition=part[test],
             consent={"claimed": f"C{test[1:]}", "acting": f"C{dev[1:]}"})
    assert any("CROSS-PARTITION" in v for v in E.validate_session(s, man))


def test_wrong_stored_partition_is_rejected():
    man, sessions, part = LF.study()
    s = LF.clone(sessions[0])
    s["partition"] = "dev" if s["partition"] == "test" else "test"
    assert any("pre-registered" in v for v in E.validate_session(s, man))


def test_evaluate_partitions_are_disjoint_for_acting_and_claimed(tmp_path):
    man, sessions, part = LF.study()
    res = E.evaluate(man, sessions, tmp_path, seed=1, n_boot=20, n_perm=200)
    assert res["participants"]["dev"] + res["participants"]["test"] == len(part)
    dev, test = _cross_pair(part)
    bad = LF.clone(next(x for x in sessions if x["session_type"] == "zero_effort_impostor"))
    bad.update(claimed_identity=test, acting_identity=dev, partition="test")
    with pytest.raises(E.Blocked):
        E.evaluate(man, sessions + [bad], tmp_path, seed=1, n_boot=5, n_perm=50)


# ------------------------------------------------------------------ consent and roles
@pytest.mark.parametrize("field,value,needle", [
    ("consent", {"claimed": "C999", "acting": "C999"}, "not in registry"),
    ("consent", {"claimed": "C002", "acting": "C002"}, "belongs to"),
    ("acting_identity", "P002", "acting_identity == claimed_identity"),
])
def test_genuine_session_consent_and_role(field, value, needle):
    man, sessions, _ = LF.study()
    s = LF.clone(next(x for x in sessions if x["session_type"] == "genuine" and x["claimed_identity"] == "P001"))
    s[field] = value
    assert any(needle in v for v in E.validate_session(s, man))


def test_withdrawn_consent_is_rejected():
    man, sessions, _ = LF.study()
    man["consents"]["C001"]["withdrawn"] = True
    s = next(x for x in sessions if x["claimed_identity"] == "P001")
    assert any("withdrawn" in v for v in E.validate_session(s, man))


def test_zero_effort_needs_a_different_consented_actor():
    man, sessions, _ = LF.study()
    z = LF.clone(next(x for x in sessions if x["session_type"] == "zero_effort_impostor"))
    z["acting_identity"] = z["claimed_identity"]
    assert any("different acting participant" in v for v in E.validate_session(z, man))


def test_attack_roles():
    man, sessions, _ = LF.study()
    a = LF.clone(next(x for x in sessions if x["session_type"] == "attack_print"))
    a["acting_identity"] = "P005"
    assert any("acting_identity null" in v for v in E.validate_session(a, man))
    a = LF.clone(next(x for x in sessions if x["session_type"] == "attack_replay"))
    a["presenter_id"] = "R99"
    assert any("registered researcher" in v for v in E.validate_session(a, man))


# ------------------------------------------------------------------ minimum counts
def test_minimum_attack_species_per_claimed_identity():
    man, sessions, _ = LF.study()
    sessions = [s for s in sessions if not (s["claimed_identity"] == "P003" and s["session_type"] == "attack_replay")]
    v = E.validate_counts(sessions, man)
    assert any("P003" in x and "attack_replay" in x for x in v)
    assert not any("attack_print" in x for x in v)


def test_minimum_genuine_days_and_zero_effort_targets():
    man, sessions, _ = LF.study()
    for s in sessions:
        if s["claimed_identity"] == "P004" and s["session_type"] == "genuine":
            s["timestamp_utc"] = "2027-01-01T09:00:00+00:00"
    sessions = [s for s in sessions if not (s["acting_identity"] == "P006" and s["session_type"] == "zero_effort_impostor")]
    v = E.validate_counts(sessions, man)
    assert any("P004" in x and "day" in x for x in v)
    assert any("P006" in x and "zero-effort attempts against" in x for x in v)


def test_minimum_participants_per_partition():
    man, sessions, _ = LF.study(n=12)
    v = E.validate_counts(sessions, man)
    assert any("consented participants" in x for x in v)
    assert any(x.startswith("partition") for x in v)


# ------------------------------------------------------------------ counterfactual / fail-closed
def _cal():
    return {"face_threshold": 0.5, "behaviour_threshold": 0.5, "fusion_weight_face": 0.5,
            "fusion_threshold": 0.0, "z": {"F": [0.5, 0.1], "B": [0.5, 0.1]}}


def _row(face=0.9, beh=0.9, live=True, live_measured=True, typ="genuine"):
    s = LF._session("x", typ, "P001", "P001" if typ == "genuine" else None, "dev", 1, face=face, beh=beh, live=live)
    s["liveness"]["measured"] = live_measured
    if not live_measured:
        s["liveness"]["passed"] = None
    return s


def test_counterfactual_face_score_used_when_liveness_gate_fails():
    d = E.decisions(E.table([_row(face=0.9, live=False)]), _cal())
    assert d["F"][0] and d["B"][0] and d["F+B"][0]
    assert not d["L"][0] and not d["F+L"][0] and not d["F+L+B"][0] and not d["L+B"][0]


@pytest.mark.parametrize("face,beh,live_measured,expect", [
    (None, 0.9, True, {"F": False, "B": True, "F+B": False, "F+L+B": False, "L+B": True}),
    (0.9, None, True, {"F": True, "B": False, "F+B": False, "F+L": True, "L+B": False}),
    (0.9, 0.9, False, {"L": False, "F+L": False, "F": True}),
])
def test_missing_scores_fail_closed(face, beh, live_measured, expect):
    d = E.decisions(E.table([_row(face=face, beh=beh, live_measured=live_measured)]), _cal())
    for k, v in expect.items():
        assert bool(d[k][0]) is v, k


def test_unmeasured_flag_overrides_a_stray_value():
    s = _row(face=0.99)
    s["face"]["measured"] = False
    assert not np.isfinite(E.table([s])["F"][0])


def test_fusion_never_imputes_missing_modality():
    z = {"F": [0.5, 0.1], "B": [0.5, 0.1]}
    assert np.isnan(E.fuse(np.array([np.nan]), np.array([5.0]), 0.0, z))[0]
    assert np.isnan(E.fuse(np.array([5.0]), np.array([np.nan]), 1.0, z))[0]


def test_calibration_ignores_missing_scores_and_reports_them():
    man, sessions, _ = LF.study()
    dev = [s for s in sessions if s["partition"] == "dev"]
    dev[0]["face"] = {"measured": False, "similarity": None}
    cal = E.calibrate(E.table(dev))
    assert cal["dev_missing"]["F"] == 1 and np.isfinite(cal["face_threshold"])


# ------------------------------------------------------------------ clustered statistics
def test_cluster_weights_two_way():
    rows = [_row(typ="genuine"), LF._session("z", "zero_effort_impostor", "P002", "P001", "dev", 1),
            LF._session("a", "attack_print", "P002", None, "dev", 1, presenter="R01")]
    t = E.table(rows)

    class FixedRng:
        def choice(self, people, size, replace):
            assert sorted(people) == ["P001", "P002"]
            return np.array(["P001", "P001"])
    w = E.cluster_weights(t, FixedRng())
    # P001 drawn twice, P002 never: genuine(P001)=2, impostor(P002<-P001)=0*2, attack(P002)=0
    assert list(w) == [2.0, 0.0, 0.0]


def test_cluster_permutation_identical_rules_p_one():
    rng = np.random.default_rng(0)
    e = np.array([True, False] * 20)
    cl = np.repeat(np.arange(10), 4)
    assert E.cluster_permutation_test(e, e, cl, 500, rng)["p_value"] == 1.0


def test_cluster_permutation_not_fooled_by_one_heavy_cluster():
    """50 discordant attempts all from ONE identity: McNemar would give
    p < 1e-10; the cluster test must not treat them as independent."""
    rng = np.random.default_rng(0)
    cl = np.repeat(np.arange(20), 50)
    a = np.zeros(1000, bool)
    a[:50] = True
    r = E.cluster_permutation_test(a, np.zeros(1000, bool), cl, 2000, rng)
    assert r["n_discordant_clusters"] == 1 and r["p_value"] > 0.5


def test_cluster_permutation_detects_consistent_effect():
    rng = np.random.default_rng(0)
    cl = np.repeat(np.arange(30), 10)
    a = np.zeros(300, bool)
    a[::10] = True
    assert E.cluster_permutation_test(a, np.zeros(300, bool), cl, 4000, rng)["p_value"] < 0.001


def test_evaluate_end_to_end_on_fixture(tmp_path):
    man, sessions, _ = LF.study()
    res = E.evaluate(man, sessions, tmp_path, seed=3, n_boot=30, n_perm=300)
    blk = res["dev_calibrated"]["combinations"]
    assert set(blk) == set(E.COMBOS)
    assert blk["F"]["test_pooled"]["iapmr_attack_print"] == 1.0
    assert blk["F+L"]["test_pooled"]["iapmr_attack_print"] == 0.0
    assert "hter_minus_face_only" in blk["F+L"]["cluster_bootstrap_ci95"]
    assert blk["F+L"]["paired_vs_face_only"]["impostor_and_attack_acceptances"]["p_value"] < 0.01
    assert (tmp_path / "linked_session_metrics.json").exists()


def test_evaluator_has_no_data_generation():
    src = EVAL.read_text()
    for forbidden in ("random.normal", "rng.normal", "make_classification", "synthesize", "fake_", "linked_fixture"):
        assert forbidden not in src
