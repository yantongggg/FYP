"""Server-issued, HMAC-signed session tokens (stdlib only).

Until now the prototype had no server-side session: the frontend kept a
'user-token-<id>' string in localStorage and every endpoint trusted the
client-supplied user_id.  These tokens let the behavioural endpoints derive the
user from a verified session instead.

Token = base64url(JSON payload) + "." + base64url(HMAC-SHA256(secret, payload)).
Payload: uid, sid (random session id), iat, exp, method, strong_at (time of the
last strong authentication: password + liveness + face, or a successful
step-up; null for weaker logins such as the OTP fallback).

The signing secret comes from AUTH_SESSION_SECRET (>= 32 characters).  Without
it a random per-process secret is used, so tokens do not survive a restart
(safe default, logged as a warning).  Revocation is in-process (single worker);
a multi-worker deployment needs a shared revocation store.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import logging
import os
import secrets
import threading
import time

logger = logging.getLogger(__name__)
DEFAULT_TTL_S = 8 * 3600


def _b64(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode()


def _unb64(s: str) -> bytes:
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


class SessionTokens:
    def __init__(self, secret: str | None = None, ttl_s: int = DEFAULT_TTL_S, clock=time.time):
        secret = secret if secret is not None else os.environ.get("AUTH_SESSION_SECRET", "")
        if len(secret) < 32:
            if secret:
                raise ValueError("AUTH_SESSION_SECRET must be at least 32 characters")
            logger.warning("AUTH_SESSION_SECRET not set: using a random per-process secret")
            secret = secrets.token_hex(32)
        self._key = secret.encode()
        self.ttl_s = ttl_s
        self.clock = clock
        self._revoked = set()
        self._lock = threading.Lock()

    def issue(self, uid: str, method: str, strong: bool, sid: str | None = None, ttl_s: int | None = None) -> str:
        now = self.clock()
        payload = {"uid": str(uid), "sid": sid or secrets.token_hex(16), "iat": now,
                   "exp": now + (ttl_s or self.ttl_s), "method": method,
                   "strong_at": now if strong else None}
        body = _b64(json.dumps(payload, sort_keys=True, separators=(",", ":")).encode())
        sig = _b64(hmac.new(self._key, body.encode(), hashlib.sha256).digest())
        return f"{body}.{sig}"

    def refresh_strong(self, payload: dict, method: str) -> str:
        """New token for the same session after a successful step-up."""
        return self.issue(payload["uid"], method, strong=True, sid=payload["sid"])

    def verify(self, token: str | None) -> dict | None:
        if not token or token.count(".") != 1:
            return None
        body, sig = token.split(".")
        expected = _b64(hmac.new(self._key, body.encode(), hashlib.sha256).digest())
        if not hmac.compare_digest(expected, sig):
            return None
        try:
            payload = json.loads(_unb64(body))
        except Exception:
            return None
        if not isinstance(payload, dict) or payload.get("exp", 0) < self.clock():
            return None
        with self._lock:
            if payload.get("sid") in self._revoked:
                return None
        return payload

    def revoke(self, sid: str) -> None:
        with self._lock:
            self._revoked.add(sid)


def bearer(request) -> str | None:
    h = request.headers.get("Authorization", "")
    return h[7:].strip() if h.startswith("Bearer ") else None
