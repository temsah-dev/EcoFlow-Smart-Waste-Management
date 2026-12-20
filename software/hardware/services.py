"""Sensor processing, blind-zone detection, alert evaluation, stale checks, and live snapshots (C6)."""
from __future__ import annotations

import threading
import time
from typing import Any

from django.conf import settings as django_settings
from django.db import connection
from django.utils import timezone

from bins.models import Bin
from hardware.models import Alert, DeviceHealth, SensorReading, SystemSettings
from waste.models import WasteTransaction

COMPARTMENTS = ("paper", "plastic", "metal", "other")
BLIND_ZONE_HIGH_PCT = 85
BLIND_ZONE_MIN_CM = 5.0

_stale_check_lock = threading.Lock()
_last_stale_check_at: float = 0.0
_snapshot_lock = threading.Lock()


def distance_to_fill_percent(
    distance_cm: float | None,
    empty_cm: float = 40.0,
    full_cm: float = 5.0,
) -> int | None:
    """Convert valid distance (cm) to fill % (0..100). Invalid -> None ('no data'), NEVER 0% (C6)."""
    if distance_cm is None:
        return None
    try:
        d = float(distance_cm)
    except (TypeError, ValueError):
        return None
    if d < 2.0 or d > 400.0:
        return None
    if empty_cm <= full_cm:
        return None
    ratio = (empty_cm - d) / (empty_cm - full_cm)
    return int(round(max(0.0, min(1.0, ratio)) * 100.0))


def _normalize_fill(value: Any) -> int | None:
    if value is None or value == "":
        return None
    try:
        iv = int(round(float(value)))
    except (TypeError, ValueError):
        return None
    if iv < 0 or iv > 100:
        return None
    return iv


def _normalize_cm(value: Any) -> float | None:
    if value is None or value == "":
        return None
    try:
        fv = float(value)
    except (TypeError, ValueError):
        return None
    if fv < 2.0 or fv > 400.0:
        return None
    return round(fv, 2)


def _upsert_alert(
    *,
    bin_obj: Bin,
    compartment: str,
    alert_type: str,
    severity: str,
    message: str,
    is_demo: bool,
) -> Alert:
    existing = Alert.objects.filter(
        bin=bin_obj,
        compartment=compartment,
        alert_type=alert_type,
        is_resolved=False,
    ).first()
    if existing is not None:
        if existing.message != message or existing.severity != severity:
            existing.message = message
            existing.severity = severity
            existing.save(update_fields=["message", "severity"])
        return existing
    return Alert.objects.create(
        bin=bin_obj,
        compartment=compartment,
        alert_type=alert_type,
        severity=severity,
        message=message,
        is_demo=is_demo,
    )


def _resolve_alerts(bin_obj: Bin, compartment: str, alert_types: list[str]) -> None:
    Alert.objects.filter(
        bin=bin_obj,
        compartment=compartment,
        alert_type__in=alert_types,
        is_resolved=False,
    ).update(is_resolved=True, resolved_at=timezone.now())


def process_and_store_sensor_reading(
    bin_obj: Bin,
    *,
    fills: dict[str, Any] | None = None,
    raw_distances_cm: dict[str, Any] | None = None,
    compartment_statuses: dict[str, str] | None = None,
    is_demo: bool = False,
) -> SensorReading:
    """Validate, calibrate, apply blind-zone checks, store SensorReading, and update Alerts."""
    fills = fills or {}
    raw_distances_cm = raw_distances_cm or {}
    compartment_statuses = compartment_statuses or {}

    prev_valid_reading = (
        SensorReading.objects.filter(bin=bin_obj, is_legacy_unreliable=False)
        .order_by("-created_at")
        .first()
    )

    stored_fills: dict[str, int | None] = {}
    stored_cm: dict[str, float | None] = {}
    stored_status: dict[str, str] = {}

    for comp in COMPARTMENTS:
        cm = _normalize_cm(raw_distances_cm.get(comp))
        if cm is not None:
            empty_cm, full_cm = bin_obj.get_calibration(comp)
            pct = distance_to_fill_percent(cm, empty_cm=empty_cm, full_cm=full_cm)
        else:
            pct = _normalize_fill(fills.get(comp))

        incoming_status = str(compartment_statuses.get(comp, "")).strip()
        if pct is not None:
            st = "ok"
        elif incoming_status == "possibly_full_blind_zone":
            st = "possibly_full_blind_zone"
        else:
            prev_pct = getattr(prev_valid_reading, f"{comp}_fill", None) if prev_valid_reading else None
            prev_st = getattr(prev_valid_reading, f"{comp}_status", "") if prev_valid_reading else ""
            if (prev_pct is not None and prev_pct >= BLIND_ZONE_HIGH_PCT) or prev_st == "possibly_full_blind_zone":
                st = "possibly_full_blind_zone"
            else:
                st = "no_data"

        stored_fills[comp] = pct
        stored_cm[comp] = cm
        stored_status[comp] = st

    now = timezone.now()
    demo_flag = bool(is_demo or bin_obj.is_demo)

    reading = SensorReading.objects.create(
        bin=bin_obj,
        paper_fill=stored_fills["paper"],
        plastic_fill=stored_fills["plastic"],
        metal_fill=stored_fills["metal"],
        other_fill=stored_fills["other"],
        paper_cm=stored_cm["paper"],
        plastic_cm=stored_cm["plastic"],
        metal_cm=stored_cm["metal"],
        other_cm=stored_cm["other"],
        paper_status=stored_status["paper"],
        plastic_status=stored_status["plastic"],
        metal_status=stored_status["metal"],
        other_status=stored_status["other"],
        is_demo=demo_flag,
        is_legacy_unreliable=False,
    )

    bin_obj.status = "online"
    bin_obj.last_seen_at = now
    bin_obj.save(update_fields=["status", "last_seen_at"])

    health, _ = DeviceHealth.objects.get_or_create(bin=bin_obj)
    health.last_reading_at = now
    health.save(update_fields=["last_reading_at"])

    _resolve_alerts(bin_obj, "system", ["offline"])

    warn_thr = int(bin_obj.warning_threshold)
    crit_thr = int(bin_obj.critical_threshold)
    for comp in COMPARTMENTS:
        pct = stored_fills[comp]
        st = stored_status[comp]
        if st == "possibly_full_blind_zone":
            _upsert_alert(
                bin_obj=bin_obj,
                compartment=comp,
                alert_type="blind_zone",
                severity="critical",
                message=f"{bin_obj.name} ({comp}): possibly full (sensor blind zone — invalid readings after >={BLIND_ZONE_HIGH_PCT}%)",
                is_demo=demo_flag,
            )
        elif pct is not None:
            _resolve_alerts(bin_obj, comp, ["blind_zone"])
            if pct >= crit_thr:
                _resolve_alerts(bin_obj, comp, ["warning"])
                _upsert_alert(
                    bin_obj=bin_obj,
                    compartment=comp,
                    alert_type="critical",
                    severity="critical",
                    message=f"{bin_obj.name} ({comp}) reached {pct}% (>= {crit_thr}% critical threshold)",
                    is_demo=demo_flag,
                )
            elif pct >= warn_thr:
                _resolve_alerts(bin_obj, comp, ["critical"])
                _upsert_alert(
                    bin_obj=bin_obj,
                    compartment=comp,
                    alert_type="warning",
                    severity="warning",
                    message=f"{bin_obj.name} ({comp}) reached {pct}% (>= {warn_thr}% warning threshold)",
                    is_demo=demo_flag,
                )
            else:
                _resolve_alerts(bin_obj, comp, ["warning", "critical"])

    return reading


def evaluate_bin_online_status(bin_obj: Bin, health: DeviceHealth | None, stale_s: int, now=None) -> tuple[bool, float | None, str]:
    """Determine online status, last-contact age, and graceful legacy firmware note (A4)."""
    now = now or timezone.now()
    last_contact = bin_obj.last_seen_at
    if health and health.last_heartbeat_at:
        if last_contact is None or health.last_heartbeat_at > last_contact:
            last_contact = health.last_heartbeat_at

    if last_contact is None:
        return False, None, "no telemetry yet"

    age_s = max(0.0, (now - last_contact).total_seconds())
    is_online = age_s <= float(stale_s)
    if is_online:
        if health and health.firmware_mode == "legacy":
            return True, round(age_s, 1), "updates after each throw"
        return True, round(age_s, 1), "live telemetry"
    return False, round(age_s, 1), f"stale ({int(age_s)}s without update)"


def check_stale_bins(force: bool = False) -> None:
    global _last_stale_check_at
    now_mono = time.monotonic()
    if not force and (now_mono - _last_stale_check_at) < 5.0:
        return
    if not _stale_check_lock.acquire(blocking=force):
        return
    try:
        _last_stale_check_at = time.monotonic()
        cfg = SystemSettings.load()
        stale_s = max(10, int(cfg.stale_timeout_seconds))
        now = timezone.now()

        for bin_obj in Bin.objects.all():
            health = DeviceHealth.objects.filter(bin=bin_obj).first()
            is_online, age_s, _ = evaluate_bin_online_status(bin_obj, health, stale_s, now=now)
            if not is_online and bin_obj.status == "online":
                bin_obj.status = "offline"
                bin_obj.save(update_fields=["status"])
                _upsert_alert(
                    bin_obj=bin_obj,
                    compartment="system",
                    alert_type="offline",
                    severity="warning",
                    message=f"{bin_obj.name} offline (no telemetry for {int(age_s or stale_s)}s)",
                    is_demo=bin_obj.is_demo,
                )
    finally:
        _stale_check_lock.release()


def _fill_level_class(pct: int | None, status_str: str, warn_thr: int, crit_thr: int) -> str:
    if status_str == "possibly_full_blind_zone":
        return "critical"
    if pct is None or status_str in ("no_data", "legacy_unreliable"):
        return "nodata"
    if pct >= crit_thr:
        return "critical"
    if pct >= warn_thr:
        return "warning"
    return "ok"


def build_live_snapshot(include_demo: bool = True) -> dict[str, Any]:
    with _snapshot_lock:
        return _build_live_snapshot_unlocked(include_demo=include_demo)


def _build_live_snapshot_unlocked(include_demo: bool = True) -> dict[str, Any]:
    check_stale_bins()
    cfg = SystemSettings.load()
    stale_s = max(10, int(cfg.stale_timeout_seconds))
    now = timezone.now()

    bins_qs = Bin.objects.all().order_by("is_demo", "id")
    if not include_demo:
        bins_qs = bins_qs.filter(is_demo=False)

    bins_data: list[dict[str, Any]] = []
    for b in bins_qs:
        health = DeviceHealth.objects.filter(bin=b).first()
        latest_reading = SensorReading.objects.filter(bin=b).order_by("-created_at").first()
        is_online, age_s, contact_note = evaluate_bin_online_status(b, health, stale_s, now=now)
        reading_age_s = (
            round(max(0.0, (now - latest_reading.created_at).total_seconds()), 1)
            if latest_reading
            else None
        )

        compartments: dict[str, dict[str, Any]] = {}
        for comp in COMPARTMENTS:
            if latest_reading is None:
                pct = None
                cm = None
                st = "no_data"
            elif latest_reading.is_legacy_unreliable:
                pct = None
                cm = None
                st = "legacy_unreliable"
            else:
                pct = getattr(latest_reading, f"{comp}_fill")
                cm = getattr(latest_reading, f"{comp}_cm")
                st = getattr(latest_reading, f"{comp}_status")

            compartments[comp] = {
                "fill_percent": pct,
                "distance_cm": cm,
                "status": st,
                "level": _fill_level_class(pct, st, b.warning_threshold, b.critical_threshold),
                "display_text": (
                    f"{pct}%"
                    if pct is not None
                    else (
                        "Possibly full (blind zone)"
                        if st == "possibly_full_blind_zone"
                        else ("Legacy/unreliable" if st == "legacy_unreliable" else "No data")
                    )
                ),
            }

        bins_data.append(
            {
                "id": b.id,
                "name": b.name,
                "device_id": b.device_id,
                "location": b.location,
                "online": is_online,
                "status": "online" if is_online else "offline",
                "data_badge": "DEMO DATA" if b.is_demo else "LIVE",
                "is_demo": b.is_demo,
                "warning_threshold": b.warning_threshold,
                "critical_threshold": b.critical_threshold,
                "last_contact_age_s": age_s,
                "last_reading_age_s": reading_age_s,
                "last_reading_at": latest_reading.created_at.isoformat() if latest_reading else None,
                "firmware_mode": health.firmware_mode if health else "legacy",
                "firmware_note": health.firmware_note if health else "updates after each throw",
                "contact_note": contact_note,
                "cv_state": health.cv_state if health else "UNKNOWN",
                "is_stuck": bool(health.is_stuck) if health else False,
                "compartments": compartments,
            }
        )

    active_alerts = [
        {
            "id": a.id,
            "bin_id": a.bin_id,
            "bin_name": a.bin.name,
            "compartment": a.compartment,
            "alert_type": a.alert_type,
            "severity": a.severity,
            "message": a.message,
            "is_acknowledged": a.is_acknowledged,
            "is_demo": a.is_demo,
            "data_badge": "DEMO DATA" if a.is_demo else "LIVE",
            "created_at": a.created_at.isoformat(),
        }
        for a in Alert.objects.select_related("bin").filter(is_resolved=False)[:30]
    ]

    recent_events = [
        {
            "id": tx.id,
            "bin_name": tx.bin.name,
            "material": tx.material,
            "confidence": round(float(tx.confidence), 3),
            "points": tx.points,
            "source": tx.source,
            "override_key": tx.override_key,
            "is_rejected": tx.is_rejected,
            "is_demo": tx.is_demo,
            "data_badge": "DEMO DATA" if tx.is_demo else "LIVE",
            "user_phone": tx.user.phone_number if tx.user else "—",
            "created_at": tx.created_at.isoformat(),
        }
        for tx in WasteTransaction.objects.select_related("bin", "user").order_by("-created_at")[:15]
    ]

    from hardware.sim_runner import is_simulator_running

    return {
        "server_time_utc": now.isoformat(),
        "simulator_enabled": bool(cfg.simulator_enabled or is_simulator_running()),
        "bins": bins_data,
        "alerts": active_alerts,
        "recent_events": recent_events,
    }


def build_health_payload() -> dict[str, Any]:
    db_ok = True
    try:
        with connection.cursor() as cur:
            cur.execute("SELECT 1")
    except Exception:
        db_ok = False

    cfg = SystemSettings.load()
    now = timezone.now()
    primary_bin = Bin.objects.filter(is_demo=False).order_by("id").first()
    health = DeviceHealth.objects.filter(bin=primary_bin).first() if primary_bin else None
    latest_reading = (
        SensorReading.objects.filter(bin=primary_bin, is_legacy_unreliable=False)
        .order_by("-created_at")
        .first()
        if primary_bin
        else None
    )

    hb_age = (
        round((now - health.last_heartbeat_at).total_seconds(), 1)
        if (health and health.last_heartbeat_at)
        else None
    )
    reading_age = (
        round((now - latest_reading.created_at).total_seconds(), 1)
        if latest_reading
        else None
    )
    bridge_fresh = hb_age is not None and hb_age <= max(20, cfg.stale_timeout_seconds)

    from hardware.sim_runner import is_simulator_running

    return {
        "status": "ok" if db_ok else "degraded",
        "server_time_utc": now.isoformat(),
        "db_ok": db_ok,
        "simulator_enabled": bool(cfg.simulator_enabled or is_simulator_running()),
        "device_token_required": bool(getattr(django_settings, "ECOFLOW_REQUIRE_DEVICE_TOKEN", True)),
        "primary_bin": primary_bin.device_id if primary_bin else None,
        "bridge_connected": bridge_fresh,
        "last_heartbeat_age_s": hb_age,
        "last_reading_age_s": reading_age,
        "serial_connected": bool(health.serial_connected and bridge_fresh) if health else False,
        "serial_port": health.serial_port if health else "",
        "firmware_mode": health.firmware_mode if health else "legacy",
        "firmware_note": health.firmware_note if health else "updates after each throw",
        "camera_ok": bool(health.camera_ok and bridge_fresh) if health else False,
        "camera_report": health.camera_report if health else "",
        "model_loaded": bool(health.model_loaded and bridge_fresh) if health else False,
        "model_name": health.model_name if health else "",
        "cv_state": health.cv_state if (health and bridge_fresh) else "BRIDGE_OFFLINE",
        "is_stuck": bool(health.is_stuck and bridge_fresh) if health else False,
        "tuned_status": health.tuned_status if health else "UNTUNED_CONSERVATIVE_DEFAULTS",
        "upload_queue_depth": health.upload_queue_depth if health else 0,
        "spooled_events": health.spooled_events if health else 0,
    }
