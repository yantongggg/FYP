"""Continuous authentication v2: explicit missing data and risk-based step-up.

Replaces the legacy /api/behavioral-check logic, which
  * fused keystroke (0.6) and mouse (0.4) similarities with unvalidated fixed
    weights,
  * used a constant 120 ms dwell for the probe and mixed px/s and px/ms,
  * substituted default scores (0.5 for a missing modality, 0.8 for
    "insufficient data") and a default template when none was enrolled.

Here every modality reports a status; a modality without enrolment or enough
data contributes NO evidence.  Behavioural signals only raise the risk level
and request a step-up (typing the reference sentence, verified by the
benchmarked keystroke detector).  Only repeated failed step-ups recommend a
lock.  No fused similarity is produced.
"""
from __future__ import annotations

import threading
import time

import numpy as np

from ml_models import keystroke_auth as K
from ml_models import mouse_auth as MA


class ContinuousAuthenticator:
    def __init__(self, cfg, clock=time.time):
        self.cfg = cfg
        self.clock = clock
        self.state = {}
        self.lock = threading.Lock()

    def _user(self, uid):
        now = self.clock()
        ttl = self.cfg["continuous"]["state_ttl_seconds"]
        with self.lock:
            s = self.state.get(uid)
            if s is None or now - s["updated"] > ttl:
                s = {"mouse_scores": [], "failed_step_ups": 0, "step_up_pending": False, "updated": now}
                self.state[uid] = s
            s["updated"] = now
            return s

    # ------------------------------------------------------------ monitoring
    def evaluate(self, uid, behavioral_data, pattern):
        """Return (response dict, updated pattern or None if unchanged)."""
        cfg = self.cfg
        s = self._user(uid)
        pattern = dict(pattern or {})
        updated = False
        out = {"engine": "v2", "modalities": {}}

        # mouse
        mc = cfg["mouse"]
        events = [m for m in (behavioral_data or {}).get("mouseMovements", []) if "timestamp" in m]
        mouse_model = pattern.get("mouse_v2") or {"status": "enrolling", "buffer": []}
        if len(events) < mc["window_events"]:
            out["modalities"]["mouse"] = {"status": "insufficient_data", "events": len(events),
                                          "required": mc["window_events"]}
        else:
            feats = MA.window_features(events[-mc["window_events"]:])
            if mouse_model.get("status") != "ready":
                buf = mouse_model.get("buffer", []) + [feats.tolist()]
                fitted = MA.fit([np.asarray(b) for b in buf], cfg)
                if fitted["status"] == "ready":
                    mouse_model = fitted
                else:
                    mouse_model = {"status": "enrolling", "buffer": buf[-mc["max_enrolment_windows"]:]}
                pattern["mouse_v2"] = mouse_model
                updated = True
                out["modalities"]["mouse"] = {"status": mouse_model["status"],
                                              "enrolment_windows": len(buf), "required": mc["min_enrolment_windows"]}
            else:
                sc = float(MA.decision(mouse_model, feats)[0])
                s["mouse_scores"] = (s["mouse_scores"] + [sc])[-mc["aggregate_windows"]:]
                agg = MA.aggregate(s["mouse_scores"], mc["aggregate_windows"])
                status = ("accumulating" if agg is None else
                          "consistent" if agg >= mouse_model["threshold"] else "inconsistent")
                out["modalities"]["mouse"] = {"status": status, "window_score": sc, "aggregated_score": agg,
                                              "threshold": mouse_model["threshold"],
                                              "windows_aggregated": len(s["mouse_scores"]),
                                              "role": "advisory"}

        # free-text keystrokes (advisory only)
        kc = cfg["keystroke"]
        ft = pattern.get("keystroke_free_text_v2")
        keys = (behavioral_data or {}).get("keystrokes", [])
        if not ft:
            out["modalities"]["keystroke_free_text"] = {"status": "not_enrolled"}
        else:
            r = K.free_text_score(ft["digraphs"], keys, kc["free_text_min_shared_digraphs"])
            if r["status"] == "scored":
                r["threshold"] = ft["threshold"]
                r["status"] = "consistent" if r["score"] >= ft["threshold"] else "inconsistent"
            r["role"] = "advisory"
            out["modalities"]["keystroke_free_text"] = r

        inconsistent = [m for m, v in out["modalities"].items() if v["status"] == "inconsistent"]
        enabled = bool(cfg["continuous"].get("step_up_enabled", False))
        if s["failed_step_ups"] >= cfg["continuous"]["max_failed_step_ups"]:
            risk, action = "high", "lock_recommended"
        elif inconsistent or s["step_up_pending"]:
            risk, action = "elevated", "step_up"
            if enabled:
                s["step_up_pending"] = True
        else:
            risk, action = "low", "none"
        out["would_step_up"] = action == "step_up"
        out["mode"] = "step_up_enabled" if enabled else "monitor_only"
        if not enabled and action == "step_up":
            action = "none"     # monitor-only: report the risk, do not interrupt the user
        evidence = [m for m, v in out["modalities"].items() if v["status"] in ("consistent", "inconsistent")]
        out.update({
            "success": True, "risk_level": risk, "recommended_action": action,
            "evidence_modalities": evidence, "inconsistent_modalities": inconsistent,
            # legacy-compatible fields (no fused similarity is fabricated)
            "similarity_score": None, "is_anomaly": risk != "low", "is_critical": risk == "high",
            "action_taken": {"none": "elevated_risk_logged" if risk == "elevated" else "passed",
                             "step_up": "step_up_required",
                             "lock_recommended": "lock_recommended"}[action],
            "severity": {"low": "low", "elevated": "medium", "high": "critical"}[risk],
        })
        return out, (pattern if updated else None)

    # ------------------------------------------------------------ step-up
    def step_up(self, uid, keystroke_events, pattern):
        """Verify the reference sentence against the keystroke template."""
        kc = self.cfg["keystroke"]
        s = self._user(uid)
        feats, why = K.extract_fixed_text_features(keystroke_events, kc["reference_text"],
                                                   kc["reject_samples_with_corrections"])
        if feats is None:
            return {"success": True, "verified": False, "status": "invalid_sample", "reason": why,
                    "counts_as_failure": False, "failed_step_ups": s["failed_step_ups"]}
        r = K.verify((pattern or {}).get("keystroke_v2"), feats)
        if r["status"] != "scored":
            return {"success": True, "verified": False, "status": r["status"], "counts_as_failure": False,
                    "failed_step_ups": s["failed_step_ups"]}
        with self.lock:
            if r["accepted"]:
                s.update(failed_step_ups=0, step_up_pending=False, mouse_scores=[])
            else:
                s["failed_step_ups"] += 1
        action = ("lock_recommended" if s["failed_step_ups"] >= self.cfg["continuous"]["max_failed_step_ups"]
                  else "none" if r["accepted"] else "retry")
        return {"success": True, "verified": bool(r["accepted"]), "status": "scored", "score": r["score"],
                "threshold": r["threshold"], "failed_step_ups": s["failed_step_ups"], "recommended_action": action}
