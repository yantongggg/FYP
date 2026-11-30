# Completion report: experimental evaluation for the journal manuscript

- **Authoritative run:** `results/runs/20261130T181608Z_a17c6467`
- **Validation:** `validation_report.json` reports **OVERALL PASS** on 32 checks. The 40 research tests and the 61 existing backend regression tests all pass.
- **Code:** base commit `4bf0d9f` (`fix/liveness-evaluation`), local branch `research/journal-evaluation`. The research code is uncommitted and identified by its fingerprint `a17c6467…` (`code_fingerprint.json`).
- **Environment:** Apple M4 Pro, 24 GB RAM, macOS 15.6 arm64, Python 3.11.15. Main packages: dlib 19.24.6, face_recognition 1.3.0 (models 0.3.0), numpy 1.26.4, scikit-learn 1.9.1, scikit-image 0.26.0. The full package list is in `environment.json`.
- **Seeds:** master seed 20261201; keystroke seeds 0–9 (primary seed 0); PAD CV seeds 0–2; `PYTHONHASHSEED=0`.

Every number below was generated programmatically from `manuscript_metrics.json`, and the validator recomputed each one from the raw score files. None was typed by hand or adjusted.

## 1. What was executed

| ID | Experiment | Status |
|---|---|---|
| F | LFW View 2 face verification with the app's exact pipeline: fixed thresholds plus train-fold-only calibration | **executed** |
| B | CMU keystroke: genuine-only statistics vs Random Forest on identical held-out partitions, timing-feature ablation, 10-seed sensitivity | **executed** |
| P | NUAA static photograph PAD: official split with dev-only threshold, plus subject-disjoint grouped CV | **executed** (research baseline, see 4.3) |
| D | Dynamic challenge-response | **performance measurement blocked**; regression suite executed |
| L | Linked-session face + liveness + behaviour fusion ablation | **blocked**; protocol and evaluator prepared |
| – | Real-camera end-to-end latency | **blocked**; offline per-component latency measured |
| – | App mouse-dynamics component | **not evaluable** with public data |

## 2. Dataset provenance and integrity

| Dataset | Source used | SHA-256 | Integrity reference |
|---|---|---|---|
| LFW `lfw.tgz` | figshare 5976018 (the scikit-learn mirror). The official `vis-www.cs.umass.edu` returned NXDOMAIN from this host on 2026-11-30/12-01. | `055f7d9c…a8d536c0` | equals the checksum pinned in scikit-learn 1.9.1 (test enforced) |
| LFW `pairs.txt` (View 2) | figshare 5976006 | `ea42330c…92dc1592` | equals the scikit-learn pin |
| CMU `DSL-StrongPasswordData.csv` | cs.cmu.edu/~keystroke (official) | `b11d2353…7eaa7a33` | first observed at acquisition; the publisher provides no checksum |
| NUAA raw / detected face / normalised | Google Drive links from the official NUAA download page | see `configs/experiment.json` | first observed at acquisition |

Content checks all pass: 13,233 LFW images, 5,749 identities, 6,000 pairs (10 × 600); 20,400 CMU rows (51 × 400, 31 features, no NaN); NUAA 1,743 / 1,748 / 3,362 / 5,761 images (12,614 total, none missing). Full detail is in `manifests/dataset_manifest.json`. **No dataset file, image or face embedding is included in the evidence zip.** NUAA's licence forbids redistributing it.

## 3. Measured results

### F. LFW View 2 (6000 pairs, 10 folds)

Images used: 7701. No face detected (FTA): 35 images, which affect 45 pairs. Those pairs are scored −∞ and kept.

| Operating point | Accuracy (mean ± SD over folds) | FAR | FRR |
|---|---|---|---|
| Fixed app threshold, similarity ≥ 0.55 (distance ≤ 0.45) | 77.80% ± 2.03% | 0.03% | 44.37% |
| Fixed library default, distance ≤ 0.60 | 97.50% ± 0.34% | – | – |
| Train-fold calibrated, max accuracy (threshold 0.3769 ± 0.0017) | 97.70% ± 0.44% | 0.87% | 3.73% |
| Train-fold calibrated, EER threshold | 97.20% ± 0.60% | 2.73% | 2.87% |

Pooled scores: EER 2.83%, AUC 0.9858, TAR at FAR 1% 96.40%, TAR at FAR 0.1% 91.43%.
Fixed threshold, confusion counts: TP 1669, FN 1331, FP 1, TN 2999.
Sensitivity analyses. Dropping the FTA pairs leaves 5955 pairs (excluded: 19 genuine, 26 impostor), with EER 2.31%. Using the largest face instead of the app's first detected face raises calibrated CV accuracy to 98.43%.
Latency (CPU, single process, n=300): detection median 14.0 ms, 128-D encoding 5.7 ms, detection + encoding per image 20.1 ms (p95 20.8 ms), one distance comparison 2.16 µs.

### B. CMU keystroke dynamics (51 subjects; each subject scored on the same 200 genuine + 125 unseen-impostor samples)

| Method | Training supervision | Per-subject EER, mean ± SD (median), primary seed | Mean EER over 10 seeds, mean ± SD | Non-oracle operating point (mean FAR / FRR) |
|---|---|---|---|---|
| Scaled Manhattan | genuine-only | 9.29% ± 6.44% (8.00%) | 9.42% ± 0.19% | validation threshold: 15.06% / 11.69% |
| Random Forest | supervised two-class (target vs 25 disjoint background subjects) | 9.86% ± 10.16% (7.00%) | 9.65% ± 0.26% | validation threshold: 11.75% / 24.23% |
| App keystroke similarity (200-sample template) | genuine-only | 23.16% ± 10.56% (24.50%) | 23.19% ± 0.57% | validation threshold: 30.67% / 25.42%; app fixed 0.5: 99.95% / 0.00% |
| App similarity, 1-sample template | genuine-only | 67.93% ± 19.54% (72.80%) | 67.74% ± 0.24% | – |
| RF, impostor subjects seen (sensitivity only) | supervised; impostor SUBJECTS seen in training (sensitivity only) | 8.44% ± 9.53% (5.00%) | 8.13% ± 0.25% | – |

RF vs scaled Manhattan, per-subject EER, Wilcoxon signed-rank (n=51): W=572, p=0.527, median difference (RF − SM) -1.00 percentage points. The difference is not significant.

Timing-feature ablation: mean EER over 10 seeds (± SD across seeds)

| Features | n | Scaled Manhattan | Random Forest |
|---|---|---|---|
| H | 11 | 15.03% ± 0.35% | 11.71% ± 0.36% |
| DD | 10 | 14.86% ± 0.32% | 16.80% ± 0.47% |
| UD | 10 | 15.61% ± 0.43% | 15.49% ± 0.46% |
| H+DD | 21 | 8.83% ± 0.22% | 9.66% ± 0.35% |
| H+UD | 21 | 9.30% ± 0.23% | 9.45% ± 0.29% |
| DD+UD | 20 | 14.80% ± 0.33% | 14.05% ± 0.43% |
| H+DD+UD | 31 | 9.42% ± 0.19% | 9.65% ± 0.26% |

Scoring latency per probe: scaled Manhattan 2.3 µs, app similarity 12.8 µs, RF (500 trees, 1 thread) 8.44 ms. RF training 0.32 s per subject.

### P. Static photograph PAD: NUAA, LBP + RBF-SVM research baseline

Official test set (session 3: 3362 bona fide, 5761 attack). The threshold is the EER threshold on dev subjects [4, 6], which are held out from the official training set (dev EER 8.37%). Result: **APCER 20.34%, BPCER 5.06%, ACER 12.70%**. Oracle test EER 10.50%, AUC 0.9465.
Subject-disjoint 5-fold grouped CV (3 seeds): ACER 13.43% ± 2.81%. APCER by seed ['23.94%', '16.75%', '9.83%']; BPCER by seed ['6.01%', '3.62%', '20.41%'].
Latency: 1.30 ms per image (median).

### D. Dynamic challenge-response: regression suite only

61 existing tests in 7 files passed: test_blink_pulse.py (11), test_face_count_guard.py (10), test_flask_liveness_flow.py (10), test_liveness_challenge.py (7), test_liveness_gate_policy.py (5), test_screen_replay_challenge.py (17), test_screen_replay_detector_wiring.py (1).

These tests check software behaviour only: challenge lifecycle, blink pulses, multi-face debounce, the static-check gate, timed replay challenges and Flask route wiring. They are **not** presentation-attack detection performance.

## 4. Findings that the manuscript must state accurately

1. **The app's face threshold is far from its best operating point.** At similarity ≥ 0.55 the system almost never accepts an impostor (FAR 0.03%) but rejects 44.4% of genuine LFW pairs. Calibrated thresholds sit near similarity 0.377 (distance ≈ 0.623, close to the library default of 0.6). This is a measured property of the deployed threshold on LFW. It is not a defect of the embedding.
2. **The app's keystroke threshold does not discriminate.** With no mouse data, the app's overall rule (≥ 0.5) reduces to keystroke similarity ≥ 0.5. On CMU this accepts 99.95% of impostor attempts. As a scorer, the app similarity reaches 23.2% mean EER, against 9.3–9.9% for scaled Manhattan and RF. A one-sample template, which mimics single-shot registration, does worse than chance (67.9% EER). The practice effect explains this: the first repetitions of a password are slow, like an unpractised impostor's.
3. **Genuine-only statistics vs Random Forest.** Both are scored on identical rows, with impostors unseen by every model. Mean per-subject EER is 9.29% (scaled Manhattan) and 9.86% (RF). The difference is not significant (Wilcoxon p = 0.527, n = 51), and seed variation is small (SD ≤ 0.26 pp). The two differ in supervision: RF needs other users' samples as negatives, while scaled Manhattan uses only the enrolee's samples. At non-oracle thresholds RF trades lower FAR for much higher FRR. When impostor subjects are also in RF training, EER drops to 8.44%. That condition leaks information and must not be reported as the RF result.
4. **Ablation.** Hold times (H) carry most of RF's information: H alone gives 11.7% EER, versus 16.8% (DD) and 15.5% (UD). The best feature set for scaled Manhattan is H+DD (8.83%). Adding UD to H+DD changes little (UD = DD − H, verified in the data).
5. **Static PAD.** A texture baseline on NUAA's official split reaches ACER 12.7% (APCER 20.3%, BPCER 5.1%) with a dev-only threshold. Subject-disjoint CV gives ACER 13.4% ± 2.8% across seeds, but per-fold rates vary widely (APCER up to 66% in one fold). This shows a strong dependence on subject.
6. **Face selection.** The app encodes the *first* detected face, although a code comment says "first/largest". Choosing the largest face would raise calibrated accuracy from 97.70% to 98.43%. The app was **not** modified; this is reported as a measured sensitivity result.

## 5. Blocked experiments (reported, not substituted)

- **Dynamic challenge-response PAD performance.** There are no recordings of bona fide and attack sessions made against the server-issued challenge. NUAA stills cannot be used: its bona fide subjects were told to keep still and not blink. The two pilot clips from Oct 12 are N = 1 per class.
- **Linked-session fusion ablation.** LFW, CMU and NUAA are unrelated populations, and pairing their records would create chimeric identities. \`linked_session/PROTOCOL.md\` (ethics, consent, pre-registered minimums, participant-disjoint dev/test, fusion configurations) and \`linked_session/evaluate_linked.py\` are ready. The evaluator exits with code 3 (BLOCKED) unless it has a manifest with an ethics ID and consent IDs, at least 30 participants and at least 10 genuine sessions each. It has no code path that generates data, and tests enforce this.
- **Real-camera end-to-end latency.** The latencies reported here are offline CPU timings per component. They exclude browser capture, network, base64 decoding and database time.
- **Mouse dynamics.** CMU has no mouse data.

## 6. Caveats and deviations

- **LFW source.** LFW came from the scikit-learn figshare mirror because the official host was unreachable. Its integrity is established by an independent pinned checksum. The study uses the original non-aligned images, the app's HOG detector and num_jitters = 1. dlib's training data was not audited here for identity overlap with LFW.
- **NUAA split and model.** The official NUAA split is session-disjoint but **subject-overlapping**, which is why the subject-disjoint CV is reported alongside it. The LBP + SVM hyper-parameters were fixed a priori; no tuning was done. This PAD model is a research baseline: **the deployed app has no single-image PAD model.**
- **Keystroke mapping.** The CMU-to-app mapping treats \`Shift.r\` as a single key, giving 11 keydowns. \`tests/test_app_equivalence.py\` checks the equivalence with \`app.py\` to 1e-9 on CMU rows. A 200-sample mean template was used for the app similarity, which gives the app's formula its best chance. The single-sample variant is reported too.
- **Execution history.** Three complete runs were executed, each re-encoding every LFW image from JPEG. All three gave byte-identical scores and identical metrics, apart from measured latency (\`logs/independent_rerun_comparison.json\`). The two earlier runs differed only in figure label placement and a test bytecode guard. They were deleted so that a single result set exists.
- **Tracked bytecode.** The repository tracks \`backend/**/__pycache__/*.pyc\`. One early test import rewrote a tracked \`.pyc\`, which was restored with \`git checkout\`. The tests now set \`sys.dont_write_bytecode\`. \`git status\` shows only the untracked \`research/\` directory; the application and liveness fixes are untouched.
- **Git.** Nothing was committed or pushed.

## 7. Files

- Manuscript numbers: \`manuscript_metrics.json\` (each block carries the SHA-256 of its source file).
- Raw outputs: \`face/lfw_pair_scores.csv\`, \`face/lfw_image_status.csv\`, \`face/lfw_latency.csv\`, \`keystroke/cmu_scores_all_features.csv.gz\`, \`keystroke/cmu_scores_ablation.csv.gz\`, \`keystroke/cmu_partitions.json\`, \`pad/nuaa_scores_official.csv\`, \`pad/nuaa_scores_subject_disjoint_cv.csv\`.
- Figures: 20 figures in \`figures/*.png\` (600 dpi) and \`*.svg\`, with \`figures_manifest.json\` holding captions and source hashes.
- Logs and test results: \`logs/run.log\`, \`logs/pytest_junit.xml\`, \`backend_tests/*.log\`.
- Evidence package: \`results/EXPERIMENT_EVIDENCE.zip\` (code, configs, protocol and all recorded outputs; excludes datasets, embeddings, virtual environments and secrets; zip contents are checked by a test).

## 8. Readiness

The evidence passes validation, and the manuscript may now be revised using **only** \`manuscript_metrics.json\` from this run. The revision should present a single result set and must not merge in historical numbers. Fusion and dynamic-PAD claims must stay out until linked sessions have been collected and evaluated under \`linked_session/PROTOCOL.md\`.
