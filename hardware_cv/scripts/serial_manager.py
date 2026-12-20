"""Arduino serial manager with auto-detect, auto-reconnect, firmware v2/legacy probe,
IDLE-only ultrasonic polling, and valid-only sensor filtering (C6, Decision #1).
"""
from __future__ import annotations

import logging
import statistics
import time
from collections import deque
from dataclasses import dataclass, field
from typing import Any, Callable

from camera_utils import detect_arduino_port
from cv_config import SensorConfig, SerialConfig

logger = logging.getLogger("ecoflow.serial")

BLIND_ZONE_WARN_CM = 5.0
BLIND_ZONE_HIGH_FILL_PCT = 85


@dataclass
class CompartmentReading:
    name: str
    raw_cm: float | None
    filtered_cm: float | None
    fill_percent: int | None  # None = "no data", NEVER 0% for invalid readings (C6)
    status: str               # "ok" | "no_data" | "possibly_full_blind_zone"


class SensorFilterBank:
    """Per-compartment rolling median filter + blind-zone detection (C6)."""

    def __init__(self, cfg: SensorConfig) -> None:
        self.cfg = cfg
        self._windows: dict[str, deque[float]] = {
            name: deque(maxlen=max(1, int(cfg.filter_window)))
            for name in cfg.sensor_order
        }
        self._last_valid_fill: dict[str, int | None] = {name: None for name in cfg.sensor_order}
        self._consecutive_invalid: dict[str, int] = {name: 0 for name in cfg.sensor_order}

    def distance_to_fill_percent(
        self,
        distance_cm: float | None,
        empty_cm: float | None = None,
        full_cm: float | None = None,
    ) -> int | None:
        """Convert valid distance (cm) to fill percentage (0..100); invalid -> None (C6)."""
        if distance_cm is None:
            return None
        if distance_cm < self.cfg.min_valid_cm or distance_cm > self.cfg.max_valid_cm:
            return None
        e_cm = self.cfg.empty_cm if empty_cm is None else empty_cm
        f_cm = self.cfg.full_cm if full_cm is None else full_cm
        if e_cm <= f_cm:
            return None
        ratio = (e_cm - distance_cm) / (e_cm - f_cm)
        return int(round(max(0.0, min(1.0, ratio)) * 100.0))

    def process_distances(self, raw_values: list[float | None]) -> dict[str, CompartmentReading]:
        """Process 4 raw ultrasonic distances in configured sensor_order."""
        results: dict[str, CompartmentReading] = {}
        for idx, name in enumerate(self.cfg.sensor_order):
            raw = raw_values[idx] if idx < len(raw_values) else None
            valid = (
                raw is not None
                and raw >= self.cfg.min_valid_cm
                and raw <= self.cfg.max_valid_cm
            )
            if valid and raw is not None:
                self._windows[name].append(float(raw))
                filtered = float(statistics.median(self._windows[name]))
                pct = self.distance_to_fill_percent(filtered)
                self._last_valid_fill[name] = pct
                self._consecutive_invalid[name] = 0
                results[name] = CompartmentReading(
                    name=name,
                    raw_cm=round(float(raw), 2),
                    filtered_cm=round(filtered, 2),
                    fill_percent=pct,
                    status="ok",
                )
            else:
                self._consecutive_invalid[name] += 1
                last_pct = self._last_valid_fill[name]
                # C6: If compartment was >= 85% and now returns only invalid readings -> blind zone
                if (
                    last_pct is not None
                    and last_pct >= BLIND_ZONE_HIGH_FILL_PCT
                    and self._consecutive_invalid[name] >= 2
                ):
                    status = "possibly_full_blind_zone"
                else:
                    status = "no_data"
                results[name] = CompartmentReading(
                    name=name,
                    raw_cm=None,
                    filtered_cm=None,
                    fill_percent=None,
                    status=status,
                )
        return results


def parse_dist_line(line: str) -> list[float | None] | None:
    """Parse 'DIST,d1,d2,d3,d4' safely. Invalid tokens become None (never 0.0)."""
    if not line.startswith("DIST,"):
        return None
    parts = line.split(",")[1:]
    if not parts:
        return None
    values: list[float | None] = []
    for token in parts[:4]:
        tok = token.strip()
        try:
            v = float(tok)
            values.append(v if v > 0 else None)
        except ValueError:
            values.append(None)
    while len(values) < 4:
        values.append(None)
    return values


class SerialManager:
    """Resilient Arduino serial manager with auto-reconnect and v2/legacy firmware detection."""

    def __init__(
        self,
        cfg: SerialConfig,
        *,
        serial_factory: Callable[..., Any] | None = None,
        port_detector: Callable[[str], tuple[str | None, str]] | None = None,
        boot_wait_s: float = 2.0,
    ) -> None:
        self.cfg = cfg
        self._serial_factory = serial_factory
        self._port_detector = port_detector or detect_arduino_port
        self._boot_wait_s = boot_wait_s

        self._board: Any = None
        self.connected: bool = False
        self.port_name: str | None = None
        self.last_error: str = ""
        self._last_connect_attempt: float = 0.0

        # Firmware detection state: "unknown" | "probing" | "v2" | "legacy"
        self.firmware_mode: str = "unknown"
        self._probe_sent_at: float | None = None
        self._last_poll_at: float = 0.0
        self._connected_at: float = 0.0
        self.last_dist_at: float | None = None

    @property
    def firmware_note(self) -> str:
        if self.firmware_mode == "v2":
            return f"v2 on-demand polling ({self.cfg.sensor_poll_interval_s:.0f}s in IDLE)"
        if self.firmware_mode == "legacy":
            return "updates after each throw"
        if self.firmware_mode == "probing":
            return "probing firmware..."
        return "not connected"

    def _open_serial(self, port: str) -> Any:
        if self._serial_factory is not None:
            return self._serial_factory(port, self.cfg.baud, timeout=0.03, write_timeout=1.0)
        import serial

        return serial.Serial(port, self.cfg.baud, timeout=0.03, write_timeout=1.0)

    def connect(self, now: float | None = None) -> bool:
        """Attempt to open the Arduino serial port (respecting reconnect backoff)."""
        t = time.monotonic() if now is None else now
        if self.connected and self._board is not None:
            return True
        if self._last_connect_attempt > 0 and (t - self._last_connect_attempt) < self.cfg.reconnect_interval_s:
            return False

        self._last_connect_attempt = t
        port, reason = self._port_detector(self.cfg.port)
        if not port:
            self.last_error = f"Arduino port not found: {reason}"
            return False

        try:
            board = self._open_serial(port)
        except Exception as exc:
            self.last_error = f"Could not open {port}: {exc}"
            logger.warning("%s", self.last_error)
            return False

        self._board = board
        self.connected = True
        self.port_name = port
        self.last_error = ""
        self._connected_at = t
        self.firmware_mode = "unknown"
        self._probe_sent_at = None
        logger.info("Serial connected on %s @ %d (%s)", port, self.cfg.baud, reason)
        if self._boot_wait_s > 0:
            time.sleep(self._boot_wait_s)
        return True

    def close(self) -> None:
        if self._board is not None:
            try:
                self._board.close()
            except Exception:
                pass
        self._board = None
        self.connected = False

    def _handle_disconnect(self, exc: Exception) -> None:
        logger.warning("Serial link lost on %s: %s (will auto-reconnect)", self.port_name, exc)
        self.last_error = f"Disconnected: {exc}"
        self.close()
        self.firmware_mode = "unknown"
        self._probe_sent_at = None

    def send_byte(self, ch: str) -> bool:
        """Send a single ASCII command byte ('a'/'b'/'c'/'d'/'r')."""
        if not self.connected or self._board is None:
            return False
        try:
            self._board.write(ch.encode("ascii"))
            self._board.flush()
            return True
        except Exception as exc:
            self._handle_disconnect(exc)
            return False

    def read_lines(self, now: float | None = None) -> list[str]:
        """Drain all currently available serial lines without blocking."""
        t = time.monotonic() if now is None else now
        if not self.connected or self._board is None:
            return []
        lines: list[str] = []
        try:
            while getattr(self._board, "in_waiting", 0) > 0:
                raw = self._board.readline()
                if not raw:
                    break
                text = raw.decode("utf-8", errors="replace").strip()
                if text:
                    lines.append(text)
                    if text.startswith("DIST,"):
                        self.last_dist_at = t
                        if self.firmware_mode == "probing":
                            self.firmware_mode = "v2"
                            self._last_poll_at = t
                            logger.info(
                                "Arduino firmware auto-detected: v2 (on-demand 'r' polling enabled)"
                            )
        except Exception as exc:
            self._handle_disconnect(exc)
        return lines

    def tick_firmware_and_polling(self, *, is_idle: bool, now: float | None = None) -> str | None:
        """Drive firmware v2/legacy auto-detection and IDLE-only periodic polling.

        Returns 'probe_sent', 'poll_sent', 'detected_legacy', or None.
        """
        t = time.monotonic() if now is None else now
        if not self.connected:
            return None

        # Default demo mode (A4): if polling is disabled, assume legacy without sending 'r'.
        if not self.cfg.sensor_poll_enabled:
            if self.firmware_mode == "unknown":
                self.firmware_mode = "legacy"
                logger.info("Sensor polling disabled by config -> firmware=legacy (updates after each throw)")
            return None

        # Check probe timeout regardless of current state
        if self.firmware_mode == "probing" and self._probe_sent_at is not None:
            if (t - self._probe_sent_at) >= float(self.cfg.firmware_probe_timeout_s):
                self.firmware_mode = "legacy"
                logger.info(
                    "No DIST reply within %.1fs -> firmware=legacy (sensors update after each throw)",
                    self.cfg.firmware_probe_timeout_s,
                )
                return "detected_legacy"
            return None

        # Never probe or poll unless strictly in IDLE (Decision #1)
        if not is_idle:
            return None

        # Initial one-shot firmware probe in IDLE
        if self.firmware_mode == "unknown":
            if self.send_byte("r"):
                self.firmware_mode = "probing"
                self._probe_sent_at = t
                logger.info("Sent firmware probe 'r' in IDLE (waiting %.1fs for DIST)...", self.cfg.firmware_probe_timeout_s)
                return "probe_sent"
            return None

        # Periodic IDLE-only polling for firmware v2
        if self.firmware_mode == "v2":
            interval = float(self.cfg.sensor_poll_interval_s)
            if interval > 0 and (t - self._last_poll_at) >= interval:
                if self.send_byte("r"):
                    self._last_poll_at = t
                    return "poll_sent"

        return None
