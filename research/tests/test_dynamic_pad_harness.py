"""Dynamic PAD / latency harness guards (run in the research venv; no backend import)."""
import importlib.util
from pathlib import Path

import pytest

from conftest import requires_data

RFX = Path(__file__).resolve().parents[1] / "rfx"


def _load(name):
    spec = importlib.util.spec_from_file_location(name, RFX / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_virtual_clock_only_moves_forward_and_delegates():
    D = _load("dynamic_pad")
    c = D.VirtualTime()
    t0 = c.monotonic()
    c.t += 0.5
    assert c.monotonic() == pytest.approx(t0 + 0.5)
    assert callable(c.perf_counter)  # other attributes come from the real time module


def test_harness_matches_production_client_constants():
    D = _load("dynamic_pad")
    src = (RFX.parents[1] / "src" / "components" / "BiometricCapture.tsx").read_text()
    assert "maxAttempts = 240" in src and D.CLIENT_MAX_FRAMES == 240
    assert "setTimeout(resolve, 500)" in src and D.CLIENT_DELAY_S == 0.5


@requires_data
def test_attack_jobs_deterministic_and_only_attack_material():
    D = _load("dynamic_pad")
    a, b = D.build_jobs(10, 1), D.build_jobs(10, 1)
    assert [j["frames"] for j in a] == [j["frames"] for j in b]
    for j in a:
        if j["species"].startswith("nuaa"):
            assert all("ImposterRaw" in f for f in j["frames"])  # never NUAA bona fide clients
    assert {j["mode"] for j in a} == {"registration", "login"}


def test_wilson_interval():
    D = _load("dynamic_pad")
    lo, hi = D.wilson(0, 118)
    assert lo == 0.0 and 0.025 < hi < 0.04


def test_harnesses_never_write_into_backend():
    import re
    for f in ("server_latency.py", "dynamic_pad.py"):
        src = (RFX / f).read_text()
        assert "sys.dont_write_bytecode = True" in src
        assert not re.search(r"REPO\s*/\s*\"backend\"[^\n]*\.(write_text|write_bytes|open\()", src)
