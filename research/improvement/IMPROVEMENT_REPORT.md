# Behavioural authentication improvements: matched before/after evaluation

- Improvement run: `results/improvement/20261201T030432Z`. Branch `improve/behavioural-auth`, commit `48a67f9` (working tree clean).
- Baseline: the frozen V3 run `20261201T005525Z_f4865358` (tag `research-v3-evidence`). It is only read. The "before" scores are V3's recorded scores, and every "after" score is computed on V3's identical partitions: the same subjects and users, enrolment rows and windows, test rows and windows, and seeds 0–9.
- "After" scores come from the revised application code (`backend/ml_models/keystroke_auth.py`, `mouse_auth.py`), executed with the production pins (Python 3.11.15, numpy 1.26.4, scikit-learn 1.3.0).
- These are offline benchmark results on public datasets. They are **not** human-participant results and **not** evidence of multimodal fusion effectiveness. The manuscript has not been changed.

## 1. Defects fixed in the application

| Area | Defect found | Change |
|---|---|---|
| Keystroke, continuous (`/api/behavioral-check`) | The probe's dwell time was the constant 120 ms. Typing speed was computed differently at enrolment (60000 / mean flight time) and at monitoring (keydowns / duration). The template came from a single typing. | v2 fixed-text scaled-Manhattan module (hold, down-down and up-down timings). Multi-sample enrolment (≥ 5 correction-free typings). A user-specific threshold fixed a priori (mean − 2 SD of leave-one-out enrolment scores). Invalid samples are rejected, never guessed. |
| Mouse | The enrolment template used px/s and the probe px/ms, so similarity was ≈ 0 for everyone. A single average-velocity feature. | One feature function in px/s with 24 features (velocity, acceleration, turning angle, straightness, timing, pauses, clicks). A per-user one-class SVM stored as JSON. Progressive enrolment from monitoring windows. 5-window aggregation. |
| Continuous decision | Fixed, unvalidated 0.6/0.4 fusion weights. A default similarity of 0.8 when keystrokes were insufficient and 0.5 for a missing modality. A default template when none was enrolled. `auto_lock` was driven by the behavioural score. | Each modality reports a status, and missing data contributes no evidence. No fused score is produced. A risk level is reported. Step-up re-authentication (`/api/behavioral-reauth`, `/reauth` page) is implemented and tested but **disabled by default** (monitor-only, see §4). Behaviour alone never locks an account. |
| Face threshold | Hard-coded similarity 0.55. | Configurable (`backend/config/auth_config.json`, env `FACE_LOGIN_THRESHOLD`) with provenance. Calibration workflow `backend/tools/calibrate_face_threshold.py` for deployment-domain data, which refuses targets the data cannot support. The default stays 0.55, marked *uncalibrated*. |
| Frontend | Monitors expected a fused `similarity_score`. Registration captured one typing. | Registration collects 5 correction-free typings. `BehavioralMonitor` and `GlobalBehavioralWrapper` handle v2 results without fabricating a score. A protected `/reauth` page. |

## 2. Keystroke (CMU, 51 subjects, identical V3 partitions, 10 seeds)

| Method | Enrolment | Mean per-subject EER (± SD over seeds) | FAR / FRR at its own decision rule |
|---|---|---|---|
| Before: deployed continuous path (`/api/behavioral-check` keystroke component) | 1 typing | 77.4% ± 0.29% | 89.3% / 25.7% (anomaly rule) |
| Before: app verify formula (V3 "app similarity") | mean of 200 | 23.2% ± 0.57% | 100.0% / 0.0% (fixed 0.5) |
| **After: v2 scaled Manhattan** | 5 | 25.5% ± 0.49% | 58.6% / 15.1% (user threshold) |
| **After: v2 scaled Manhattan** | 10 | 22.7% ± 0.50% | 47.9% / 12.8% (user threshold) |
| **After: v2 scaled Manhattan** | 50 | 15.2% ± 0.41% | 32.5% / 11.2% (user threshold) |
| **After: v2 scaled Manhattan** | 200 | 9.4% ± 0.19% | 28.2% / 3.6% (user threshold) |
| Reference: V3 scaled Manhattan | 200 | 9.4% ± 0.19% | – |

Paired Wilcoxon tests on per-subject EER (primary seed, n = 51):

- v2 with n = 5: against the deployed path, median difference -52.0 pp, p = 5.5e-10; against the app verify formula, +0.2 pp, p = 0.38.
- v2 with n = 10: against the deployed path, median difference -55.7 pp, p = 5.5e-10; against the app verify formula, -0.7 pp, p = 0.46.
- v2 with n = 50: against the deployed path, median difference -65.1 pp, p = 5.1e-10; against the app verify formula, -8.8 pp, p = 4.7e-06.
- v2 with n = 200: against the deployed path, median difference -70.0 pp, p = 5.1e-10; against the app verify formula, -14.6 pp, p = 8.8e-10.

Rows rejected by the app's validity rules: 1 (implausible_hold). Policy: rejected enrolment rows are excluded from the template; rejected test rows are scored -inf and count as rejections.

## 3. Mouse (Balabit, 10 users, identical V3 protocol A partitions, 10 seeds)

| Method | Enrolment windows | EER, 1 window | EER, 5 windows | 5-window false step-up / missed impostor at the user threshold |
|---|---|---|---|---|
| Before: app as deployed | – | 49.3% ± 0.83% | – | – |
| **After: v2 one-class SVM** | 20 | 36.1% ± 0.70% | 32.7% ± 1.3% | 93.7% / 1.7% |
| **After: v2 one-class SVM** | 50 | 34.7% ± 0.81% | 31.2% ± 1.6% | 64.0% / 8.8% |
| **After: v2 one-class SVM** | 300 | 32.0% ± 0.97% | 27.3% ± 2.0% | 9.9% / 49.0% |
| Reference: V3 one-class SVM | 300 | 32.0% ± 0.97% | – | – |

aggregated trials use consecutive monitoring windows from the same partitioned sessions (genuine: target's test sessions, <=40 blocks; impostor: each test-impostor user's test-half sessions, <=8 blocks); single-window results use the exact V3 windows.

## 4. Deployment decisions (evidence-based)

- **Keystroke.** v2 removes the deployed path's defects: the EER drops from 77.4% to 25.5% at the prototype's 5-sample enrolment. However, at 5–10 samples it is **not better** than the legacy verify formula with a 200-sample template, and its impostor acceptance at the a priori user threshold stays high (58.6%). EER reaches ≤ 15.2% only with 50 or more typings. Keystroke is therefore configured as **advisory**.
- **Mouse.** v2 lowers the EER from chance level (49.3%) to 27.3% with 300 enrolment windows and 5-window aggregation. With 20 enrolment windows, 93.7% of genuine 5-window blocks would trigger a step-up. Mouse is **advisory**, and it never locks an account.
- **Step-up re-authentication is therefore disabled by default (monitor-only).** Risk is computed, reported (`would_step_up`) and logged, but users are not interrupted. Following the instruction not to deploy a weak model merely because it beats the original, enabling it (`continuous.step_up_enabled`) requires validation on consented linked sessions (Protocol 2.0).
- **Face.** The calibration workflow works on LFW (target FAR 1%: 10/10 folds calibrated, mean threshold 0.373, test FAR 1.0%, FRR 3.6%). It **refuses** target FAR 0.1%, because 2700 training impostors cannot support it. LFW is not the deployment domain, so the shipped default stays 0.55 and is marked uncalibrated (on LFW it gives FAR 0.03% and FRR 44.4%). Calibrate on the dev partition of the linked-session study before relying on it.

## 5. Remaining weaknesses

- Behavioural modalities remain weak at realistic enrolment sizes. Keystroke needs many more samples, or template adaptation from verified sessions, which is not implemented.
- CMU enrolment uses each subject's first, least-practised repetitions. The small-enrolment results therefore include a learning effect, which a real registration also has.
- Free-text keystroke monitoring has no benchmark validation (advisory only). Balabit is RDP traffic from administrative work, not this web application.
- Progressive mouse enrolment trusts the first post-login windows, so an attacker active during enrolment would be enrolled. This must be bounded to sessions shortly after a strong (face + liveness) login before step-up is enabled.
- The API trusts the client-supplied `user_id` (an existing architectural limitation, see `backend/LIVENESS_EVALUATION_NOTES.md`).
- No human-participant or fusion evidence exists. Whole-system security claims still need Protocol 2.0 data.

## 6. Verification

- Backend regression suite, including 18 new v2 tests (`backend/tests/test_behavioral_v2.py`, also run in CI).
- Research suite, including harness tests: the CMU event conversion reproduces V3 timings exactly; backend mouse features equal the V3 research features; v2 at equal enrolment matches the V3 detector.
- `npm run build` succeeds, and the TypeScript error count is unchanged from the base commit (all errors pre-existing).
- The frozen V3 run and the published tags are untouched.
