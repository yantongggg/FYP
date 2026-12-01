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

## Re-review follow-up

- **`/api/update-profile` checks identity and ownership in every mode.** The real handler calls
  `require_session_owner()` before any other logic, whatever `step_up_enabled` is set to. Without a session, or
  with a forged, revoked or expired one, it returns 401. With another user's `user_id` it returns 403. The step-up
  guard is an additional check, applied only when step-up is enabled.
- **Regression tests, all in monitor-only mode:**
  - `test_profile_update_requires_owner_session_in_monitor_only`: unauthenticated, forged, cross-user, missing id
    and own-user cases;
  - `test_profile_update_with_revoked_or_expired_session_is_refused`;
  - `AppUpdateProfileWiringTests`: a static check that the real `app.update_profile` runs the owner check first,
    unconditionally, and before any database access;
  - `RealAppUpdateProfileTests`: drives the real Flask route; it runs where the full backend stack is installed and
    is skipped in the minimal CI job.
- Module globals replaced by tests are now restored after each test, which removes an order dependence.
- **Behavioural step-up stays disabled by default** (`continuous.step_up_enabled = false`, asserted by
  `test_shipped_config_is_monitor_only`).
- **Compatibility consequence.** A user who has no server session cannot update their profile until they sign in
  through `/login`. This covers a user who is only signed in on the client, for example straight after
  registration, where the frontend creates its own client-side session.

## Frontend/backend compatibility

- `src/lib/serverSession.ts` keeps the server token in `sessionStorage`.
- `Login.tsx` stores it at all three success branches.
- `AuthContext.logout` revokes the session on the server, then clears local state.
- `BehavioralMonitor`, `GlobalBehavioralWrapper`, `ReAuth`, `EditProfile` and `UserHome` send `Authorization`.
- The monitors keep the server-issued challenge id, and `/reauth` sends it.
- `FrontendContractTests` checks these statically.
- `npm run build` succeeds, and the TypeScript error count is unchanged (67, all pre-existing).

## Validation performed

- Backend: 110 tests pass with the full backend stack, including 25 negative security tests (22 from the first remediation plus 3 from the re-review follow-up; the real-route test runs here) and 18 v2 tests.
- A fresh environment with only the CI dependencies (numpy < 2, scikit-learn 1.3.0, Flask 2.3.3) passes both v2
  files. Only `RealAppUpdateProfileTests` and the storage test are skipped there, because they need the full backend. The stdlib-only `challenge-unit` files (6) pass with plain Python.
- Research: 97 tests pass, including the before/after harness and V3 integrity tests.
- CI: the new security tests were added to the `behavioural-v2-unit` job.

## Remaining limitations (documented, out of scope for this PR)

These only matter if behavioural step-up is enabled, except the last two. Step-up is disabled by default.

- **Step-up recovery.**
  - After `max_failed_step_ups` failures, the session is revoked and the per-user failure counter stays at its
    maximum. While step-up is enabled, every later session of that user keeps returning `lock_recommended`, because
    a successful keystroke step-up is the only thing that resets the counter, and no challenge is issued in this
    state.
  - A fresh biometric login lifts the sensitive-operation block but does not reset the counter.
  - There is no administrator or out-of-band recovery flow, and the counter is lost on a process restart.
  - An operational recovery procedure, or a counter reset on strong re-authentication, must be designed before
    step-up is enabled.
- **Cross-session challenges.**
  - A challenge belongs to the session that triggered it, but the sensitive-operation block applies to the user.
  - The user's other sessions are therefore blocked too, yet they cannot answer the challenge by typing, because
    the challenge is bound to the other session. Only a fresh biometric login, or the original session, resolves it.
  - A challenge also expires after 300 s. Until monitoring issues a new one, nothing blocks.
- **Client-generated behavioural evidence.**
  - Keystroke and mouse events are produced by browser JavaScript. A user, or an attacker, who controls the client
    can fabricate or replay timing data that looks plausible.
  - The server prevents the same events from being counted twice, and it binds enrolment to strong
    authentication. It cannot prove that events came from a real person at a real device.
  - Behavioural signals therefore remain advisory.
- **Multiple processes.**
  - Token revocation, per-user locks, monitoring state, challenges and failure counters live in one process's memory.
  - With several workers or instances, a revoked token stays valid on the others, locks do not serialise template
    updates (the last writer can win), and challenges are not shared.
  - A shared store (for example Redis) and a database-level compare-and-swap on templates would be required.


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
