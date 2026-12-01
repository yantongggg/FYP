# Linked-session collection: exact instructions for the researcher (protocol 2.0.0)

This procedure produces the only data that can support the following:

- the fusion ablation;
- the bona fide side of dynamic PAD (BPCER, challenge completion rate, timeout rate);
- real-camera latency.

Nothing may be collected before steps 1–3 are complete. The rules here come from
`../linked_session/PROTOCOL.md`, and the numbers come from `../linked_session/protocol_config.json`.

## 0. Prerequisites

- The application build must contain commit `82f9836`, which fixes login-mode liveness. Before
  starting, re-run the backend regression suite:
  `python -m unittest discover -s backend/tests -v`.
- The study must use its own Supabase project, not production.

## 1. Ethics approval

Obtain approval for the study in `PROTOCOL.md`. Keep the approval ID; the server will not start without it.

## 2. Participants and consent

Recruit at least 30 adults. Each participant signs `../linked_session/CONSENT_TEMPLATE.md` (adapted to your
committee's format), and each gets a pseudonym (`P001`…) and **exactly one** consent ID (`C001`…).

## 3. Data folder, consent registry and partition salt

Create an encrypted folder (for example an encrypted APFS disk image) and write `consent_registry.json` in it:

```json
{"consents": [
  {"consent_id": "C001", "participant": "P001", "signed_utc": "2027-01-10T09:00:00Z", "withdrawn": false}
 ],
 "researchers": ["R01"]}
```

The first time the server starts on this folder, it writes `partition_salt.txt`. **Never edit, replace or delete
that file.** It fixes every participant's dev/test assignment, and the evaluator re-derives the assignment from it.
Add participants to the registry as they consent; their partition follows automatically. The page shows the
partition when a session starts.

## 4. Enrolment (not a session record)

Each participant registers once through the normal `/register` page, with a study-only e-mail and password.
Registration captures face, liveness and behaviour enrolment exactly as in the prototype. The researcher keeps
the credentials, which are needed for impostor and attack sessions.

## 5. Start the system

```bash
cd ~/Research/FYP-Research
RESEARCH_ETHICS_ID=<approval-id> RESEARCH_DATA_DIR=/Volumes/StudyData research/.venv-backend/bin/python -I -B research/collection/collection_server.py
```

```bash
cd ~/Research/FYP-Research && VITE_RESEARCH_COLLECTION=1 npm run dev
```

Open `http://localhost:5173/research-session`. The header must show protocol 2.0.0, the backend commit, and
`ethics ID configured: true`.

## 6. Sessions (minimums; the evaluator refuses the dataset if any is missing)

| Type | Live person | Account (claimed identity) | How | Minimum |
|---|---|---|---|---|
| genuine | the account owner | own | normal behaviour | 10 per participant, on ≥ 2 different days |
| zero_effort_impostor | another participant in the **same partition** (the server refuses cross-partition pairs) | someone else's | own face, own typing | each participant attacks ≥ 3 different accounts; each account receives ≥ 3 attempts |
| attack_print | a registered researcher (presenter) | the target's | colour print of the target's face (A4, 600 dpi), held in front of the camera through every step | 3 per target |
| attack_replay | a registered researcher (presenter) | the target's | a consented recording of the target on a phone or tablet, shown through every step | 3 per target |

For every attempt, in the research page:

1. Choose the session type and enter the claimed identity. For zero-effort sessions, also enter the acting
   participant; for attacks, choose the presenter. Enter the account credentials. Note the camera, lighting
   and attack instrument.
2. **Step 1:** submit the password. The page binds the session to the account.
3. **Step 2:** the production liveness challenge. If it fails or times out, press **continue measuring**. Do not
   end the attempt.
4. **Step 3:** capture one counterfactual face frame while the **same** person or instrument is presented. This
   step always happens.
5. **Step 4:** production face verification. This only appears if liveness passed.
6. **Step 5:** the person present (for attacks, the presenter) types the reference sentence. This step always happens.
7. Save. Use **aborted** or **system error** only if the attempt really could not continue. A retry is always a
   new session.

Scores and gate outcomes are computed and stored by the server; the browser cannot overwrite them. Missing
measurements, such as no face detected or no enrolment, are stored as *not measured*. The analysis counts them
as rejections.

## 7. Analysis

```bash
cd ~/Research/FYP-Research/research
.venv/bin/python -I linked_session/evaluate_linked.py --sessions /Volumes/StudyData --out results/linked_session
```

The evaluator refuses to run (exit 3, every violation listed) unless consent, roles, partitions and the minimum
counts above all hold. It then produces:

- the seven-combination ablation, with dev-only calibration and fail-closed decisions;
- two-way participant cluster bootstrap 95% CIs;
- cluster permutation tests against face-only.

## 8. What never goes into the evidence package

The following never leave the encrypted folder:

- face images and videos;
- typed text other than the reference sentence;
- credentials;
- `consent_registry.json`;
- `partition_salt.txt` (reported only as a SHA-256 hash);
- signed forms.

Only aggregate metrics and the scripts are shared.
