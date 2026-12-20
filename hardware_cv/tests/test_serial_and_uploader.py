"""Unit tests for SerialManager (firmware v2/legacy auto-detect, IDLE-only polling,
valid-only sensor filter & blind-zone C6), ReliableBackendClient (spool + idempotency C14),
and OperatorControlServer (loopback + token auth C9).
"""
from __future__ import annotations

import json
import queue
import sys
import tempfile
import unittest
import urllib.error
import urllib.request
from pathlib import Path

SCRIPTS_DIR = Path(__file__).resolve().parents[1] / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from cv_config import BackendConfig, SensorConfig, SerialConfig
from operator_server import OperatorControlServer
from reliable_uploader import ReliableBackendClient
from serial_manager import SensorFilterBank, SerialManager, parse_dist_line


class FakeSerialPort:
    def __init__(self, respond_to_r: bool = True) -> None:
        self.respond_to_r = respond_to_r
        self.written: list[bytes] = []
        self._rx: list[bytes] = []
        self.closed = False

    @property
    def in_waiting(self) -> int:
        return sum(len(x) for x in self._rx)

    def write(self, data: bytes) -> int:
        self.written.append(data)
        if data == b"r" and self.respond_to_r:
            self._rx.append(b"DIST,22.5,12.0,33.0,19.0\r\n")
        return len(data)

    def flush(self) -> None:
        pass

    def readline(self) -> bytes:
        return self._rx.pop(0) if self._rx else b""

    def close(self) -> None:
        self.closed = True


class TestSerialAndFirmwareDetection(unittest.TestCase):
    def test_default_polling_off_stays_legacy_without_sending_r(self) -> None:
        fake = FakeSerialPort(respond_to_r=True)
        mgr = SerialManager(
            SerialConfig(port="COM99"),  # sensor_poll_enabled defaults to False (A4)
            serial_factory=lambda *a, **kw: fake,
            port_detector=lambda p: ("COM99", "test"),
            boot_wait_s=0.0,
        )
        self.assertTrue(mgr.connect(now=0.0))
        self.assertIsNone(mgr.tick_firmware_and_polling(is_idle=True, now=1.0))
        self.assertEqual(mgr.firmware_mode, "legacy")
        self.assertEqual(mgr.firmware_note, "updates after each throw")
        self.assertEqual(fake.written, [])

    def test_auto_detects_firmware_v2_and_polls_only_in_idle(self) -> None:
        fake = FakeSerialPort(respond_to_r=True)
        mgr = SerialManager(
            SerialConfig(
                port="COM99",
                sensor_poll_enabled=True,
                firmware_probe_timeout_s=2.0,
                sensor_poll_interval_s=15.0,
            ),
            serial_factory=lambda *a, **kw: fake,
            port_detector=lambda p: ("COM99", "test"),
            boot_wait_s=0.0,
        )
        self.assertTrue(mgr.connect(now=0.0))

        # Not IDLE -> must NOT send probe yet
        self.assertIsNone(mgr.tick_firmware_and_polling(is_idle=False, now=1.0))
        self.assertEqual(fake.written, [])

        # In IDLE -> sends 'r' probe once
        self.assertEqual(mgr.tick_firmware_and_polling(is_idle=True, now=2.0), "probe_sent")
        self.assertEqual(fake.written, [b"r"])
        self.assertEqual(mgr.firmware_mode, "probing")

        # Read DIST reply -> firmware_mode becomes v2
        lines = mgr.read_lines(now=2.1)
        self.assertEqual(lines, ["DIST,22.5,12.0,33.0,19.0"])
        self.assertEqual(mgr.firmware_mode, "v2")

        # 16s later, NOT IDLE -> must NOT poll during a sort
        self.assertIsNone(mgr.tick_firmware_and_polling(is_idle=False, now=18.0))
        self.assertEqual(len(fake.written), 1)

        # Back in IDLE -> polls once
        self.assertEqual(mgr.tick_firmware_and_polling(is_idle=True, now=18.5), "poll_sent")
        self.assertEqual(len(fake.written), 2)

    def test_auto_detects_legacy_firmware_and_stops_polling(self) -> None:
        fake = FakeSerialPort(respond_to_r=False)
        mgr = SerialManager(
            SerialConfig(
                port="COM99",
                sensor_poll_enabled=True,
                firmware_probe_timeout_s=2.0,
                sensor_poll_interval_s=15.0,
            ),
            serial_factory=lambda *a, **kw: fake,
            port_detector=lambda p: ("COM99", "test"),
            boot_wait_s=0.0,
        )
        self.assertTrue(mgr.connect(now=0.0))
        self.assertEqual(mgr.tick_firmware_and_polling(is_idle=True, now=1.0), "probe_sent")
        # 2.1s later with no DIST -> legacy
        self.assertEqual(mgr.tick_firmware_and_polling(is_idle=True, now=3.1), "detected_legacy")
        self.assertEqual(mgr.firmware_mode, "legacy")
        self.assertEqual(mgr.firmware_note, "updates after each throw")

        # 60s later in IDLE -> must NEVER send another 'r'
        self.assertIsNone(mgr.tick_firmware_and_polling(is_idle=True, now=65.0))
        self.assertEqual(fake.written, [b"r"])

    def test_sensor_validity_never_zeros_invalid_and_detects_blind_zone(self) -> None:
        bank = SensorFilterBank(SensorConfig(empty_cm=40.0, full_cm=5.0, filter_window=3))
        # Parse malformed / negative values -> None, NEVER 0
        parsed = parse_dist_line("DIST,-1.0,0.0,bad,22.5")
        self.assertEqual(parsed, [None, None, None, 22.5])
        readings = bank.process_distances(parsed or [])
        self.assertIsNone(readings["paper"].fill_percent)
        self.assertEqual(readings["paper"].status, "no_data")
        self.assertIsNone(readings["plastic"].fill_percent)
        self.assertEqual(readings["other"].fill_percent, 50)

        # Compartment reaches >= 85% (e.g. 7.0 cm -> 94%), then returns consecutive invalid readings -> blind zone
        r1 = bank.process_distances([7.0, 20.0, 20.0, 20.0])
        self.assertGreaterEqual(r1["paper"].fill_percent or 0, 85)
        r2 = bank.process_distances([None, 20.0, 20.0, 20.0])
        self.assertEqual(r2["paper"].status, "no_data")
        r3 = bank.process_distances([None, 20.0, 20.0, 20.0])
        self.assertEqual(r3["paper"].status, "possibly_full_blind_zone")
        self.assertIsNone(r3["paper"].fill_percent)


class TestReliableUploader(unittest.TestCase):
    def test_offline_spool_and_idempotent_replay(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            spool = Path(tmp) / "spool.jsonl"
            online = {"up": False}
            received: list[tuple[str, dict, dict]] = []

            def fake_post(endpoint: str, payload: dict, headers: dict):
                if not online["up"]:
                    return None, {"error": "connection refused"}
                received.append((endpoint, payload, headers))
                return 201, {"points_added": 10, "total_points": 10}

            cfg = BackendConfig(device_token="secret-dev-token")
            client = ReliableBackendClient(cfg, spool_path=spool, post_fn=fake_post, start_worker=False)

            idem = client.enqueue_waste(
                session_id=7, material="plastic", confidence=0.91, source="model"
            )
            # First flush while Django is down -> spooled to JSONL
            self.assertEqual(client.flush_once(), 0)
            self.assertEqual(client.spooled_count(), 1)
            self.assertTrue(spool.is_file())

            # Django comes back online -> replay preserves exact idempotency_key + X-Device-Token
            online["up"] = True
            self.assertEqual(client.flush_once(), 1)
            self.assertEqual(client.spooled_count(), 0)
            self.assertEqual(len(received), 1)
            ep, payload, headers = received[0]
            self.assertEqual(ep, "hardware/waste/")
            self.assertEqual(payload["idempotency_key"], idem)
            self.assertEqual(headers["X-Idempotency-Key"], idem)
            self.assertEqual(headers["X-Device-Token"], "secret-dev-token")


class TestOperatorServer(unittest.TestCase):
    def test_loopback_enforced_and_token_required(self) -> None:
        q: queue.Queue = queue.Queue()
        with self.assertRaises(ValueError):
            OperatorControlServer(
                host="0.0.0.0", port=0, token="abc", status_provider=lambda: {}, action_queue=q
            )

        srv = OperatorControlServer(
            host="127.0.0.1",
            port=0,
            token="test-op-token",
            status_provider=lambda: {"cv_state": "IDLE"},
            action_queue=q,
        )
        port = srv.start()
        try:
            # Unauthorized GET -> 401
            with self.assertRaises(urllib.error.HTTPError) as ctx:
                urllib.request.urlopen(f"http://127.0.0.1:{port}/status", timeout=2)
            self.assertEqual(ctx.exception.code, 401)

            # Authorized GET -> 200
            req = urllib.request.Request(
                f"http://127.0.0.1:{port}/status",
                headers={"X-Operator-Token": "test-op-token"},
            )
            with urllib.request.urlopen(req, timeout=2) as resp:
                self.assertEqual(resp.status, 200)
                self.assertEqual(json.loads(resp.read().decode())["cv_state"], "IDLE")

            # Authorized POST /action -> 202 and queued
            req_post = urllib.request.Request(
                f"http://127.0.0.1:{port}/action",
                data=json.dumps({"action": "manual_metal"}).encode("utf-8"),
                headers={"Content-Type": "application/json", "X-Operator-Token": "test-op-token"},
                method="POST",
            )
            with urllib.request.urlopen(req_post, timeout=2) as resp:
                self.assertEqual(resp.status, 202)
            self.assertEqual(q.get_nowait()["action"], "manual_metal")
        finally:
            srv.stop()


if __name__ == "__main__":
    unittest.main()
