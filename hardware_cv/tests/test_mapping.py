"""Unit tests for canonical class -> serial byte -> servo angles mapping (C5)."""
from __future__ import annotations

import re
import sys
import unittest
from pathlib import Path

SCRIPTS_DIR = Path(__file__).resolve().parents[1] / "scripts"
ARDUINO_V2 = Path(__file__).resolve().parents[1] / "arduino" / "waste_sorter_session_v2" / "waste_sorter_session_v2.ino"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from cv_mapping import (
    ACTION_KEY_TO_CLASS,
    CLASS_TO_COMMAND,
    CLASS_TO_SERVO_ANGLES,
    COMMAND_TO_CLASS,
    CV_TO_BACKEND_MATERIAL,
    KEY_TO_BACKEND_MATERIAL,
    MANUAL_HOTKEY_TO_CLASS,
    MODEL_CLASS_ORDER,
    validate_model_classes,
)


class TestCanonicalMapping(unittest.TestCase):
    def test_model_class_order(self) -> None:
        self.assertEqual(MODEL_CLASS_ORDER, ("metal", "other", "paper", "plastic"))
        self.assertEqual(validate_model_classes(["Metal", "Other", "Paper", "Plastic"]), list(MODEL_CLASS_ORDER))

    def test_class_to_serial_byte_and_servos(self) -> None:
        expected = {
            "paper": ("a", "A", "paper", (0, 0)),
            "plastic": ("b", "B", "plastic", (90, 180)),
            "metal": ("c", "C", "metal", (0, 180)),
            "other": ("d", "D", "other", (90, 0)),
        }
        for cls_name, (cmd, key, mat, angles) in expected.items():
            self.assertEqual(CLASS_TO_COMMAND[cls_name], cmd)
            self.assertEqual(COMMAND_TO_CLASS[cmd], cls_name)
            self.assertEqual(ACTION_KEY_TO_CLASS[key], cls_name)
            self.assertEqual(CV_TO_BACKEND_MATERIAL[cls_name], mat)
            self.assertEqual(KEY_TO_BACKEND_MATERIAL[key], mat)
            self.assertEqual(CLASS_TO_SERVO_ANGLES[cls_name], angles)

    def test_manual_hotkeys_cover_all_classes(self) -> None:
        self.assertEqual(
            MANUAL_HOTKEY_TO_CLASS,
            {"P": "paper", "M": "metal", "L": "plastic", "O": "other"},
        )

    def test_mapping_matches_arduino_v2_sketch(self) -> None:
        sketch = ARDUINO_V2.read_text(encoding="utf-8")
        # Verify void a()/b()/c()/d() servo angle calls in firmware match CLASS_TO_SERVO_ANGLES
        for cls_name, cmd in CLASS_TO_COMMAND.items():
            b_deg, t_deg = CLASS_TO_SERVO_ANGLES[cls_name]
            pattern = rf"void\s+{cmd}\(\)\s*\{{\s*runCombo\(\s*{b_deg}\s*,\s*{t_deg}\s*\);\s*\}}"
            self.assertRegex(sketch, pattern, f"Servo combo mismatch in v2 sketch for {cls_name}/{cmd}")


if __name__ == "__main__":
    unittest.main()
