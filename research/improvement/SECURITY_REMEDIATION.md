# PR #3 security remediation report

This report answers the independent review of PR #3 at HEAD `62b7312`. It covers only security fixes to the
behavioural-authentication v2 code. No research scope was added, no human-participant work was done, and the
manuscript was not changed. The frozen V3 evidence and the tags `research-v3-evidence` and `research-protocol-v2`
are untouched. The matched before/after benchmark results (`IMPROVEMENT_REPORT.md`) are unaffected: the keystroke
and mouse scoring modules did not change, and the harness tests still pass.

**This is not production readiness, and it is not evidence of multimodal effectiveness.**

## P0: authentication and authorisation

| Requirement | Implementation | Regression tests (`backend/tests/test_behavioral_security.py`) |
|---|---|---|
| Server-side authentication on monitoring and re-auth endpoints | New `backend/utils/session_tokens.py`: an HMAC-SHA256 signed token carrying user id, random session id, expiry, login method and `strong_at`. It is issued by the server after a biometric login (strong), an OTP fallback login (weak) or the demo-admin bypass (weak). `/api/behavioral-check` (v2) and `/api/behavioral-reauth` require `Authorization: Bearer`. `/api/session/logout` revokes the token. | `test_requires_server_session` (no token, forged token), `TokenTests.test_forged_tampered_expired_revoked`, `test_revoked_session_is_refused` |
| Identity from the verified session, not the client `user_id` | The user id is taken from the token. A body `user_id` that differs is rejected with 403. | `test_identity_comes_from_token_and_cross_user_is_rejected` |
| Session ownership and no cross-user template reads, writes or state changes | Template reads and writes use only the token's user. Monitoring state is keyed by (user, session). | same test (Bob's template is unchanged), `test_session_isolation_of_monitoring_state` |

## P0: monitor-only enforcement

| Requirement | Implementation | Tests |
|---|---|---|
| With `step_up_enabled = false`, re-auth must not mutate counters or state | `/api/behavioral-reauth` returns 409 before touching any state. `ContinuousAuthenticator.step_up()` also refuses (`status: disabled`) as a second line of defence. | `test_monitor_only_reauth_refused_without_state_change` (state is byte-identical before and after), `test_reauth_refused_in_monitor_only` |
| Monitor-only never yields `step_up` or `lock_recommended` | The action is decided only when step-up is enabled, and an assertion guards the invariant. No challenge is issued. The sensitive-operation guard is inactive. | `test_monitor_only_never_returns_step_up_or_lock` (even with a poisoned failure counter and a stale challenge), `test_shipped_config_is_monitor_only`, `test_sensitive_guard_inactive_in_monitor_only` |

## P1: template integrity

| Requirement | Implementation | Tests |
|---|---|---|
| Progressive enrolment bound to a recent strong authentication | Enrolment windows are accepted only when the token's `strong_at` (password + liveness + face) is ≤ 900 s old. Weak (OTP) sessions and keystroke step-ups never enable enrolment. | `test_enrolment_requires_recent_strong_authentication`, `test_keystroke_step_up_does_not_grant_strong_authentication` |
| Duplicate windows never count twice | The server consumes only events newer than the session's last consumed event and builds non-overlapping 100-event windows itself; the client resends its last 100 events every check, which previously re-used the same evidence. Enrolment windows carry a SHA-256 content hash, and a known hash is skipped across sessions. | `test_resubmitted_and_overlapping_events_are_not_double_counted`, `test_identical_window_from_another_session_counts_once` |
| Concurrent updates, session isolation, poisoning | A per-user lock around the template read-modify-write. A per-session cap of 30 enrolment windows. The model is fitted only after windows from ≥ 2 sessions exist. Monitoring state is per session; the failure counter is per user, so a new session cannot reset it. | `test_concurrent_requests_do_not_lose_updates`, `test_per_session_enrolment_cap_and_minimum_sessions`, `test_session_isolation_of_monitoring_state` |

## P1: step-up security (when enabled)

| Requirement | Implementation | Tests |
|---|---|---|
| Server-side enforcement of sensitive operations | `sensitive_operation_guard()` is applied to `/api/update-profile`. When step-up is enabled it requires a valid token for the same user and no unresolved challenge (403 `step_up_required`). Repeated failures revoke the session server-side. | `test_sensitive_operation_blocked_until_step_up_resolved`, `test_repeated_failures_revoke_session_server_side` |
| Re-auth bound to a valid pending challenge | The server issues a random, single-use challenge that is bound to the session and expires after 300 s. Missing, wrong, expired, reused and other-session challenges are refused with 409 and no counter change. A failed attempt issues a fresh challenge. | `test_reauth_requires_the_pending_challenge`, `test_expired_challenge_rejected`, `ContinuousTests.test_step_up_success_clears_and_failures_lock` |
| Stronger fallback | The `/reauth` page offers "Sign in again with face", a full password + liveness + face login. A strong session issued strictly after the challenge resolves it. Keystroke success clears the challenge but is not treated as strong authentication. | `test_sensitive_operation_blocked_until_step_up_resolved` (fresh strong token), `test_keystroke_step_up_does_not_grant_strong_authentication` |

A defect found while writing these tests is now fixed: a token whose `strong_at` equalled the challenge time was
accepted as the fallback. The comparison is now strictly greater.

## Frontend/backend compatibility

- `src/lib/serverSession.ts` keeps the server token in `sessionStorage`.
- `Login.tsx` stores it at all three success branches.
- `AuthContext.logout` revokes the session on the server, then clears local state.
- `BehavioralMonitor`, `GlobalBehavioralWrapper`, `ReAuth`, `EditProfile` and `UserHome` send `Authorization`.
- The monitors keep the server-issued challenge id, and `/reauth` sends it.
- `FrontendContractTests` checks these statically.
- `npm run build` succeeds, and the TypeScript error count is unchanged (67, all pre-existing).

## Validation performed

- Backend: 107 tests pass across all files, including 22 new negative security tests and 18 v2 tests.
- A fresh environment with only the CI dependencies (numpy < 2, scikit-learn 1.3.0, Flask 2.3.3) passes both v2
  files. The stdlib-only `challenge-unit` files pass with plain Python.
- Research: 97 tests pass, including the before/after harness and V3 integrity tests.
- CI: the new security tests were added to the `behavioural-v2-unit` job.

## Remaining limitations (not fixed here)

- Token revocation, per-user locks and challenge state are in-process. A multi-worker deployment needs a shared
  store (for example Redis) and a database-level compare-and-swap on templates.
- Set `AUTH_SESSION_SECRET` (≥ 32 characters) in deployment. Without it a per-process random secret is used,
  and sessions end on restart.
- The frontend still performs its own client-side Supabase login, and other legacy endpoints still trust a
  client-supplied `user_id`: `/api/behavioral-verify`, `/api/behavioral-test`, `/api/save-anomaly`, the admin
  endpoints, and `/api/update-profile` when step-up is disabled. They are outside this PR's v2 scope and remain
  documented architectural risks (`backend/LIVENESS_EVALUATION_NOTES.md`).
- `sessionStorage` is readable by injected scripts (XSS), and an HTTP-only cookie would be stronger.
- No end-to-end browser test against a live Supabase project was run.
- The behavioural modalities remain weak at realistic enrolment sizes (`IMPROVEMENT_REPORT.md`), so step-up
  stays disabled by default.
