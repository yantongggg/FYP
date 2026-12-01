"""Package EXPERIMENT_EVIDENCE.zip (code + recorded outputs, no restricted data).

Excluded by construction: research/data/ (all dataset archives and images),
virtual environments, cached embeddings (biometric templates derived from
LFW), any image/archive from the datasets, .env files and anything matching
secret-like names.  The zip carries its own file manifest with SHA-256s.
"""
from __future__ import annotations

import hashlib
import json
import sys
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parents[1]
REPO = HERE.parent
EXCLUDE_DIRS = {"data", ".venv", ".venv-backend", "__pycache__", ".pytest_cache", "cache", "embeddings"}
EXCLUDE_EXT = {".jpg", ".jpeg", ".bmp", ".tgz", ".zip", ".npz", ".npy", ".pyc", ".env", ".pkl", ".joblib"}
SECRET_WORDS = ("secret", "credential", "token", ".env", "password", "apikey")


def wanted(p: Path, run_dir: Path):
    rel = p.relative_to(HERE)
    if any(part in EXCLUDE_DIRS for part in rel.parts):
        return False
    if p.suffix.lower() in EXCLUDE_EXT:
        return False
    if any(w in p.name.lower() for w in SECRET_WORDS):
        return False
    if rel.parts[0] == "results":
        # only the selected run and the pointer file
        return p.is_relative_to(run_dir) or rel == Path("results/LATEST_RUN")
    return True


def main(run_id=None):
    run_id = run_id or (HERE / "results" / "LATEST_RUN").read_text().strip()
    run_dir = HERE / "results" / "runs" / run_id
    rep = json.loads((run_dir / "validation_report.json").read_text())
    files = sorted(p for p in HERE.rglob("*") if p.is_file() and wanted(p, run_dir))
    out = HERE / "results" / "EXPERIMENT_EVIDENCE_V2.zip"
    manifest = []
    with zipfile.ZipFile(out, "w", compression=zipfile.ZIP_DEFLATED) as z:
        for p in files:
            data = p.read_bytes()
            arc = "research/" + str(p.relative_to(HERE))
            z.writestr(arc, data)
            manifest.append({"path": arc, "bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()})
        # repository context needed to interpret the evidence (no app secrets)
        for extra in ("backend/LIVENESS_EVALUATION_NOTES.md", "backend/PHYSICAL_SCREEN_REPLAY_MITIGATION.md",
                      "src/pages/ResearchSession.tsx", "src/App.tsx"):
            data = (REPO / extra).read_bytes()
            z.writestr(extra, data)
            manifest.append({"path": extra, "bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()})
        z.writestr("EVIDENCE_MANIFEST.json", json.dumps({
            "run_id": run_id, "validation_overall": rep["overall"], "files": manifest,
            "excluded": "datasets (LFW, CMU, NUAA) and all images, cached face embeddings, virtualenvs, .env/secrets",
        }, indent=2))
    print(out, len(manifest), "files", "validation:", rep["overall"])


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else None)
