"""Regression: login-mode liveness must construct a valid server challenge.

Before this fix, login mode requested one head movement while
ScreenReplayChallenge requires >= 2 (one left and one right turn), so every
login frame failed with ValueError('Invalid action counts').
No camera, database or real biometric data are used.
"""
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from ml_models import liveness_detector as ld
from ml_models.screen_replay_challenge import ScreenReplayChallenge


class StaticFaceDetector:
    def detect(self, _rgb):
        return np.array([[15, 15, 100, 100]], dtype=float), np.array([0.99])


class LoginModeChallengeTests(unittest.TestCase):
    def test_every_mode_builds_a_valid_challenge(self):
        for mode in ("login", "registration"):
            for _ in range(50):  # requirements are randomised
                state = ld.UserState()
                state.set_mode(mode)
                challenge = state.screen_challenge
                self.assertIsInstance(challenge, ScreenReplayChallenge)
                self.assertIn("turn_left", challenge.actions)
                self.assertIn("turn_right", challenge.actions)
                self.assertGreaterEqual(state.required_head_movements, 2)

    def test_login_requirements_stay_lighter_than_registration(self):
        login, reg = ld.UserState(), ld.UserState()
        login.set_mode("login")
        reg.set_mode("registration")
        self.assertLessEqual(login.required_blinks, 3)
        self.assertLessEqual(login.required_mouth_opens, 2)
        self.assertEqual(login.required_head_movements, reg.required_head_movements)

    def test_login_frame_is_processed_not_rejected(self):
        detector = ld.LivenessDetector(None)
        landmarks = {
            "left_eye": [(35, 35)] * 6,
            "right_eye": [(65, 35)] * 6,
            "nose_tip": [(50, 55)] * 5,
        }
        img = np.zeros((128, 128, 3), dtype=np.uint8)
        with (patch.object(ld, "MTCNN_MODEL", StaticFaceDetector()),
              patch.object(ld.face_recognition, "face_landmarks", return_value=[landmarks]),
              patch.object(ld, "get_eye_aspect_ratio", return_value=0.35),
              patch.object(ld, "get_ear", return_value=0.35),
              patch.object(ld, "get_mouth_aspect_ratio", return_value=0.15)):
            result = detector.process_frame_for_user(img, "login_regression", mode="login")
        self.assertTrue(result["success"], result.get("error"))
        self.assertFalse(result["liveness_passed"])
        self.assertEqual(
            result["sequential_state"]["screen_replay_challenge"]["status"], "active"
        )


if __name__ == "__main__":
    unittest.main()
