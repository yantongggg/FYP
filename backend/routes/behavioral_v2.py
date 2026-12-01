"""v2 behavioural endpoints (continuous monitoring + step-up re-authentication).

/api/behavioral-check dispatches here when auth_config engine == "v2" (the
legacy implementation stays in app.py for before/after comparison).
A missing enrolment pattern is reported as such; the legacy default template
is never substituted.
"""
import logging

from flask import Blueprint, jsonify, request

from ml_models.auth_config import load_config
from ml_models.continuous_auth import ContinuousAuthenticator

logger = logging.getLogger(__name__)
behavioral_v2_bp = Blueprint("behavioral_v2", __name__)
AUTHENTICATOR = ContinuousAuthenticator(load_config())
_SUPABASE = {"manager": None}


def init_behavioral_v2(supabase_manager):
    _SUPABASE["manager"] = supabase_manager


def _client():
    m = _SUPABASE["manager"]
    return getattr(m, "client", None) if m else None


def get_active_pattern(user_id):
    client = _client()
    if client is None:
        return None
    res = client.table("behavioral_patterns").select("pattern_data").eq("user_id", user_id) \
        .eq("is_active", True).limit(1).execute()
    return res.data[0]["pattern_data"] if res.data else None


def save_pattern(user_id, pattern):
    client = _client()
    if client is not None:
        client.table("behavioral_patterns").update({"pattern_data": pattern}) \
            .eq("user_id", user_id).eq("is_active", True).execute()


def behavioral_check_v2():
    data = request.get_json(silent=True) or {}
    user_id = data.get("user_id")
    behavioral_data = data.get("behavioralData")
    if not user_id or not isinstance(behavioral_data, dict):
        return jsonify({"success": False, "error": "Missing required fields"}), 400
    if _client() is None:
        return jsonify({"success": False, "error": "Database not available"}), 503
    pattern = get_active_pattern(user_id)
    if not pattern:
        return jsonify({"success": True, "engine": "v2", "risk_level": "unknown", "recommended_action": "none",
                        "modalities": {}, "evidence_modalities": [], "note": "no behavioural enrolment",
                        "similarity_score": None, "is_anomaly": False, "is_critical": False,
                        "action_taken": "not_enrolled", "severity": "low"})
    out, updated = AUTHENTICATOR.evaluate(user_id, behavioral_data, pattern)
    if updated is not None:
        save_pattern(user_id, updated)
    return jsonify(out)


@behavioral_v2_bp.route("/api/behavioral-reauth", methods=["POST"])
def behavioral_reauth():
    data = request.get_json(silent=True) or {}
    user_id = data.get("user_id")
    keystrokes = data.get("keystrokes")
    if not user_id or not isinstance(keystrokes, list):
        return jsonify({"success": False, "error": "Missing required fields"}), 400
    if _client() is None:
        return jsonify({"success": False, "error": "Database not available"}), 503
    pattern = get_active_pattern(user_id)
    out = AUTHENTICATOR.step_up(user_id, keystrokes, pattern)
    logger.info("STEP_UP user=%s verified=%s status=%s", user_id, out.get("verified"), out.get("status"))
    return jsonify(out)
