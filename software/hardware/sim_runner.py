"""Built-in DEMO DATA simulator runner for live demos without physical Arduino hardware.

Strictly isolates simulated rows with is_demo=True (badged DEMO DATA in UI, never mixed
with real hardware bins or real student points).
"""
from __future__ import annotations

import logging
import random
import threading
import time

from django.db import close_old_connections

logger = logging.getLogger("ecoflow.simulator")

_lock = threading.Lock()
_stop_event = threading.Event()
_thread: threading.Thread | None = None

DEMO_BINS_SPEC = [
    ("sim-bin-cafeteria", "Demo Bin - Main Cafeteria", "Main Cafeteria Plaza", 120.0, 90.0),
    ("sim-bin-cs", "Demo Bin - CS Building", "CS Faculty Entrance", 260.0, 140.0),
    ("sim-bin-library", "Demo Bin - Central Library", "Central Library Hall", 180.0, 210.0),
]


def is_simulator_running() -> bool:
    with _lock:
        return _thread is not None and _thread.is_alive() and not _stop_event.is_set()


def ensure_demo_bins():
    from bins.models import Bin

    bins = []
    for dev_id, name, loc, x, y in DEMO_BINS_SPEC:
        obj, _ = Bin.objects.get_or_create(
            device_id=dev_id,
            defaults={
                "name": name,
                "location": loc,
                "status": "online",
                "x_pos": x,
                "y_pos": y,
                "is_demo": True,
            },
        )
        if not obj.is_demo:
            obj.is_demo = True
            obj.save(update_fields=["is_demo"])
        bins.append(obj)
    return bins


def run_simulator_tick(rng: random.Random | None = None) -> None:
    """Execute one realistic simulator tick across DEMO bins."""
    from hardware.models import DeviceHealth, SensorReading
    from hardware.services import process_and_store_sensor_reading
    from waste.services import record_waste_event
    from django.utils import timezone

    rng = rng or random.Random()
    demo_bins = ensure_demo_bins()
    target_bin = rng.choice(demo_bins)

    latest = SensorReading.objects.filter(bin=target_bin, is_demo=True).order_by("-created_at").first()
    base_fills = {
        "paper": (latest.paper_fill if latest and latest.paper_fill is not None else rng.randint(15, 55)),
        "plastic": (latest.plastic_fill if latest and latest.plastic_fill is not None else rng.randint(20, 65)),
        "metal": (latest.metal_fill if latest and latest.metal_fill is not None else rng.randint(10, 45)),
        "other": (latest.other_fill if latest and latest.other_fill is not None else rng.randint(5, 35)),
    }

    chosen_mat = rng.choices(["plastic", "paper", "metal", "other"], weights=[40, 30, 18, 12], k=1)[0]
    is_rejected = chosen_mat == "other" and rng.random() < 0.45
    conf = round(rng.uniform(0.45, 0.68), 3) if is_rejected else round(rng.uniform(0.76, 0.98), 3)

    # Bump chosen compartment fill gradually; reset if "emptied" past 96%
    new_fills: dict[str, int] = {}
    for comp, val in base_fills.items():
        if comp == chosen_mat:
            nxt = val + rng.randint(2, 6)
            if nxt > 96:
                nxt = rng.randint(8, 18)  # simulated collection
            new_fills[comp] = nxt
        else:
            new_fills[comp] = min(98, max(0, val + rng.randint(0, 1)))

    record_waste_event(
        bin_obj=target_bin,
        material=chosen_mat,
        confidence=conf,
        source="simulator",
        is_rejected=is_rejected,
        is_demo=True,
        award_points=False,
    )

    # Convert simulated fill % back to realistic distances (cm) for calibration consistency
    raw_cm = {}
    for comp, pct in new_fills.items():
        empty_cm, full_cm = target_bin.get_calibration(comp)
        raw_cm[comp] = round(empty_cm - (pct / 100.0) * (empty_cm - full_cm), 1)

    process_and_store_sensor_reading(
        target_bin,
        fills=new_fills,
        raw_distances_cm=raw_cm,
        is_demo=True,
    )

    health, _ = DeviceHealth.objects.get_or_create(bin=target_bin)
    health.serial_connected = False
    health.firmware_mode = "simulator"
    health.firmware_note = "DEMO DATA simulator active"
    health.camera_ok = False
    health.model_loaded = False
    health.cv_state = "SIMULATOR"
    health.last_heartbeat_at = timezone.now()
    health.save()


def _loop(interval_s: float) -> None:
    rng = random.Random()
    logger.info("EcoFlow DEMO simulator started (interval=%.1fs).", interval_s)
    while not _stop_event.is_set():
        try:
            close_old_connections()
            from hardware.models import SystemSettings

            if not SystemSettings.load().simulator_enabled:
                break
            run_simulator_tick(rng)
        except Exception as exc:
            logger.warning("Simulator tick error: %s", exc)
        _stop_event.wait(timeout=interval_s)
    logger.info("EcoFlow DEMO simulator stopped.")


def start_simulator(interval_s: float = 4.0) -> None:
    global _thread
    with _lock:
        if _thread is not None and _thread.is_alive():
            return
        _stop_event.clear()
        _thread = threading.Thread(target=_loop, args=(interval_s,), name="ecoflow-sim", daemon=True)
        _thread.start()


def stop_simulator() -> None:
    with _lock:
        _stop_event.set()
