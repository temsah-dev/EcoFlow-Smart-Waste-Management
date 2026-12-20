"""Single shared points table & atomic, idempotent waste event recorder (C4, C14, Phase 5)."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import timedelta

from django.db import IntegrityError, transaction
from django.db.models import F, Sum
from django.utils import timezone

from accounts.models import User
from bins.models import Bin
from hardware.models import SystemSettings
from waste.models import RecyclingSession, WasteTransaction

VALID_SOURCES = {"model", "manual_override", "keypad", "simulator"}


@dataclass
class RecordWasteOutcome:
    transaction: WasteTransaction
    created: bool
    points_added: int
    total_points: int | None
    reason: str


def get_points_map() -> dict[str, int]:
    """Single source of truth for material -> points (configurable in SystemSettings)."""
    return SystemSettings.load().points_map()


def record_waste_event(
    *,
    bin_obj: Bin,
    material: str,
    confidence: float = 0.0,
    user: User | None = None,
    session: RecyclingSession | None = None,
    source: str = "model",
    override_key: str = "",
    is_rejected: bool = False,
    is_demo: bool = False,
    award_points: bool = True,
    idempotency_key: str | None = None,
) -> RecordWasteOutcome:
    """Atomically record a waste event with idempotency, rejected-item exclusion,
    daily points cap, and short anti-cheat cooldown.
    """
    mat = str(material or "").strip().lower()
    cfg = SystemSettings.load()
    points_map = cfg.points_map()
    if mat not in points_map:
        raise ValueError(f"Invalid material: {material!r}")

    src = str(source or "model").strip().lower()
    if src not in VALID_SOURCES:
        src = "model"

    conf = float(confidence)
    if conf < 0.0 or conf > 1.0:
        raise ValueError("Confidence must be between 0 and 1")

    idem = (idempotency_key or "").strip() or None

    if idem:
        existing = WasteTransaction.objects.select_related("user").filter(idempotency_key=idem).first()
        if existing is not None:
            return RecordWasteOutcome(
                transaction=existing,
                created=False,
                points_added=0,
                total_points=existing.user.points if existing.user else None,
                reason="duplicate_idempotency_key_ignored",
            )

    if session is not None and user is None:
        user = session.user

    now = timezone.now()
    reason = "awarded"

    try:
        with transaction.atomic():
            if idem:
                existing = (
                    WasteTransaction.objects.select_related("user")
                    .filter(idempotency_key=idem)
                    .first()
                )
                if existing is not None:
                    return RecordWasteOutcome(
                        transaction=existing,
                        created=False,
                        points_added=0,
                        total_points=existing.user.points if existing.user else None,
                        reason="duplicate_idempotency_key_ignored",
                    )

            pts = points_map[mat]

            if is_demo or src == "simulator":
                pts = 0
                reason = "demo_event_no_real_points"
            elif user is None:
                pts = 0
                reason = "no_user_identified"
            elif is_rejected:
                pts = 0
                reason = "rejected_or_uncertain_zero_points"
            elif not award_points:
                pts = 0
                reason = "award_disabled_by_caller"
            elif src == "manual_override" and not cfg.award_points_on_override:
                pts = 0
                reason = "manual_override_points_disabled"
            elif pts > 0:
                if cfg.points_cooldown_seconds > 0:
                    cutoff = now - timedelta(seconds=int(cfg.points_cooldown_seconds))
                    recent_award = (
                        WasteTransaction.objects.filter(
                            user=user,
                            is_demo=False,
                            points__gt=0,
                            created_at__gte=cutoff,
                        )
                        .order_by("-created_at")
                        .first()
                    )
                    if recent_award is not None:
                        pts = 0
                        reason = f"cooldown_active_{cfg.points_cooldown_seconds}s"

                if pts > 0 and cfg.daily_points_cap > 0:
                    day_start = now.replace(hour=0, minute=0, second=0, microsecond=0)
                    today_pts = (
                        WasteTransaction.objects.filter(
                            user=user,
                            is_demo=False,
                            created_at__gte=day_start,
                        ).aggregate(total=Sum("points"))["total"]
                        or 0
                    )
                    remaining = max(0, int(cfg.daily_points_cap) - int(today_pts))
                    if remaining == 0:
                        pts = 0
                        reason = f"daily_cap_reached_{cfg.daily_points_cap}"
                    elif pts > remaining:
                        pts = remaining
                        reason = f"daily_cap_clamped_{cfg.daily_points_cap}"

            tx = WasteTransaction.objects.create(
                user=user,
                bin=bin_obj,
                session=session,
                material=mat,
                confidence=round(conf, 4),
                points=pts,
                source=src,
                override_key=str(override_key or "")[:16],
                is_rejected=bool(is_rejected),
                is_demo=bool(is_demo or bin_obj.is_demo or src == "simulator"),
                idempotency_key=idem,
            )

            total_pts: int | None = None
            if user is not None:
                if pts > 0:
                    User.objects.filter(pk=user.pk).update(points=F("points") + pts)
                user.refresh_from_db(fields=["points"])
                total_pts = int(user.points)

            return RecordWasteOutcome(
                transaction=tx,
                created=True,
                points_added=pts,
                total_points=total_pts,
                reason=reason,
            )
    except IntegrityError:
        if idem:
            existing = WasteTransaction.objects.select_related("user").filter(idempotency_key=idem).first()
            if existing is not None:
                return RecordWasteOutcome(
                    transaction=existing,
                    created=False,
                    points_added=0,
                    total_points=existing.user.points if existing.user else None,
                    reason="duplicate_idempotency_key_ignored",
                )
        raise
