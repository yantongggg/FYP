# Linked-session collection: exact instructions for the researcher

This procedure produces the only data that can support the fusion ablation and the bona fide side of
the dynamic PAD evaluation: BPCER, challenge completion rate, timeout rate and real-camera latency.
Nothing may be collected before steps 1–3 are complete.

## 0. Blocking defect to resolve first

On branch `fix/liveness-evaluation`, every login-mode liveness frame fails with
`Invalid action counts`. Login mode requests one head movement, but `ScreenReplayChallenge`
requires at least two. Experiment D measured this on 296 login-mode attempts. Collection through
the login flow is impossible until this is fixed in the application. The fix is a decision for the
application owner: either set login `required_head_movements = 2`, or relax the challenge's lower
bound for login. Re-run the backend regression suite after the change.

## 1. Ethics approval

Obtain approval from your institution's research ethics committee for the study described in
`../linked_session/PROTOCOL.md`. Keep the approval ID; the collection server will not start without it.

## 2. Participants and consent

Recruit at least 30 adult participants. Each participant reads and signs `../linked_session/CONSENT_TEMPLATE.md`
(adapted to your committee's format). Give each participant a pseudonym (`P001`…) and a consent ID
(`C001`…). Store the signed forms offline.

## 3. Data folder and consent registry

On the collection machine, create an encrypted folder (for example an encrypted APFS disk image) and
write `consent_registry.json` in it:

```json
{"consents": [
  {"consent_id": "C001", "participant": "P001", "signed_utc": "2027-01-10T09:00:00Z", "withdrawn": false}
]}
```

To withdraw a participant, set `"withdrawn": true` and delete their files in `sessions/`.
The manifest is rewritten automatically on the next saved session.

## 4. Test accounts and enrolment

1. Configure the backend `.env` with the study's Supabase project (not production).
2. Each participant registers once through the normal `/register` page. This captures their face,
   liveness and behaviour enrolment exactly as in the prototype. Use a study-only e-mail and password per
   participant. The researcher keeps the credentials, which are needed for impostor sessions.

## 5. Start the system

```bash
cd ~/Research/FYP-Research
RESEARCH_ETHICS_ID=<approval-id> RESEARCH_DATA_DIR=/Volumes/StudyData research/.venv-backend/bin/python -I -B research/collection/collection_server.py
```

In a second terminal:

```bash
cd ~/Research/FYP-Research && VITE_RESEARCH_COLLECTION=1 npm run dev
```

Open `http://localhost:5173/research-session`. The header must show the backend commit and
`ethics ID configured: true`.

## 6. Sessions per participant (minimums, fixed in advance)

| Type | Who is present | Account used | How | Count |
|---|---|---|---|---|
| genuine | the account owner | own | normal behaviour; spread over ≥ 2 days | 10 |
| zero_effort_impostor | another participant | someone else's | own face, own typing | ≥ 3 different accounts |
| attack_print | researcher holding a print | target's | colour print of the target's enrolment-quality face photo (A4, 600 dpi), held in front of the camera, follow the prompts as far as possible (tilt/bend) | ≥ 3 per target |
| attack_replay | researcher holding a phone/tablet | target's | play a consented recording of the target performing blinks, mouth opening and head turns; try to time actions to prompts | ≥ 3 per target |

For every attempt, in the research page:

1. Fill in the participant pseudonym (the person physically present), the consent ID, the session
   type, the claimed identity, and the account credentials. Note the camera model, lighting and
   attack instrument.
2. Step 1: submit the password. This issues the server login challenge.
3. Step 2: follow the prompts. If the challenge times out or errors, press the matching **Record**
   button. Never retry silently; a retry is a new session.
4. Step 3: verify the face.
5. Step 4: type the reference sentence.
6. Save the session.

Every attempt is saved, including failures. The server stores its own liveness outcome
(challenge status, failure reason, action counts) and the wall time of every API request
(`server_timing.csv`). The browser stores per-stage timings (`latency_ms`).

## 7. Analysis

```bash
cd ~/Research/FYP-Research/research
.venv/bin/python -I linked_session/evaluate_linked.py --sessions /Volumes/StudyData --out results/linked_session
```

The evaluator refuses to run (exit code 3) without an ethics ID, consent IDs, at least 30 participants
and at least 10 genuine sessions each. It produces the seven-combination ablation with participant-disjoint
calibration, participant-bootstrap 95% CIs and McNemar comparisons. Bona fide liveness completion
and timeout rates, BPCER per attack species, and real-camera end-to-end latency can be computed from
the same session records and `server_timing.csv`.

## 8. What never goes into the evidence package

Face images, videos, raw keystroke text other than the reference sentence, credentials, the consent
registry, and signed forms. Only aggregate metrics and the scripts are shared.
