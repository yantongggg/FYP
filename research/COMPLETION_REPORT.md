# Completion report V3: experimental evidence for the journal manuscript

- **Authoritative run:** `results/runs/20261201T005525Z_f4865358` (V3, on the application with the login-mode fix).
- **Validation:** `validation_report.json` reports **OVERALL PASS** on 43 checks. All research tests pass, including the evidence-zip content test, which is run after packaging. The 61 existing backend regression tests pass.
- **Code:** application commit `82f9836` (login-mode liveness fix) on branch `research/journal-evaluation`; `git_state.json` records it. The research code is identified by its fingerprint `f4865358…` (`code_fingerprint.json`).
- **Environment and seeds:** recorded in `environment.json` and `seeds.json` (Apple M4 Pro, macOS 15.6, Python 3.11.15, `PYTHONHASHSEED=0`).
- **Preserved evidence:** the V1 run (`20261130T181608Z_a17c6467`) and the V2 run (`20261130T200314Z_be2155a7`) are kept intact. V2 documents the login-mode defect before the fix. All outputs not affected by the fix are byte-identical across V1, V2 and V3 (`logs/comparison_vs_v1_preserved_benchmarks.json`, `logs/comparison_vs_v2.json`). **The manuscript should cite V3 only**: it is one result set, on the fixed application, that contains every experiment.

Every number below was generated programmatically from `manuscript_metrics.json`. The validator recomputed each one from the raw score files. None was typed by hand or adjusted.

## 1. Status of each reviewer requirement

| Requirement | Status | Evidence |
|---|---|---|
| 1. Multimodal fusion ablation | **Evaluator complete and unit-tested; measurement blocked by data.** It covers participant-disjoint calibration/test, dev-only thresholds and fusion weights, all 7 combinations (F, L, B, F+L, F+B, L+B, F+L+B), z-normalised score-level fusion, participant-bootstrap 95% CIs (2000 resamples), and exact McNemar tests against face-only. A dataset survey found no public dataset that fits. A consent-gated collection interface is integrated with the prototype. | `linked_session/evaluate_linked.py`, `linked_session/DATASET_SURVEY.md`, `collection/`, `src/pages/ResearchSession.tsx`, `tests/test_linked_session_guard.py` |
| 2. Dynamic PAD performance | **Attack side measured on the real code; bona fide side blocked.** 592 automated attack attempts were run against the deployed randomised, server-timed challenge-response (`process_frame_api`, unmodified). The measurements are APCER with Wilson CIs, outcome and timeout rates, stage reached, and per-frame latency. No public dataset contains prompt-aligned bona fide recordings. A **login-mode defect** was found, measured before the fix (V2: 296 of 296 login attempts errored), and fixed in `82f9836`. In V3, login-mode attacks go through the real challenge. | `dynamic_pad/` |
| 3. Mouse dynamics | **Measured.** Balabit data; the app's own mouse code was replayed through the app's capture pipeline; compared with scaled Manhattan, one-class SVM and Random Forest under a leakage-free, user-disjoint protocol; 10 seeds; ROC, DET, EER, FAR/FRR, confusion matrices and score distributions. | `mouse/` |
| 4. End-to-end latency | **Automated local server latency measured.** Real Flask app over HTTP; median, mean, SD, p95 and p99. **Real-camera, browser and database latency are blocked**: they need participants and the study's Supabase project. The collection server records them per session. | `server_latency/` |

## 2. Dataset provenance (V2 adds Balabit)

| Dataset | Source | Integrity |
|---|---|---|
| LFW (`lfw.tgz`, `pairs.txt`) | figshare mirror used by scikit-learn (the official UMass host returned NXDOMAIN) | SHA-256 matches the scikit-learn pins |
| CMU keystroke | official cs.cmu.edu file | SHA-256 `b11d2353…7eaa7a33`, recorded at acquisition |
| NUAA (raw, detected face, normalised) | Google Drive links on the official NUAA page | SHA-256 recorded at acquisition; never redistributed |
| Balabit mouse | github.com/balabit/Mouse-Dynamics-Challenge at commit `d00d6f7` | SHA-256 over the data tree (`2b4d0bb4…`), pinned in config |

None of the datasets, images, face embeddings or Balabit files is included in the evidence zip.

## 3. Measured results

### F. Face verification: LFW View 2 (6000 pairs, 10 folds)

Images: 7701. 35 images had no detected face (FTA), affecting 45 pairs; these pairs are scored −∞ and kept in all results.

| Operating point | Accuracy (mean ± SD over folds) | FAR | FRR |
|---|---|---|---|
| Fixed app threshold: similarity ≥ 0.55 (distance ≤ 0.45) | 77.80% ± 2.03% | 0.03% | 44.37% |
| Fixed library default: distance ≤ 0.60 | 97.50% ± 0.34% | – | – |
| Threshold calibrated on training folds, max accuracy (threshold 0.3769 ± 0.0017) | 97.70% ± 0.44% | 0.87% | 3.73% |
| Threshold calibrated on training folds, EER criterion | 97.20% ± 0.60% | 2.73% | 2.87% |

Pooled over all pairs: EER 2.83%, AUC 0.9858, TAR at FAR 1% = 96.40%, TAR at FAR 0.1% = 91.43%.
Sensitivity analyses: excluding the FTA pairs gives EER 2.31% (n=5955). Encoding the largest detected face instead of the first raises calibrated CV accuracy to 98.43%.
Latency per image: detection 14.0 ms, encoding 6.2 ms, total 20.6 ms (median; p95 22.1 ms).

### B. Keystroke dynamics: CMU (51 subjects; every method scored on the same 200 genuine and 125 unseen-impostor samples per subject)

| Method | Training supervision | Per-subject EER, mean ± SD (median) | Mean EER across 10 seeds | Non-oracle FAR / FRR |
|---|---|---|---|---|
| Scaled Manhattan | genuine-only | 9.29% ± 6.44% (8.00%) | 9.42% ± 0.19% | validation threshold: 15.06% / 11.69% |
| Random Forest | supervised two-class (target vs 25 disjoint background subjects) | 9.86% ± 10.16% (7.00%) | 9.65% ± 0.26% | validation threshold: 11.75% / 24.23% |
| App keystroke similarity | genuine-only | 23.16% ± 10.56% (24.50%) | 23.19% ± 0.57% | validation threshold: 30.67% / 25.42%; app's fixed 0.5: 99.95% / 0.00% |
| App similarity, single-sample template | genuine-only | 67.93% ± 19.54% (72.80%) | 67.74% ± 0.24% | – |
| RF with impostor subjects seen in training (sensitivity only) | supervised; impostor SUBJECTS seen in training (sensitivity only) | 8.44% ± 9.53% (5.00%) | 8.13% ± 0.25% | – |

RF vs scaled Manhattan, paired Wilcoxon signed-rank test on per-subject EER: p = 0.527 (not significant).

Ablation by timing-feature group: mean EER ± SD across seeds

| Features | Count | Scaled Manhattan | Random Forest |
|---|---|---|---|
| H | 11 | 15.03% ± 0.35% | 11.71% ± 0.36% |
| DD | 10 | 14.86% ± 0.32% | 16.80% ± 0.47% |
| UD | 10 | 15.61% ± 0.43% | 15.49% ± 0.46% |
| H+DD | 21 | 8.83% ± 0.22% | 9.66% ± 0.35% |
| H+UD | 21 | 9.30% ± 0.23% | 9.45% ± 0.29% |
| DD+UD | 20 | 14.80% ± 0.33% | 14.05% ± 0.43% |
| H+DD+UD | 31 | 9.42% ± 0.19% | 9.65% ± 0.26% |

### P. Static photograph PAD: NUAA, LBP + SVM research baseline

Official test set with a threshold chosen on dev subjects only: **APCER 20.34%, BPCER 5.06%, ACER 12.70%** (3362 bona fide / 5761 attack images). For reference, the EER computed on the test set itself (oracle threshold) is 10.50%; AUC 0.9465. Subject-disjoint CV: ACER 13.43% ± 2.81% across 3 seeds.

### M. Mouse dynamics: Balabit (10 users; app capture pipeline replayed; 100-event windows; protocol A, leakage-free)

| Method | Training supervision | Per-user EER, mean ± SD (median) | Mean EER across 10 seeds | FAR / FRR at validation threshold |
|---|---|---|---|---|
| App mouse similarity, as deployed | genuine-only (deployed code path, px/s template vs px/ms probe) | 48.10% ± 11.00% (50.50%) | 49.27% ± 0.83% | 93.10% / 5.00% |
| App, single registration window | genuine-only (one registration window) | 48.10% ± 11.00% (50.50%) | 49.27% ± 0.83% | – |
| App formula with units made consistent (hypothetical; not deployed) | genuine-only (hypothetical unit fix; not the deployed code) | 49.40% ± 5.54% (51.50%) | 49.77% ± 0.85% | – |
| Scaled Manhattan | genuine-only | 39.40% ± 8.62% (43.00%) | 38.74% ± 0.84% | 86.00% / 8.50% |
| One-class SVM | genuine-only (ML, one-class) | 33.10% ± 7.59% (36.50%) | 32.00% ± 0.97% | 72.00% / 8.10% |
| Random Forest | supervised two-class (target vs 3 disjoint background users) | 23.30% ± 11.72% (20.50%) | 23.47% ± 1.04% | 35.20% / 15.70% |
| RF with impostor users seen in training (sensitivity only) | supervised; impostor USERS seen in training (sensitivity only) | 19.75% ± 10.29% (19.50%) | 18.30% ± 1.26% | – |

The deployed app's mouse score, analysed:
- Mean similarity is 0.0123 for genuine windows and 0.0093 for impostor windows.
- 97.50% of all scores fall below 0.01.
- Root cause: the enrolment template stores velocity in px/s while each probe is computed in px/ms.
- Under the /api/behavioral-check rule (anomaly if 0.6·keystroke + 0.4·mouse < 0.35), the median keystroke similarity needed to avoid an anomaly flag is 0.583.

RF vs scaled Manhattan, paired Wilcoxon test: p = 0.004 (only 10 users, so the test has low power).
Protocol B, the official public labels (816 sessions scored; 0 had no capturable events): app_as_deployed AUC 0.440 / EER 53.33%; one_class_svm AUC 0.829 / EER 22.96%; random_forest_seen_impostors AUC 0.929 / EER 14.07% (impostor identities seen in training, so not leakage-free); scaled_manhattan AUC 0.762 / EER 29.63%.

### D. The deployed randomised challenge-response under automated presentation attacks

| Mode / attack species | Attempts | APCER (Wilson 95% CI) | Reached action stage | ≥ 1 action credited | Outcomes | Frame processing time, median / p95 / p99 |
|---|---|---|---|---|---|---|
| login/lfw_photo_still | 60 | 0.00% [0.00%, 6.02%] | 16 | 0 | challenge_expired: 50, challenge_rejected_multiple_faces: 10 | 21.0 / 33.4 / 45.0 ms |
| login/nuaa_print_sequence | 118 | 0.00% [0.00%, 3.15%] | 50 | 4 | challenge_expired: 101, challenge_rejected_multiple_faces: 17 | 47.4 / 71.5 / 82.9 ms |
| login/nuaa_print_still | 118 | 0.00% [0.00%, 3.15%] | 48 | 0 | challenge_expired: 110, challenge_rejected_multiple_faces: 6, client_timeout: 2 | 45.0 / 66.6 / 78.2 ms |
| registration/lfw_photo_still | 60 | 0.00% [0.00%, 6.02%] | 16 | 0 | challenge_expired: 50, challenge_rejected_multiple_faces: 10 | 20.9 / 34.6 / 45.6 ms |
| registration/nuaa_print_sequence | 118 | 0.00% [0.00%, 3.15%] | 50 | 4 | challenge_expired: 101, challenge_rejected_multiple_faces: 17 | 46.2 / 71.1 / 84.8 ms |
| registration/nuaa_print_still | 118 | 0.00% [0.00%, 3.15%] | 48 | 0 | challenge_expired: 110, challenge_rejected_multiple_faces: 6, client_timeout: 2 | 43.6 / 64.2 / 73.6 ms |

Bona fide attempts: 0. BPCER, bona fide completion rate and bona fide timeout rate require prompted live participants; none were available, so they are not reported.

### E. Automated local server latency (real Flask app over HTTP on 127.0.0.1; database mocked; no browser or camera)

| Endpoint | n | Median | Mean ± SD | p95 | p99 | HTTP status |
|---|---|---|---|---|---|---|
| biometric_login_verify | 100 | 21.5 ms | 21.7 ± 0.8 ms | 22.9 ms | 23.1 ms | {'200': 58, '401': 42} |
| liveness_frame_login | 50 | 27.4 ms | 29.0 ± 6.8 ms | 44.1 ms | 48.3 ms | {'200': 50} |
| liveness_frame_registration | 300 | 26.8 ms | 27.4 ± 5.1 ms | 40.5 ms | 46.9 ms | {'200': 300} |

### Software regression (not biometric performance)

64 existing backend tests passed. This shows the code behaves as specified; it does not measure PAD performance.


## 4. Findings the manuscript must report accurately

1. **Login-mode liveness defect: found, measured, fixed.** Before the fix, `mode="login"` (sent by `Login.tsx`) built `ScreenReplayChallenge(head=1)`, but that class requires `head >= 2`. Every login frame therefore raised `ValueError('Invalid action counts')` and returned HTTP 400. The V2 evidence (commit `c609419`) records 296 of 296 automated login-mode attempts failing this way; genuine users would have been rejected just the same. The defect appeared when commit 107f50a (head >= 2) met the earlier login setting (head = 1). Commit `82f9836` sets login `required_head_movements = 2` and adds a regression test, which fails 3 of 3 before the fix. In this V3 run, login frames return HTTP 200 and pass through the full pipeline (table E).
2. **The randomised challenge resisted all automated attacks in both modes.** 0 of 592 attacks succeeded: 296 in registration mode and 296 in login mode. The Wilson 95% upper bound is 3.15% per NUAA species and 6.02% for LFW stills. About 40% of the printed photographs passed the initial neutral-pose stage. In 4 of 118 recorded hand-held print sequences per mode, the challenge credited one action (photo motion counted as a gesture), but no attack completed. The test was limited to non-responsive media: static images and recordings that do not follow the prompts. Adaptive attackers, such as a live puppet video or real-time face reenactment, were not tested.
3. **The deployed mouse score carries no identity information.** The enrolment template is computed in px/s (`supabase_manager._process_mouse_movements`), but monitoring probes are computed in px/ms (`app.py extract_basic_behavioral_features`). As a result, 97.5% of mouse similarities fall below 0.01, and per-user EER is at chance (48.1%; 49.3% across seeds). Making the units consistent would not help: the single average-velocity feature also performs at chance (49.4%). The single-window template gives the same EER as the mean template, because with near-zero similarities the score ranking depends only on the probe's velocity. Because the mouse term is near 0, `/api/behavioral-check` flags an anomaly unless keystroke similarity is at least about 0.58. Richer features do discriminate: one-class SVM 33.1% EER (genuine-only) and Random Forest 23.3% (supervised, unseen impostor users). RF beats scaled Manhattan (Wilcoxon p = 0.004, n = 10 users, low power).
4. **Earlier findings from V1, unchanged in V2.** The face threshold of 0.55 gives FRR 44.4%; the real server confirms this, rejecting 42 of 100 genuine LFW probes. Calibrated face accuracy is 97.7%. The app's keystroke threshold of 0.5 accepts 99.95% of impostors. Scaled Manhattan and RF do not differ significantly on CMU. The NUAA LBP + SVM baseline has ACER 12.7%. The app encodes the first detected face rather than the largest.
5. **Latency.** Server round trips for a registration liveness frame and for a face verification are a few tens of milliseconds (table E; measured on 127.0.0.1 with the database mocked). The production client waits 500 ms between frames, so the challenge duration is dominated by client pacing and human response, not by inference.

## 5. Blocked experiments (reported, not substituted)

- **Bona fide dynamic PAD (BPCER, completion rate, timeout rate):** needs prompted live participants. The login-mode prerequisite is now fixed.
- **Linked-session fusion ablation:** needs consented linked sessions. No public dataset combines face, prompted liveness and keystroke/mouse from the same sessions (`linked_session/DATASET_SURVEY.md`). Pairing records from unrelated datasets was not done.
- **Real-camera, browser and database latency:** needs participants and the study's Supabase project.

What you need to do is in `collection/COLLECTION_GUIDE.md`: ethics approval, consent, ≥ 30 participants, the session plan, the exact commands, and the analysis command.

## 6. Methodological notes and caveats

- **Mouse.** Ownership is known only for Balabit's training files, so protocol A builds verification trials from them: each user's sessions are split into enrolment and test halves, test impostors are 5 users unseen by any model, RF uses 3 other background users plus 1 validation user, and there are 10 seeds. Protocol B uses the official public labels. In protocol B the impostors come from the other 9 accounts, so supervised models there are not leakage-free and are flagged as such. Mouse events were replayed through the app's exact capture rules: 50 ms registration throttle, 200 ms monitoring throttle, 10 px rounding, 100-event windows. Balabit was recorded over RDP on administrative work, not in this web app.
- **Dynamic PAD harness.** The real `process_frame_api` was used. The server clock was virtual and advanced by the production client's 500 ms wait plus a fixed 100 ms nominal round trip, so results are deterministic; measured processing times are reported separately. The app's challenge RNG was seeded per attempt; the challenge distribution is unchanged, and the issued action sequence is recorded per attempt. Attacks were digital injections of recorded print attacks (NUAA imposter recordings) and photographs (LFW), not physical presentations to a camera. An independent rerun reproduced all 592 attempts exactly (`logs/comparison_dynamic_pad_independent_rerun.json`).
- **Server latency.** Supabase reads were answered in memory, and writes were no-ops. A harness-only route, added at runtime, issued challenges and, for face verification only, marked liveness complete, because completing the randomised challenge needs a live, prompted person.
- **Prototype integration.** Integration with the prototype adds one gated route in `src/App.tsx` (active only with `VITE_RESEARCH_COLLECTION=1`) and the new page `src/pages/ResearchSession.tsx`; `npm run build` succeeds. The collection server attaches to the unmodified backend at runtime. `backend/` is byte-identical to the base commit, which the `backend_untouched` stage checks.
- **Execution history.** V3 was a single run on the fixed application. Its outputs not affected by the fix are byte-identical to V2 and V1. An independent standalone rerun of the dynamic-PAD harness on the fixed code reproduced all 592 attempts exactly. The earlier V2 runs that were superseded during development are listed in V2's `logs/superseded_runs.json`.

## 7. Readiness

All four requirements have been executed as far as the available evidence allows, and the login-mode defect is fixed. Before the manuscript is revised, human-participant data must be collected under `collection/COLLECTION_GUIDE.md` before any fusion, bona fide dynamic-PAD or real-camera latency claims are made. The manuscript may use `manuscript_metrics.json` from this run for everything else.
