"""Provenance: hashing, environment capture, run logging, JSON I/O."""
from __future__ import annotations

import hashlib
import json
import logging
import os
import platform
import subprocess
import sys
import time
from pathlib import Path

RESEARCH_DIR = Path(__file__).resolve().parents[1]
REPO_DIR = RESEARCH_DIR.parent
DATA_DIR = RESEARCH_DIR / "data"


def sha256_file(path, chunk=1 << 20):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for block in iter(lambda: fh.read(chunk), b""):
            h.update(block)
    return h.hexdigest()


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_json(obj) -> str:
    return sha256_bytes(json.dumps(obj, sort_keys=True, default=_default).encode())


def _default(o):
    import numpy as np
    if isinstance(o, (np.integer,)):
        return int(o)
    if isinstance(o, (np.floating,)):
        return float(o)
    if isinstance(o, np.ndarray):
        return o.tolist()
    if isinstance(o, Path):
        return str(o)
    raise TypeError(f"not JSON serialisable: {type(o)}")


def write_json(path, obj):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(obj, indent=2, sort_keys=True, default=_default) + "\n")
    tmp.replace(path)


def read_json(path):
    return json.loads(Path(path).read_text())


def git_state():
    def run(*args):
        try:
            return subprocess.check_output(["git", *args], cwd=REPO_DIR, text=True,
                                           stderr=subprocess.DEVNULL).strip()
        except Exception:
            return None
    return {
        "commit": run("rev-parse", "HEAD"),
        "branch": run("rev-parse", "--abbrev-ref", "HEAD"),
        "remote": run("remote", "get-url", "origin"),
        "dirty_files": (run("status", "--porcelain") or "").splitlines(),
    }


def code_fingerprint():
    """SHA-256 of every research source file (identifies uncommitted code)."""
    files = sorted(p for p in list(RESEARCH_DIR.rglob("*.py")) + list(RESEARCH_DIR.glob("configs/*.json"))
                   if not any(part.startswith(".venv") for part in p.parts)
                   and "data" not in p.parts and "results" not in p.parts)
    per_file = {str(p.relative_to(REPO_DIR)): sha256_file(p) for p in files}
    return {"files": per_file, "combined": sha256_json(per_file)}


def environment():
    pkgs = {}
    try:
        from importlib import metadata
        for d in metadata.distributions():
            pkgs[d.metadata["Name"]] = d.version
    except Exception as exc:  # pragma: no cover
        pkgs["_error"] = repr(exc)
    cpu = None
    try:
        cpu = subprocess.check_output(["sysctl", "-n", "machdep.cpu.brand_string"], text=True).strip()
    except Exception:
        cpu = platform.processor()
    mem = None
    try:
        mem = int(subprocess.check_output(["sysctl", "-n", "hw.memsize"], text=True).strip())
    except Exception:
        pass
    return {
        "python": sys.version,
        "executable": sys.executable,
        "platform": platform.platform(),
        "machine": platform.machine(),
        "cpu": cpu,
        "logical_cpus": os.cpu_count(),
        "memory_bytes": mem,
        "packages": dict(sorted(pkgs.items(), key=lambda kv: kv[0].lower())),
        "env_flags": {k: os.environ.get(k) for k in
                      ("OMP_NUM_THREADS", "PYTHONHASHSEED", "OPENBLAS_NUM_THREADS")},
    }


def get_logger(name, logfile):
    logfile = Path(logfile)
    logfile.parent.mkdir(parents=True, exist_ok=True)
    logger = logging.getLogger(name)
    logger.setLevel(logging.INFO)
    logger.handlers.clear()
    fmt = logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s")
    fh = logging.FileHandler(logfile)
    fh.setFormatter(fmt)
    sh = logging.StreamHandler(sys.stdout)
    sh.setFormatter(fmt)
    logger.addHandler(fh)
    logger.addHandler(sh)
    logger.propagate = False
    return logger


def utc_now():
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
