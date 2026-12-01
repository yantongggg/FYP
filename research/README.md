# Experimental evaluation pipeline (journal manuscript)

Isolated research workspace for the FYP eKYC prototype. Nothing under `backend/`
or `src/` is modified; the application is loaded read-only by the equivalence
tests. Base commit: `4bf0d9f` (`fix/liveness-evaluation`), research branch
`research/journal-evaluation`.

## One protocol, one result set

`scripts/run_all.py` executes every feasible experiment into a new
`results/runs/<UTC>_<code-hash>/` directory. `results/LATEST_RUN` names the
authoritative run. `scripts/validate_evidence.py` recomputes the headline
numbers from the raw score files and must report `OVERALL PASS` before any number
is used in the manuscript. Use only `manuscript_metrics.json` from a validated run.

| ID | Experiment | Data | Model / decision | Thresholds |
|---|---|---|---|---|
| F | Face verification | LFW View 2, 6000 pairs, 10 folds | app pipeline: dlib HOG detector (upsample 1, first face) + dlib ResNet 128-D, similarity = 1 − L2 | fixed app 0.55 (also 0.40 = library default, 0.35 = app fallback); per test fold, the max-accuracy (and EER) threshold from the 9 training folds only |
| B | Keystroke dynamics | CMU DSL-StrongPassword, 51 × 400 | genuine-only: scaled Manhattan, app keystroke similarity; supervised: Random Forest | per-subject EER; deployable thresholds from enrolment-derived validation only; app fixed 0.5 |
| P | Static photo PAD | NUAA (normalised 64×64) | multi-scale uniform LBP + RBF-SVM (research baseline) | dev-subject EER threshold, official test reported; subject-disjoint grouped CV as sensitivity |
| M | Mouse dynamics | Balabit (10 users) | the app's own mouse code (enrolment px/s template vs monitoring px/ms probe), scaled Manhattan, one-class SVM, RF | per-user EER; validation thresholds; protocol A leakage-free, public-label protocol B secondary |
| D | Dynamic challenge-response under attack | NUAA recorded print attacks, LFW photos | the real `process_frame_api` with a virtual server clock paced like the production client | APCER with Wilson CI, outcome and stage reached; bona fide side blocked (needs participants) |
| E | Server latency | local HTTP to the real Flask app (DB mocked) | median/mean/SD/p95/p99 per endpoint | browser/camera latency blocked (needs participants) |
| L | Linked-session fusion | — | `linked_session/evaluate_linked.py` (7 combinations, participant bootstrap, McNemar) + `collection/` interface | blocked until consented data exist |

Rules applied throughout:

- Failures are never dropped. LFW face-detection failures score −∞ (rejected).
  CMU and NUAA have no failure modes in this pipeline, and the validator checks
  that row counts are complete.
- Test data never influences a threshold, a hyper-parameter or a fusion weight.
  The tests in `tests/test_threshold_selection.py` and `tests/test_leakage.py`
  enforce this.
- Keystroke: every method is scored on identical held-out rows. Test impostors
  come from 25 subjects that no model sees. The Random Forest's negatives come
  from 25 other, disjoint background subjects. `random_forest_seen_impostors` is
  a deliberately leaky sensitivity condition only.
- Figures are drawn only from recorded CSV/JSON files. `figures/figures_manifest.json`
  stores the SHA-256 of every source file used.

## Reproduce

```bash
cd research
uv venv --python 3.11 .venv && source .venv/bin/activate
uv pip install numpy==1.26.4 scipy pandas scikit-learn scikit-image matplotlib seaborn \
  opencv-python-headless Pillow pytest joblib 'setuptools<81' face_recognition_models==0.3.0 \
  dlib==19.24.6 face_recognition==1.3.0
# backend regression env (separate): see logs/backend_env_install.log for the exact list
# place datasets as recorded in configs/experiment.json -> data/raw/{lfw,cmu,nuaa}
# and extract to data/extracted/ (the exact versions are in each run's environment.json)
PYTHONHASHSEED=0 .venv/bin/python -I -B scripts/run_all.py --workers 10
.venv/bin/python -I scripts/validate_evidence.py
.venv/bin/python -I scripts/build_evidence_zip.py
```

Dataset files are not redistributed. The NUAA licence forbids redistributing it.
Obtain each dataset from the source listed in `configs/experiment.json` and check
it against the pinned SHA-256 values. `scripts/run_all.py` aborts on any mismatch.
