"""动作状态机与几何计算单元测试（无需摄像头或 MediaPipe 模型）。"""

import math
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from pose_engine import (  # noqa: E402
    L_ANKLE, L_ELBOW, L_HIP, L_KNEE, L_SHOULDER, L_WRIST,
    R_ANKLE, R_ELBOW, R_HIP, R_KNEE, R_SHOULDER, R_WRIST,
    EXERCISES, angle_at, create_analyzer, synthesize_pose,
)


def base_pose():
    pts = [(0.0, 0.0)] * 33
    pts[L_SHOULDER], pts[R_SHOULDER] = (0.42, 0.30), (0.58, 0.30)
    pts[L_ELBOW], pts[R_ELBOW] = (0.36, 0.45), (0.64, 0.45)
    pts[L_WRIST], pts[R_WRIST] = (0.32, 0.58), (0.68, 0.58)
    pts[L_HIP], pts[R_HIP] = (0.44, 0.56), (0.56, 0.56)
    pts[L_KNEE], pts[R_KNEE] = (0.44, 0.74), (0.56, 0.74)
    pts[L_ANKLE], pts[R_ANKLE] = (0.44, 0.92), (0.56, 0.92)
    return pts


def with_updates(**updates):
    pts = base_pose()
    for idx, xy in updates.items():
        pts[globals()[idx]] = xy
    return pts


class TestGeometry(unittest.TestCase):
    def test_right_angle(self):
        self.assertAlmostEqual(angle_at((0, 0), (0, 1), (1, 1)), 90.0, places=4)

    def test_straight_angle(self):
        self.assertAlmostEqual(angle_at((0, 0), (0, 1), (0, 2)), 180.0, places=4)

    def test_degenerate_angle(self):
        self.assertEqual(angle_at((0, 0), (0, 0), (1, 1)), 0.0)

    def test_synthetic_pose_reaches_expected_cycle(self):
        poses = [synthesize_pose(i * 0.6, "squat") for i in range(12)]
        angles = [angle_at(p[L_HIP], p[L_KNEE], p[L_ANKLE], 1.6) for p in poses]
        self.assertGreater(max(angles), 155)
        self.assertLess(min(angles), 112)


class TestSquat(unittest.TestCase):
    def test_counts_one_rep_for_down_and_up(self):
        a = create_analyzer("squat")
        up = base_pose()
        down = with_updates(
            L_HIP=(0.44, 0.72), R_HIP=(0.56, 0.72),
            L_KNEE=(0.40, 0.74), R_KNEE=(0.60, 0.74),
            L_SHOULDER=(0.42, 0.48), R_SHOULDER=(0.58, 0.48),
        )
        m1 = a.analyze(up, 0.1)
        self.assertEqual(m1.phase, "up")
        m2 = a.analyze(down, 0.5)
        self.assertEqual(m2.phase, "down")
        self.assertEqual(m2.reps, 0)
        m3 = a.analyze(up, 0.5)
        self.assertEqual(m3.reps, 1)
        self.assertEqual(m3.good_reps, 1)
        self.assertGreaterEqual(m3.form_score, 70)

    def test_missing_landmarks_reports_no_person(self):
        a = create_analyzer("squat")
        m = a.analyze([(0, 0)] * 33, 0.1)
        self.assertFalse(m.has_person)
        self.assertEqual(m.reps, 0)


class TestPushup(unittest.TestCase):
    def test_counts_one_rep(self):
        a = create_analyzer("pushup")
        up = with_updates(
            L_SHOULDER=(0.42, 0.34), R_SHOULDER=(0.58, 0.34),
            L_ELBOW=(0.36, 0.52), R_ELBOW=(0.64, 0.52),
            L_WRIST=(0.36, 0.72), R_WRIST=(0.64, 0.72),
            L_HIP=(0.44, 0.46), R_HIP=(0.56, 0.46),
            L_ANKLE=(0.44, 0.80), R_ANKLE=(0.56, 0.80),
        )
        down = with_updates(
            L_SHOULDER=(0.42, 0.34), R_SHOULDER=(0.58, 0.34),
            L_ELBOW=(0.28, 0.40), R_ELBOW=(0.72, 0.40),
            L_WRIST=(0.36, 0.72), R_WRIST=(0.64, 0.72),
            L_HIP=(0.44, 0.46), R_HIP=(0.56, 0.46),
            L_ANKLE=(0.44, 0.80), R_ANKLE=(0.56, 0.80),
        )
        a.analyze(up, 0.1)
        a.analyze(down, 0.5)
        m = a.analyze(up, 0.5)
        self.assertEqual(m.reps, 1)
        self.assertGreaterEqual(m.form_score, 70)


class TestJumpingJack(unittest.TestCase):
    def test_counts_one_rep(self):
        a = create_analyzer("jumping_jack")
        closed = base_pose()
        opened = with_updates(
            L_WRIST=(0.30, 0.12), R_WRIST=(0.70, 0.12),
            L_ANKLE=(0.30, 0.92), R_ANKLE=(0.70, 0.92),
        )
        a.analyze(closed, 0.1)
        m_open = a.analyze(opened, 0.3)
        self.assertEqual(m_open.phase, "open")
        m_close = a.analyze(closed, 0.3)
        self.assertEqual(m_close.reps, 1)


class TestPlank(unittest.TestCase):
    def test_holds_and_resets_on_sag(self):
        a = create_analyzer("plank")
        good = with_updates(
            L_SHOULDER=(0.42, 0.30), R_SHOULDER=(0.58, 0.30),
            L_HIP=(0.44, 0.55), R_HIP=(0.56, 0.55),
            L_ANKLE=(0.44, 0.80), R_ANKLE=(0.56, 0.80),
        )
        sag = with_updates(
            L_SHOULDER=(0.42, 0.30), R_SHOULDER=(0.58, 0.30),
            L_HIP=(0.44, 0.66), R_HIP=(0.56, 0.66),
            L_ANKLE=(0.44, 0.80), R_ANKLE=(0.56, 0.80),
        )
        a.analyze(good, 0.5)
        m = a.analyze(good, 0.5)
        self.assertAlmostEqual(m.hold_seconds, 1.0)
        self.assertEqual(m.phase, "holding")
        a.analyze(sag, 1.0)
        m2 = a.analyze(sag, 1.0)
        self.assertIn("臀部下沉", " ".join(m2.cues))
        self.assertEqual(m2.hold_seconds, 0.0)


class TestRegistry(unittest.TestCase):
    def test_all_configs_have_analyzers(self):
        for key, cfg in EXERCISES.items():
            analyzer = create_analyzer(key)
            self.assertEqual(analyzer.config.name, cfg.name)

    def test_unknown_exercise_raises(self):
        with self.assertRaises(ValueError):
            create_analyzer("unknown")


if __name__ == "__main__":
    unittest.main()
