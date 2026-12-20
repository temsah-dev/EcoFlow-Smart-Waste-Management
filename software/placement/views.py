"""Django views & JSON APIs for Phase 4 Bin Placement & Location Intelligence."""
from __future__ import annotations

import json
import os
from pathlib import Path

from django.conf import settings
from django.contrib.auth.decorators import user_passes_test
from django.http import FileResponse, HttpResponse, JsonResponse
from django.shortcuts import render

from bins.models import Bin

from .engine import PlacementError, compute_kde_heatmap, compute_location_analytics, solve_p_median
from .models import CampusObject, CampusRoad, OBJECT_TYPES, OptimizationRun

BG_DIR = Path(settings.MEDIA_ROOT) / "placement"


def _staff_required(view_func):
    return user_passes_test(
        lambda u: u.is_authenticated and u.is_staff,
        login_url="/admin-panel/login/",
    )(view_func)


def _find_bg_image() -> Path | None:
    for ext in (".png", ".jpg", ".jpeg"):
        p = BG_DIR / f"floorplan{ext}"
        if p.is_file():
            return p
    return None


@_staff_required
def placement_page(request):
    analytics = compute_location_analytics(days=7)
    latest_run = OptimizationRun.objects.order_by("-run_at").first()
    return render(
        request,
        "admin_panel/placement.html",
        {
            "nav": "placement",
            "object_types_json": json.dumps(OBJECT_TYPES),
            "analytics": analytics,
            "latest_run": latest_run,
            "has_bg": _find_bg_image() is not None,
        },
    )


@_staff_required
def api_state(request):
    objects = [
        {
            "id": o.id,
            "type": o.obj_type,
            "label": o.label or OBJECT_TYPES.get(o.obj_type, {}).get("label", o.obj_type),
            "x": o.x,
            "y": o.y,
            "weight": o.weight,
            "is_demo": o.is_demo,
        }
        for o in CampusObject.objects.all().order_by("id")
    ]
    roads = [
        {
            "id": r.id,
            "from_object_id": r.from_object_id,
            "to_object_id": r.to_object_id,
            "length_m": r.length_m,
            "is_demo": r.is_demo,
        }
        for r in CampusRoad.objects.all().order_by("id")
    ]
    bins = [
        {
            "id": b.id,
            "name": b.name,
            "device_id": b.device_id,
            "location": b.location,
            "x": b.x_pos if b.x_pos is not None else 120.0 + b.id * 40.0,
            "y": b.y_pos if b.y_pos is not None else 100.0,
            "status": b.status,
            "is_demo": b.is_demo,
        }
        for b in Bin.objects.all().order_by("is_demo", "id")
    ]
    latest_run = OptimizationRun.objects.order_by("-run_at").first()
    return JsonResponse(
        {
            "object_types": OBJECT_TYPES,
            "objects": objects,
            "roads": roads,
            "bins": bins,
            "has_bg": _find_bg_image() is not None,
            "latest_run": (
                {
                    "k": latest_run.k_value,
                    "avg_walk_distance_m": latest_run.avg_walk_distance_m,
                    "method_used": latest_run.method_used,
                    "bins": latest_run.suggested_bins_json,
                }
                if latest_run
                else None
            ),
        }
    )


@_staff_required
def api_objects(request):
    if request.method == "POST":
        data = json.loads(request.body or "{}")
        obj_type = str(data.get("type") or "").strip()
        if obj_type not in OBJECT_TYPES:
            return JsonResponse({"error": "Invalid object type"}, status=400)
        x = float(data.get("x", 100.0))
        y = float(data.get("y", 100.0))
        weight = 0.0 if obj_type == "roundabout" else float(data.get("weight", OBJECT_TYPES[obj_type]["default_weight"]))
        weight = max(0.0, min(10.0, weight))
        label = str(data.get("label") or OBJECT_TYPES[obj_type]["label"])[:100]
        obj = CampusObject.objects.create(obj_type=obj_type, label=label, x=x, y=y, weight=weight)
        return JsonResponse(
            {"id": obj.id, "type": obj.obj_type, "label": obj.label, "x": obj.x, "y": obj.y, "weight": obj.weight},
            status=201,
        )
    return JsonResponse({"error": "Method not allowed"}, status=405)


@_staff_required
def api_object_detail(request, pk: int):
    try:
        obj = CampusObject.objects.get(pk=pk)
    except CampusObject.DoesNotExist:
        return JsonResponse({"error": "Not found"}, status=404)

    if request.method == "PATCH":
        data = json.loads(request.body or "{}")
        if "x" in data:
            obj.x = float(data["x"])
        if "y" in data:
            obj.y = float(data["y"])
        if "weight" in data and obj.obj_type != "roundabout":
            obj.weight = max(0.0, min(10.0, float(data["weight"])))
        if "label" in data:
            obj.label = str(data["label"])[:100]
        obj.save()
        return JsonResponse({"id": obj.id, "x": obj.x, "y": obj.y, "weight": obj.weight, "label": obj.label})

    if request.method == "DELETE":
        obj.delete()
        return HttpResponse(status=204)

    return JsonResponse({"error": "Method not allowed"}, status=405)


@_staff_required
def api_roads(request):
    if request.method == "POST":
        data = json.loads(request.body or "{}")
        from_id = int(data.get("from_object_id", 0))
        to_id = int(data.get("to_object_id", 0))
        length_m = float(data.get("length_m", 0))
        if from_id == to_id or length_m <= 0:
            return JsonResponse({"error": "Distinct objects and positive length_m required"}, status=400)
        if not (CampusObject.objects.filter(pk=from_id).exists() and CampusObject.objects.filter(pk=to_id).exists()):
            return JsonResponse({"error": "Campus object not found"}, status=404)
        road = CampusRoad.objects.create(from_object_id=from_id, to_object_id=to_id, length_m=length_m)
        return JsonResponse(
            {"id": road.id, "from_object_id": road.from_object_id, "to_object_id": road.to_object_id, "length_m": road.length_m},
            status=201,
        )
    return JsonResponse({"error": "Method not allowed"}, status=405)


@_staff_required
def api_road_detail(request, pk: int):
    try:
        road = CampusRoad.objects.get(pk=pk)
    except CampusRoad.DoesNotExist:
        return JsonResponse({"error": "Not found"}, status=404)

    if request.method == "PATCH":
        data = json.loads(request.body or "{}")
        length_m = float(data.get("length_m", 0))
        if length_m <= 0:
            return JsonResponse({"error": "length_m must be positive"}, status=400)
        road.length_m = length_m
        road.save(update_fields=["length_m"])
        return JsonResponse({"id": road.id, "length_m": road.length_m})

    if request.method == "DELETE":
        road.delete()
        return HttpResponse(status=204)

    return JsonResponse({"error": "Method not allowed"}, status=405)


@_staff_required
def api_bin_position(request, pk: int):
    if request.method != "PATCH":
        return JsonResponse({"error": "Method not allowed"}, status=405)
    try:
        bin_obj = Bin.objects.get(pk=pk)
    except Bin.DoesNotExist:
        return JsonResponse({"error": "Bin not found"}, status=404)
    data = json.loads(request.body or "{}")
    bin_obj.x_pos = float(data.get("x", bin_obj.x_pos or 100.0))
    bin_obj.y_pos = float(data.get("y", bin_obj.y_pos or 100.0))
    if "location" in data:
        bin_obj.location = str(data["location"])[:255]
    bin_obj.save(update_fields=["x_pos", "y_pos", "location"])
    return JsonResponse({"id": bin_obj.id, "x": bin_obj.x_pos, "y": bin_obj.y_pos, "location": bin_obj.location})


@_staff_required
def api_optimize(request):
    if request.method != "POST":
        return JsonResponse({"error": "POST required"}, status=405)
    data = json.loads(request.body or "{}")
    try:
        k = int(data.get("k", 3))
    except (TypeError, ValueError):
        return JsonResponse({"error": "k must be an integer"}, status=400)

    objects = [
        {"id": o.id, "type": o.obj_type, "x": o.x, "y": o.y, "weight": o.weight}
        for o in CampusObject.objects.all()
    ]
    roads = [
        {"id": r.id, "from_object_id": r.from_object_id, "to_object_id": r.to_object_id, "length_m": r.length_m}
        for r in CampusRoad.objects.all()
    ]

    try:
        result = solve_p_median(objects, roads, k)
    except PlacementError as exc:
        return JsonResponse({"error": str(exc)}, status=400)

    run = OptimizationRun.objects.create(
        k_value=k,
        avg_walk_distance_m=result["avg_walk_distance_m"],
        method_used=result["method_used"],
        suggested_bins_json=result["bins"],
        is_demo=CampusObject.objects.filter(is_demo=True).exists(),
    )
    result["run_id"] = run.id
    return JsonResponse(result)


@_staff_required
def api_heatmap(request):
    objects = [{"x": o.x, "y": o.y, "weight": o.weight} for o in CampusObject.objects.all()]
    try:
        pts = compute_kde_heatmap(objects)
    except PlacementError as exc:
        return JsonResponse({"error": str(exc)}, status=400)
    return JsonResponse({"points": pts})


@_staff_required
def api_background(request):
    if request.method == "GET":
        bg = _find_bg_image()
        if not bg:
            return JsonResponse({"error": "No floorplan uploaded"}, status=404)
        ct = "image/png" if bg.suffix == ".png" else "image/jpeg"
        return FileResponse(bg.open("rb"), content_type=ct)

    if request.method == "POST":
        f = request.FILES.get("image")
        if not f:
            return JsonResponse({"error": "image file required"}, status=400)
        header = f.read(8)
        f.seek(0)
        is_png = header.startswith(b"\x89PNG\r\n\x1a\n")
        is_jpg = header.startswith(b"\xff\xd8\xff")
        if not (is_png or is_jpg):
            return JsonResponse({"error": "File must be valid PNG or JPEG"}, status=400)
        old = _find_bg_image()
        if old:
            old.unlink(missing_ok=True)
        BG_DIR.mkdir(parents=True, exist_ok=True)
        dst = BG_DIR / ("floorplan.png" if is_png else "floorplan.jpg")
        with dst.open("wb") as out:
            for chunk in f.chunks():
                out.write(chunk)
        return JsonResponse({"status": "ok"}, status=201)

    if request.method == "DELETE":
        old = _find_bg_image()
        if old:
            old.unlink(missing_ok=True)
        return HttpResponse(status=204)

    return JsonResponse({"error": "Method not allowed"}, status=405)
