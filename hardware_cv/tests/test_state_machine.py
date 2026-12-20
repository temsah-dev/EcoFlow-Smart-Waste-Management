"""Unit tests for SorterStateMachine: full cycle, no double-sort, hand rejection,
uncertain handling, timeouts, ITEM_STUCK (C10), and operator overrides.
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

import numpy as np

SCRIPTS_DIR = Path(__file__).resolve().parents[1] / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from cv_config import StateMachineConfig
from presence import PresenceResult
from state_machine import (
    CVState,
    SorterStateMachine,
    aggregate_burst_predictions,
)


def make_pres(*, present: bool, empty: bool, motion: float = 0.002, diff: float = 0.12) -> PresenceResult:
    return PresenceResult(
        is_present=present,
        is_empty=empty,
        diff_ratio=diff if present else 0.004,
        max_contour_ratio=0.06 if present else 0.001,
        motion_ratio=motion,
        bbox_xyxy=(100, 100, 300, 300) if present else None,
        glare_ratio=0.03,
        roi_center_xy=(300, 300),
        roi_radius_px=200,
    )


class TestStateMachine(unittest.TestCase):
    def _make_sm(self, **overrides) -> SorterStateMachine:
        cfg = StateMachineConfig(
            settle_frames=3,
            wait_clear_frames=3,
            post_throw_settle_s=0.5,
            sort_timeout_s=5.0,
            stuck_timeout_s=3.0,
            confidence_threshold=0.70,
            min_vote_agreement=0.60,
            **overrides,
        )
        return SorterStateMachine(cfg, motion_max_ratio=0.015)

    def test_full_lifecycle_and_no_double_sort(self) -> None:
        sm = self._make_sm()
        t = 0.0

        # Empty plate -> stays IDLE, zero model calls
        for _ in range(10):
            d = sm.step(make_pres(present=False, empty=True), user_ready=True, now=t)
            self.assertEqual(d.kind, "none")
            self.assertEqual(sm.state, CVState.IDLE)
            t += 0.1
        self.assertEqual(sm.model_invocations, 0)

        # Place settled item -> OBJECT_DETECTED -> after 3 settled frames -> CLASSIFY
        d = sm.step(make_pres(present=True, empty=False, motion=0.003), user_ready=True, now=t)
        self.assertEqual(sm.state, CVState.OBJECT_DETECTED)
        self.assertEqual(d.kind, "none")
        for _ in range(2):
            t += 0.1
            d = sm.step(make_pres(present=True, empty=False, motion=0.003), user_ready=True, now=t)
            self.assertEqual(d.kind, "none")
        t += 0.1
        d = sm.step(make_pres(present=True, empty=False, motion=0.003), user_ready=True, now=t)
        self.assertEqual(d.kind, "run_classify")
        self.assertEqual(sm.state, CVState.CLASSIFY)
        self.assertEqual(sm.model_invocations, 1)

        # Classification returns plastic with 92% confidence -> SORT ('b')
        probs = [np.array([0.02, 0.02, 0.04, 0.92]) for _ in range(5)]
        dec = aggregate_burst_predictions(probs, ["metal", "other", "paper", "plastic"], 0.70, 0.60)
        d2 = sm.on_classification_complete(dec, now=t)
        self.assertEqual(d2.kind, "send_command")
        self.assertEqual(d2.serial_command, "b")
        self.assertEqual(d2.cv_class, "plastic")
        self.assertFalse(d2.is_rejected)
        self.assertEqual(sm.state, CVState.SORT)

        # Arduino reports AI_DONE -> WAIT_CLEAR
        t += 2.0
        sm.on_arduino_sort_done(now=t)
        self.assertEqual(sm.state, CVState.WAIT_CLEAR)

        # Even if item is still momentarily visible, it must NOT trigger a second classify!
        t += 0.6
        d_still = sm.step(make_pres(present=True, empty=False), user_ready=True, now=t)
        self.assertEqual(d_still.kind, "none")
        self.assertEqual(sm.model_invocations, 1)

        # 3 consecutive empty frames -> returns to IDLE
        for _ in range(3):
            t += 0.1
            sm.step(make_pres(present=False, empty=True), user_ready=True, now=t)
        self.assertEqual(sm.state, CVState.IDLE)
        self.assertEqual(sm.serial_commands_sent, 1)

    def test_hand_entering_and_leaving_triggers_nothing(self) -> None:
        sm = self._make_sm()
        t = 0.0
        # Hand enters and moves continuously (high motion)
        sm.step(make_pres(present=True, empty=False, motion=0.08), user_ready=True, now=t)
        self.assertEqual(sm.state, CVState.OBJECT_DETECTED)
        for _ in range(15):
            t += 0.1
            d = sm.step(make_pres(present=True, empty=False, motion=0.06), user_ready=True, now=t)
            self.assertEqual(d.kind, "none")
        # Hand leaves
        t += 0.1
        sm.step(make_pres(present=False, empty=True, motion=0.002), user_ready=True, now=t)
        self.assertEqual(sm.state, CVState.IDLE)
        self.assertEqual(sm.model_invocations, 0)
        self.assertEqual(sm.serial_commands_sent, 0)

    def test_low_confidence_routes_to_other_and_logs_rejected(self) -> None:
        sm = self._make_sm(uncertain_policy="route_other")
        probs = [np.array([0.40, 0.20, 0.20, 0.20]) for _ in range(5)]
        dec = aggregate_burst_predictions(probs, ["metal", "other", "paper", "plastic"], 0.70, 0.60)
        self.assertTrue(dec.is_uncertain)
        d = sm.on_classification_complete(dec, now=1.0)
        self.assertEqual(d.kind, "send_command")
        self.assertEqual(d.cv_class, "other")
        self.assertEqual(d.serial_command, "d")
        self.assertTrue(d.is_rejected)
        self.assertEqual(sm.uncertain_count, 1)

    def test_stuck_item_enters_item_stuck_without_auto_resort(self) -> None:
        sm = self._make_sm()
        d = sm.request_manual_sort("P", now=0.0)
        self.assertEqual(d.serial_command, "a")
        sm.on_arduino_sort_done(now=2.0)
        self.assertEqual(sm.state, CVState.WAIT_CLEAR)

        # Item remains stuck past post_throw_settle_s (0.5s) + stuck_timeout_s (3.0s)
        t = 2.6
        for _ in range(40):
            t += 0.2
            d_loop = sm.step(make_pres(present=True, empty=False), user_ready=True, now=t)
            self.assertEqual(d_loop.kind, "none")
        self.assertEqual(sm.state, CVState.ITEM_STUCK)
        self.assertTrue(sm.is_stuck)
        self.assertEqual(sm.serial_commands_sent, 1)  # No auto re-sort!

        # Operator presses H -> resets cleanly to IDLE
        sm.request_home_reset(now=t + 0.1)
        self.assertEqual(sm.state, CVState.IDLE)

    def test_operator_overrides_log_manual_override_source(self) -> None:
        sm = self._make_sm()
        # S = force sort
        d_s = sm.request_force_sort(now=1.0)
        self.assertEqual(d_s.kind, "run_classify")
        self.assertEqual(d_s.source, "manual_override")
        self.assertEqual(d_s.override_key, "S")

        # P/M/L/O = direct manual sorts
        for key, expected_cmd, expected_cls in [
            ("P", "a", "paper"),
            ("L", "b", "plastic"),
            ("M", "c", "metal"),
            ("O", "d", "other"),
        ]:
            d = sm.request_manual_sort(key, now=2.0)
            self.assertEqual(d.serial_command, expected_cmd)
            self.assertEqual(d.cv_class, expected_cls)
            self.assertEqual(d.source, "manual_override")
            self.assertEqual(d.override_key, key)

    def test_h_reset_with_item_still_on_plate_waits_for_remove_never_resorts(self) -> None:
        sm = self._make_sm()
        # Operator presses H while item is still sitting on the plate
        sm.request_home_reset(plate_is_empty=False, now=1.0)
        self.assertEqual(sm.state, CVState.WAIT_REMOVE)
        self.assertIn("REMOVE ITEM", sm.last_status_message)

        # Item stays on plate for 20 frames -> MUST NOT classify or sort!
        t = 1.1
        for _ in range(20):
            d = sm.step(make_pres(present=True, empty=False, motion=0.002), user_ready=True, now=t)
            self.assertEqual(d.kind, "none")
            self.assertEqual(sm.state, CVState.WAIT_REMOVE)
            t += 0.1
        self.assertEqual(sm.model_invocations, 0)
        self.assertEqual(sm.serial_commands_sent, 0)

        # Item is removed for wait_clear_frames (3) -> resumes IDLE cleanly
        for _ in range(3):
            t += 0.1
            sm.step(make_pres(present=False, empty=True, motion=0.001), user_ready=True, now=t)
        self.assertEqual(sm.state, CVState.IDLE)


if __name__ == "__main__":
    unittest.main()
