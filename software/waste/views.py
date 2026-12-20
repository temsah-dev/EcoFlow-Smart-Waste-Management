"""Waste endpoints — delegates all points & recording to waste.services (single points table, C4)."""
from __future__ import annotations

import json

from django.http import JsonResponse
from django.views.decorators.csrf import csrf_exempt
from rest_framework import status
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from accounts.models import User
from bins.models import Bin
from hardware.auth import check_device_token

from .models import RecyclingSession
from .serializers import RecyclingSessionSerializer
from .services import record_waste_event


class RecyclingSessionAPIView(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request):
        bin_id = request.data.get("bin_id")
        try:
            bin_obj = Bin.objects.get(id=bin_id)
        except (Bin.DoesNotExist, ValueError, TypeError):
            return Response({"error": "Bin not found"}, status=status.HTTP_404_NOT_FOUND)

        active_session = RecyclingSession.objects.filter(
            user=request.user,
            status="active",
        ).first()

        if active_session:
            return Response(
                {"error": "You already have an active recycling session"},
                status=status.HTTP_400_BAD_REQUEST,
            )

        session = RecyclingSession.objects.create(user=request.user, bin=bin_obj)
        return Response(RecyclingSessionSerializer(session).data, status=status.HTTP_201_CREATED)


@csrf_exempt
def receive_waste_result(request):
    """Legacy waste ingestion endpoint — now enforces device token and shared atomic points service."""
    if request.method != "POST":
        return JsonResponse({"success": False, "error": "Only POST requests are allowed"}, status=405)

    auth_err = check_device_token(request)
    if auth_err is not None:
        return JsonResponse({"success": False, **auth_err.data}, status=auth_err.status_code)

    try:
        data = json.loads(request.body)
    except json.JSONDecodeError:
        return JsonResponse({"success": False, "error": "Invalid JSON"}, status=400)

    phone_number = str(data.get("phone_number") or "").strip()
    device_id = str(data.get("device_id") or "").strip()
    material = str(data.get("material") or "").strip().lower()
    confidence = data.get("confidence", 0.0)
    idem_key = (
        request.headers.get("X-Idempotency-Key")
        or data.get("idempotency_key")
        or ""
    ).strip()

    if not phone_number or not device_id or not material:
        return JsonResponse(
            {"success": False, "error": "phone_number, device_id and material are required"},
            status=400,
        )

    try:
        confidence_val = float(confidence)
    except (TypeError, ValueError):
        return JsonResponse({"success": False, "error": "Confidence must be a number"}, status=400)

    try:
        user = User.objects.get(phone_number=phone_number)
    except User.DoesNotExist:
        return JsonResponse({"success": False, "error": "User not found"}, status=404)

    try:
        bin_obj = Bin.objects.get(device_id=device_id)
    except Bin.DoesNotExist:
        return JsonResponse({"success": False, "error": "Bin not found"}, status=404)

    active_session = RecyclingSession.objects.filter(
        user=user, bin=bin_obj, status="active"
    ).first()
    if not active_session:
        return JsonResponse({"success": False, "error": "No active recycling session found"}, status=400)

    try:
        outcome = record_waste_event(
            bin_obj=bin_obj,
            material=material,
            confidence=confidence_val,
            user=user,
            session=active_session,
            source=str(data.get("source") or "model"),
            override_key=str(data.get("override_key") or ""),
            is_rejected=bool(data.get("is_rejected", False)),
            idempotency_key=idem_key or None,
        )
    except ValueError as exc:
        return JsonResponse({"success": False, "error": str(exc)}, status=400)

    return JsonResponse(
        {
            "success": True,
            "duplicate": not outcome.created,
            "message": "Waste recorded successfully" if outcome.created else "Duplicate ignored",
            "transaction_id": outcome.transaction.id,
            "user": user.phone_number,
            "material": outcome.transaction.material,
            "confidence": outcome.transaction.confidence,
            "points_added": outcome.points_added,
            "total_points": outcome.total_points,
            "reason": outcome.reason,
        },
        status=201 if outcome.created else 200,
    )
