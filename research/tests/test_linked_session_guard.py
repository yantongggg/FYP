"""The linked-session evaluator must refuse to run without real consented data."""
import json
import pytest
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parents[1]
EVAL = HERE / "linked_session" / "evaluate_linked.py"


def _run(d):
    return subprocess.run([sys.executable, "-I", str(EVAL), "--sessions", str(d), "--out", str(d / "out")],
                          capture_output=True, text=True)


def test_blocked_without_manifest(tmp_path):
    r = _run(tmp_path)
    assert r.returncode == 3 and "BLOCKED" in r.stdout


def test_blocked_without_ethics_or_consent(tmp_path):
    (tmp_path / "manifest.json").write_text(json.dumps({"consent_ids": ["c1"]}))
    assert _run(tmp_path).returncode == 3
    (tmp_path / "manifest.json").write_text(json.dumps({"ethics_approval_id": "E1", "consent_ids": []}))
    assert _run(tmp_path).returncode == 3


def test_blocked_when_marked_synthetic(tmp_path):
    (tmp_path / "manifest.json").write_text(json.dumps(
        {"ethics_approval_id": "E1", "consent_ids": ["c1"], "synthetic": True}))
    r = _run(tmp_path)
    assert r.returncode == 3 and "synthetic" in r.stdout


def test_blocked_below_minimum_participants(tmp_path):
    (tmp_path / "manifest.json").write_text(json.dumps({"ethics_approval_id": "E1", "consent_ids": ["c1"]}))
    (tmp_path / "sessions").mkdir()
    r = _run(tmp_path)
    assert r.returncode == 3 and "minimum" in r.stdout


def test_evaluator_has_no_data_generation():
    src = EVAL.read_text()
    for forbidden in ("random.normal", "rng.normal", "make_classification", "synthesize", "fake_"):
        assert forbidden not in src


# ---------------------------------------------------------------------------
# Code-correctness checks of the analysis functions.  The fixture below is a
# tiny hand-written TEST FIXTURE (not data, never written to results); it only
# exercises the arithmetic of the evaluator.
def _fixture_sessions():
    sessions = []
    for i in range(9):
        ident = f"id{i}"
        for k in range(4):
            sessions.append({"claimed_identity": ident, "session_type": "genuine", "attempt_status": "completed",
                             "face": {"similarity": 0.8 + 0.01 * k, "fta": False},
                             "behaviour": {"overall_similarity": 0.7}, "liveness": {"passed": True}})
        for k in range(2):
            sessions.append({"claimed_identity": ident, "session_type": "zero_effort_impostor",
                             "attempt_status": "completed", "face": {"similarity": 0.2 + 0.01 * k, "fta": False},
                             "behaviour": {"overall_similarity": 0.3}, "liveness": {"passed": True}})
        sessions.append({"claimed_identity": ident, "session_type": "attack_print", "attempt_status": "completed",
                         "face": {"similarity": 0.9, "fta": False}, "behaviour": {"overall_similarity": 0.2},
                         "liveness": {"passed": False}})
        sessions.append({"claimed_identity": ident, "session_type": "genuine", "attempt_status": "aborted_by_user",
                         "face": {"similarity": None, "fta": True}, "behaviour": {"overall_similarity": None},
                         "liveness": {"passed": False}})
    return sessions


def test_evaluator_arithmetic_on_fixture(tmp_path):
    sys.path.insert(0, str(HERE / "linked_session"))
    import evaluate_linked as E
    res = E.evaluate({}, _fixture_sessions(), tmp_path, seed=1, n_boot=50)
    blk = res["dev_calibrated"]["combinations"]
    assert set(blk) == set(E.COMBOS) and len(blk) == 7
    # aborted genuine attempts are rejections: 1 of 5 genuine per identity
    assert blk["F"]["test"]["frr"] == pytest.approx(0.2)
    assert blk["F"]["test"]["far_zero_effort"] == 0.0
    # a printed photo with high face similarity passes F but is stopped by the L gate
    assert blk["F"]["test"]["iapmr_attack_print"] == 1.0
    assert blk["F+L"]["test"]["iapmr_attack_print"] == 0.0
    assert blk["F+L+B"]["test"]["iapmr_attack_print"] == 0.0
    m = blk["F+L"]["mcnemar_vs_face_only"]["impostor_and_attack_acceptances"]
    assert m["discordant_a_only"] > 0 and m["p_value"] < 0.05
    assert "hter_minus_face_only" in blk["F+L"]["bootstrap_ci95"]
    assert (tmp_path / "linked_session_metrics.json").exists()
