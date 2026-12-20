"""Phase 2 tests: sensor validity/blind-zone, alert thresholds, idempotent atomic points,
daily cap & cooldown, device token auth, simulator DEMO isolation, and 3-client SSE.
"""
from __future__ import annotations

import json
import threading
from datetime import timedelta

from django.test import Client, TestCase, TransactionTestCase, override_settings
from django.utils import timezone

from accounts.models import User
from bins.models import Bin
from hardware.models import Alert, DeviceHealth, SensorReading, SystemSettings
from hardware.services import (
    build_health_payload,
    build_live_snapshot,
    distance_to_fill_percent,
    evaluate_bin_online_status,
    process_and_store_sensor_reading,
)
from hardware.sim_runner import run_simulator_tick
from waste.models import RecyclingSession, WasteTransaction
from waste.services import record_waste_event


class SensorAndAlertTests(TestCase):
    def setUp(self):
        self.bin = Bin.objects.create(
            name="Test Bin 1",
            device_id="test-bin-01",
            location="Lab",
            warning_threshold=70,
            critical_threshold=90,
        )

    def test_distance_to_fill_invalid_returns_none_never_zero(self):
        self.assertIsNone(distance_to_fill_percent(-1.0))
        self.assertIsNone(distance_to_fill_percent(0.0))
        self.assertIsNone(distance_to_fill_percent(1.5))
        self.assertIsNone(distance_to_fill_percent(500.0))
        self.assertIsNone(distance_to_fill_percent(None))
        self.assertEqual(distance_to_fill_percent(40.0, 40.0, 5.0), 0)
        self.assertEqual(distance_to_fill_percent(22.5, 40.0, 5.0), 50)
        self.assertEqual(distance_to_fill_percent(5.0, 40.0, 5.0), 100)

    def test_invalid_sensor_stored_as_no_data_and_blind_zone_detected(self):
        r1 = process_and_store_sensor_reading(
            self.bin,
            raw_distances_cm={"paper": -1.0, "plastic": 12.0, "metal": 7.0, "other": None},
        )
        self.assertIsNone(r1.paper_fill)
        self.assertEqual(r1.paper_status, "no_data")
        self.assertEqual(r1.plastic_fill, 80)
        self.assertGreaterEqual(r1.metal_fill, 90)
        self.assertIsNone(r1.other_fill)
        self.assertEqual(r1.other_status, "no_data")

        # Warning alert for plastic (80% >= 70%), critical alert for metal (>= 90%)
        self.assertTrue(Alert.objects.filter(bin=self.bin, compartment="plastic", alert_type="warning", is_resolved=False).exists())
        self.assertTrue(Alert.objects.filter(bin=self.bin, compartment="metal", alert_type="critical", is_resolved=False).exists())

        # Now metal returns invalid reading after being >=85% -> blind zone alert!
        r2 = process_and_store_sensor_reading(
            self.bin,
            raw_distances_cm={"paper": 30.0, "plastic": 30.0, "metal": -1.0, "other": 30.0},
        )
        self.assertIsNone(r2.metal_fill)
        self.assertEqual(r2.metal_status, "possibly_full_blind_zone")
        self.assertTrue(Alert.objects.filter(bin=self.bin, compartment="metal", alert_type="blind_zone", is_resolved=False).exists())
        # Plastic dropped to 29% -> previous warning resolved
        self.assertFalse(Alert.objects.filter(bin=self.bin, compartment="plastic", alert_type="warning", is_resolved=False).exists())

    def test_legacy_firmware_heartbeat_shows_online_gracefully(self):
        health = DeviceHealth.objects.create(
            bin=self.bin,
            firmware_mode="legacy",
            firmware_note="updates after each throw",
            last_heartbeat_at=timezone.now(),
        )
        is_online, age, note = evaluate_bin_online_status(self.bin, health, stale_s=60)
        self.assertTrue(is_online)
        self.assertEqual(note, "updates after each throw")


class AtomicPointsAndSecurityTests(TestCase):
    def setUp(self):
        self.bin = Bin.objects.create(name="Bin A", device_id="bin-a", location="Hall")
        self.user = User.objects.create_user(phone_number="01012345678", password="Password123!", username="01012345678")
        self.session = RecyclingSession.objects.create(user=self.user, bin=self.bin, status="active")
        cfg = SystemSettings.load()
        cfg.daily_points_cap = 25
        cfg.points_cooldown_seconds = 0
        cfg.save()

    def test_idempotency_prevents_double_points_and_enforces_daily_cap(self):
        # First award: metal (+15 pts)
        o1 = record_waste_event(
            bin_obj=self.bin,
            material="metal",
            confidence=0.95,
            user=self.user,
            session=self.session,
            idempotency_key="evt-unique-001",
        )
        self.assertTrue(o1.created)
        self.assertEqual(o1.points_added, 15)
        self.assertEqual(o1.total_points, 15)

        # Replay exact same idempotency_key -> ignored, 0 points added!
        o1_dup = record_waste_event(
            bin_obj=self.bin,
            material="metal",
            confidence=0.95,
            user=self.user,
            session=self.session,
            idempotency_key="evt-unique-001",
        )
        self.assertFalse(o1_dup.created)
        self.assertEqual(o1_dup.points_added, 0)
        self.assertEqual(o1_dup.total_points, 15)

        # Rejected / uncertain item -> 0 points
        o_rej = record_waste_event(
            bin_obj=self.bin,
            material="other",
            confidence=0.45,
            user=self.user,
            session=self.session,
            is_rejected=True,
            idempotency_key="evt-rej-002",
        )
        self.assertEqual(o_rej.points_added, 0)

        # Second metal (+15) gets clamped to remaining daily cap (25 - 15 = 10)
        o2 = record_waste_event(
            bin_obj=self.bin,
            material="metal",
            confidence=0.92,
            user=self.user,
            session=self.session,
            idempotency_key="evt-cap-003",
        )
        self.assertEqual(o2.points_added, 10)
        self.assertEqual(o2.total_points, 25)

        # Third award -> daily cap reached -> 0 pts
        o3 = record_waste_event(
            bin_obj=self.bin,
            material="plastic",
            confidence=0.90,
            user=self.user,
            session=self.session,
            idempotency_key="evt-cap-004",
        )
        self.assertEqual(o3.points_added, 0)
        self.assertEqual(o3.total_points, 25)

    def test_cooldown_blocks_rapid_points(self):
        cfg = SystemSettings.load()
        cfg.points_cooldown_seconds = 30
        cfg.daily_points_cap = 200
        cfg.save()

        o1 = record_waste_event(bin_obj=self.bin, material="plastic", confidence=0.9, user=self.user, session=self.session)
        self.assertEqual(o1.points_added, 10)
        o2 = record_waste_event(bin_obj=self.bin, material="plastic", confidence=0.9, user=self.user, session=self.session)
        self.assertEqual(o2.points_added, 0)
        self.assertIn("cooldown", o2.reason)

    @override_settings(ECOFLOW_REQUIRE_DEVICE_TOKEN=True, ECOFLOW_DEVICE_TOKEN="top-secret-token")
    def test_device_token_enforced_on_hardware_api(self):
        c = Client()
        resp = c.post(
            "/api/hardware/sensors/",
            data=json.dumps({"device_id": "bin-a", "paper_fill": 40}),
            content_type="application/json",
        )
        self.assertEqual(resp.status_code, 401)

        resp_ok = c.post(
            "/api/hardware/sensors/",
            data=json.dumps({"device_id": "bin-a", "paper_fill": 40, "plastic_fill": 50, "metal_fill": 60, "other_fill": 20}),
            content_type="application/json",
            HTTP_X_DEVICE_TOKEN="top-secret-token",
        )
        self.assertEqual(resp_ok.status_code, 201)

    def test_simulator_creates_demo_badged_data_only(self):
        run_simulator_tick()
        snap = build_live_snapshot(include_demo=True)
        demo_bins = [b for b in snap["bins"] if b["is_demo"]]
        self.assertTrue(len(demo_bins) >= 1)
        self.assertTrue(all(b["data_badge"] == "DEMO DATA" for b in demo_bins))
        self.assertTrue(WasteTransaction.objects.filter(is_demo=True, source="simulator").exists())

class SSEConcurrencyTests(TransactionTestCase):
    def test_sse_stream_serves_three_concurrent_clients(self):
        Bin.objects.create(name="SSE Bin", device_id="sse-bin-1", location="Hall")
        results: list[tuple[int, str]] = []
        errors: list[Exception] = []

        def fetch():
            try:
                c = Client()
                resp = c.get("/api/hardware/stream/?max_events=1")
                body = b"".join(resp.streaming_content).decode("utf-8")
                results.append((resp.status_code, body))
            except Exception as exc:
                errors.append(exc)

        threads = [threading.Thread(target=fetch) for _ in range(3)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=10)

        self.assertEqual(errors, [])
        self.assertEqual(len(results), 3)
        for code, body in results:
            self.assertEqual(code, 200)
            self.assertIn("retry: 3000", body)
            self.assertIn("event: state", body)
            self.assertIn('"bins"', body)
