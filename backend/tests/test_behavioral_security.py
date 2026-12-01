"""Negative security regression tests for PR #3 remediation (behavioural v2).

Covers: server-side session authentication, identity from the token,
cross-user isolation, the monitor-only invariant, strong-auth-bound
enrolment, de-duplication of evidence, session isolation, concurrent
updates, challenge-bound step-up, server-side lock, the biometric fallback
and the sensitive-operation guard.  Inputs are hand-built fixtures.
"""
import json
import sys
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from ml_models import auth_config  # noqa: E402
from ml_models import keystroke_auth as K  # noqa: E402
from ml_models.continuous_auth import ContinuousAuthenticator, window_hash  # noqa: E402
from utils.session_tokens import SessionTokens  # noqa: E402
from test_behavioral_v2 import mouse_window, typing  # noqa: E402

CFG = auth_config.load_config()
SECRET = "s" * 48


def cfg_with(**cont):
    c = json.loads(json.dumps(CFG))
    c["continuous"].update(cont)
    return c


class Clock:
    def __init__(self, t=1_000_000.0):
        self.t = t

    def __call__(self):
        return self.t


# ======================================================================= tokens
class TokenTests(unittest.TestCase):
    def test_forged_tampered_expired_revoked(self):
        clk = Clock()
        T = SessionTokens(SECRET, ttl_s=60, clock=clk)
        tok = T.issue("alice", "password+liveness+face", strong=True)
        self.assertEqual(T.verify(tok)["uid"], "alice")
        self.assertIsNone(SessionTokens("t" * 48, clock=clk).verify(tok))              # other secret
        body, sig = tok.split(".")
        import base64
        forged = base64.urlsafe_b64encode(json.dumps({"uid": "bob", "sid": "x", "iat": 0, "exp": 9e12,
                                                      "method": "m", "strong_at": 0}).encode()).rstrip(b"=").decode()
        self.assertIsNone(T.verify(forged + "." + sig))                                # tampered payload
        self.assertIsNone(T.verify(None))
        self.assertIsNone(T.verify("garbage"))
        clk.t += 61
        self.assertIsNone(T.verify(tok))                                                # expired
        clk.t -= 61
        T.revoke(T.verify(tok)["sid"])
        self.assertIsNone(T.verify(tok))                                                # revoked

    def test_weak_logins_have_no_strong_time_and_short_secret_rejected(self):
        T = SessionTokens(SECRET)
        self.assertIsNone(T.verify(T.issue("a", "otp_fallback", strong=False))["strong_at"])
        with self.assertRaises(ValueError):
            SessionTokens("short")


# ======================================================================= endpoints
class FakeDB:
    def __init__(self):
        self.rows = []
        self.lock = threading.Lock()

    def table(self, name):
        db = self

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
                with db.lock:
                    hit = [r for r in db.rows if all(r.get(c) == v for c, v in q.f.items())]
                    if q.upd:
                        for r in hit:
                            r.update(json.loads(json.dumps(q.upd)))
                    return SimpleNamespace(data=json.loads(json.dumps(hit)))
        return Q()


class EndpointSecurityTests(unittest.TestCase):
    def make(self, **cont):
        from flask import Flask
        from routes import behavioral_v2 as BV
        self.BV = BV
        saved = (BV.AUTHENTICATOR, BV.TOKENS, dict(BV._SUPABASE))     # restore module globals afterwards
        self.addCleanup(lambda: (setattr(BV, "AUTHENTICATOR", saved[0]), setattr(BV, "TOKENS", saved[1]),
                                 BV._SUPABASE.update(saved[2])))
        self.db = FakeDB()
        self.clk = Clock()
        BV.init_behavioral_v2(SimpleNamespace(client=self.db))
        c = cfg_with(**cont)
        c["mouse"]["min_enrolment_sessions"] = 1
        BV.AUTHENTICATOR = ContinuousAuthenticator(c, clock=self.clk)
        BV.TOKENS = SessionTokens(SECRET, clock=self.clk)
        app = Flask("t")
        app.add_url_rule("/api/behavioral-check", view_func=BV.behavioral_check_v2, methods=["POST"])
        def update_profile():                                    # mirrors app.update_profile's guards
            uid = __import__("flask").request.get_json().get("user_id")
            return (BV.require_session_owner(uid) or BV.sensitive_operation_guard(uid)
                    or ({"success": True}, 200))
        app.add_url_rule("/api/update-profile", view_func=update_profile, methods=["POST"])
        app.register_blueprint(BV.behavioral_v2_bp)
        self.c = app.test_client()
        for uid in ("alice", "bob"):
            self.db.rows.append({"user_id": uid, "is_active": True,
                                 "pattern_data": {"mouse_v2": {"status": "enrolling", "buffer": []}}})
        return BV

    def tok(self, uid="alice", strong=True):
        return {"Authorization": "Bearer " + self.BV.TOKENS.issue(uid, "test", strong=strong)}

    def check(self, headers, uid=None, t0=0.0, n=100):
        body = {"behavioralData": {"mouseMovements": mouse_window(n=n, t0=t0)}}
        if uid is not None:
            body["user_id"] = uid
        return self.c.post("/api/behavioral-check", json=body, headers=headers)

    def buf(self, uid):
        return next(r for r in self.db.rows if r["user_id"] == uid)["pattern_data"]["mouse_v2"]["buffer"]

    # --- P0 authentication / authorisation
    def test_requires_server_session(self):
        self.make()
        self.assertEqual(self.check({}).status_code, 401)
        self.assertEqual(self.check({"Authorization": "Bearer forged.token"}).status_code, 401)
        self.assertEqual(self.c.post("/api/behavioral-reauth", json={"keystrokes": []}).status_code, 401)

    def test_identity_comes_from_token_and_cross_user_is_rejected(self):
        self.make()
        r = self.check(self.tok("alice"), uid="bob")
        self.assertEqual(r.status_code, 403)
        self.assertEqual(self.buf("bob"), [])                    # no write to bob
        self.assertEqual(self.buf("alice"), [])
        self.assertEqual(self.check(self.tok("alice")).status_code, 200)
        self.assertEqual(len(self.buf("alice")), 1)              # write lands on token user
        self.assertEqual(self.buf("bob"), [])

    def test_revoked_session_is_refused(self):
        self.make()
        h = self.tok("alice")
        self.assertEqual(self.c.post("/api/session/logout", headers=h).status_code, 200)
        self.assertEqual(self.check(h).status_code, 401)

    # --- P0 monitor-only invariant
    def test_monitor_only_reauth_refused_without_state_change(self):
        BV = self.make()
        before = json.dumps(BV.AUTHENTICATOR.users, sort_keys=True)
        r = self.c.post("/api/behavioral-reauth", json={"keystrokes": typing("x"), "challenge_id": "anything"},
                        headers=self.tok("alice"))
        self.assertEqual(r.status_code, 409)
        self.assertEqual(json.dumps(BV.AUTHENTICATOR.users, sort_keys=True), before)

    def test_monitor_only_never_returns_step_up_or_lock(self):
        auth = ContinuousAuthenticator(cfg_with(step_up_enabled=False))
        u = auth._user("x")
        u["failed_step_ups"] = 99                                # even with a poisoned counter
        u["challenge"] = {"id": "c", "issued_at": 0, "sid": "s", "expires_at": 9e12}
        pattern = {"keystroke_free_text_v2": {"digraphs": {"ab": [1.0, 5.0]}, "threshold": 0.0}}
        keys = [{"key": "a" if i % 2 == 0 else "b", "type": "keydown", "timestamp": 1000.0 + 900 * i} for i in range(40)]
        out, _ = auth.evaluate("x", "s", {"keystrokes": keys}, pattern)
        self.assertEqual(out["modalities"]["keystroke_free_text"]["status"], "inconsistent")
        self.assertEqual(out["recommended_action"], "none")
        self.assertNotIn(out["action_taken"], ("step_up_required", "lock_recommended"))
        self.assertIsNone(out["step_up_challenge_id"])
        self.assertFalse(auth.step_up_pending("x"))
        self.assertEqual(auth.step_up("x", "s", "c", typing("x"), {})["status"], "disabled")
        self.assertEqual(u["failed_step_ups"], 99)               # unchanged

    def test_profile_update_requires_owner_session_in_monitor_only(self):
        BV = self.make()
        self.assertFalse(BV.AUTHENTICATOR.enabled())
        self.assertEqual(self.c.post("/api/update-profile", json={"user_id": "alice"}).status_code, 401)
        bad = {"Authorization": "Bearer forged.token"}
        self.assertEqual(self.c.post("/api/update-profile", json={"user_id": "alice"}, headers=bad).status_code, 401)
        self.assertEqual(self.c.post("/api/update-profile", json={"user_id": "bob"}, headers=self.tok("alice")).status_code, 403)
        self.assertEqual(self.c.post("/api/update-profile", json={}, headers=self.tok("alice")).status_code, 400)
        self.assertEqual(self.c.post("/api/update-profile", json={"user_id": "alice"}, headers=self.tok("alice")).status_code, 200)

    def test_profile_update_with_revoked_or_expired_session_is_refused(self):
        BV = self.make()
        h = self.tok("alice")
        self.c.post("/api/session/logout", headers=h)
        self.assertEqual(self.c.post("/api/update-profile", json={"user_id": "alice"}, headers=h).status_code, 401)
        h = self.tok("alice")
        self.clk.t += BV.TOKENS.ttl_s + 1
        self.assertEqual(self.c.post("/api/update-profile", json={"user_id": "alice"}, headers=h).status_code, 401)

    # --- P1 template integrity
    def test_enrolment_requires_recent_strong_authentication(self):
        BV = self.make()
        self.check(self.tok("alice", strong=False), t0=0)
        self.assertEqual(self.buf("alice"), [])                  # weak (OTP) session cannot enrol
        h = self.tok("alice", strong=True)
        self.clk.t += CFG["mouse"]["enrolment_strong_auth_max_age_s"] + 1
        self.check(h, t0=1e6)
        self.assertEqual(self.buf("alice"), [])                  # stale strong auth cannot enrol
        self.check(self.tok("alice", strong=True), t0=2e6)
        self.assertEqual(len(self.buf("alice")), 1)

    def test_resubmitted_and_overlapping_events_are_not_double_counted(self):
        self.make()
        h = self.tok("alice")
        ev = mouse_window(n=150, t0=0)
        for _ in range(3):                                       # same payload three times
            self.c.post("/api/behavioral-check", json={"behavioralData": {"mouseMovements": ev}}, headers=h)
        self.assertEqual(len(self.buf("alice")), 1)              # 150 new events -> one window, once
        more = ev[50:] + mouse_window(n=60, t0=ev[-1]["timestamp"] + 1, seed=9)
        self.c.post("/api/behavioral-check", json={"behavioralData": {"mouseMovements": more}}, headers=h)
        self.assertEqual(len(self.buf("alice")), 2)              # only 50 + 60 NEW events used -> 1 more window

    def test_identical_window_from_another_session_counts_once(self):
        auth = ContinuousAuthenticator(cfg_with())
        w = mouse_window(t0=0)
        p = {}
        _, p = auth.evaluate("u", "s1", {"mouseMovements": w}, p, strong_at=auth.clock())
        _, upd = auth.evaluate("u", "s2", {"mouseMovements": w}, p, strong_at=auth.clock())
        self.assertEqual(len((upd or p)["mouse_v2"]["buffer"]), 1)
        self.assertEqual(window_hash(w), p["mouse_v2"]["buffer"][0]["h"])

    def test_per_session_enrolment_cap_and_minimum_sessions(self):
        c = cfg_with()
        c["mouse"]["enrolment_windows_per_session"] = 3
        c["mouse"]["min_enrolment_windows"] = 4
        c["mouse"]["min_enrolment_sessions"] = 2
        auth = ContinuousAuthenticator(c)
        p = {}
        for k in range(6):
            _, upd = auth.evaluate("u", "s1", {"mouseMovements": mouse_window(seed=k, t0=k * 1e5)}, p, strong_at=auth.clock())
            p = upd or p
        self.assertEqual(len(p["mouse_v2"]["buffer"]), 3)        # capped per session
        self.assertEqual(p["mouse_v2"]["status"], "enrolling")   # one session is not enough
        _, p = auth.evaluate("u", "s2", {"mouseMovements": mouse_window(seed=50, t0=0)}, p, strong_at=auth.clock())
        self.assertEqual(p["mouse_v2"]["status"], "ready")
        self.assertEqual(p["mouse_v2"]["enrolment_sessions"], 2)

    def test_session_isolation_of_monitoring_state(self):
        auth = ContinuousAuthenticator(cfg_with())
        auth.evaluate("u", "s1", {"mouseMovements": mouse_window(n=60, t0=0)}, {})
        self.assertEqual(len(auth.sessions[("u", "s1")]["pending_mouse"]), 60)
        self.assertNotIn(("u", "s2"), auth.sessions)
        auth.evaluate("u", "s2", {"mouseMovements": mouse_window(n=10, t0=0)}, {})
        self.assertEqual(len(auth.sessions[("u", "s2")]["pending_mouse"]), 10)
        self.assertEqual(len(auth.sessions[("u", "s1")]["pending_mouse"]), 60)

    def test_concurrent_requests_do_not_lose_updates(self):
        self.make()
        h = self.tok("alice")
        windows = [mouse_window(seed=k, t0=k * 1e5) for k in range(8)]
        def post(w):
            self.c.post("/api/behavioral-check", json={"behavioralData": {"mouseMovements": w}}, headers=h)
        ts = [threading.Thread(target=post, args=(w,)) for w in windows]
        for t in ts:
            t.start()
        for t in ts:
            t.join()
        buf = self.buf("alice")
        self.assertEqual(len({b["h"] for b in buf}), len(buf))   # no duplicates
        self.assertGreaterEqual(len(buf), 1)
        self.assertLessEqual(len(buf), 8)

    # --- P1 step-up security (enabled)
    def _enable_with_template(self):
        BV = self.make(step_up_enabled=True)
        c = BV.AUTHENTICATOR.cfg
        c["keystroke"]["reference_text"] = "ab c."
        rng = np.random.default_rng(1)
        row = next(r for r in self.db.rows if r["user_id"] == "alice")
        row["pattern_data"]["keystroke_v2"] = K.enrol_from_events([typing("ab c.", jitter=8, rng=rng) for _ in range(6)], c)
        return BV

    def _issue_challenge(self, BV, h):
        sid = BV.TOKENS.verify(h["Authorization"][7:])["sid"]
        BV.AUTHENTICATOR._user("alice")["challenge"] = {"id": "good", "issued_at": self.clk.t, "sid": sid,
                                                         "expires_at": self.clk.t + 300}
        return "good"

    def test_reauth_requires_the_pending_challenge(self):
        BV = self._enable_with_template()
        h = self.tok("alice")
        r = self.c.post("/api/behavioral-reauth", json={"keystrokes": typing("ab c.")}, headers=h)
        self.assertEqual(r.status_code, 409)                     # no challenge
        self._issue_challenge(BV, h)
        r = self.c.post("/api/behavioral-reauth", json={"keystrokes": typing("ab c."), "challenge_id": "bad"}, headers=h)
        self.assertEqual(r.status_code, 409)                     # wrong id
        other = self.tok("alice")                                # same user, other session
        r = self.c.post("/api/behavioral-reauth", json={"keystrokes": typing("ab c."), "challenge_id": "good"}, headers=other)
        self.assertEqual(r.status_code, 409)
        self.assertEqual(BV.AUTHENTICATOR.users["alice"]["failed_step_ups"], 0)
        r = self.c.post("/api/behavioral-reauth", json={"keystrokes": typing("ab c."), "challenge_id": "good"}, headers=h)
        self.assertTrue(r.get_json()["verified"])
        r = self.c.post("/api/behavioral-reauth", json={"keystrokes": typing("ab c."), "challenge_id": "good"}, headers=h)
        self.assertEqual(r.status_code, 409)                     # single use

    def test_expired_challenge_rejected(self):
        BV = self._enable_with_template()
        h = self.tok("alice")
        self._issue_challenge(BV, h)
        self.clk.t += 301
        r = self.c.post("/api/behavioral-reauth", json={"keystrokes": typing("ab c."), "challenge_id": "good"}, headers=h)
        self.assertEqual(r.status_code, 409)

    def test_repeated_failures_revoke_session_server_side(self):
        BV = self._enable_with_template()
        h = self.tok("alice")
        ch = self._issue_challenge(BV, h)
        j = None
        for _ in range(BV.AUTHENTICATOR.cfg["continuous"]["max_failed_step_ups"]):
            j = self.c.post("/api/behavioral-reauth", json={"keystrokes": typing("ab c.", holds=300, gap=600),
                                                            "challenge_id": ch}, headers=h).get_json()
            ch = j.get("next_challenge_id")
        self.assertEqual(j["recommended_action"], "lock_recommended")
        self.assertTrue(j["session_revoked"])
        self.assertEqual(self.check(h).status_code, 401)         # not just a frontend redirect

    def test_sensitive_operation_blocked_until_step_up_resolved(self):
        BV = self._enable_with_template()
        h = self.tok("alice")
        self.assertEqual(self.c.post("/api/update-profile", json={"user_id": "alice"}).status_code, 401)
        self.assertEqual(self.c.post("/api/update-profile", json={"user_id": "bob"}, headers=h).status_code, 403)
        self.assertEqual(self.c.post("/api/update-profile", json={"user_id": "alice"}, headers=h).status_code, 200)
        self._issue_challenge(BV, h)
        r = self.c.post("/api/update-profile", json={"user_id": "alice"}, headers=h)
        self.assertEqual(r.status_code, 403)
        self.assertEqual(r.get_json()["error"], "step_up_required")
        self.clk.t += 1
        fresh = self.tok("alice", strong=True)                   # biometric login fallback
        self.assertEqual(self.c.post("/api/update-profile", json={"user_id": "alice"}, headers=fresh).status_code, 200)

    def test_keystroke_step_up_does_not_grant_strong_authentication(self):
        BV = self._enable_with_template()
        h = self.tok("alice", strong=False)
        ch = self._issue_challenge(BV, h)
        j = self.c.post("/api/behavioral-reauth", json={"keystrokes": typing("ab c."), "challenge_id": ch}, headers=h).get_json()
        self.assertTrue(j["verified"])
        self.assertNotIn("session_token", j)                     # no strong token from a weak modality
        self.check(h, t0=5e6)
        self.assertEqual(self.buf("alice"), [])                  # still cannot enrol


class AppUpdateProfileWiringTests(unittest.TestCase):
    """The REAL app.update_profile must check session ownership first, always."""
    APP = Path(__file__).resolve().parents[1] / "app.py"

    def test_owner_check_precedes_everything_and_is_unconditional(self):
        import ast
        fn = next(n for n in ast.walk(ast.parse(self.APP.read_text()))
                  if isinstance(n, ast.FunctionDef) and n.name == "update_profile")
        calls = [n.func.id for n in ast.walk(fn) if isinstance(n, ast.Call) and isinstance(n.func, ast.Name)]
        self.assertIn("require_session_owner", calls)
        src = ast.get_source_segment(self.APP.read_text(), fn)
        i_owner = src.index("require_session_owner(")
        self.assertLess(i_owner, src.index("sensitive_operation_guard("))
        self.assertLess(i_owner, src.index("supabase_manager"))
        # not nested under any condition on step-up / engine settings
        line = next(l for l in src.splitlines() if "require_session_owner(" in l)
        self.assertEqual(len(line) - len(line.lstrip()), 8)


def _have_full_backend():
    try:
        import app  # noqa: F401
        return True
    except Exception:
        return False


@unittest.skipUnless(_have_full_backend(), "full backend dependencies not installed")
class RealAppUpdateProfileTests(unittest.TestCase):
    def test_real_route_monitor_only(self):
        import app as backend_app
        from routes import behavioral_v2 as BV
        self.assertFalse(BV.AUTHENTICATOR.enabled())
        c = backend_app.app.test_client()
        tok = BV.TOKENS.issue("alice-id", "password+liveness+face", strong=True)
        self.assertEqual(c.post("/api/update-profile", json={"user_id": "alice-id", "username": "x"}).status_code, 401)
        r = c.post("/api/update-profile", json={"user_id": "bob-id", "username": "x"},
                   headers={"Authorization": f"Bearer {tok}"})
        self.assertEqual(r.status_code, 403)
        r = c.post("/api/update-profile", json={"user_id": "alice-id", "username": "x"},
                   headers={"Authorization": f"Bearer {tok}"})
        self.assertNotIn(r.status_code, (401, 403))              # passes auth; outcome then depends on the DB


class FrontendContractTests(unittest.TestCase):
    """Static checks that the frontend sends what the backend now requires."""
    SRC = Path(__file__).resolve().parents[2] / "src"

    def read(self, rel):
        return (self.SRC / rel).read_text()

    def test_monitors_and_reauth_send_bearer_token(self):
        for rel in ("components/BehavioralMonitor.tsx", "components/GlobalBehavioralWrapper.tsx", "pages/ReAuth.tsx"):
            self.assertIn("authHeaders(", self.read(rel), rel)

    def test_reauth_sends_challenge_and_offers_biometric_fallback(self):
        src = self.read("pages/ReAuth.tsx")
        self.assertIn("challenge_id", src)
        self.assertIn("/login?reason=step_up", src)

    def test_login_stores_server_session_token(self):
        src = self.read("pages/Login.tsx")
        self.assertIn("setServerSession(", src)
        self.assertIn("clearServerSession", self.read("contexts/AuthContext.tsx"))


if __name__ == "__main__":
    unittest.main()
