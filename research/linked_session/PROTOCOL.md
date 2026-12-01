# Consented linked-session evaluation protocol (face + liveness + behaviour + fusion)

Protocol version **2.0.0**. All numeric settings live in `protocol_config.json` and are read
from there by the collection server, the evaluator and the tests.

Status: **PREPARED, NOT EXECUTED.** No linked sessions have been collected. No result in this
repository comes from linked sessions, and none may be reported until data collected under this
protocol exist. Changes from version 1 are listed in `AUDIT_2026-12-01.md`.

## 1. Why linked sessions are required

LFW, CMU, NUAA and Balabit are unrelated populations. Combining their records would create
chimeric identities whose joint score distribution is unknown. Claims about fusion and
end-to-end security therefore require sessions in which the same person, in the same attempt,
provides every modality. Benchmark records, synthetic data or simulated scores are never substituted.

## 2. Ethics and consent (prerequisites; nothing is collected before these exist)

1. Approval from the institution's research ethics committee. The collection server will not start without the approval ID.
2. Written informed consent from every participant (`CONSENT_TEMPLATE.md`), recorded in
   `consent_registry.json` with exactly one active consent ID per participant.
   - A participant's consent covers their own sessions, the sessions in which their account is targeted
     (zero-effort impostors and presentation attacks), and the attack instruments made from their face.
   - A participant acting as an impostor against someone else is covered by their own consent.
3. Researchers who present attack instruments are listed in the registry under `researchers`. They are
   not participants, and no biometric data of theirs is evaluated, apart from the typing they produce
   during attack sessions, which is scored as impostor behaviour.
4. Withdrawal: mark the consent `withdrawn`. The evaluator then refuses every session that involves that
   participant, so delete those session files and re-run the analysis. Report the number of withdrawals.

## 3. Identity roles (enforced at collection and evaluation)

| session_type | claimed_identity (account) | acting_identity (live person) | presenter_id |
|---|---|---|---|
| genuine | participant P | P | null |
| zero_effort_impostor | participant Q | another participant P ≠ Q, own face and typing | null |
| attack_print / attack_replay | participant Q | null (no live participant) | a registered researcher |

Enrolment is not a session record. Participants enrol once through the normal `/register` page.

## 4. Pre-registered participant partitions

- Before the first enrolment, the collection server generates a random 32-hex `partition_salt`. It is never
  changed afterwards.
- Each participant is assigned to dev or test by
  `sha256(salt:participant) / 16^15 < dev_fraction`, with `dev_fraction` = 1/3 (`partition.py`).
- **A participant's account and every session in which they act belong to the same partition.**
  - The server refuses to start a zero-effort session whose acting and claimed participants are in different
    partitions.
  - The evaluator re-derives every assignment from the salt and refuses the dataset if any stored
    partition differs, or if any identity appears in both partitions.

## 5. Minimum counts (checked by the evaluator; values from `protocol_config.json`)

| Setting | Value |
|---|---|
| total consented participants (`participants_total`) | 30 |
| participants per partition | dev ≥ 8, test ≥ 16 |
| genuine sessions per participant (`genuine_per_participant`) | 10, on ≥ 2 distinct UTC days |
| zero-effort: distinct target accounts per acting participant (`zero_effort_distinct_targets_per_acting_participant`) | 3, all in the same partition |
| zero-effort attempts received per account | 3 |
| attacks per species per claimed identity (`attack_attempts_per_species_per_claimed_identity`) | 3 for attack_print and 3 for attack_replay |

These minimums are fixed before collection and are never changed after seeing results.

## 6. What is recorded per attempt (`session_schema.json`, schema version 2)

Every attempt measures **every** modality, whatever the production gates decide.

- **Liveness (L).** The server's own outcome from the production `/api/sequential-liveness-detect`:
  challenge status, failure reason and action counts.
- **Face, counterfactual (F).** One frame captured after the liveness step, while the same person or attack
  instrument is presented. It is scored by `/api/research/score/face`, which uses the app's own face model
  and the enrolled embedding, grants no login, consumes no challenge and writes nothing. A missing enrolment
  or a failure to detect a face is recorded as *not measured*.
- **Face, production.** The production `/api/biometric-login-verify` result, reachable only when liveness passed.
- **Behaviour, counterfactual (B).** The reference sentence typed in every attempt, with mouse events captured
  under the app's rules. It is scored by `/api/research/score/behaviour`, using the app's own similarity
  functions with no database writes. A missing enrolment pattern is *not measured*; the production helper's
  silent default template is not used.
- **Integrity.** Scores and gate outcomes are taken only from server-side state; values the browser submits
  are ignored. Every API request is timed server-side (`server_timing.csv`), and browser stage timings are
  stored in `latency_ms`.
- Every attempt is recorded, including aborted and errored ones.

## 7. Analysis plan (fixed in advance; `evaluate_linked.py`)

- **Calibration.** All thresholds, the z-normalisation and the F+B fusion weight are fitted on the dev partition
  only, using genuine and zero-effort attempts with measured scores. The app's fixed thresholds (face 0.55;
  behaviour anomaly below 0.35) are reported alongside.
- **Combinations.** All seven are evaluated on test: F, L, B, F+L, F+B, L+B, F+L+B. L acts as an AND gate.
  F+B is a z-normalised weighted sum.
- **Fail-closed.** A combination accepts only if every modality it uses was measured and passes. A missing score
  counts as a rejection and is never imputed. Missingness is reported per modality and session type.
- **Metrics.** FRR (genuine), FAR (zero-effort), IAPMR per attack species and HTER, both pooled over attempts and
  macro-averaged over claimed identities.
- **Dependence between repeated sessions.**
  - 95% CIs come from a two-way participant cluster bootstrap with 2000 resamples. A session's weight is the
    product of the bootstrap multiplicities of its claimed and acting identities.
  - Each combination is compared with face-only by a cluster sign-flip permutation test (10000 draws) on
    per-claimed-identity differences in error counts.
  - Exact McNemar tests are not used, because they assume independent attempts.
- **Real-camera latency.** Computed from `latency_ms` and `server_timing.csv`, and reported as median, mean, SD,
  p95 and p99 per stage.

## 8. Running

```
.venv/bin/python -I linked_session/evaluate_linked.py --sessions <data folder>
```

The evaluator exits with status 3 and lists every violation unless all checks in sections 2–5 pass. It contains
no code path that generates data.
