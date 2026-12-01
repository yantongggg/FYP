"""Continuous authentication v2: explicit missing data and risk-based step-up.

Replaces the legacy /api/behavioral-check logic (fixed 0.6/0.4 fusion, constant
120 ms dwell, px/s vs px/ms, default scores 0.5/0.8, default template).

Security properties (PR #3 remediation):
  * the caller (routes/behavioral_v2.py) passes the user id and session id
    from a verified server-issued token, never from the request body;
  * monitoring state is isolated per (user, session); only the failed
    step-up counter is per user, so a new session cannot reset it;
  * evidence is de-duplicated: only events newer than the last consumed event
    of the session are used, windows are formed server-side from consecutive
    new events, and enrolment windows carry a content hash so the same window
    can never count twice;
  * progressive mouse enrolment only accepts windows from a session whose last
    STRONG authentication (password + liveness + face) is recent, caps windows
    per session and requires windows from >= min_enrolment_sessions sessions;
  * monitor-only (step_up_enabled = false) is an invariant: no 'step_up' or
    'lock_recommended' action, no challenge, and step-up attempts are refused
    without touching any counter or state;
  * when enabled, step-up is bound to a server-issued, single-use, expiring
    challenge; a keystroke step-up clears the challenge but is NOT a strong
    authentication; a fresh biometric login (strong_at strictly after the challenge) is
    the stronger fallback and also clears it.
"""
from __future__ import annotations

import hashlib
import json
import secrets
import threading
import time
from collections import defaultdict

import numpy as np

from ml_models import keystroke_auth as K
from ml_models import mouse_auth as MA

_EV_FIELDS = ("type", "x", "y", "timestamp")


def window_hash(events):
    canon = [[e.get(k) for k in _EV_FIELDS] for e in events]
    return hashlib.sha256(json.dumps(canon, separators=(",", ":")).encode()).hexdigest()


class ContinuousAuthenticator:
    def __init__(self, cfg, clock=time.time):
        self.cfg = cfg
        self.clock = clock
        self.sessions = {}                      # (uid, sid) -> monitoring state
        self.users = {}                         # uid -> step-up state
        self._locks = defaultdict(threading.Lock)
        self._meta = threading.Lock()

    # ------------------------------------------------------------ state
    def user_lock(self, uid):
        with self._meta:
            return self._locks[uid]

    def _session(self, uid, sid):
        now = self.clock()
        ttl = self.cfg["continuous"]["state_ttl_seconds"]
        s = self.sessions.get((uid, sid))
        if s is None or now - s["updated"] > ttl:
            s = {"last_mouse_ts": float("-inf"), "pending_mouse": [], "mouse_scores": [],
                 "last_key_ts": float("-inf"), "enrolled_windows": 0, "updated": now}
            self.sessions[(uid, sid)] = s
        s["updated"] = now
        return s

    def _user(self, uid):
        u = self.users.get(uid)
        if u is None:
            u = {"failed_step_ups": 0, "challenge": None, "last_satisfied_at": None}
            self.users[uid] = u
        return u

    def enabled(self):
        return bool(self.cfg["continuous"].get("step_up_enabled", False))

    # ------------------------------------------------------------ monitoring
    def evaluate(self, uid, sid, behavioral_data, pattern, strong_at=None):
        """Return (response dict, updated pattern or None).  Caller holds user_lock(uid)."""
        cfg, mc = self.cfg, self.cfg["mouse"]
        now = self.clock()
        s = self._session(uid, sid)
        u = self._user(uid)
        pattern = json.loads(json.dumps(pattern or {}))
        updated = False
        out = {"engine": "v2", "modalities": {}}

        # --- mouse: consume only NEW events of this session, form windows server-side
        events = sorted((m for m in (behavioral_data or {}).get("mouseMovements", [])
                         if isinstance(m, dict) and isinstance(m.get("timestamp"), (int, float))),
                        key=lambda m: float(m["timestamp"]))
        new = [m for m in events if float(m["timestamp"]) > s["last_mouse_ts"]]
        if new:
            s["last_mouse_ts"] = float(new[-1]["timestamp"])
            s["pending_mouse"] = (s["pending_mouse"] + new)[-5 * mc["window_events"]:]
        windows = []
        while len(s["pending_mouse"]) >= mc["window_events"]:
            windows.append(s["pending_mouse"][:mc["window_events"]])
            s["pending_mouse"] = s["pending_mouse"][mc["window_events"]:]
        model = pattern.get("mouse_v2") or {"status": "enrolling", "buffer": []}
        mouse = {"new_events": len(new), "pending_events": len(s["pending_mouse"]), "windows_formed": len(windows)}
        if model.get("status") != "ready":
            recent_strong = strong_at is not None and now - strong_at <= mc["enrolment_strong_auth_max_age_s"]
            buf = model.get("buffer", [])
            seen = {b["h"] for b in buf}
            added = 0
            for w in windows:
                if not recent_strong or s["enrolled_windows"] >= mc["enrolment_windows_per_session"]:
                    break
                h = window_hash(w)
                if h in seen:
                    continue
                buf.append({"f": MA.window_features(w).tolist(), "h": h,
                            "s": hashlib.sha256(sid.encode()).hexdigest()[:16]})
                seen.add(h)
                s["enrolled_windows"] += 1
                added += 1
            n_sessions = len({b["s"] for b in buf})
            status = "enrolling"
            if added:
                if n_sessions >= mc["min_enrolment_sessions"]:
                    fitted = MA.fit([np.asarray(b["f"]) for b in buf], cfg)
                    if fitted["status"] == "ready":
                        fitted["enrolment_sessions"] = n_sessions
                        model, status = fitted, "ready"
                if status != "ready":
                    model = {"status": "enrolling", "buffer": buf[-mc["max_enrolment_windows"]:]}
                pattern["mouse_v2"] = model
                updated = True
            mouse.update({"status": "enrolling" if status != "ready" else "enrolled",
                          "enrolment_windows": len(buf), "enrolment_sessions": n_sessions,
                          "required_windows": mc["min_enrolment_windows"],
                          "required_sessions": mc["min_enrolment_sessions"],
                          "enrolment_allowed": recent_strong,
                          "windows_added": added})
            if windows and not recent_strong:
                mouse["note"] = "enrolment paused: requires a recent strong (biometric) authentication"
        else:
            for w in windows:
                s["mouse_scores"] = (s["mouse_scores"] + [float(MA.decision(model, MA.window_features(w))[0])]
                                     )[-mc["aggregate_windows"]:]
            agg = MA.aggregate(s["mouse_scores"], mc["aggregate_windows"])
            mouse.update({"status": ("insufficient_data" if not windows and agg is None else
                                     "accumulating" if agg is None else
                                     "consistent" if agg >= model["threshold"] else "inconsistent"),
                          "aggregated_score": agg, "threshold": model["threshold"],
                          "windows_aggregated": len(s["mouse_scores"]), "role": "advisory"})
        out["modalities"]["mouse"] = mouse

        # --- free-text keystrokes (advisory): only keystrokes newer than the last check
        ft = pattern.get("keystroke_free_text_v2")
        keys = [k for k in (behavioral_data or {}).get("keystrokes", [])
                if isinstance(k, dict) and isinstance(k.get("timestamp"), (int, float))
                and float(k["timestamp"]) > s["last_key_ts"]]
        if keys:
            s["last_key_ts"] = max(float(k["timestamp"]) for k in keys)
        if not ft:
            out["modalities"]["keystroke_free_text"] = {"status": "not_enrolled"}
        else:
            r = K.free_text_score(ft["digraphs"], keys, cfg["keystroke"]["free_text_min_shared_digraphs"])
            if r["status"] == "scored":
                r["threshold"] = ft["threshold"]
                r["status"] = "consistent" if r["score"] >= ft["threshold"] else "inconsistent"
            r["role"] = "advisory"
            out["modalities"]["keystroke_free_text"] = r

        # --- risk and action
        inconsistent = [m for m, v in out["modalities"].items() if v["status"] == "inconsistent"]
        risk = "elevated" if inconsistent else "low"
        action, challenge_id = "none", None
        if self.enabled():
            ch = u["challenge"]
            if ch and strong_at is not None and strong_at > ch["issued_at"]:
                u["challenge"], u["last_satisfied_at"] = None, now        # fallback: fresh biometric login
                ch = None
            if u["failed_step_ups"] >= cfg["continuous"]["max_failed_step_ups"]:
                risk, action = "high", "lock_recommended"
            elif inconsistent or (ch and ch["expires_at"] > now):
                if not ch or ch["expires_at"] <= now:
                    ch = {"id": secrets.token_urlsafe(24), "issued_at": now, "sid": sid,
                          "expires_at": now + cfg["continuous"]["step_up_challenge_ttl_s"]}
                    u["challenge"] = ch
                risk, action, challenge_id = "elevated", "step_up", ch["id"]
        evidence = [m for m, v in out["modalities"].items() if v["status"] in ("consistent", "inconsistent")]
        out.update({
            "success": True, "mode": "step_up_enabled" if self.enabled() else "monitor_only",
            "risk_level": risk, "would_step_up": bool(inconsistent), "recommended_action": action,
            "step_up_challenge_id": challenge_id,
            "evidence_modalities": evidence, "inconsistent_modalities": inconsistent,
            "similarity_score": None, "is_anomaly": risk != "low", "is_critical": risk == "high",
            "action_taken": {"none": "elevated_risk_logged" if risk == "elevated" else "passed",
                             "step_up": "step_up_required", "lock_recommended": "lock_recommended"}[action],
            "severity": {"low": "low", "elevated": "medium", "high": "critical"}[risk],
        })
        assert self.enabled() or action == "none"            # monitor-only invariant
        return out, (pattern if updated else None)

    # ------------------------------------------------------------ step-up
    def step_up_pending(self, uid, strong_at=None):
        """True when an unresolved, unexpired challenge exists (used by sensitive-operation guards)."""
        if not self.enabled():
            return False
        u = self._user(uid)
        ch = u["challenge"]
        if ch is None:
            return u["failed_step_ups"] >= self.cfg["continuous"]["max_failed_step_ups"]
        if strong_at is not None and strong_at > ch["issued_at"]:
            return False
        return True

    def step_up(self, uid, sid, challenge_id, keystroke_events, pattern):
        """Verify the reference sentence for a pending challenge.  Caller holds user_lock(uid)."""
        if not self.enabled():
            return {"success": False, "status": "disabled", "verified": False,
                    "error": "step-up is disabled (monitor-only)"}
        u = self._user(uid)
        now = self.clock()
        ch = u["challenge"]
        if not ch or not challenge_id or ch["id"] != challenge_id or ch["sid"] != sid or ch["expires_at"] <= now:
            return {"success": False, "status": "no_valid_challenge", "verified": False,
                    "failed_step_ups": u["failed_step_ups"]}
        kc = self.cfg["keystroke"]
        feats, why = K.extract_fixed_text_features(keystroke_events, kc["reference_text"],
                                                   kc["reject_samples_with_corrections"])
        if feats is None:
            return {"success": True, "verified": False, "status": "invalid_sample", "reason": why,
                    "counts_as_failure": False, "failed_step_ups": u["failed_step_ups"]}
        r = K.verify((pattern or {}).get("keystroke_v2"), feats)
        if r["status"] != "scored":
            return {"success": True, "verified": False, "status": r["status"], "counts_as_failure": False,
                    "failed_step_ups": u["failed_step_ups"], "fallback": "biometric_login"}
        u["challenge"] = None                                   # single use
        if r["accepted"]:
            u["failed_step_ups"], u["last_satisfied_at"] = 0, now
            action = "none"
        else:
            u["failed_step_ups"] += 1
            action = ("lock_recommended" if u["failed_step_ups"] >= self.cfg["continuous"]["max_failed_step_ups"]
                      else "retry")
            if action == "retry":                                 # identity still unproven: new single-use challenge
                u["challenge"] = {"id": secrets.token_urlsafe(24), "issued_at": now, "sid": sid,
                                  "expires_at": now + self.cfg["continuous"]["step_up_challenge_ttl_s"]}
        return {"success": True, "verified": bool(r["accepted"]), "status": "scored", "score": r["score"],
                "threshold": r["threshold"], "failed_step_ups": u["failed_step_ups"],
                "recommended_action": action, "fallback": "biometric_login",
                "next_challenge_id": u["challenge"]["id"] if u["challenge"] else None}
