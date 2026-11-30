"""The linked-session evaluator must refuse to run without real consented data."""
import json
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
