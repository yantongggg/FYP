# Consented linked-session evaluation protocol (face + liveness + behaviour + fusion)

Status: **PREPARED, NOT EXECUTED.** No linked sessions have been collected. No
result in this repository is derived from linked sessions, and none may be
reported until data collected under this protocol exists.

## 1. Why linked sessions are required

LFW (faces), CMU (keystrokes) and NUAA (printed-photo attacks) are unrelated
populations. Combining their records would create chimeric identities whose
joint score distribution is unknown. Fusion and end-to-end security claims
(e.g. "the full system rejects X% of attacks") therefore require sessions in
which **the same person, in the same session**, provides the face probe, the
liveness challenge response and the behavioural sample. Benchmark records,
synthetic data or simulated scores must never be substituted.

## 2. Ethics and consent (prerequisites; nothing is collected before these exist)

1. Approval from the institution's research ethics committee; record the approval
   ID in `sessions/manifest.json` (`ethics_approval_id`).
2. Written informed consent per participant (template: `CONSENT_TEMPLATE.md`),
   covering face video, keystroke and mouse timing, the attack recordings made
   *of* the participant, retention period, and withdrawal. Record a consent ID
   per participant; the evaluator refuses records without one.
3. Data protection: pseudonymous participant IDs; raw media encrypted at rest on
   the collection machine; only derived scores leave it. Raw media are never
   included in `EXPERIMENT_EVIDENCE.zip`.
4. Withdrawal: deleting a participant removes all of their sessions; the
   evaluation is re-run and the withdrawal is logged (count only).

## 3. Participants and sessions (pre-registered minimums)

| Item | Minimum |
|---|---|
| Participants | 30 (adults, informed consent) |
| Enrolment | 1 per participant (face template + liveness + reference sentence typed 5 times) |
| Genuine verification sessions | 10 per participant, over >= 2 days |
| Zero-effort impostor sessions | each participant attempts >= 3 other participants' accounts (own face and own typing) |
| Presentation attacks (per target participant) | printed photo >= 3, screen replay video >= 3 (PAI species reported separately) |
| Devices | record camera model, resolution, FPS, browser, OS |

The sample-size minimums are fixed before collection and are not changed after
seeing results.

## 4. What is recorded per session (`session_schema.json`)

- session ID, participant pseudonym, consent ID, timestamp, device metadata;
- backend commit SHA and frontend build hash;
- session type: `genuine`, `zero_effort_impostor`, `attack_print`, `attack_replay`;
- claimed identity and true identity (pseudonyms);
- server-issued liveness challenge (order and counts) and its outcome, failure
  reason and per-frame `LIVENESS_DIAG` trace (no images);
- face similarity of the probe against the claimed identity's template, FTA flag;
- keystroke similarity (app formula) and the raw keydown/keyup timing array of
  the reference sentence; mouse similarity and raw event timings;
- end-to-end latencies (capture -> decision) per stage;
- every attempt, including failed/aborted ones, with its failure reason.
  Nothing is dropped; aborted attempts count as rejections for the genuine user
  and are reported separately.

## 5. Analysis plan (fixed in advance)

- Split participants into dev (1/3) and test (2/3), participant-disjoint, with
  the recorded seed. All thresholds and fusion weights come from dev only.
- Per modality on test: FAR, FRR, EER (face, behaviour); APCER per PAI species,
  BPCER (liveness). Confidence intervals by participant-level bootstrap (2000).
- Fusion ablation on test, each at its dev-selected operating point:
  1. face only; 2. face + liveness gate (current app AND-rule);
  3. face + behaviour (score-level weighted sum, weight from dev);
  4. face + liveness + behaviour; 5. behaviour only.
  Report for every configuration: FAR (zero-effort), IAPMR / APCER per attack
  species, FRR, and the end-to-end latency.
- The app's fixed thresholds (face similarity >= 0.55; behaviour >= 0.5) are
  reported alongside dev-calibrated thresholds; neither is tuned on test.

## 6. Running

```
.venv/bin/python -I linked_session/evaluate_linked.py --sessions <dir>
```

The evaluator validates the manifest (ethics ID, consent IDs, minimum counts,
schema) and **exits with status 3 (BLOCKED)** when no valid consented linked
sessions are present. It contains no code path that generates data.
