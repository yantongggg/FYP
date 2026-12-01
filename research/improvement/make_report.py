"""Generate IMPROVEMENT_REPORT.md from the latest improvement run (numbers are
read from improvement_metrics.json; nothing is typed by hand)."""
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
RES = HERE.parent / "results" / "improvement"
rid = sys.argv[1] if len(sys.argv) > 1 else (RES / "LATEST").read_text().strip()
m = json.loads((RES / rid / "improvement_metrics.json").read_text())
pc = lambda x: "–" if x is None else (f"{100 * x:.2f}%" if 0 < x < 0.01 else f"{100 * x:.1f}%")  # noqa: E731
k, ms, fc = m["keystroke"], m["mouse"], m["face_calibration"]
A, B = k["across_seeds"], ms["across_seeds"]
agg = ms["aggregate_windows"]


def ms_(d, key):
    return f"{pc(d[key]['mean'])} ± {pc(d[key]['std'])}"


L = []
P = L.append
P("# Behavioural authentication improvements: matched before/after evaluation")
P("")
P(f"- Improvement run: `results/improvement/{rid}`. Branch `improve/behavioural-auth`, commit `{m['git_commit'][:7]}`"
  + (" (working tree clean)." if not m["git_dirty"] else f" ({len(m['git_dirty'])} uncommitted paths at run time)."))
P(f"- Baseline: the frozen V3 run `{m['v3_baseline_run']}` (tag `research-v3-evidence`). It is only read. The \"before\" "
  "scores are V3's recorded scores, and every \"after\" score is computed on V3's identical partitions: the same "
  "subjects and users, enrolment rows and windows, test rows and windows, and seeds 0–9.")
P(f"- \"After\" scores come from the revised application code (`backend/ml_models/keystroke_auth.py`, `mouse_auth.py`), "
  f"executed with the production pins (Python {m['python']}, numpy {m['numpy']}, scikit-learn {m['sklearn']}).")
P("- These are offline benchmark results on public datasets. They are **not** human-participant results and **not** "
  "evidence of multimodal fusion effectiveness. The manuscript has not been changed.")
P("")
P("## 1. Defects fixed in the application")
P("")
P("| Area | Defect found | Change |")
P("|---|---|---|")
P("| Keystroke, continuous (`/api/behavioral-check`) | The probe's dwell time was the constant 120 ms. Typing speed was computed differently at enrolment (60000 / mean flight time) and at monitoring (keydowns / duration). The template came from a single typing. | v2 fixed-text scaled-Manhattan module (hold, down-down and up-down timings). Multi-sample enrolment (≥ 5 correction-free typings). A user-specific threshold fixed a priori (mean − 2 SD of leave-one-out enrolment scores). Invalid samples are rejected, never guessed. |")
P("| Mouse | The enrolment template used px/s and the probe px/ms, so similarity was ≈ 0 for everyone. A single average-velocity feature. | One feature function in px/s with 24 features (velocity, acceleration, turning angle, straightness, timing, pauses, clicks). A per-user one-class SVM stored as JSON. Progressive enrolment from monitoring windows. 5-window aggregation. |")
P("| Continuous decision | Fixed, unvalidated 0.6/0.4 fusion weights. A default similarity of 0.8 when keystrokes were insufficient and 0.5 for a missing modality. A default template when none was enrolled. `auto_lock` was driven by the behavioural score. | Each modality reports a status, and missing data contributes no evidence. No fused score is produced. A risk level is reported. Step-up re-authentication (`/api/behavioral-reauth`, `/reauth` page) is implemented and tested but **disabled by default** (monitor-only, see §4). Behaviour alone never locks an account. |")
P("| Face threshold | Hard-coded similarity 0.55. | Configurable (`backend/config/auth_config.json`, env `FACE_LOGIN_THRESHOLD`) with provenance. Calibration workflow `backend/tools/calibrate_face_threshold.py` for deployment-domain data, which refuses targets the data cannot support. The default stays 0.55, marked *uncalibrated*. |")
P("| Frontend | Monitors expected a fused `similarity_score`. Registration captured one typing. | Registration collects 5 correction-free typings. `BehavioralMonitor` and `GlobalBehavioralWrapper` handle v2 results without fabricating a score. A protected `/reauth` page. |")
P("")
P("## 2. Keystroke (CMU, 51 subjects, identical V3 partitions, 10 seeds)")
P("")
P("| Method | Enrolment | Mean per-subject EER (± SD over seeds) | FAR / FRR at its own decision rule |")
P("|---|---|---|---|")
P(f"| Before: deployed continuous path (`/api/behavioral-check` keystroke component) | 1 typing | {ms_(A, 'before_deployed_continuous_eer')} | {pc(A['before_deployed_continuous_far_at_0.25']['mean'])} / {pc(A['before_deployed_continuous_frr_at_0.25']['mean'])} (anomaly rule) |")
P(f"| Before: app verify formula (V3 \"app similarity\") | mean of 200 | {ms_(A, 'before_app_derived')} | {pc(A['before_app_far_at_0.5']['mean'])} / {pc(A['before_app_frr_at_0.5']['mean'])} (fixed 0.5) |")
for n in k["enrol_sizes"]:
    P(f"| **After: v2 scaled Manhattan** | {n} | {ms_(A, f'after_v2_n{n}_eer')} | {pc(A[f'after_v2_n{n}_far']['mean'])} / {pc(A[f'after_v2_n{n}_frr']['mean'])} (user threshold) |")
P(f"| Reference: V3 scaled Manhattan | 200 | {ms_(A, 'v3_scaled_manhattan_200')} | – |")
P("")
pt = k["paired_tests_primary_seed"]
P("Paired Wilcoxon tests on per-subject EER (primary seed, n = 51):")
P("")
for n in k["enrol_sizes"]:
    a = pt[f"v2_n{n}_vs_before_deployed_continuous"]
    b = pt[f"v2_n{n}_vs_before_app"]
    P(f"- v2 with n = {n}: against the deployed path, median difference {100 * a['median_diff']:+.1f} pp, "
      f"p = {a['wilcoxon_p']:.2g}; against the app verify formula, {100 * b['median_diff']:+.1f} pp, "
      f"p = {b['wilcoxon_p']:.2g}.")
P("")
P(f"Rows rejected by the app's validity rules: {len(k['rows_rejected_by_app_validity_rules'])} "
  f"({', '.join(v['why'] for v in k['rows_rejected_by_app_validity_rules'].values())}). Policy: {k['rejected_policy']}.")
P("")
P("## 3. Mouse (Balabit, 10 users, identical V3 protocol A partitions, 10 seeds)")
P("")
P(f"| Method | Enrolment windows | EER, 1 window | EER, {agg} windows | {agg}-window false step-up / missed impostor at the user threshold |")
P("|---|---|---|---|---|")
P(f"| Before: app as deployed | – | {ms_(B, 'before_app_as_deployed')} | – | – |")
for n in ms["enrol_sizes"]:
    P(f"| **After: v2 one-class SVM** | {n} | {ms_(B, f'after_v2_n{n}_window_eer')} | {ms_(B, f'after_v2_n{n}_agg{agg}_eer')} | "
      f"{pc(B[f'after_v2_n{n}_agg{agg}_false_step_up_rate']['mean'])} / {pc(B[f'after_v2_n{n}_agg{agg}_missed_impostor_rate']['mean'])} |")
P(f"| Reference: V3 one-class SVM | 300 | {ms_(B, 'v3_one_class_svm_300')} | – | – |")
P("")
P(f"{ms['aggregation_note']}.")
P("")
P("## 4. Deployment decisions (evidence-based)")
P("")
P("- **Keystroke.** v2 removes the deployed path's defects: the EER drops from "
  f"{pc(A['before_deployed_continuous_eer']['mean'])} to {pc(A['after_v2_n5_eer']['mean'])} at the prototype's 5-sample enrolment. "
  "However, at 5–10 samples it is **not better** than the legacy verify formula with a 200-sample template, and its "
  f"impostor acceptance at the a priori user threshold stays high ({pc(A['after_v2_n5_far']['mean'])}). EER reaches "
  f"≤ {pc(A['after_v2_n50_eer']['mean'])} only with 50 or more typings. Keystroke is therefore configured as **advisory**.")
P(f"- **Mouse.** v2 lowers the EER from chance level ({pc(B['before_app_as_deployed']['mean'])}) to "
  f"{pc(B['after_v2_n300_agg' + str(agg) + '_eer']['mean'])} with 300 enrolment windows and {agg}-window aggregation. With 20 "
  f"enrolment windows, {pc(B['after_v2_n20_agg' + str(agg) + '_false_step_up_rate']['mean'])} of genuine {agg}-window blocks "
  "would trigger a step-up. Mouse is **advisory**, and it never locks an account.")
P("- **Step-up re-authentication is therefore disabled by default (monitor-only).** Risk is computed, reported "
  "(`would_step_up`) and logged, but users are not interrupted. Following the instruction not to deploy a weak "
  "model merely because it beats the original, enabling it (`continuous.step_up_enabled`) requires validation on "
  "consented linked sessions (Protocol 2.0).")
fo = fc["targets"]
P(f"- **Face.** The calibration workflow works on LFW (target FAR 1%: {fo['0.01']['n_folds_calibrated']}/10 folds calibrated, "
  f"mean threshold {fo['0.01']['threshold_mean']:.3f}, test FAR {pc(fo['0.01']['test_far_mean'])}, FRR {pc(fo['0.01']['test_frr_mean'])}). "
  f"It **refuses** target FAR 0.1%, because 2700 training impostors cannot support it. LFW is not the deployment domain, "
  f"so the shipped default stays 0.55 and is marked uncalibrated (on LFW it gives FAR {pc(fc['legacy_fixed_0.55']['far'])} "
  f"and FRR {pc(fc['legacy_fixed_0.55']['frr'])}). Calibrate on the dev partition of the linked-session study before relying on it.")
P("")
P("## 5. Remaining weaknesses")
P("")
P("- Behavioural modalities remain weak at realistic enrolment sizes. Keystroke needs many more samples, or template "
  "adaptation from verified sessions, which is not implemented.")
P("- CMU enrolment uses each subject's first, least-practised repetitions. The small-enrolment results therefore "
  "include a learning effect, which a real registration also has.")
P("- Free-text keystroke monitoring has no benchmark validation (advisory only). Balabit is RDP traffic from "
  "administrative work, not this web application.")
P("- Progressive mouse enrolment trusts the first post-login windows, so an attacker active during enrolment would be "
  "enrolled. This must be bounded to sessions shortly after a strong (face + liveness) login before step-up is enabled.")
P("- The API trusts the client-supplied `user_id` (an existing architectural limitation, see "
  "`backend/LIVENESS_EVALUATION_NOTES.md`).")
P("- No human-participant or fusion evidence exists. Whole-system security claims still need Protocol 2.0 data.")
P("")
P("## 6. Verification")
P("")
P("- Backend regression suite, including 18 new v2 tests (`backend/tests/test_behavioral_v2.py`, also run in CI).")
P("- Research suite, including harness tests: the CMU event conversion reproduces V3 timings exactly; backend mouse "
  "features equal the V3 research features; v2 at equal enrolment matches the V3 detector.")
P("- `npm run build` succeeds, and the TypeScript error count is unchanged from the base commit (all errors pre-existing).")
P("- The frozen V3 run and the published tags are untouched.")
(HERE / "IMPROVEMENT_REPORT.md").write_text("\n".join(L) + "\n")
print("written", rid)
