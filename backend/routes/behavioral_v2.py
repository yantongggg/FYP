"""v2 behavioural endpoints with server-side session authentication.

* Every endpoint requires a server-issued session token (Authorization:
  Bearer).  The user id comes from the token; a request-body user_id that
  differs is rejected (403), so one user cannot read, write or change another
  user's template or state.
* Template read-modify-write happens under a per-user lock (single process).
* Monitor-only (default): /api/behavioral-reauth is refused with 409 and no
  state is changed.
* Step-up (when enabled) is bound to the server-issued challenge; three
  failures revoke the session server-side, not only via a frontend redirect.
* sensitive_operation_guard() lets app.py endpoints refuse sensitive
  operations while a step-up is unresolved (only when step-up is enabled).
"""
import logging

from flask import Blueprint, jsonify, request

from ml_models.auth_config import load_config
from ml_models.continuous_auth import ContinuousAuthenticator
from utils.session_tokens import SessionTokens, bearer

logger = logging.getLogger(__name__)
behavioral_v2_bp = Blueprint("behavioral_v2", __name__)
AUTHENTICATOR = ContinuousAuthenticator(load_config())
TOKENS = SessionTokens()
_SUPABASE = {"manager": None}


def init_behavioral_v2(supabase_manager):
    _SUPABASE["manager"] = supabase_manager


def issue_session(user_id, method, strong):
    return TOKENS.issue(user_id, method, strong=strong)


def _client():
    m = _SUPABASE["manager"]
    return getattr(m, "client", None) if m else None


def _authenticate(body):
    """(payload, None) or (None, (response, status))."""
    payload = TOKENS.verify(bearer(request))
    if payload is None:
        return None, (jsonify({"success": False, "error": "authentication required"}), 401)
    claimed = (body or {}).get("user_id")
    if claimed is not None and str(claimed) != payload["uid"]:
        logger.warning("CROSS_USER_REJECTED token_uid=%s body_uid=%s", payload["uid"], claimed)
        return None, (jsonify({"success": False, "error": "user mismatch"}), 403)
    return payload, None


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
    payload, err = _authenticate(data)
    if err:
        return err
    behavioral_data = data.get("behavioralData")
    if not isinstance(behavioral_data, dict):
        return jsonify({"success": False, "error": "Missing required fields"}), 400
    if _client() is None:
        return jsonify({"success": False, "error": "Database not available"}), 503
    uid, sid = payload["uid"], payload["sid"]
    with AUTHENTICATOR.user_lock(uid):
        pattern = get_active_pattern(uid)                # read inside the lock
        if not pattern:
            return jsonify({"success": True, "engine": "v2", "mode": "monitor_only" if not AUTHENTICATOR.enabled()
                            else "step_up_enabled", "risk_level": "unknown", "recommended_action": "none",
                            "modalities": {}, "evidence_modalities": [], "note": "no behavioural enrolment",
                            "similarity_score": None, "is_anomaly": False, "is_critical": False,
                            "action_taken": "not_enrolled", "severity": "low"})
        out, updated = AUTHENTICATOR.evaluate(uid, sid, behavioral_data, pattern, payload.get("strong_at"))
        if updated is not None:
            save_pattern(uid, updated)
    return jsonify(out)


@behavioral_v2_bp.route("/api/behavioral-reauth", methods=["POST"])
def behavioral_reauth():
    data = request.get_json(silent=True) or {}
    payload, err = _authenticate(data)
    if err:
        return err
    if not AUTHENTICATOR.enabled():
        return jsonify({"success": False, "status": "disabled", "error": "step-up is disabled (monitor-only)"}), 409
    keystrokes = data.get("keystrokes")
    if not isinstance(keystrokes, list):
        return jsonify({"success": False, "error": "Missing required fields"}), 400
    if _client() is None:
        return jsonify({"success": False, "error": "Database not available"}), 503
    uid, sid = payload["uid"], payload["sid"]
    with AUTHENTICATOR.user_lock(uid):
        out = AUTHENTICATOR.step_up(uid, sid, data.get("challenge_id"), keystrokes, get_active_pattern(uid))
    if out.get("status") == "no_valid_challenge":
        return jsonify(out), 409
    if out.get("recommended_action") == "lock_recommended":
        TOKENS.revoke(sid)                                    # server-side enforcement
        out["session_revoked"] = True
    logger.info("STEP_UP user=%s verified=%s status=%s", uid, out.get("verified"), out.get("status"))
    return jsonify(out)


@behavioral_v2_bp.route("/api/session/logout", methods=["POST"])
def session_logout():
    payload = TOKENS.verify(bearer(request))
    if payload is not None:
        TOKENS.revoke(payload["sid"])
    return jsonify({"success": True})


def require_session_owner(body_user_id):
    """Always-on ownership check for profile updates, independent of step-up.
    None if the request carries a valid server session for body_user_id;
    otherwise (response, status): 401 without/with an invalid session, 403 for
    another user's id, 400 if no user id is given."""
    payload = TOKENS.verify(bearer(request))
    if payload is None:
        return jsonify({"success": False, "error": "authentication required"}), 401
    if body_user_id is None:
        return jsonify({"success": False, "error": "User ID required"}), 400
    if str(body_user_id) != payload["uid"]:
        logger.warning("CROSS_USER_PROFILE_UPDATE_REJECTED token_uid=%s body_uid=%s", payload["uid"], body_user_id)
        return jsonify({"success": False, "error": "user mismatch"}), 403
    return None


def sensitive_operation_guard(body_user_id):
    """None if allowed; otherwise (response, status).  No effect in monitor-only mode."""
    if not AUTHENTICATOR.enabled():
        return None
    payload = TOKENS.verify(bearer(request))
    if payload is None:
        return jsonify({"success": False, "error": "authentication required"}), 401
    if body_user_id is not None and str(body_user_id) != payload["uid"]:
        return jsonify({"success": False, "error": "user mismatch"}), 403
    with AUTHENTICATOR.user_lock(payload["uid"]):
        pending = AUTHENTICATOR.step_up_pending(payload["uid"], payload.get("strong_at"))
    if pending:
        return jsonify({"success": False, "error": "step_up_required"}), 403
    return None
