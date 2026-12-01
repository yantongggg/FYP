"""Load backend/config/auth_config.json (thresholds and policy with provenance)."""
import json
import os
from functools import lru_cache
from pathlib import Path

CONFIG_PATH = Path(__file__).resolve().parents[1] / "config" / "auth_config.json"


@lru_cache(maxsize=1)
def load_config(path: str = str(CONFIG_PATH)) -> dict:
    return json.loads(Path(path).read_text())


def face_login_threshold(cfg: dict = None) -> float:
    """Env override FACE_LOGIN_THRESHOLD wins; otherwise the configured value."""
    cfg = cfg or load_config()
    env = os.environ.get(cfg["face"].get("env_override", "FACE_LOGIN_THRESHOLD"))
    if env:
        value = float(env)
        if not 0.0 < value < 1.0:
            raise ValueError(f"FACE_LOGIN_THRESHOLD must be in (0, 1), got {value}")
        return value
    return float(cfg["face"]["login_similarity_threshold"])


def engine(cfg: dict = None) -> str:
    cfg = cfg or load_config()
    return os.environ.get("AUTH_ENGINE", cfg.get("engine", "v2"))
