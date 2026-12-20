"""EcoFlow Admin Dashboard, Operator Control (C9), /health, Presentation View, and CSV Export."""
from __future__ import annotations

import csv
import json
import urllib.error
import urllib.request
from datetime import timedelta
from pathlib import Path

from django.conf import settings
from django.contrib import messages
from django.contrib.auth import authenticate, login
from django.contrib.auth.decorators import user_passes_test
from django.core.cache import cache
from django.db.models import Avg, Count, Q, Sum
from django.db.models.functions import TruncDate
from django.http import HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.utils.http import url_has_allowed_host_and_scheme

from accounts.models import User
from bins.models import Bin
from hardware.models import Alert, DeviceHealth, SensorReading, SystemSettings
from hardware.services import build_health_payload, build_live_snapshot
from hardware.sim_runner import is_simulator_running, start_simulator, stop_simulator
from waste.models import WasteTransaction

VALID_OPERATOR_ACTIONS = {
    "force_sort": "Force Classify & Sort [S]",
    "manual_paper": "Manual Paper [P]",
    "manual_metal": "Manual Metal [M]",
    "manual_plastic": "Manual Plastic [L]",
    "manual_other": "Manual Other [O]",
    "rebaseline": "Re-Capture Empty Baseline [B]",
    "reset": "Reset / Clear State [H]",
}


def _staff_required(view_func):
    return user_passes_test(
        lambda u: u.is_authenticated and u.is_staff,
        login_url="/admin-panel/login/",
    )(view_func)


def _client_ip(request) -> str:
    xff = request.META.get("HTTP_X_FORWARDED_FOR")
    if xff:
        return xff.split(",")[0].strip()
    return request.META.get("REMOTE_ADDR", "unknown")


def _rate_limit_check(scope: str, key: str) -> bool:
    """Return True if request is rate-limited."""
    limit = int(getattr(settings, "ECOFLOW_LOGIN_RATE_LIMIT", 10))
    cache_key = f"rl:{scope}:{key}"
    return int(cache.get(cache_key, 0)) >= limit


def _rate_limit_hit(scope: str, key: str) -> None:
    window = int(getattr(settings, "ECOFLOW_LOGIN_RATE_WINDOW_S", 300))
    cache_key = f"rl:{scope}:{key}"
    cur = int(cache.get(cache_key, 0)) + 1
    cache.set(cache_key, cur, timeout=window)


def _rate_limit_clear(scope: str, key: str) -> None:
    cache.delete(f"rl:{scope}:{key}")


def _call_bridge_operator(method: str, path: str, payload: dict | None = None) -> tuple[int | None, dict]:
    """Server-side loopback call to local CV bridge operator server (C9)."""
    base = getattr(settings, "ECOFLOW_OPERATOR_URL", "http://127.0.0.1:8765").rstrip("/")
    token = getattr(settings, "ECOFLOW_OPERATOR_TOKEN", "").strip()
    if not token:
        return None, {"error": "ECOFLOW_OPERATOR_TOKEN is not configured in .env"}

    url = f"{base}/{path.lstrip('/')}"
    headers = {"X-Operator-Token": token}
    data_bytes = None
    if payload is not None:
        headers["Content-Type"] = "application/json"
        data_bytes = json.dumps(payload).encode("utf-8")

    req = urllib.request.Request(url=url, data=data_bytes, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=2.5) as resp:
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
        return None, {"error": f"Bridge unreachable at {base}: {exc}"}


def admin_login_page(request):
    if request.user.is_authenticated and request.user.is_staff:
        return redirect("/admin-panel/")

    raw_next = request.GET.get("next") or request.POST.get("next") or "/admin-panel/"
    next_url = (
        raw_next
        if url_has_allowed_host_and_scheme(raw_next, allowed_hosts={request.get_host()})
        else "/admin-panel/"
    )

    if request.method == "POST":
        ip = _client_ip(request)
        phone = (request.POST.get("phone_number") or "").strip()
        password = request.POST.get("password") or ""

        if _rate_limit_check("admin_login", f"{ip}:{phone}"):
            return render(
                request,
                "admin_panel/login.html",
                {"error": "Too many failed login attempts. Please wait a few minutes.", "next_url": next_url},
                status=429,
            )

        user = authenticate(request, phone_number=phone, password=password)
        if user is not None and user.is_staff:
            _rate_limit_clear("admin_login", f"{ip}:{phone}")
            login(request, user)
            return redirect(next_url)

        _rate_limit_hit("admin_login", f"{ip}:{phone}")
        return render(
            request,
            "admin_panel/login.html",
            {"error": "Invalid admin credentials or insufficient privileges.", "next_url": next_url},
            status=401,
        )

    return render(request, "admin_panel/login.html", {"next_url": next_url})


@_staff_required
def admin_overview(request):
    snapshot = build_live_snapshot(include_demo=True)
    return render(
        request,
        "admin_panel/overview.html",
        {
            "nav": "overview",
            "snapshot": snapshot,
            "snapshot_json": json.dumps(snapshot),
        },
    )


@_staff_required
def admin_presentation_live(request):
    snapshot = build_live_snapshot(include_demo=True)
    return render(
        request,
        "admin_panel/presentation_live.html",
        {
            "snapshot": snapshot,
            "snapshot_json": json.dumps(snapshot),
        },
    )


@_staff_required
def admin_alerts(request):
    if request.method == "POST":
        action = request.POST.get("action")
        alert_id = request.POST.get("alert_id")
        alert = get_object_or_404(Alert, pk=alert_id)
        now = timezone.now()
        if action == "ack":
            alert.is_acknowledged = True
            alert.acknowledged_at = now
            alert.save(update_fields=["is_acknowledged", "acknowledged_at"])
            messages.success(request, f"Alert #{alert.id} acknowledged.")
        elif action == "resolve":
            alert.is_resolved = True
            alert.resolved_at = now
            alert.save(update_fields=["is_resolved", "resolved_at"])
            messages.success(request, f"Alert #{alert.id} resolved.")
        return redirect("admin_alerts")

    show = request.GET.get("show", "active")
    qs = Alert.objects.select_related("bin")
    if show == "active":
        qs = qs.filter(is_resolved=False)
    elif show == "resolved":
        qs = qs.filter(is_resolved=True)
    return render(
        request,
        "admin_panel/alerts.html",
        {"nav": "alerts", "alerts": qs[:100], "show": show},
    )


@_staff_required
def admin_operator(request):
    action_result = None
    if request.method == "POST":
        action = (request.POST.get("action") or "").strip().lower()
        if action not in VALID_OPERATOR_ACTIONS:
            messages.error(request, f"Invalid operator action: {action}")
        else:
            code, data = _call_bridge_operator(
                "POST",
                "/action",
                {"action": action, "actor": f"admin:{request.user.phone_number}"},
            )
            if code in (200, 202):
                messages.success(request, f"Sent '{VALID_OPERATOR_ACTIONS[action]}' to CV bridge.")
            else:
                messages.error(request, f"Bridge command failed ({code or 'offline'}): {data.get('error', data)}")
            action_result = {"code": code, "data": data}

    status_code, bridge_status = _call_bridge_operator("GET", "/status")
    health = build_health_payload()
    return render(
        request,
        "admin_panel/operator.html",
        {
            "nav": "operator",
            "bridge_online": status_code == 200,
            "bridge_status": bridge_status,
            "health": health,
            "action_result": action_result,
            "token_configured": bool(getattr(settings, "ECOFLOW_OPERATOR_TOKEN", "").strip()),
        },
    )


@_staff_required
def admin_history(request):
    bins = list(Bin.objects.all().order_by("is_demo", "id"))
    selected_bin_id = request.GET.get("bin_id")
    selected_bin = (
        Bin.objects.filter(id=selected_bin_id).first() if selected_bin_id else (bins[0] if bins else None)
    )
    range_key = request.GET.get("range", "24h")
    delta_map = {
        "1h": timedelta(hours=1),
        "24h": timedelta(hours=24),
        "7d": timedelta(days=7),
        "30d": timedelta(days=30),
    }
    since = timezone.now() - delta_map.get(range_key, timedelta(hours=24))

    readings_qs = SensorReading.objects.filter(created_at__gte=since).order_by("created_at")
    if selected_bin:
        readings_qs = readings_qs.filter(bin=selected_bin)
    readings = list(readings_qs[:300])

    chart_payload = {
        "labels": [r.created_at.strftime("%m-%d %H:%M") for r in readings],
        "paper": [None if r.is_legacy_unreliable else r.paper_fill for r in readings],
        "plastic": [None if r.is_legacy_unreliable else r.plastic_fill for r in readings],
        "metal": [None if r.is_legacy_unreliable else r.metal_fill for r in readings],
        "other": [None if r.is_legacy_unreliable else r.other_fill for r in readings],
    }
    legacy_count = sum(1 for r in readings if r.is_legacy_unreliable)

    events_qs = WasteTransaction.objects.select_related("bin", "user").filter(created_at__gte=since).order_by("-created_at")
    if selected_bin:
        events_qs = events_qs.filter(bin=selected_bin)

    return render(
        request,
        "admin_panel/history.html",
        {
            "nav": "history",
            "bins": bins,
            "selected_bin": selected_bin,
            "range_key": range_key,
            "chart_json": json.dumps(chart_payload),
            "legacy_count": legacy_count,
            "events": list(events_qs[:120]),
        },
    )


@_staff_required
def admin_composition(request):
    period = request.GET.get("period", "week")
    scope = request.GET.get("scope", "live")  # live | demo | all
    now = timezone.now()
    qs = WasteTransaction.objects.all()
    if period == "day":
        qs = qs.filter(created_at__gte=now - timedelta(days=1))
    elif period == "week":
        qs = qs.filter(created_at__gte=now - timedelta(days=7))

    if scope == "live":
        qs = qs.filter(is_demo=False)
    elif scope == "demo":
        qs = qs.filter(is_demo=True)

    counts = {m: 0 for m in ("paper", "plastic", "metal", "other", "unknown")}
    for row in qs.values("material").annotate(c=Count("id")):
        if row["material"] in counts:
            counts[row["material"]] = row["c"]

    total_items = sum(counts.values())
    rejected_count = qs.filter(is_rejected=True).count()
    rejected_pct = round(100.0 * rejected_count / total_items, 1) if total_items else 0.0
    override_count = qs.filter(source="manual_override").count()

    # Rule #8: Average model confidence computed STRICTLY on source="model" (excludes manual overrides!)
    model_only = qs.filter(source="model")
    avg_conf = model_only.aggregate(avg=Avg("confidence"))["avg"]
    avg_conf_pct = round(float(avg_conf) * 100.0, 1) if avg_conf is not None else None

    # C7: Load dataset test accuracy separately from live webcam accuracy
    dataset_metrics = None
    metrics_path = Path(settings.PROJECT_ROOT) / "hardware_cv" / "reports" / "test_metrics.json"
    if metrics_path.is_file():
        try:
            raw_m = json.loads(metrics_path.read_text(encoding="utf-8"))
            dataset_metrics = {
                "accuracy_pct": round(float(raw_m.get("accuracy", 0.0)) * 100.0, 2),
                "macro_f1_pct": round(float(raw_m.get("macro_f1", 0.0)) * 100.0, 2),
                "samples": int(raw_m.get("samples", 0)),
                "model_name": raw_m.get("model_name", "efficientnet_v2_s"),
            }
        except Exception:
            pass

    return render(
        request,
        "admin_panel/composition.html",
        {
            "nav": "composition",
            "period": period,
            "scope": scope,
            "counts": counts,
            "counts_json": json.dumps(counts),
            "total_items": total_items,
            "rejected_count": rejected_count,
            "rejected_pct": rejected_pct,
            "override_count": override_count,
            "model_count": model_only.count(),
            "avg_conf_pct": avg_conf_pct,
            "dataset_metrics": dataset_metrics,
        },
    )


@_staff_required
def admin_settings(request):
    sys_cfg = SystemSettings.load()
    bins = list(Bin.objects.all().order_by("is_demo", "id"))

    if request.method == "POST":
        form_kind = request.POST.get("form_kind")
        if form_kind == "system":
            sim_on = request.POST.get("simulator_enabled") == "on"
            sys_cfg.simulator_enabled = sim_on
            sys_cfg.stale_timeout_seconds = max(15, int(request.POST.get("stale_timeout_seconds", 60)))
            sys_cfg.points_plastic = max(0, int(request.POST.get("points_plastic", 10)))
            sys_cfg.points_paper = max(0, int(request.POST.get("points_paper", 5)))
            sys_cfg.points_metal = max(0, int(request.POST.get("points_metal", 15)))
            sys_cfg.points_other = max(0, int(request.POST.get("points_other", 0)))
            sys_cfg.daily_points_cap = max(0, int(request.POST.get("daily_points_cap", 200)))
            sys_cfg.points_cooldown_seconds = max(0, int(request.POST.get("points_cooldown_seconds", 5)))
            sys_cfg.award_points_on_override = request.POST.get("award_points_on_override") == "on"
            sys_cfg.save()
            if sim_on:
                start_simulator()
                messages.success(request, "Settings saved. DEMO DATA simulator STARTED.")
            else:
                stop_simulator()
                messages.success(request, "Settings saved. DEMO DATA simulator STOPPED.")
            return redirect("admin_settings")

        if form_kind == "bin_calibration":
            bin_obj = get_object_or_404(Bin, pk=request.POST.get("bin_id"))
            for comp in ("paper", "plastic", "metal", "other"):
                e_cm = float(request.POST.get(f"{comp}_empty_cm", 40.0))
                f_cm = float(request.POST.get(f"{comp}_full_cm", 5.0))
                if e_cm <= f_cm:
                    messages.error(request, f"{comp}: empty_cm ({e_cm}) must be greater than full_cm ({f_cm}).")
                    return redirect("admin_settings")
                setattr(bin_obj, f"{comp}_empty_cm", e_cm)
                setattr(bin_obj, f"{comp}_full_cm", f_cm)
            w_thr = int(request.POST.get("warning_threshold", 70))
            c_thr = int(request.POST.get("critical_threshold", 90))
            if not (10 <= w_thr < c_thr <= 100):
                messages.error(request, "Thresholds must satisfy 10 <= warning < critical <= 100.")
                return redirect("admin_settings")
            bin_obj.warning_threshold = w_thr
            bin_obj.critical_threshold = c_thr
            bin_obj.save()
            if bin_obj.has_blind_zone_warning():
                messages.warning(
                    request,
                    f"Saved {bin_obj.name}, but full_cm < 5 cm is inside the HC-SR04 ultrasonic blind zone (~2-5 cm)!",
                )
            else:
                messages.success(request, f"Calibration saved for {bin_obj.name}.")
            return redirect("admin_settings")

    health = build_health_payload()
    return render(
        request,
        "admin_panel/settings.html",
        {
            "nav": "settings",
            "sys_cfg": sys_cfg,
            "bins": bins,
            "health": health,
            "sim_running": is_simulator_running(),
        },
    )


@_staff_required
def admin_students(request):
    students = list(
        User.objects.filter(is_staff=False, is_active=True)
        .annotate(
            item_count=Count("waste_transactions", filter=Q(waste_transactions__is_demo=False)),
        )
        .order_by("-points", "first_name")
    )
    total_points_issued = sum(s.points for s in students)
    since = timezone.now() - timedelta(days=14)
    daily_qs = (
        WasteTransaction.objects.filter(is_demo=False, created_at__gte=since)
        .annotate(day=TruncDate("created_at"))
        .values("day")
        .annotate(items=Count("id"), pts=Sum("points"))
        .order_by("day")
    )
    daily_chart = {
        "labels": [str(r["day"]) for r in daily_qs],
        "items": [r["items"] for r in daily_qs],
        "points": [r["pts"] or 0 for r in daily_qs],
    }
    return render(
        request,
        "admin_panel/students.html",
        {
            "nav": "students",
            "students": students,
            "total_points_issued": total_points_issued,
            "daily_json": json.dumps(daily_chart),
        },
    )


@_staff_required
def admin_export_events_csv(request):
    response = HttpResponse(content_type="text/csv")
    response["Content-Disposition"] = 'attachment; filename="ecoflow_events.csv"'
    writer = csv.writer(response)
    writer.writerow(
        [
            "id",
            "created_at_utc",
            "bin_device_id",
            "bin_name",
            "user_phone",
            "material",
            "confidence",
            "points",
            "source",
            "override_key",
            "is_rejected",
            "data_type",
            "idempotency_key",
        ]
    )
    qs = WasteTransaction.objects.select_related("bin", "user").order_by("-created_at")
    for tx in qs.iterator():
        writer.writerow(
            [
                tx.id,
                tx.created_at.isoformat(),
                tx.bin.device_id,
                tx.bin.name,
                tx.user.phone_number if tx.user else "",
                tx.material,
                tx.confidence,
                tx.points,
                tx.source,
                tx.override_key,
                tx.is_rejected,
                "DEMO DATA" if tx.is_demo else "LIVE",
                tx.idempotency_key or "",
            ]
        )
    return response


@_staff_required
def admin_export_readings_csv(request):
    response = HttpResponse(content_type="text/csv")
    response["Content-Disposition"] = 'attachment; filename="ecoflow_sensor_readings.csv"'
    writer = csv.writer(response)
    writer.writerow(
        [
            "id",
            "created_at_utc",
            "bin_device_id",
            "paper_fill_pct",
            "plastic_fill_pct",
            "metal_fill_pct",
            "other_fill_pct",
            "paper_cm",
            "plastic_cm",
            "metal_cm",
            "other_cm",
            "paper_status",
            "plastic_status",
            "metal_status",
            "other_status",
            "is_legacy_unreliable",
            "data_type",
        ]
    )
    qs = SensorReading.objects.select_related("bin").order_by("-created_at")
    for r in qs.iterator():
        writer.writerow(
            [
                r.id,
                r.created_at.isoformat(),
                r.bin.device_id,
                "" if r.paper_fill is None else r.paper_fill,
                "" if r.plastic_fill is None else r.plastic_fill,
                "" if r.metal_fill is None else r.metal_fill,
                "" if r.other_fill is None else r.other_fill,
                "" if r.paper_cm is None else r.paper_cm,
                "" if r.plastic_cm is None else r.plastic_cm,
                "" if r.metal_cm is None else r.metal_cm,
                "" if r.other_cm is None else r.other_cm,
                r.paper_status,
                r.plastic_status,
                r.metal_status,
                r.other_status,
                r.is_legacy_unreliable,
                "DEMO DATA" if r.is_demo else "LIVE",
            ]
        )
    return response


def health_page(request):
    payload = build_health_payload()
    if request.GET.get("format") == "json" or "application/json" in request.headers.get("Accept", ""):
        return JsonResponse(payload)
    return render(request, "admin_panel/health.html", {"nav": "health", "health": payload})
