"""Tests for tight single-object bounding box (ignoring red-plate shadows/shift)
and the lightweight Basic Website (4 ultrasonic sensors + visual bins + logs).
"""
from __future__ import annotations

import json
import queue
import sys
import tempfile
import unittest
import urllib.request
from pathlib import Path

import cv2
import numpy as np

CV_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = CV_ROOT / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from cv_config import PresenceConfig, SensorConfig
from ecoflow_bridge import ArduinoBridgeState
from presence import PresenceDetector, crop_detected_object
from serial_manager import SensorFilterBank
from web_dashboard import BasicDashboardStore, BasicWebDashboardServer


class TestTightObjectLocalization(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        ref_path = CV_ROOT / "data" / "empty_reference.jpg"
        cls.ref_bgr = cv2.imread(str(ref_path))
        assert cls.ref_bgr is not None, f"Missing {ref_path}"

    def test_bbox_locks_onto_object_not_whole_red_plate_under_shadow_and_shift(self) -> None:
        h, w = self.ref_bgr.shape[:2]
        det = PresenceDetector(PresenceConfig())
        det.set_baseline(self.ref_bgr)

        # Simulate slight bowl shift (4px) + dark shadow on left side of red plate
        M = np.float32([[1, 0, 4], [0, 1, 3]])
        shifted = cv2.warpAffine(self.ref_bgr, M, (w, h), borderMode=cv2.BORDER_REPLICATE)
        shadow_layer = shifted.copy()
        cv2.circle(shadow_layer, (165, 300), 55, (0, 0, 0), -1)
        scene = cv2.addWeighted(shifted, 0.78, shadow_layer, 0.22, 0)

        # Place a 90x90 blue plastic bottle cap/object on the right-center of the plate
        ox1, oy1, ox2, oy2 = 285, 225, 375, 315
        cv2.rectangle(scene, (ox1, oy1), (ox2, oy2), (200, 110, 30), -1)
        cv2.rectangle(scene, (ox1 + 15, oy1 + 20), (ox2 - 15, oy2 - 20), (240, 240, 240), -1)

        res = det.analyze(scene)
        self.assertTrue(res.is_present)
        self.assertIsNotNone(res.bbox_xyxy)
        bx1, by1, bx2, by2 = res.bbox_xyxy  # type: ignore[misc]

        # Must stay tightly around the object itself (NOT engulfing the shadow at x=110 or whole plate)
        box_area_ratio = ((bx2 - bx1) * (by2 - by1)) / float(w * h)
        self.assertLess(box_area_ratio, 0.08, f"Box too huge (plate included!): {res.bbox_xyxy}")
        self.assertGreater(bx1, 240, f"Box leaked left into red-plate shadow: {res.bbox_xyxy}")
        self.assertLess(bx2, 420, f"Box leaked right beyond object: {res.bbox_xyxy}")

        # Tight crop must stay square and focused on the object (not inflated to 180px full red plate)
        crop = crop_detected_object(scene, res.bbox_xyxy)
        self.assertEqual(crop.shape[0], crop.shape[1])
        self.assertLess(crop.shape[0], 130, f"Crop inflated with extra red plate: {crop.shape}")

        # Real object present -> must NOT be considered empty red plate
        self.assertFalse(det.is_plate_only_red_or_glare(scene))

    def test_shifted_empty_red_plate_is_detected_as_empty_red_bowl(self) -> None:
        h, w = self.ref_bgr.shape[:2]
        det = PresenceDetector(PresenceConfig())
        det.set_baseline(self.ref_bgr)

        # Simulate 8px servo backlash shift on an EMPTY red plate
        M = np.float32([[1, 0, 8], [0, 1, 6]])
        shifted_empty = cv2.warpAffine(self.ref_bgr, M, (w, h), borderMode=cv2.BORDER_REPLICATE)
        self.assertTrue(det.is_plate_only_red_or_glare(shifted_empty))


class TestBasicWebsiteAndFlow(unittest.TestCase):
    def test_id_then_sort_then_4_sensors_and_http_dashboard(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            log_file = Path(tmp) / "basic_web_logs.jsonl"
            store = BasicDashboardStore(log_file)
            sensor_filter = SensorFilterBank(SensorConfig(empty_cm=40.0, full_cm=5.0, filter_window=3))
            bridge = ArduinoBridgeState(
                backend=None,
                sensor_filter=sensor_filter,
                web_store=store,
            )

            # 1. User enters ANY ID on Arduino LCD/keypad
            bridge.handle_serial_line("USER,2026041")
            self.assertEqual(bridge.active_phone, "2026041")
            self.assertTrue(bridge.camera_enabled)

            # 2. AI classifies plastic (93%) and Arduino finishes throw -> Plastic basket +8%
            bridge.register_ai_send("plastic", 0.93)
            bridge.handle_serial_line("AI_DONE,B")

            # Even when sensor reports -1 or 0% (83.7cm > empty_cm), Plastic MUST keep +8%
            bridge.handle_serial_line("DIST,-1.0,83.7,-1.0,-1.0")
            snap_mid = store.build_snapshot({"active_phone": bridge.active_phone})
            mid_bins = {b["key"]: b for b in snap_mid["bins"]}
            self.assertEqual(mid_bins["plastic"]["fill_percent"], 8)
            self.assertEqual(mid_bins["plastic"]["item_count"], 1)

            # 2nd plastic item -> +8% again = 16%
            bridge.register_ai_send("plastic", 0.91)
            bridge.handle_serial_line("AI_DONE,B")
            snap_mid2 = store.build_snapshot({"active_phone": bridge.active_phone})
            self.assertEqual({b["key"]: b for b in snap_mid2["bins"]}["plastic"]["fill_percent"], 16)

            # 3. Arduino reports real higher ultrasonic fills (send twice so 3-sample median settles to 12.0cm -> 80%)
            bridge.handle_serial_line("DIST,22.5,12.0,33.0,-1.0")
            bridge.handle_serial_line("DIST,22.5,12.0,33.0,-1.0")

            # 4. Spin up live BasicWebDashboardServer and verify HTML + /api/state + POST endpoints
            action_q: queue.Queue = queue.Queue()
            srv = BasicWebDashboardServer(
                host="127.0.0.1",
                port=0,
                store=store,
                status_provider=lambda: {
                    "active_phone": bridge.active_phone,
                    "cv_state": "IDLE",
                    "status_message": "READY",
                    "serial_connected": True,
                    "serial_port": "COM5",
                    "firmware_mode": "v2",
                    "camera_ok": True,
                    "has_baseline": True,
                    "require_user_id": True,
                },
                action_queue=action_q,
            )
            port = srv.start()
            try:
                with urllib.request.urlopen(f"http://127.0.0.1:{port}/", timeout=2) as resp:
                    self.assertEqual(resp.status, 200)
                    html = resp.read().decode("utf-8")
                    self.assertIn("EcoFlow Smart Waste Monitor", html)
                    self.assertIn("bins-grid", html)
                    self.assertIn("logs-body", html)

                with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/state", timeout=2) as resp:
                    self.assertEqual(resp.status, 200)
                    state = json.loads(resp.read().decode("utf-8"))

                self.assertEqual(state["active_user_id"], "2026041")
                bins_by_key = {b["key"]: b for b in state["bins"]}
                self.assertEqual(bins_by_key["paper"]["fill_percent"], 50)
                self.assertEqual(bins_by_key["plastic"]["fill_percent"], 80)
                self.assertEqual(bins_by_key["metal"]["fill_percent"], 20)
                self.assertEqual(bins_by_key["other"]["fill_percent"], 0)
                self.assertEqual(bins_by_key["other"]["sensor_status"], "no_data")

                # Reset bins button resets item counters back to 0%
                req_rst = urllib.request.Request(f"http://127.0.0.1:{port}/api/reset-bins", method="POST")
                with urllib.request.urlopen(req_rst, timeout=2) as resp:
                    self.assertEqual(resp.status, 200)
                with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/state", timeout=2) as resp:
                    state_rst = json.loads(resp.read().decode("utf-8"))
                self.assertEqual({b["key"]: b for b in state_rst["bins"]}["plastic"]["item_count"], 0)

                cats = [entry["category"] for entry in state["logs"]]
                self.assertIn("id", cats)
                self.assertIn("sort", cats)
                self.assertIn("sensor", cats)

                # Poll sensors button enqueues poll_sensors action
                req_poll = urllib.request.Request(f"http://127.0.0.1:{port}/api/poll-sensors", method="POST")
                with urllib.request.urlopen(req_poll, timeout=2) as resp:
                    self.assertEqual(resp.status, 200)
                self.assertEqual(action_q.get_nowait()["action"], "poll_sensors")

                # Clear logs endpoint clears memory + file
                req_clr = urllib.request.Request(f"http://127.0.0.1:{port}/api/clear-logs", method="POST")
                with urllib.request.urlopen(req_clr, timeout=2) as resp:
                    self.assertEqual(resp.status, 200)
                with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/state", timeout=2) as resp:
                    state_after = json.loads(resp.read().decode("utf-8"))
                self.assertEqual(state_after["logs"], [])
            finally:
                srv.stop()


if __name__ == "__main__":
    unittest.main()
