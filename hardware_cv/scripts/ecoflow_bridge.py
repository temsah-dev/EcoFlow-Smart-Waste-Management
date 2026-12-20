"""EcoFlow Integrated CV + Arduino + Backend Bridge (Phase 1 Hardened).

Features:
- External YAML + .env config (no hardcoded COM ports, IPs, or secrets).
- Robust circular-ROI CIE Lab presence detection with AWB/AE median drift immunity,
  specular LED glare masking, frame-to-frame motion gate (blocks hands/arms),
  hysteresis, and safe slow drift adaptation (never absorbs real objects).
- Explicit logged state machine:
  IDLE -> OBJECT_DETECTED -> CLASSIFY -> SORT -> WAIT_CLEAR -> IDLE (plus ITEM_STUCK).
- Camera stability: Windows DSHOW/MSMF AE/AWB/gain lock attempts + warmup discard.
- Arduino firmware auto-detection (v2 IDLE-only 'r' polling vs legacy post-throw DIST)
  + serial auto-reconnect + 4-compartment valid-only sensor filtering.
- Operator safety net: OpenCV hotkeys (S/P/M/L/O/H/B/D/Q) + local 127.0.0.1 token-auth
  HTTP control server; every override logged as source='manual_override' and excluded
  from model accuracy statistics.
- Non-blocking reliable backend uploader with JSONL offline spool, retry/backoff, and
  idempotency keys.
"""
from __future__ import annotations

import argparse
import json
import logging
import queue
import threading
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from cv_config import CVConfig, CV_ROOT, load_cv_config
from cv_mapping import (
    CLASS_TO_COMMAND,
    CV_TO_BACKEND_MATERIAL,
    KEY_TO_BACKEND_MATERIAL,
    MANUAL_HOTKEY_TO_CLASS,
    OPERATOR_ACTION_TO_CLASS,
    validate_model_classes,
)
from presence import PresenceDetector, PresenceResult, crop_detected_object
from reliable_uploader import EventAuditLogger, ReliableBackendClient
from serial_manager import SensorFilterBank, SerialManager, parse_dist_line
from state_machine import (
    BurstDecision,
    CVState,
    SortDirective,
    SorterStateMachine,
    aggregate_burst_predictions,
)
from web_dashboard import BasicDashboardStore, BasicWebDashboardServer
from cloud_sync import DEFAULT_NETLIFY_URL, DEFAULT_SYNC_TOKEN, NetlifyStatePusher

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    datefmt="%H:%M:%S",
)
logger = logging.getLogger("ecoflow.bridge")

# Backward-compatible alias for legacy callers/tests
ARDUINO_COMMANDS = CLASS_TO_COMMAND


def distance_to_fill_percent(
    distance_cm: float,
    empty_cm: float = 40.0,
    full_cm: float = 5.0,
    fallback: int | None = None,
) -> int | None:
    """Convert valid ultrasonic distance (cm) to fill % (0..100).

    Invalid distances (< 2 cm or > 400 cm, e.g. -1.0 timeout) return fallback
    (default None = 'no data', never silently 0%).
    """
    if distance_cm < 2.0 or distance_cm > 400.0:
        return fallback
    if empty_cm <= full_cm:
        return fallback
    ratio = (empty_cm - distance_cm) / (empty_cm - full_cm)
    return int(round(max(0.0, min(1.0, ratio)) * 100.0))


class BackendClient:
    """Synchronous HTTP JSON client kept compatible with test_integration.py."""

    def __init__(
        self,
        api_base: str,
        device_id: str,
        timeout: float = 3.0,
        device_token: str = "",
    ) -> None:
        self.api_base = api_base.rstrip("/")
        self.device_id = device_id
        self.timeout = timeout
        self.device_token = device_token

    def _post(self, endpoint: str, payload: dict[str, Any]) -> tuple[int | None, dict[str, Any]]:
        url = f"{self.api_base}/{endpoint.lstrip('/')}"
        body = json.dumps(payload).encode("utf-8")
        headers = {"Content-Type": "application/json"}
        if self.device_token:
            headers["X-Device-Token"] = self.device_token
        req = urllib.request.Request(url=url, data=body, headers=headers, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                raw = resp.read().decode("utf-8", errors="replace")
                return resp.status, json.loads(raw) if raw else {}
        except urllib.error.HTTPError as exc:
            raw = exc.read().decode("utf-8", errors="replace")
            try:
                parsed = json.loads(raw) if raw else {"error": str(exc)}
            except json.JSONDecodeError:
                parsed = {"error": raw or str(exc)}
            return exc.code, parsed
        except Exception as exc:
            return None, {"error": f"Connection failed: {exc}"}

    def identify_user(
        self,
        phone_number: str,
        auto_start_session: bool = True,
    ) -> tuple[int | None, dict[str, Any]]:
        return self._post(
            "hardware/identify-user/",
            {
                "device_id": self.device_id,
                "phone_number": phone_number,
                "auto_start_session": auto_start_session,
            },
        )

    def record_waste(
        self,
        session_id: int,
        material: str,
        confidence: float,
        source: str = "model",
        override_key: str = "",
        is_rejected: bool = False,
    ) -> tuple[int | None, dict[str, Any]]:
        return self._post(
            "hardware/waste/",
            {
                "device_id": self.device_id,
                "session_id": session_id,
                "material": material,
                "confidence": round(float(confidence), 4),
                "source": source,
                "override_key": override_key,
                "is_rejected": is_rejected,
            },
        )

    def send_sensors(
        self,
        paper_fill: int | None,
        plastic_fill: int | None,
        metal_fill: int | None,
        other_fill: int | None = None,
    ) -> tuple[int | None, dict[str, Any]]:
        payload: dict[str, Any] = {
            "device_id": self.device_id,
            "paper_fill": paper_fill,
            "plastic_fill": plastic_fill,
            "metal_fill": metal_fill,
        }
        if other_fill is not None:
            payload["other_fill"] = other_fill
        return self._post("hardware/sensors/", payload)

    def end_session(
        self,
        session_id: int | None = None,
        phone_number: str | None = None,
    ) -> tuple[int | None, dict[str, Any]]:
        payload: dict[str, Any] = {"device_id": self.device_id}
        if session_id is not None:
            payload["session_id"] = session_id
        if phone_number:
            payload["phone_number"] = phone_number
        return self._post("hardware/end-session/", payload)


@dataclass
class PendingSortItem:
    action_key: str
    cv_class: str
    material: str
    confidence: float
    source: str = "model"
    override_key: str | None = None
    is_rejected: bool = False
    award_points: bool = True


@dataclass
class ArduinoBridgeState:
    """Tracks Arduino session/camera state, 4-compartment sensors, and backend syncing."""

    backend: BackendClient | ReliableBackendClient | None
    auto_start_session: bool = True
    bin_empty_cm: float = 40.0
    bin_full_cm: float = 5.0
    paper_sensor_idx: int = 0
    plastic_sensor_idx: int = 1
    metal_sensor_idx: int = 2
    other_sensor_idx: int = 3
    sensor_filter: SensorFilterBank | None = None
    audit_logger: EventAuditLogger | None = None
    web_store: BasicDashboardStore | None = None
    on_sort_done_cb: Any = None
    award_points_on_override: bool = True

    camera_enabled: bool = False
    active_phone: str | None = None
    active_session_id: int | None = None
    active_user_name: str | None = None
    total_points: int | None = None
    pending_ai: PendingSortItem | None = None
    last_throw_finished_at: float | None = None
    last_sensor_at: float | None = None
    _force_next_sensor_log: bool = True
    _last_logged_fills: dict[str, int | None] | None = None
    last_fills: dict[str, int | None] = field(
        default_factory=lambda: {"paper": None, "plastic": None, "metal": None, "other": None}
    )
    last_sensor_statuses: dict[str, str] = field(
        default_factory=lambda: {
            "paper": "no_data",
            "plastic": "no_data",
            "metal": "no_data",
            "other": "no_data",
        }
    )
    backend_status_text: str = "WAITING FOR USER ID ON LCD"

    def register_ai_send(
        self,
        cv_class: str,
        confidence: float,
        *,
        source: str = "model",
        override_key: str | None = None,
        is_rejected: bool = False,
    ) -> None:
        cmd = CLASS_TO_COMMAND[cv_class]
        award = True
        if is_rejected:
            award = False
        elif source == "manual_override":
            award = self.award_points_on_override
        self.pending_ai = PendingSortItem(
            action_key=cmd.upper(),
            cv_class=cv_class,
            material=CV_TO_BACKEND_MATERIAL[cv_class],
            confidence=confidence,
            source=source,
            override_key=override_key,
            is_rejected=is_rejected,
            award_points=award,
        )
        self.last_throw_finished_at = None

    def _log_audit(
        self,
        *,
        material: str,
        confidence: float,
        source: str,
        override_key: str | None,
        is_rejected: bool,
        idempotency_key: str | None = None,
    ) -> None:
        if self.audit_logger is None:
            return
        self.audit_logger.record(
            {
                "event": "waste_sorted",
                "material": material,
                "confidence": round(float(confidence), 4),
                "source": source,
                "override_key": override_key,
                "is_rejected": is_rejected,
                "phone_number": self.active_phone,
                "session_id": self.active_session_id,
                "idempotency_key": idempotency_key,
            }
        )

    def _submit_waste(
        self,
        material: str,
        confidence: float,
        source: str,
        override_key: str | None = None,
        is_rejected: bool = False,
        award_points: bool = True,
    ) -> None:
        if self.backend is None:
            self._log_audit(
                material=material,
                confidence=confidence,
                source=source,
                override_key=override_key,
                is_rejected=is_rejected,
            )
            return

        if isinstance(self.backend, ReliableBackendClient):
            if self.active_session_id is None:
                self.backend_status_text = f"SORTED {material.upper()} (NO USER SESSION)"
                self._log_audit(
                    material=material,
                    confidence=confidence,
                    source=source,
                    override_key=override_key,
                    is_rejected=is_rejected,
                )
                return
            idem = self.backend.enqueue_waste(
                session_id=self.active_session_id,
                material=material,
                confidence=confidence,
                source=source,
                override_key=override_key,
                is_rejected=is_rejected,
                award_points=award_points,
            )
            self.backend_status_text = f"QUEUED {material.upper()} ({source})"
            self._log_audit(
                material=material,
                confidence=confidence,
                source=source,
                override_key=override_key,
                is_rejected=is_rejected,
                idempotency_key=idem,
            )
            return

        # Synchronous BackendClient path (used by test_integration.py)
        if self.active_session_id is None:
            self.backend_status_text = f"SORTED {material.upper()} (NO ACTIVE USER SESSION)"
            return

        code, data = self.backend.record_waste(
            session_id=self.active_session_id,
            material=material,
            confidence=confidence,
            source=source,
            override_key=override_key or "",
            is_rejected=is_rejected,
        )
        # Backward compatibility if Django server hasn't been migrated to 'other' yet
        if code == 400 and material == "other" and "Invalid material" in str(data):
            code, data = self.backend.record_waste(
                session_id=self.active_session_id,
                material="unknown",
                confidence=confidence,
                source=source,
                override_key=override_key or "",
                is_rejected=is_rejected,
            )
        if code == 201:
            added = data.get("points_added", 0)
            self.total_points = data.get("total_points", self.total_points)
            self.backend_status_text = (
                f"USER {self.active_phone} | +{added} PTS (TOTAL: {self.total_points})"
            )
        else:
            err = data.get("error", str(data))
            self.backend_status_text = f"BACKEND WASTE ERROR ({code}): {err}"

        self._log_audit(
            material=material,
            confidence=confidence,
            source=source,
            override_key=override_key,
            is_rejected=is_rejected,
        )

    def _identify_user(self, phone: str) -> None:
        if self.backend is None:
            return
        if isinstance(self.backend, ReliableBackendClient):
            code, data = self.backend.identify_user_sync(
                phone_number=phone,
                auto_start_session=self.auto_start_session,
            )
        else:
            code, data = self.backend.identify_user(
                phone_number=phone,
                auto_start_session=self.auto_start_session,
            )
        if code == 200 and data.get("authorized"):
            self.active_session_id = int(data["session_id"])
            user_info = data.get("user", {})
            self.active_user_name = user_info.get("name") or phone
            self.total_points = user_info.get("points")
            self.backend_status_text = (
                f"USER {self.active_user_name} | SESSION #{self.active_session_id}"
            )
            logger.info(
                "Authorized %s (%s), session_id=%s",
                phone,
                self.active_user_name,
                self.active_session_id,
            )
        else:
            err = data.get("error", str(data))
            self.backend_status_text = f"USER {phone} NOT AUTHORIZED: {err}"
            logger.warning("Identify failed for %s (status=%s): %s", phone, code, err)

    def handle_serial_line(self, line: str, *, async_identify: bool = False) -> None:
        line = line.strip()
        if not line:
            return
        logger.info("[Arduino] %s", line)

        if line == "CAMERA_START":
            self.camera_enabled = True
            return

        if line == "CAMERA_STOP":
            prev_phone = self.active_phone
            self.camera_enabled = False
            if self.backend is not None and (self.active_session_id is not None or self.active_phone):
                if isinstance(self.backend, ReliableBackendClient):
                    self.backend.enqueue_end_session(
                        session_id=self.active_session_id,
                        phone_number=self.active_phone,
                    )
                else:
                    self.backend.end_session(
                        session_id=self.active_session_id,
                        phone_number=self.active_phone,
                    )
            if self.web_store is not None and prev_phone:
                self.web_store.add_log(
                    "id",
                    f"Session ended for ID {prev_phone}",
                    user_id=prev_phone,
                )
            self.active_phone = None
            self.active_session_id = None
            self.active_user_name = None
            self.total_points = None
            self.pending_ai = None
            self.last_throw_finished_at = None
            self.backend_status_text = "SESSION ENDED (WAITING FOR USER ID)"
            return

        if line.startswith("USER,"):
            phone = line.split(",", 1)[1].strip()
            self.camera_enabled = True
            self.active_phone = phone
            self.active_session_id = None
            self.active_user_name = phone
            self.backend_status_text = f"USER ID: {phone} | READY FOR WASTE"
            if self.web_store is not None:
                self.web_store.add_log(
                    "id",
                    f"User ID {phone} entered on LCD — ready to place waste",
                    user_id=phone,
                )
            if self.backend is not None:
                if async_identify:
                    threading.Thread(
                        target=self._identify_user, args=(phone,), daemon=True
                    ).start()
                else:
                    self._identify_user(phone)
            return

        if line.startswith("AI_DONE,"):
            key = line.split(",", 1)[1].strip().upper()
            if self.pending_ai is not None and self.pending_ai.action_key == key:
                item = self.pending_ai
                material = item.material
                confidence = item.confidence
                source = item.source
                override_key = item.override_key
                is_rejected = item.is_rejected
                award_points = item.award_points
            else:
                material = KEY_TO_BACKEND_MATERIAL.get(key, "other")
                confidence = 0.0
                source = "model"
                override_key = None
                is_rejected = True
                award_points = False
            self.pending_ai = None
            self.last_throw_finished_at = time.monotonic()
            self._force_next_sensor_log = True
            if self.on_sort_done_cb is not None:
                self.on_sort_done_cb()
            if self.web_store is not None:
                cmd = CLASS_TO_COMMAND.get(material, key.lower())
                new_fill = self.web_store.record_sorted_item(material)
                tag = "MANUAL" if source == "manual_override" else ("AI (UNCERTAIN->OTHER)" if is_rejected else "AI")
                self.web_store.add_log(
                    "sort",
                    f"{tag} sorted {material.upper()} ({confidence * 100:.1f}%) -> Arduino '{cmd}' | {material.upper()} bin: {new_fill}% (+8%)",
                    user_id=self.active_phone,
                    material=material,
                    confidence=confidence,
                    command=cmd,
                )
            self._submit_waste(
                material=material,
                confidence=confidence,
                source=source,
                override_key=override_key,
                is_rejected=is_rejected,
                award_points=award_points,
            )
            return

        if line.startswith("SCORE,"):
            parts = line.split(",")
            if len(parts) >= 3:
                key = parts[2].strip().upper()
                if self.pending_ai is not None and self.pending_ai.action_key == key:
                    return
                material = KEY_TO_BACKEND_MATERIAL.get(key, "other")
                self._force_next_sensor_log = True
                if self.web_store is not None:
                    new_fill = self.web_store.record_sorted_item(material)
                    self.web_store.add_log(
                        "sort",
                        f"Keypad sorted {material.upper()} (key '{key}') | {material.upper()} bin: {new_fill}% (+8%)",
                        user_id=self.active_phone,
                        material=material,
                        confidence=1.0,
                        command=key.lower(),
                    )
                self._submit_waste(
                    material=material,
                    confidence=1.0,
                    source="keypad",
                    override_key=key,
                    is_rejected=False,
                    award_points=True,
                )
            return

        if line.startswith("DIST,"):
            self.last_sensor_at = time.monotonic()
            if self.last_throw_finished_at is not None:
                self.last_throw_finished_at = time.monotonic()
                if self.on_sort_done_cb is not None:
                    self.on_sort_done_cb()

            parsed = parse_dist_line(line)
            if parsed is None:
                return

            if self.sensor_filter is not None:
                readings = self.sensor_filter.process_distances(parsed)
                self.last_fills = {k: v.fill_percent for k, v in readings.items()}
                self.last_sensor_statuses = {k: v.status for k, v in readings.items()}
                raw_map = {k: v.raw_cm for k, v in readings.items()}
            else:
                idx_map = {
                    "paper": self.paper_sensor_idx,
                    "plastic": self.plastic_sensor_idx,
                    "metal": self.metal_sensor_idx,
                    "other": self.other_sensor_idx,
                }
                raw_map = {}
                for name, idx in idx_map.items():
                    val = parsed[idx] if idx < len(parsed) else None
                    raw_map[name] = val
                    pct = (
                        distance_to_fill_percent(
                            val, empty_cm=self.bin_empty_cm, full_cm=self.bin_full_cm, fallback=None
                        )
                        if val is not None
                        else None
                    )
                    self.last_fills[name] = pct
                    self.last_sensor_statuses[name] = "ok" if pct is not None else "no_data"

            if self.web_store is not None:
                # Log sensors on first reading, after a throw/manual poll, or when any bin shifts >= 5%
                changed_enough = False
                if self._last_logged_fills is None:
                    changed_enough = True
                else:
                    for k, cur_v in self.last_fills.items():
                        prev_v = self._last_logged_fills.get(k)
                        if (cur_v is None) != (prev_v is None):
                            changed_enough = True
                            break
                        if cur_v is not None and prev_v is not None and abs(cur_v - prev_v) >= 5:
                            changed_enough = True
                            break
                should_log = self._force_next_sensor_log or changed_enough
                self._force_next_sensor_log = False
                if should_log:
                    self._last_logged_fills = dict(self.last_fills)
                self.web_store.update_sensors(
                    self.last_fills,
                    raw_map,
                    self.last_sensor_statuses,
                    log_event=should_log,
                    user_id=self.active_phone,
                )

            if self.backend is not None:
                if isinstance(self.backend, ReliableBackendClient):
                    self.backend.enqueue_sensors(
                        paper_fill=self.last_fills.get("paper"),
                        plastic_fill=self.last_fills.get("plastic"),
                        metal_fill=self.last_fills.get("metal"),
                        other_fill=self.last_fills.get("other"),
                        raw_distances_cm=raw_map,
                        compartment_statuses=dict(self.last_sensor_statuses),
                    )
                else:
                    # Sync BackendClient path (compatibility with existing Django until Phase 2)
                    self.backend.send_sensors(
                        paper_fill=self.last_fills.get("paper") or 0,
                        plastic_fill=self.last_fills.get("plastic") or 0,
                        metal_fill=self.last_fills.get("metal") or 0,
                        other_fill=self.last_fills.get("other"),
                    )
            return


def classify_burst_cropped(
    cap: Any,
    model: Any,
    preprocess: Any,
    class_names: list[str],
    device: Any,
    detector: PresenceDetector,
    cfg: CVConfig,
    *,
    force_best: bool = False,
) -> tuple[BurstDecision | None, Any, Any]:
    """Capture K frames, crop around foreground object, run 2x H-flip TTA, and aggregate."""
    import cv2
    import numpy as np
    import torch
    from PIL import Image

    probability_rows: list[np.ndarray] = []
    last_frame: Any = None
    last_ai_crop: Any = None
    use_cuda = device.type == "cuda"

    frame_count = max(1, int(cfg.state_machine.burst_frames))
    interval_ms = max(0, int(cfg.state_machine.sample_interval_ms))

    for idx in range(frame_count):
        ok, frame = cap.read()
        if not ok or frame is None:
            return None, last_frame, last_ai_crop

        last_frame = frame
        pres = detector.analyze(frame, include_debug=False)

        # Unless force_best (key S), abort if the item disappeared mid-burst
        if not force_best and pres.is_empty:
            return None, last_frame, last_ai_crop

        obj_crop = crop_detected_object(
            frame,
            pres.bbox_xyxy,
            roi_center_xy=pres.roi_center_xy,
            roi_radius_px=pres.roi_radius_px,
        )
        last_ai_crop = obj_crop

        rgb = cv2.cvtColor(obj_crop, cv2.COLOR_BGR2RGB)
        pil_orig = Image.fromarray(rgb)
        pil_flip = pil_orig.transpose(Image.Transpose.FLIP_LEFT_RIGHT)
        batch = torch.stack([preprocess(pil_orig), preprocess(pil_flip)], dim=0).to(device)

        with torch.inference_mode():
            if use_cuda:
                with torch.autocast(device_type="cuda", dtype=torch.float16):
                    logits = model(batch)
            else:
                logits = model(batch)
            probs = torch.softmax(logits.float(), dim=1).mean(dim=0)

        probability_rows.append(probs.detach().cpu().numpy())

        if interval_ms > 0 and idx < frame_count - 1:
            time.sleep(interval_ms / 1000.0)

    if not probability_rows:
        return None, last_frame, last_ai_crop

    decision = aggregate_burst_predictions(
        probability_rows=probability_rows,
        class_names=class_names,
        confidence_threshold=cfg.state_machine.confidence_threshold,
        min_vote_agreement=cfg.state_machine.min_vote_agreement,
        uncertain_policy=cfg.state_machine.uncertain_policy,
        force_best=force_best,
    )
    return decision, last_frame, last_ai_crop


def draw_hud(
    frame: Any,
    *,
    presence: PresenceResult,
    sm: SorterStateMachine,
    bridge: ArduinoBridgeState,
    serial_mgr: SerialManager,
    uploader: ReliableBackendClient,
    cfg: CVConfig,
    debug_overlay: bool,
    last_decision: BurstDecision | None,
    last_ai_crop: Any,
    has_baseline: bool,
) -> Any:
    """Render clean operator HUD + optional Debug Overlay ('D')."""
    import cv2
    import numpy as np

    display = frame.copy()
    h, w = display.shape[:2]

    # Debug overlay: translucent foreground diff (green) + glare mask (magenta)
    if debug_overlay and presence.debug_mask is not None:
        overlay = display.copy()
        overlay[presence.debug_mask > 0] = (0, 220, 0)
        if presence.debug_glare_mask is not None:
            overlay[presence.debug_glare_mask > 0] = (255, 0, 255)
        cv2.addWeighted(overlay, 0.35, display, 0.65, 0, display)

    # Always draw subtle circular plate ROI outline (cyan in debug, faint gray-teal otherwise)
    roi_color = (0, 255, 255) if debug_overlay else (110, 150, 150)
    cv2.circle(display, presence.roi_center_xy, presence.roi_radius_px, roi_color, 2 if debug_overlay else 1)

    # Tight bounding box around the OBJECT ITSELF (never the whole red plate!)
    if presence.bbox_xyxy is not None and presence.is_present:
        x1, y1, x2, y2 = presence.bbox_xyxy
        if sm.state in (CVState.SORT, CVState.WAIT_CLEAR) and last_decision is not None:
            box_color = (0, 240, 0)
            cmd_ch = CLASS_TO_COMMAND.get(last_decision.routed_class, "?")
            box_label = f"{last_decision.routed_class.upper()} {last_decision.confidence * 100:.0f}% -> [{cmd_ch}]"
        elif sm.state == CVState.CLASSIFY:
            box_color = (255, 220, 0)
            box_label = "CONFIRMING TYPE..."
        elif sm.state == CVState.OBJECT_DETECTED:
            box_color = (0, 220, 255)
            box_label = f"OBJECT ({sm.stable_frames}/{cfg.state_machine.settle_frames})"
        else:
            box_color = (0, 255, 0)
            box_label = "OBJECT"

        cv2.rectangle(display, (x1, y1), (x2, y2), box_color, 3)
        (tw, th), _ = cv2.getTextSize(box_label, cv2.FONT_HERSHEY_SIMPLEX, 0.56, 2)
        ly = max(th + 10, y1 - 6)
        cv2.rectangle(display, (x1, ly - th - 8), (min(w - 4, x1 + tw + 12), ly + 2), box_color, -1)
        cv2.putText(
            display,
            box_label,
            (x1 + 6, ly - 3),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.56,
            (15, 18, 22),
            2,
            cv2.LINE_AA,
        )

    # Top status banner
    banner_h = 108 if not debug_overlay else 136
    cv2.rectangle(display, (6, 6), (w - 6, banner_h), (18, 22, 28), -1)
    cv2.rectangle(display, (6, 6), (w - 6, banner_h), (60, 75, 95), 1)

    state_colors = {
        CVState.IDLE: (120, 240, 140),
        CVState.OBJECT_DETECTED: (0, 220, 255),
        CVState.CLASSIFY: (0, 180, 255),
        CVState.SORT: (255, 190, 50),
        CVState.WAIT_CLEAR: (220, 200, 90),
        CVState.ITEM_STUCK: (60, 60, 255),
        CVState.WAIT_REMOVE: (0, 165, 255),
    }
    st_color = state_colors.get(sm.state, (220, 220, 220))
    fw_tag = f"FW:{serial_mgr.firmware_mode}" if serial_mgr.connected else "SERIAL:OFFLINE"
    tune_tag = " [UNTUNED]" if "UNTUNED" in cfg.tuned_status else ""

    cv2.putText(
        display,
        f"STATE: {sm.state.value} | {fw_tag}{tune_tag}",
        (14, 28),
        cv2.FONT_HERSHEY_SIMPLEX,
        0.58,
        st_color,
        2,
        cv2.LINE_AA,
    )
    cv2.putText(
        display,
        sm.last_status_message[:74],
        (14, 52),
        cv2.FONT_HERSHEY_SIMPLEX,
        0.48,
        (235, 240, 245),
        1,
        cv2.LINE_AA,
    )
    q_str = (
        f" | Q:{uploader.queue_depth} Spool:{uploader.spooled_count()}"
        if uploader is not None
        else ""
    )
    cv2.putText(
        display,
        f"{bridge.backend_status_text[:58]}{q_str}",
        (14, 74),
        cv2.FONT_HERSHEY_SIMPLEX,
        0.45,
        (140, 245, 165),
        1,
        cv2.LINE_AA,
    )

    if last_decision is not None:
        probs_str = " ".join(f"{k[0].upper()}:{v * 100:.0f}%" for k, v in sorted(last_decision.prob_map.items()))
        unc_tag = " [UNCERTAIN]" if last_decision.is_uncertain else ""
        cv2.putText(
            display,
            f"LAST: {last_decision.routed_class.upper()} {last_decision.confidence * 100:.0f}%{unc_tag} ({probs_str})",
            (14, 96),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.46,
            (255, 225, 130),
            1,
            cv2.LINE_AA,
        )
    elif not has_baseline:
        cv2.putText(
            display,
            "NO BASELINE - CLEAR PLATE & PRESS [B]",
            (14, 96),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.50,
            (80, 120, 255),
            2,
            cv2.LINE_AA,
        )

    if debug_overlay:
        cv2.putText(
            display,
            f"DIFF:{presence.diff_ratio * 100:.2f}% (in>{cfg.presence.enter_ratio * 100:.1f}% out<{cfg.presence.exit_ratio * 100:.1f}%) "
            f"BLOB:{presence.max_contour_ratio * 100:.2f}% MOT:{presence.motion_ratio * 100:.2f}% GLARE:{presence.glare_ratio * 100:.1f}%",
            (14, 124),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.42,
            (160, 225, 255),
            1,
            cv2.LINE_AA,
        )

    # Prominent REMOVE ITEM banner after H-reset while plate occupied (A5)
    if sm.state == CVState.WAIT_REMOVE:
        cv2.rectangle(display, (12, h // 2 - 34), (w - 12, h // 2 + 34), (10, 110, 210), -1)
        cv2.rectangle(display, (12, h // 2 - 34), (w - 12, h // 2 + 34), (255, 255, 255), 2)
        cv2.putText(
            display,
            "REMOVE ITEM FROM PLATE",
            (28, h // 2 - 4),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.75,
            (255, 255, 255),
            2,
            cv2.LINE_AA,
        )
        cv2.putText(
            display,
            "Sorting paused after [H] reset. Resumes IDLE automatically once plate is empty.",
            (28, h // 2 + 22),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.44,
            (255, 245, 200),
            1,
            cv2.LINE_AA,
        )

    # Prominent ITEM STUCK banner (C10)
    if sm.is_stuck:
        cv2.rectangle(display, (12, h // 2 - 36), (w - 12, h // 2 + 36), (20, 20, 200), -1)
        cv2.rectangle(display, (12, h // 2 - 36), (w - 12, h // 2 + 36), (255, 255, 255), 2)
        cv2.putText(
            display,
            "ITEM STUCK ON PLATE - AUTO RE-SORT DISABLED",
            (28, h // 2 - 6),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.62,
            (255, 255, 255),
            2,
            cv2.LINE_AA,
        )
        cv2.putText(
            display,
            "Clear item or press [P]Paper [M]Metal [L]Plastic [O]Other [H]Reset",
            (28, h // 2 + 22),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.46,
            (255, 240, 180),
            1,
            cv2.LINE_AA,
        )

    # Always-visible PiP thumbnail showing the exact tight object crop sent to AI
    if last_ai_crop is not None and w > 220 and h > 240:
        thumb = cv2.resize(last_ai_crop, (112, 112), interpolation=cv2.INTER_AREA)
        tx, ty = w - 122, banner_h + 8
        display[ty : ty + 112, tx : tx + 112] = thumb
        cv2.rectangle(display, (tx, ty), (tx + 112, ty + 112), (0, 255, 0), 2)
        cv2.rectangle(display, (tx, ty), (tx + 74, ty + 18), (0, 255, 0), -1)
        cv2.putText(
            display,
            "AI CROP",
            (tx + 5, ty + 13),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.42,
            (10, 15, 20),
            1,
            cv2.LINE_AA,
        )

    # Compact always-visible key legend at bottom
    cv2.rectangle(display, (0, h - 26), (w, h), (18, 22, 28), -1)
    cv2.putText(
        display,
        "[S]Force [P]Paper [M]Metal [L]Plastic [O]Other [H]Reset [B]Baseline [D]Debug [Q]Quit",
        (10, h - 8),
        cv2.FONT_HERSHEY_SIMPLEX,
        0.41,
        (210, 220, 230),
        1,
        cv2.LINE_AA,
    )
    return display


def _capture_multiframe_baseline(cap: Any, count: int) -> list[Any]:
    frames = []
    for _ in range(max(1, count)):
        ok, f = cap.read()
        if ok and f is not None:
            frames.append(f)
    return frames


def main() -> None:
    import cv2
    import torch
    from torchvision import transforms

    from camera_utils import apply_software_normalization, open_camera_stable
    from operator_server import OperatorControlServer
    from train_compare import MODEL_DIR, build_model

    parser = argparse.ArgumentParser(description="EcoFlow Hardened CV + Arduino + Backend Bridge")
    parser.add_argument("--config", default=str(CV_ROOT / "config" / "cv_config.yaml"))
    parser.add_argument("--model", default=str(MODEL_DIR / "best_model.pt"))
    parser.add_argument("--port", default=None, help="Arduino COM port or 'auto'")
    parser.add_argument("--baud", type=int, default=None)
    parser.add_argument("--camera", default=None, help="Camera index (0, 1, ...) or 'auto' for external red-plate camera")
    parser.add_argument("--backend", choices=["dshow", "msmf", "any"], default=None)
    parser.add_argument("--api-base", default=None)
    parser.add_argument("--device-id", default=None)
    parser.add_argument("--empty-ref", default=str(CV_ROOT / "data" / "empty_reference.jpg"))
    parser.add_argument("--allow-without-id", action="store_true")
    parser.add_argument("--no-serial", action="store_true", help="Run camera+CV without Arduino serial")
    parser.add_argument("--debug", action="store_true", help="Start with debug overlay enabled")
    parser.add_argument(
        "--web-port",
        type=int,
        default=8000,
        help="Port for built-in basic 4-bin + logs website (0 to disable, default 8000)",
    )
    parser.add_argument(
        "--django",
        action="store_true",
        help="Also forward events to legacy Django backend API (default: standalone basic website)",
    )
    parser.add_argument(
        "--cloud-url",
        "--netlify-url",
        dest="netlify_url",
        default=DEFAULT_NETLIFY_URL,
        help="Live cloud dashboard URL to push 4-bin levels & logs (pass empty string to disable)",
    )
    parser.add_argument("--sync-token", default=DEFAULT_SYNC_TOKEN)
    args = parser.parse_args()

    cfg = load_cv_config(args.config)
    if args.port is not None:
        cfg.serial.port = args.port
    if args.baud is not None:
        cfg.serial.baud = args.baud
    if args.camera is not None:
        cam_arg = str(args.camera).strip().lower()
        cfg.camera.index = -1 if cam_arg == "auto" else int(cam_arg)
    if args.backend is not None:
        cfg.camera.backend = args.backend
    if args.api_base is not None:
        cfg.backend.api_base = args.api_base
    if args.device_id is not None:
        cfg.backend.device_id = args.device_id
    if args.allow_without_id:
        cfg.state_machine.require_user_id = False

    # Load model (CUDA preferred, safe CPU fallback)
    model_path = Path(args.model).expanduser().resolve()
    if not model_path.is_file():
        raise FileNotFoundError(f"Trained model checkpoint not found: {model_path}")

    device = torch.device("cuda:0" if torch.cuda.is_available() else "cpu")
    if device.type != "cuda":
        logger.warning("CUDA unavailable; falling back to CPU inference (slower).")

    checkpoint = torch.load(model_path, map_location="cpu", weights_only=True)
    model_name = str(checkpoint["model_name"])
    class_names = validate_model_classes(checkpoint["class_names"])
    img_size = int(checkpoint["img_size"])
    mean = checkpoint.get("mean", [0.485, 0.456, 0.406])
    std = checkpoint.get("std", [0.229, 0.224, 0.225])

    model = build_model(model_name, len(class_names), pretrained=False)
    state_dict = {
        k: (v.float() if hasattr(v, "is_floating_point") and v.is_floating_point() else v)
        for k, v in checkpoint["state_dict"].items()
    }
    model.load_state_dict(state_dict)
    model.to(device).eval()
    preprocess = transforms.Compose([
        transforms.Resize(int(img_size * 1.14)),
        transforms.CenterCrop(img_size),
        transforms.ToTensor(),
        transforms.Normalize(mean, std),
    ])

    audit_logger = EventAuditLogger(CV_ROOT / cfg.backend.event_log_file)
    uploader = ReliableBackendClient(cfg.backend) if args.django else None
    web_store = BasicDashboardStore(CV_ROOT / "logs" / "basic_web_logs.jsonl")
    sensor_filter = SensorFilterBank(cfg.sensors)
    detector = PresenceDetector(cfg.presence)
    sm = SorterStateMachine(cfg.state_machine, motion_max_ratio=cfg.presence.motion_max_ratio)

    empty_ref_path = Path(args.empty_ref).expanduser().resolve()
    if empty_ref_path.is_file():
        loaded_ref = cv2.imread(str(empty_ref_path))
        if loaded_ref is not None:
            detector.set_baseline(loaded_ref)
            logger.info("Loaded empty baseline from %s (press B under current lighting to refresh).", empty_ref_path)

    bridge = ArduinoBridgeState(
        backend=uploader,
        auto_start_session=cfg.backend.auto_start_session,
        bin_empty_cm=cfg.sensors.empty_cm,
        bin_full_cm=cfg.sensors.full_cm,
        sensor_filter=sensor_filter,
        audit_logger=audit_logger,
        web_store=web_store,
        on_sort_done_cb=sm.on_arduino_sort_done,
        award_points_on_override=cfg.override.award_points_on_override,
    )
    # Keep live camera open immediately so user can see tight object box & press [B] to calibrate
    bridge.camera_enabled = True

    serial_mgr = SerialManager(cfg.serial)
    action_queue: queue.Queue[dict[str, Any]] = queue.Queue(maxsize=32)

    cap: Any = None
    cam_report: Any = None
    debug_overlay = bool(args.debug)
    last_decision: BurstDecision | None = None
    last_ai_crop: Any = None
    last_diff_ratio: float = 0.0
    last_heartbeat_at: float = 0.0

    def status_provider() -> dict[str, Any]:
        now = time.monotonic()
        reading_age = None if bridge.last_sensor_at is None else round(now - bridge.last_sensor_at, 1)
        return {
            "cv_state": sm.state.value,
            "is_stuck": sm.is_stuck,
            "status_message": sm.last_status_message,
            "camera_ok": cap is not None and cap.isOpened(),
            "camera_report": cam_report.summary() if cam_report is not None else None,
            "has_baseline": detector.has_baseline,
            "require_user_id": cfg.state_machine.require_user_id,
            "serial_connected": serial_mgr.connected,
            "serial_port": serial_mgr.port_name,
            "serial_error": serial_mgr.last_error,
            "firmware_mode": serial_mgr.firmware_mode,
            "firmware_note": serial_mgr.firmware_note,
            "model_loaded": True,
            "model_name": model_name,
            "device": str(device),
            "tuned_status": cfg.tuned_status,
            "active_phone": bridge.active_phone,
            "active_session_id": bridge.active_session_id,
            "last_reading_age_s": reading_age,
            "last_fills": dict(bridge.last_fills),
            "last_sensor_statuses": dict(bridge.last_sensor_statuses),
            "diff_ratio": round(last_diff_ratio, 4),
            "upload_queue_depth": uploader.queue_depth if uploader is not None else 0,
            "spooled_events": uploader.spooled_count() if uploader is not None else 0,
            "metrics": {
                "model_invocations": sm.model_invocations,
                "serial_commands_sent": sm.serial_commands_sent,
                "uncertain_count": sm.uncertain_count,
                "override_count": sm.override_count,
                "stuck_count": sm.stuck_count,
                "drift_updates": detector.drift_updates_count,
            },
        }

    op_server = OperatorControlServer(
        host=cfg.override.operator_host,
        port=cfg.override.operator_port,
        token=cfg.override.operator_token,
        status_provider=status_provider,
        action_queue=action_queue,
    )
    op_port = op_server.start()

    web_server: BasicWebDashboardServer | None = None
    web_port_actual: int | None = None
    if args.web_port > 0:
        web_server = BasicWebDashboardServer(
            host="0.0.0.0",
            port=args.web_port,
            store=web_store,
            status_provider=status_provider,
            action_queue=action_queue,
        )
        web_port_actual = web_server.start()

    netlify_pusher: NetlifyStatePusher | None = None
    if (args.netlify_url or "").strip():
        netlify_pusher = NetlifyStatePusher(
            netlify_url=args.netlify_url.strip(),
            store=web_store,
            status_provider=status_provider,
            token=args.sync_token,
            interval_s=2.5,
        )
        netlify_pusher.start()

    web_store.add_log("system", f"EcoFlow started ({model_name} on {device})")

    print("=" * 76)
    print("ECOFLOW CV + ARDUINO + BASIC 4-BIN MONITOR")
    print(f"Model:    {model_name} ({device}) | Classes: {class_names}")
    print(f"Serial:   {'DISABLED (--no-serial)' if args.no_serial else cfg.serial.port + ' @ ' + str(cfg.serial.baud)}")
    if web_port_actual is not None:
        print(f"Website:  http://127.0.0.1:{web_port_actual}  (4-Bin Sensors + Logs)")
    if netlify_pusher is not None:
        print(f"Online:   {args.netlify_url}  (Live Cloud Dashboard)")
    if args.django:
        print(f"Django:   {cfg.backend.api_base} | Device: {cfg.backend.device_id}")
    print(f"Operator: http://{cfg.override.operator_host}:{op_port} (loopback only)")
    print("Flow:     1) Enter ID on LCD (#) -> 2) Put waste -> 3) AI boxes object & sorts")
    print("Keys:     [S]Force [P]Paper [M]Metal [L]Plastic [O]Other [H]Reset [B]Baseline [C]SwitchCam [D]Debug [Q]Quit")
    print("=" * 76)

    def execute_directive(directive: SortDirective) -> None:
        nonlocal last_decision, last_ai_crop
        if directive.kind == "none":
            return

        if directive.kind == "run_classify":
            is_force = directive.source == "manual_override" and directive.override_key == "S"
            decision, _, ai_crop = classify_burst_cropped(
                cap=cap,
                model=model,
                preprocess=preprocess,
                class_names=class_names,
                device=device,
                detector=detector,
                cfg=cfg,
                force_best=is_force,
            )
            if ai_crop is not None:
                last_ai_crop = ai_crop
            if decision is not None:
                last_decision = decision
            follow_up = sm.on_classification_complete(
                decision,
                source=directive.source,
                override_key=directive.override_key,
            )
            execute_directive(follow_up)
            return

        if directive.kind == "log_rejected_hold":
            audit_logger.record(
                {
                    "event": "uncertain_held",
                    "material": "other",
                    "confidence": round(directive.confidence, 4),
                    "source": directive.source,
                    "is_rejected": True,
                    "reason": directive.reason,
                    "prob_map": directive.prob_map,
                }
            )
            return

        if directive.kind == "send_command" and directive.serial_command and directive.cv_class:
            bridge.register_ai_send(
                directive.cv_class,
                directive.confidence,
                source=directive.source,
                override_key=directive.override_key,
                is_rejected=directive.is_rejected,
            )
            if args.no_serial:
                logger.info(
                    "[DRY-RUN] Would send %r for %s (source=%s, key=%s, conf=%.2f, rejected=%s)",
                    directive.serial_command,
                    directive.cv_class,
                    directive.source,
                    directive.override_key,
                    directive.confidence,
                    directive.is_rejected,
                )
                new_fill = web_store.record_sorted_item(directive.cv_class)
                web_store.add_log(
                    "sort",
                    f"[DRY-RUN] AI confirmed {directive.cv_class.upper()} ({directive.confidence * 100:.1f}%) -> '{directive.serial_command}' | {directive.cv_class.upper()} bin: {new_fill}% (+8%)",
                    user_id=bridge.active_phone,
                    material=directive.cv_class,
                    confidence=directive.confidence,
                    command=directive.serial_command,
                )
                sm.on_arduino_sort_done()
            else:
                if not serial_mgr.send_byte(directive.serial_command):
                    logger.error("Failed to send %r: serial disconnected", directive.serial_command)
                    web_store.add_log(
                        "system",
                        f"Failed to send '{directive.serial_command}' ({directive.cv_class.upper()}): Arduino disconnected",
                        user_id=bridge.active_phone,
                    )
                    sm.request_home_reset()
                else:
                    logger.info(
                        "Sent %r -> %s (source=%s, key=%s, conf=%.2f, rejected=%s)",
                        directive.serial_command,
                        directive.cv_class.upper(),
                        directive.source,
                        directive.override_key,
                        directive.confidence,
                        directive.is_rejected,
                    )

    window_name = "EcoFlow CV — Object Detection & Sorter"
    empty_red_streak = 0

    try:
        while True:
            now = time.monotonic()

            if not args.no_serial:
                if not serial_mgr.connected:
                    if serial_mgr.connect(now=now):
                        web_store.add_log(
                            "system",
                            f"Arduino connected on {serial_mgr.port_name}",
                        )
                        if netlify_pusher is not None:
                            netlify_pusher.trigger_now()
                serial_lines = serial_mgr.read_lines(now=now)
                for line in serial_lines:
                    bridge.handle_serial_line(line, async_identify=True)
                if serial_lines and netlify_pusher is not None:
                    netlify_pusher.trigger_now()
                serial_mgr.tick_firmware_and_polling(is_idle=sm.is_idle, now=now)

            # Periodic heartbeat to optional Django backend every 5s
            if uploader is not None and now - last_heartbeat_at >= 5.0:
                last_heartbeat_at = now
                uploader.enqueue_heartbeat(status_provider())

            if cap is None:
                try:
                    cap, cam_report = open_camera_stable(cfg.camera)
                    logger.info("Camera ready: %s", cam_report.summary())
                except Exception as exc:
                    logger.error("Camera open failed: %s", exc)
                    time.sleep(1.0)
                    continue

            ok, frame = cap.read()
            if not ok or frame is None:
                logger.warning("Camera frame read failed; retrying...")
                time.sleep(0.05)
                continue

            if cfg.camera.software_wb_norm and cam_report and not cam_report.exposure_lock_supported:
                frame = apply_software_normalization(frame)

            pres = detector.analyze(frame, include_debug=debug_overlay)
            last_diff_ratio = pres.diff_ratio

            # Keep live AI crop preview synchronized whenever an object is detected on the plate
            if pres.is_present and pres.bbox_xyxy is not None:
                last_ai_crop = crop_detected_object(
                    frame,
                    pres.bbox_xyxy,
                    roi_center_xy=pres.roi_center_xy,
                    roi_radius_px=pres.roi_radius_px,
                )

            # Process any pending web/operator HTTP actions
            while True:
                try:
                    op_req = action_queue.get_nowait()
                except queue.Empty:
                    break
                act = op_req["action"]
                logger.info("Action received: %s (actor=%s)", act, op_req.get("actor"))
                if act == "poll_sensors":
                    bridge._force_next_sensor_log = True
                    if not args.no_serial and serial_mgr.connected and sm.is_idle:
                        serial_mgr.send_byte("r")
                elif act == "force_sort":
                    execute_directive(sm.request_force_sort())
                elif act in OPERATOR_ACTION_TO_CLASS:
                    key_map = {"manual_paper": "P", "manual_metal": "M", "manual_plastic": "L", "manual_other": "O"}
                    execute_directive(sm.request_manual_sort(key_map[act]))
                elif act == "reset":
                    sm.request_home_reset(plate_is_empty=(not detector.has_baseline or pres.is_empty))
                    bridge.pending_ai = None
                    audit_logger.record({"event": "operator_reset", "source": "manual_override", "override_key": "H"})
                elif act == "rebaseline":
                    frames = _capture_multiframe_baseline(cap, cfg.presence.baseline_capture_frames)
                    if frames:
                        med = detector.set_baseline_from_frames(frames)
                        empty_ref_path.parent.mkdir(parents=True, exist_ok=True)
                        cv2.imwrite(str(empty_ref_path), med)
                        sm.on_baseline_recaptured()
                        audit_logger.record({"event": "rebaseline", "source": "manual_override", "override_key": "B"})
                        web_store.add_log("system", "Empty red-plate baseline re-calibrated")

            if detector.has_baseline:
                # Auto-recover from servo return backlash or ambient sunlight shift on empty red plate:
                # If the plate is completely still and contains ONLY red-plate pixels + LED glare
                # (no real waste object), silently refresh the baseline so ITEM_STUCK never fires falsely.
                settled_after_throw = (
                    sm.state == CVState.WAIT_CLEAR
                    and (
                        now - (sm.sort_finished_at if sm.sort_finished_at is not None else sm.state_entered_at)
                    ) >= float(cfg.state_machine.post_throw_settle_s)
                )
                need_empty_plate_check = (
                    sm.state == CVState.ITEM_STUCK
                    or settled_after_throw
                    or (sm.state == CVState.OBJECT_DETECTED and not pres.is_empty)
                )
                if (
                    need_empty_plate_check
                    and not pres.is_empty
                    and pres.motion_ratio <= cfg.presence.motion_max_ratio
                    and detector.is_plate_only_red_or_glare(frame)
                ):
                    empty_red_streak += 1
                    if empty_red_streak >= 5:
                        empty_red_streak = 0
                        detector.set_baseline(frame)
                        sm.on_baseline_recaptured()
                        last_ai_crop = None
                        logger.info("Auto-refreshed empty red-plate baseline (prevented false ITEM_STUCK/drift).")
                        pres = detector.analyze(frame, include_debug=debug_overlay)
                else:
                    empty_red_streak = 0

                # Strict flow: wait for User ID from Arduino LCD/keypad before sorting
                user_ready = (not cfg.state_machine.require_user_id) or (bridge.active_phone is not None)
                directive = sm.step(pres, user_ready=user_ready, now=now)
                execute_directive(directive)

                # Safe slow drift adaptation ONLY during sustained confirmed-empty IDLE
                detector.maybe_adapt_baseline(frame, pres, state_is_idle=sm.is_idle, now=now)

            hud = draw_hud(
                frame,
                presence=pres,
                sm=sm,
                bridge=bridge,
                serial_mgr=serial_mgr,
                uploader=uploader,
                cfg=cfg,
                debug_overlay=debug_overlay,
                last_decision=last_decision,
                last_ai_crop=last_ai_crop,
                has_baseline=detector.has_baseline,
            )
            cv2.imshow(window_name, hud)

            key = cv2.waitKey(1) & 0xFF
            if key == 255:
                continue
            ch = chr(key).upper() if 32 <= key < 127 else ""
            if ch == "Q":
                logger.info("Q pressed -> clean shutdown.")
                break
            elif ch == "C":
                cur_idx = cam_report.camera_index if cam_report is not None else max(0, cfg.camera.index)
                next_idx = 1 if cur_idx == 0 else 0
                if cap is not None:
                    cap.release()
                    cap = None
                cfg.camera.index = next_idx
                logger.info("Switching camera: %d -> %d", cur_idx, next_idx)
                web_store.add_log("system", f"Switched camera to index {next_idx} [C]")
            elif ch == "D":
                debug_overlay = not debug_overlay
                logger.info("Debug overlay: %s", "ON" if debug_overlay else "OFF")
            elif ch == "B":
                frames = _capture_multiframe_baseline(cap, cfg.presence.baseline_capture_frames)
                if frames:
                    med = detector.set_baseline_from_frames(frames)
                    empty_ref_path.parent.mkdir(parents=True, exist_ok=True)
                    cv2.imwrite(str(empty_ref_path), med)
                    sm.on_baseline_recaptured()
                    audit_logger.record({"event": "rebaseline", "source": "manual_override", "override_key": "B"})
                    web_store.add_log("system", "Empty red-plate baseline re-calibrated [B]")
                    logger.info("Re-captured %d-frame median empty baseline -> %s", len(frames), empty_ref_path)
            elif ch == "H":
                sm.request_home_reset(plate_is_empty=(not detector.has_baseline or pres.is_empty))
                bridge.pending_ai = None
                audit_logger.record({"event": "operator_reset", "source": "manual_override", "override_key": "H"})
            elif ch == "S":
                execute_directive(sm.request_force_sort())
            elif ch in MANUAL_HOTKEY_TO_CLASS:
                execute_directive(sm.request_manual_sort(ch))

    finally:
        if netlify_pusher is not None:
            netlify_pusher.stop()
        if web_server is not None:
            web_server.stop()
        op_server.stop()
        if uploader is not None:
            uploader.stop()
        serial_mgr.close()
        if cap is not None:
            cap.release()
        cv2.destroyAllWindows()
        logger.info("EcoFlow bridge shut down cleanly.")


if __name__ == "__main__":
    main()
