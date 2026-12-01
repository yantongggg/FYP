"""Dependency-free regression for the login-mode liveness defect (CI-safe).

The full test (test_login_mode_challenge.py) imports the liveness detector,
which needs numpy, OpenCV, dlib and torch.  This test needs only the standard
library: it reads the per-mode requirement constants from
ml_models/liveness_detector.py with `ast` and checks that every mode, including
the randomised ranges, builds a valid ScreenReplayChallenge (pure Python).
Before the fix, login mode set required_head_movements = 1, which the
challenge rejects with ValueError('Invalid action counts').
"""
import ast
import random
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from ml_models.screen_replay_challenge import ScreenReplayChallenge  # noqa: E402  (stdlib-only module)


def _set_mode_assignments():
    tree = ast.parse((ROOT / "ml_models" / "liveness_detector.py").read_text())
    fn = next(n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef) and n.name == "set_mode")
    modes = {}
    for node in ast.walk(fn):
        if isinstance(node, ast.If) and isinstance(node.test, ast.Compare) and \
                isinstance(node.test.comparators[0], ast.Constant) and node.test.comparators[0].value == "login":
            for branch, body in (("login", node.body), ("registration", node.orelse)):
                vals = modes.setdefault(branch, {})
                for st in body:
                    if isinstance(st, ast.Assign) and isinstance(st.targets[0], ast.Attribute) \
                            and isinstance(st.value, ast.Constant):
                        vals[st.targets[0].attr] = st.value.value
                    if isinstance(st, ast.Assign) and isinstance(st.targets[0], ast.Attribute) \
                            and isinstance(st.value, ast.Call) and getattr(st.value.func, "attr", "") == "randint":
                        args = st.value.args
                        if all(isinstance(a, ast.Constant) for a in args):
                            vals[st.targets[0].attr + "_range"] = (args[0].value, args[1].value)
    return modes


class LoginModeRequirementsStaticTests(unittest.TestCase):
    def test_fixed_requirements_build_a_valid_challenge_in_every_mode(self):
        modes = _set_mode_assignments()
        self.assertIn("login", modes)
        for mode, v in modes.items():
            if not {"required_blinks", "required_mouth_opens", "required_head_movements"} <= set(v):
                continue
            ScreenReplayChallenge(blinks=v["required_blinks"], mouth=v["required_mouth_opens"],
                                  head=v["required_head_movements"])
            self.assertGreaterEqual(v["required_head_movements"], 2, mode)

    def test_login_head_movements_is_at_least_two(self):
        self.assertGreaterEqual(_set_mode_assignments()["login"]["required_head_movements"], 2)

    def test_randomised_login_ranges_stay_valid(self):
        login = _set_mode_assignments()["login"]
        head = login["required_head_movements"]
        rng = random.Random(0)
        b_lo, b_hi = 2, 3
        m_lo, m_hi = 1, 2
        src = (ROOT / "ml_models" / "liveness_detector.py").read_text()
        self.assertIn("random.randint(2, 3)", src)      # login blinks range used by set_mode
        self.assertIn("random.randint(1, 2)", src)      # login mouth range used by set_mode
        for _ in range(200):
            ScreenReplayChallenge(blinks=rng.randint(b_lo, b_hi), mouth=rng.randint(m_lo, m_hi), head=head)


if __name__ == "__main__":
    unittest.main()
