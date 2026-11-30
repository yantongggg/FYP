import sys
from pathlib import Path

import pytest

# never rewrite the repository's tracked backend __pycache__/*.pyc files
sys.dont_write_bytecode = True

RESEARCH = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RESEARCH))

from rfx.provenance import DATA_DIR, read_json  # noqa: E402


def _have_data():
    return (DATA_DIR / "raw" / "cmu" / "DSL-StrongPasswordData.csv").exists()


requires_data = pytest.mark.skipif(not _have_data(), reason="restricted datasets not present locally")


@pytest.fixture(scope="session")
def cfg():
    return read_json(RESEARCH / "configs" / "experiment.json")


@pytest.fixture(scope="session")
def latest_run():
    p = RESEARCH / "results" / "LATEST_RUN"
    if not p.exists():
        pytest.skip("no recorded run yet")
    return RESEARCH / "results" / "runs" / p.read_text().strip()
