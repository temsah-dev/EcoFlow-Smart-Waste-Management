"""Unit tests for empty-plate presence detection, AWB/glare/ROI immunity, motion gate, and safe drift."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

import cv2
import numpy as np

CV_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = CV_ROOT / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from cv_config import CVConfig, PresenceConfig
from eval_offline import (
    generate_synthetic_empty_stress_frames,
    legacy_analyze_foreground,
    run_empty_benchmark_on_frames,
    run_synthetic_sensitivity_check,
)
from presence import PresenceDetector


class TestPresenceDetector(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        ref_path = CV_ROOT / "data" / "empty_reference.jpg"
        cls.ref_bgr = cv2.imread(str(ref_path))
        assert cls.ref_bgr is not None, f"Missing {ref_path}"

    def test_identical_empty_plate_is_empty(self) -> None:
        det = PresenceDetector(PresenceConfig())
        det.set_baseline(self.ref_bgr)
        res = det.analyze(self.ref_bgr.copy())
        self.assertFalse(res.is_present)
        self.assertTrue(res.is_empty)
        self.assertLess(res.diff_ratio, 0.005)

    def test_empty_plate_with_awb_exposure_drift_and_outside_wire_jitter_has_zero_false_triggers(self) -> None:
        stress_frames = generate_synthetic_empty_stress_frames(self.ref_bgr, count=120, seed=7)
        cfg = CVConfig()
        bench = run_empty_benchmark_on_frames(self.ref_bgr, stress_frames, cfg, fps_assumed=10.0)
        # Legacy algorithm false-triggers heavily under AWB drift + unmasked wires
        self.assertGreater(bench["before_legacy"]["false_triggers"], 0)
        # New hardened detector + state machine has ZERO false triggers
        self.assertEqual(bench["after_hardened"]["model_invocations"], 0)
        self.assertEqual(bench["after_hardened"]["serial_commands_sent"], 0)

    def test_real_object_inside_plate_roi_is_detected(self) -> None:
        det = PresenceDetector(PresenceConfig())
        det.set_baseline(self.ref_bgr)
        with_obj = self.ref_bgr.copy()
        h, w = with_obj.shape[:2]
        # Place a realistic dark/blue bottle-sized object inside the circular plate ROI
        cx, cy = int(0.46 * w), int(0.55 * h)
        cv2.rectangle(with_obj, (cx - 55, cy - 45), (cx + 55, cy + 45), (180, 90, 20), -1)
        res = det.analyze(with_obj)
        self.assertTrue(res.is_present)
        self.assertFalse(res.is_empty)
        self.assertIsNotNone(res.bbox_xyxy)

    def test_motion_outside_circular_roi_is_ignored(self) -> None:
        det = PresenceDetector(PresenceConfig())
        det.set_baseline(self.ref_bgr)
        changed_top = self.ref_bgr.copy()
        # Paint a giant bright green block in the top 60px wire area outside the circular plate
        changed_top[0:55, :] = (0, 255, 0)
        res = det.analyze(changed_top)
        self.assertFalse(res.is_present)
        self.assertTrue(res.is_empty)

    def test_hand_moving_across_plate_reports_high_motion(self) -> None:
        det = PresenceDetector(PresenceConfig())
        det.set_baseline(self.ref_bgr)
        h, w = self.ref_bgr.shape[:2]
        f1 = self.ref_bgr.copy()
        f2 = self.ref_bgr.copy()
        cv2.rectangle(f1, (int(0.28 * w), int(0.45 * h)), (int(0.45 * w), int(0.75 * h)), (80, 110, 150), -1)
        cv2.rectangle(f2, (int(0.48 * w), int(0.45 * h)), (int(0.65 * w), int(0.75 * h)), (80, 110, 150), -1)
        det.analyze(f1)
        r2 = det.analyze(f2)
        self.assertGreater(r2.motion_ratio, det.cfg.motion_max_ratio)

    def test_safe_drift_adaptation_never_absorbs_object(self) -> None:
        cfg = PresenceConfig(drift_empty_seconds=2.0, drift_interval_seconds=1.0)
        det = PresenceDetector(cfg)
        det.set_baseline(self.ref_bgr)

        # Place an object and call maybe_adapt_baseline over 100s -> must NEVER adapt
        with_obj = self.ref_bgr.copy()
        h, w = with_obj.shape[:2]
        cv2.circle(with_obj, (int(0.46 * w), int(0.60 * h)), 60, (30, 160, 40), -1)
        det.analyze(with_obj)
        for sec in range(0, 100, 2):
            res = det.analyze(with_obj)
            adapted = det.maybe_adapt_baseline(with_obj, res, state_is_idle=True, now=float(sec))
            self.assertFalse(adapted)
        self.assertEqual(det.drift_updates_count, 0)

        # Now empty plate in IDLE for > drift_empty_seconds -> adapts safely
        det.analyze(self.ref_bgr)
        adapted_any = False
        for sec in range(200, 210):
            res = det.analyze(self.ref_bgr)
            if det.maybe_adapt_baseline(self.ref_bgr, res, state_is_idle=True, now=float(sec)):
                adapted_any = True
        self.assertTrue(adapted_any)

    def test_sensitivity_white_paper_can_cap_and_dark_object_have_zero_misses(self) -> None:
        cfg = CVConfig()
        report = run_synthetic_sensitivity_check(self.ref_bgr, cfg)
        self.assertEqual(report["misses"], 0, f"Unexpected misses: {report['scenarios']}")
        self.assertTrue(report["scenarios"]["white_paper_off_glare"]["detected"])
        self.assertTrue(report["scenarios"]["white_paper_over_glare"]["detected"])
        self.assertTrue(report["scenarios"]["silver_can_disc"]["detected"])
        self.assertTrue(report["scenarios"]["small_transparent_bottle_cap"]["detected"])
        self.assertTrue(report["scenarios"]["small_dark_object"]["detected"])
        self.assertIsNotNone(report["min_detectable_object"]["diameter_px"])
        self.assertLessEqual(report["min_detectable_object"]["diameter_px"], 60)


if __name__ == "__main__":
    unittest.main()
