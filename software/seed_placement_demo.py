"""Documented seed script for multi-location DEMO DATA campus analytics & placement.

Rule #4 & C16:
- Every record created by this script is strictly tagged `is_demo=True` (badged DEMO DATA).
- NEVER modifies or mixes with the real physical bin (`ecoflow-bin-01`) or real student accounts.
- Safe to re-run (idempotent via fixed device_ids and cleanup of previous seeded demo rows).
"""
from __future__ import annotations

import os
import random
import sys
from datetime import timedelta
from pathlib import Path

SOFTWARE_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(SOFTWARE_DIR))
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")

import django

django.setup()

from django.utils import timezone
from bins.models import Bin
from hardware.models import SensorReading
from placement.models import CampusObject, CampusRoad
from waste.models import WasteTransaction


def seed_demo_campus(reset: bool = False) -> None:
    if reset:
        CampusRoad.objects.filter(is_demo=True).delete()
        CampusObject.objects.filter(is_demo=True).delete()
        WasteTransaction.objects.filter(is_demo=True).delete()
        SensorReading.objects.filter(is_demo=True).delete()
        Bin.objects.filter(is_demo=True).delete()

    # 1. Seed schematic campus POIs (ASSUMED demand weights) if none exist
    if not CampusObject.objects.exists():
        objs = {
            "gate": CampusObject.objects.create(obj_type="gate", label="Main Gate", x=100, y=230, weight=2, is_demo=True),
            "cs": CampusObject.objects.create(obj_type="lecture_building", label="CS Faculty", x=240, y=130, weight=6, is_demo=True),
            "cafe": CampusObject.objects.create(obj_type="cafeteria", label="Central Cafeteria", x=420, y=120, weight=9, is_demo=True),
            "plaza": CampusObject.objects.create(obj_type="gathering_area", label="Student Plaza", x=390, y=270, weight=7, is_demo=True),
            "lib": CampusObject.objects.create(obj_type="library", label="Main Library", x=620, y=150, weight=4, is_demo=True),
            "admin": CampusObject.objects.create(obj_type="admin_building", label="Admin Building", x=640, y=330, weight=2, is_demo=True),
        }
        roads = [
            ("gate", "cs", 45),
            ("gate", "plaza", 60),
            ("cs", "cafe", 40),
            ("cs", "plaza", 35),
            ("cafe", "plaza", 30),
            ("cafe", "lib", 50),
            ("plaza", "admin", 55),
            ("lib", "admin", 42),
        ]
        for a, b, dist_m in roads:
            CampusRoad.objects.create(from_object=objs[a], to_object=objs[b], length_m=dist_m, is_demo=True)
        print("Seeded 6 campus POIs and 8 roads (DEMO DATA / ASSUMED weights).")

    # 2. Seed 3 realistic multi-location DEMO bins with distinct profiles:
    #    - Cafeteria (overloaded -> ADD A BIN HERE)
    #    - Student Plaza (steady fast fill -> INCREASE COLLECTION FREQUENCY)
    #    - Admin Corridor (rarely used -> RELOCATE / REMOVE)
    profiles = [
        ("demo-cafeteria-01", "Demo Bin - Cafeteria", "Central Cafeteria Exit", 435.0, 145.0, 62, 11.5, 4),
        ("demo-plaza-02", "Demo Bin - Student Plaza", "Student Plaza North", 375.0, 250.0, 28, 7.2, 1),
        ("demo-admin-03", "Demo Bin - Admin Corridor", "Admin Building East", 650.0, 315.0, 2, 0.6, 0),
    ]
    rng = random.Random(2026)
    now = timezone.now()

    for dev_id, name, loc, x, y, items_per_day, rate_hr, overflows in profiles:
        b, _ = Bin.objects.get_or_create(
            device_id=dev_id,
            defaults={
                "name": name,
                "location": loc,
                "status": "online",
                "x_pos": x,
                "y_pos": y,
                "last_seen_at": now,
                "is_demo": True,
            },
        )
        if SensorReading.objects.filter(bin=b, is_demo=True).count() < 12:
            # Generate 7-day realistic fill progression
            fill = 15
            for step in range(28):
                ts = now - timedelta(hours=(28 - step) * 6)
                fill = min(98, int(round(fill + rate_hr * 1.4)))
                if overflows > 0 and step % max(4, 28 // (overflows + 1)) == 0:
                    fill = 94
                r = SensorReading.objects.create(
                    bin=b,
                    paper_fill=max(5, fill - rng.randint(5, 18)),
                    plastic_fill=fill,
                    metal_fill=max(5, fill - rng.randint(10, 25)),
                    other_fill=max(3, fill - rng.randint(20, 35)),
                    paper_status="ok",
                    plastic_status="ok",
                    metal_status="ok",
                    other_status="ok",
                    is_demo=True,
                )
                SensorReading.objects.filter(pk=r.pk).update(created_at=ts)
                if fill >= 92:
                    fill = 12  # simulated collection

        if WasteTransaction.objects.filter(bin=b, is_demo=True).count() < items_per_day * 3:
            total = int(items_per_day * 7)
            for i in range(total):
                mat = rng.choices(["plastic", "paper", "metal", "other"], weights=[42, 30, 18, 10], k=1)[0]
                is_rej = mat == "other" and rng.random() < 0.4
                ts = now - timedelta(
                    days=rng.randint(0, 6),
                    hours=rng.choice([10, 11, 12, 13, 14, 15, 16]),
                    minutes=rng.randint(0, 59),
                )
                tx = WasteTransaction.objects.create(
                    bin=b,
                    material=mat,
                    confidence=round(rng.uniform(0.45, 0.65) if is_rej else rng.uniform(0.78, 0.98), 3),
                    points=0,
                    source="simulator",
                    is_rejected=is_rej,
                    is_demo=True,
                )
                WasteTransaction.objects.filter(pk=tx.pk).update(created_at=ts)

    print("Seeded 3 multi-location DEMO DATA bins with 7-day telemetry (isolated from LIVE hardware).")


if __name__ == "__main__":
    seed_demo_campus(reset="--reset" in sys.argv)
