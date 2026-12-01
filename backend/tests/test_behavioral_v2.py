"""Regression tests for behavioural authentication v2 and the face-threshold config.

Unit-level inputs are hand-built event streams (test fixtures, not data).
No database, camera or real biometric data are used.
"""
import asyncio
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from ml_models import auth_config, keystroke_auth as K, mouse_auth as MA  # noqa: E402
from ml_models.continuous_auth import ContinuousAuthenticator  # noqa: E402

CFG = auth_config.load_config()
REF = "ab c."


def typing(text, holds=80, gap=150, jitter=0.0, rng=None, extra=None):
    rng = rng or np.random.default_rng(0)
    ev, t = [], 1000.0
    for ch in text:
        h = holds + jitter * rng.standard_normal()
        ev.append({"key": ch, "code": f"K{ord(ch)}", "timestamp": t, "type": "keydown"})
        ev.append({"key": ch, "code": f"K{ord(ch)}", "timestamp": t + max(h, 5), "type": "keyup"})
        t += gap + jitter * rng.standard_normal()
    return ev + (extra or [])


class KeystrokeTests(unittest.TestCase):
    def test_features_layout_and_values(self):
        f, why = K.extract_fixed_text_features(typing(REF), REF)
        self.assertIsNone(why)
        n = len(REF)
        self.assertEqual(f.size, 3 * n - 2)
        self.assertTrue(np.allclose(f[:n], 80))           # holds
        self.assertTrue(np.allclose(f[n:2 * n - 1], 150))  # down-down
        self.assertTrue(np.allclose(f[2 * n - 1:], 70))    # up-down

    def test_rejects_corrections_mismatch_and_missing_release(self):
        ev = typing(REF, extra=[{"key": "Backspace", "code": "Backspace", "timestamp": 99999, "type": "keydown"}])
        self.assertEqual(K.extract_fixed_text_features(ev, REF)[1], "corrections")
        self.assertEqual(K.extract_fixed_text_features(typing("ab c!"), REF)[1], "text_mismatch")
        ev = [e for e in typing(REF) if not (e["type"] == "keyup" and e["key"] == "c")]
        self.assertEqual(K.extract_fixed_text_features(ev, REF)[1], "missing_keyup")

    def test_modifiers_and_autorepeat_ignored(self):
        ev = typing("Ab")
        ev.insert(0, {"key": "Shift", "code": "ShiftLeft", "timestamp": 990, "type": "keydown"})
        ev.append({"key": "b", "code": "K98", "timestamp": 1160, "type": "keydown"})  # auto-repeat while held
        f, why = K.extract_fixed_text_features(ev, "Ab")
        self.assertIsNone(why)

    def test_enrolment_needs_minimum_samples_and_is_json(self):
        cfg = json.loads(json.dumps(CFG))
        cfg["keystroke"]["reference_text"] = REF
        rng = np.random.default_rng(1)
        samples = [typing(REF, jitter=8, rng=rng) for _ in range(4)]
        self.assertEqual(K.enrol_from_events(samples, cfg)["status"], "insufficient_data")
        samples += [typing(REF, jitter=8, rng=rng) for _ in range(4)]
        t = K.enrol_from_events(samples, cfg)
        self.assertEqual(t["status"], "ready")
        json.dumps(t)
        same, _ = K.extract_fixed_text_features(typing(REF, jitter=8, rng=rng), REF)
        other, _ = K.extract_fixed_text_features(typing(REF, holds=200, gap=400), REF)
        self.assertTrue(K.verify(t, same)["accepted"])
        self.assertFalse(K.verify(t, other)["accepted"])
        self.assertEqual(K.verify(None, same)["status"], "not_enrolled")


def mouse_window(speed=1.0, n=100, seed=0, t0=0.0):
    rng = np.random.default_rng(seed)
    ev, x, y, t = [], 100.0, 100.0, t0
    for i in range(n):
        t += 210 + 20 * rng.random()
        x += speed * 40 * rng.standard_normal()
        y += speed * 40 * rng.standard_normal()
        ev.append({"x": int(round(x / 10) * 10), "y": int(round(y / 10) * 10), "timestamp": t,
                   "type": "click" if i % 25 == 0 else "mousemove"})
    return ev


class MouseTests(unittest.TestCase):
    def test_velocity_is_px_per_second(self):
        ev = [{"x": 0, "y": 0, "timestamp": 0, "type": "mousemove"},
              {"x": 30, "y": 40, "timestamp": 100, "type": "mousemove"},
              {"x": 60, "y": 80, "timestamp": 200, "type": "mousemove"},
              {"x": 90, "y": 120, "timestamp": 300, "type": "mousemove"}]
        f = MA.window_features(ev)
        self.assertAlmostEqual(f[MA.FEATURES.index("v_mean")], 500.0)

    def test_json_model_matches_sklearn_decision(self):
        from sklearn.svm import OneClassSVM
        X = np.vstack([MA.window_features(mouse_window(seed=s)) for s in range(30)])
        m = MA.fit(list(X), CFG)
        self.assertEqual(m["status"], "ready")
        json.dumps(m)
        Z = (X - np.asarray(m["mean"])) / np.asarray(m["scale"])
        ref = OneClassSVM(nu=0.1, kernel="rbf", gamma=m["gamma"]).fit(Z).decision_function(Z)
        self.assertTrue(np.allclose(MA.decision(m, X), ref, atol=1e-8))

    def test_enrolling_until_minimum(self):
        X = [MA.window_features(mouse_window(seed=s)) for s in range(5)]
        self.assertEqual(MA.fit(X, CFG)["status"], "enrolling")


class ContinuousTests(unittest.TestCase):
    """Engine behaviour with step-up enabled (mechanism under test)."""

    def setUp(self):
        self.cfg = json.loads(json.dumps(CFG))
        self.cfg["keystroke"]["reference_text"] = REF
        self.cfg["continuous"]["step_up_enabled"] = True
        self.cfg["mouse"]["min_enrolment_sessions"] = 1
        self.now = [10_000.0]
        self.auth = ContinuousAuthenticator(self.cfg, clock=lambda: self.now[0])

    def feed(self, pattern, n, speed=1.0, sid="s1", seed0=0, t0=0.0, strong_at=None):
        out = None
        for k in range(n):
            ev = mouse_window(speed=speed, seed=seed0 + k, t0=t0 + k * 100_000)
            out, upd = self.auth.evaluate("u", sid, {"mouseMovements": ev}, pattern,
                                          strong_at=self.now[0] if strong_at is None else strong_at)
            pattern = upd or pattern
        return out, pattern

    def test_no_default_scores_when_data_missing(self):
        out, _ = self.auth.evaluate("u", "s1", {"keystrokes": [], "mouseMovements": mouse_window(n=10)}, {})
        self.assertIsNone(out["similarity_score"])
        self.assertEqual(out["evidence_modalities"], [])
        self.assertEqual(out["risk_level"], "low")
        self.assertEqual(out["modalities"]["keystroke_free_text"]["status"], "not_enrolled")

    def test_progressive_enrolment_then_inconsistent_requests_step_up(self):
        out, pattern = self.feed({}, self.cfg["mouse"]["min_enrolment_windows"])
        self.assertEqual(pattern["mouse_v2"]["status"], "ready")
        out, _ = self.feed(pattern, self.cfg["mouse"]["aggregate_windows"], speed=12.0, seed0=100, t0=1e8)
        self.assertEqual(out["modalities"]["mouse"]["status"], "inconsistent")
        self.assertEqual(out["recommended_action"], "step_up")
        self.assertTrue(out["step_up_challenge_id"])

    def test_step_up_success_clears_and_failures_lock(self):
        rng = np.random.default_rng(3)
        pattern = {"keystroke_v2": K.enrol_from_events([typing(REF, jitter=8, rng=rng) for _ in range(6)], self.cfg)}
        ch = self._challenge()
        ok = self.auth.step_up("u", "s1", ch, typing(REF), pattern)
        self.assertTrue(ok["verified"])
        self.assertIsNone(self.auth.users["u"]["challenge"])
        ch = self._challenge()
        bad = None
        for _ in range(self.cfg["continuous"]["max_failed_step_ups"]):
            bad = self.auth.step_up("u", "s1", ch, typing(REF, holds=250, gap=500), pattern)
            ch = bad.get("next_challenge_id")
        self.assertEqual(bad["recommended_action"], "lock_recommended")
        out, _ = self.auth.evaluate("u", "s1", {"mouseMovements": []}, pattern)
        self.assertEqual(out["recommended_action"], "lock_recommended")

    def test_invalid_sample_is_not_a_failure(self):
        ch = self._challenge()
        r = self.auth.step_up("u", "s1", ch, typing("wrong"), {"keystroke_v2": None})
        self.assertFalse(r["verified"])
        self.assertFalse(r["counts_as_failure"])
        self.assertEqual(self.auth.users["u"]["failed_step_ups"], 0)

    def _challenge(self):
        self.auth._user("u")["challenge"] = {"id": "c-" + str(len(self.auth.users)), "issued_at": self.now[0],
                                            "sid": "s1", "expires_at": self.now[0] + 300}
        return self.auth.users["u"]["challenge"]["id"]


class MonitorOnlyDefaultTests(unittest.TestCase):
    def test_shipped_config_is_monitor_only(self):
        self.assertFalse(CFG["continuous"]["step_up_enabled"])
        cfg = json.loads(json.dumps(CFG))
        cfg["mouse"]["min_enrolment_sessions"] = 1
        auth = ContinuousAuthenticator(cfg)
        pattern = {}
        for s in range(cfg["mouse"]["min_enrolment_windows"]):
            _, upd = auth.evaluate("m", "s", {"mouseMovements": mouse_window(seed=s, t0=s * 100_000)}, pattern,
                                   strong_at=auth.clock())
            pattern = upd or pattern
        for s in range(cfg["mouse"]["aggregate_windows"]):
            out, _ = auth.evaluate("m", "s", {"mouseMovements": mouse_window(speed=12.0, seed=200 + s,
                                                                             t0=1e8 + s * 100_000)}, pattern)
        self.assertEqual(out["risk_level"], "elevated")
        self.assertTrue(out["would_step_up"])
        self.assertEqual(out["recommended_action"], "none")
        self.assertIsNone(out["step_up_challenge_id"])
        self.assertEqual(out["mode"], "monitor_only")


class FaceConfigTests(unittest.TestCase):
    def test_default_and_env_override(self):
        self.assertEqual(auth_config.face_login_threshold(CFG), CFG["face"]["login_similarity_threshold"])
        with patch.dict(os.environ, {"FACE_LOGIN_THRESHOLD": "0.42"}):
            self.assertAlmostEqual(auth_config.face_login_threshold(CFG), 0.42)
        with patch.dict(os.environ, {"FACE_LOGIN_THRESHOLD": "1.5"}):
            with self.assertRaises(ValueError):
                auth_config.face_login_threshold(CFG)

    def test_calibration_tool(self):
        sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
        import calibrate_face_threshold as C
        rows = [(1, 0.6)] * 50 + [(0, 0.1)] * 100
        self.assertEqual(C.calibrate(rows, 0.001)["status"], "insufficient_impostor_data")
        rows = [(1, 0.7)] * 90 + [(1, 0.3)] * 10 + [(0, 0.2)] * 2999 + [(0, 0.5)]
        r = C.calibrate(rows, 0.001)
        self.assertEqual(r["status"], "ok")
        self.assertLessEqual(r["achieved_far"], 0.001)
        self.assertAlmostEqual(r["threshold"], 0.3)    # smallest threshold with FAR <= 0.001
        self.assertAlmostEqual(r["frr"], 0.0)          # genuine scores at 0.3 are accepted (>=)
        with tempfile.TemporaryDirectory() as d:
            cfg = Path(d) / "c.json"
            cfg.write_text(json.dumps(CFG))
            csvp = Path(d) / "s.csv"
            csvp.write_text("label,similarity\n" + "\n".join(f"{y},{s}" for y, s in rows))
            self.assertEqual(C.main([str(csvp), "--source", "unit", "--config", str(cfg)]), 0)
            self.assertEqual(json.loads(cfg.read_text())["face"]["calibration"], None)   # no --write: unchanged
            C.main([str(csvp), "--source", "unit", "--config", str(cfg), "--write"])
            self.assertEqual(json.loads(cfg.read_text())["face"]["calibration"]["source"], "unit")


class EndpointTests(unittest.TestCase):
    def setUp(self):
        from flask import Flask
        from routes import behavioral_v2 as BV
        from utils.session_tokens import SessionTokens
        self.BV = BV
        saved = (BV.AUTHENTICATOR, BV.TOKENS, dict(BV._SUPABASE))
        self.addCleanup(lambda: (setattr(BV, "AUTHENTICATOR", saved[0]), setattr(BV, "TOKENS", saved[1]),
                                 BV._SUPABASE.update(saved[2])))
        self.rows = []
        rows = self.rows

        class Q:
            def __init__(q):
                q.f, q.upd = {}, None

            def select(q, *a, **k):
                return q

            def eq(q, c, v):
                q.f[c] = v
                return q

            def limit(q, *a):
                return q

            def update(q, d):
                q.upd = d
                return q

            def execute(q):
                hit = [r for r in rows if all(r.get(c) == v for c, v in q.f.items())]
                if q.upd:
                    for r in hit:
                        r.update(json.loads(json.dumps(q.upd)))
                return SimpleNamespace(data=hit)
        BV.init_behavioral_v2(SimpleNamespace(client=SimpleNamespace(table=lambda n: Q())))
        BV.AUTHENTICATOR = ContinuousAuthenticator(CFG)
        BV.TOKENS = SessionTokens("x" * 40)
        app = Flask("t")
        app.add_url_rule("/api/behavioral-check", view_func=BV.behavioral_check_v2, methods=["POST"])
        app.register_blueprint(BV.behavioral_v2_bp)
        self.c = app.test_client()
        self.tok = BV.TOKENS.issue("u", "password+liveness+face", strong=True)

    def h(self, tok=None):
        return {"Authorization": f"Bearer {tok or self.tok}"}

    def test_unenrolled_user_gets_no_default_pass(self):
        r = self.c.post("/api/behavioral-check", json={"behavioralData": {"keystrokes": []}}, headers=self.h()).get_json()
        self.assertEqual(r["action_taken"], "not_enrolled")
        self.assertIsNone(r["similarity_score"])

    def test_mouse_enrolment_is_persisted_for_token_user(self):
        self.rows.append({"user_id": "u", "is_active": True, "pattern_data": {"mouse_v2": {"status": "enrolling", "buffer": []}}})
        self.c.post("/api/behavioral-check", json={"behavioralData": {"mouseMovements": mouse_window()}}, headers=self.h())
        self.assertEqual(len(self.rows[0]["pattern_data"]["mouse_v2"]["buffer"]), 1)

    def test_reauth_refused_in_monitor_only(self):
        self.rows.append({"user_id": "u", "is_active": True, "pattern_data": {}})
        r = self.c.post("/api/behavioral-reauth", json={"keystrokes": typing(CFG["keystroke"]["reference_text"])},
                        headers=self.h())
        self.assertEqual(r.status_code, 409)
        self.assertEqual(self.c.post("/api/behavioral-reauth", json={}).status_code, 401)


def _have_full_backend():
    try:
        import utils.supabase_manager  # noqa: F401  (needs supabase, cv2, face_recognition)
        return True
    except Exception:
        return False


@unittest.skipUnless(_have_full_backend(), "full backend dependencies not installed")
class EnrolmentStorageTests(unittest.TestCase):
    def test_v2_registration_requires_valid_samples(self):
        from flask import Flask
        from utils.supabase_manager import SupabaseManager
        m = SupabaseManager.__new__(SupabaseManager)
        m.client = None
        ref = CFG["keystroke"]["reference_text"]
        with Flask("t").test_request_context("/"):
            bad = asyncio.run(m.store_behavioral_pattern("u", {"keystrokes": [], "mouseMovements": []}))
            self.assertFalse(bad["success"])
            rng = np.random.default_rng(5)
            good = asyncio.run(m.store_behavioral_pattern("u", {
                "keystrokes": [], "mouseMovements": [],
                "enrolmentSamples": [typing(ref, jitter=8, rng=rng) for _ in range(CFG["keystroke"]["min_enrolment_samples"])]}))
            self.assertTrue(good["success"], good)


if __name__ == "__main__":
    unittest.main()
