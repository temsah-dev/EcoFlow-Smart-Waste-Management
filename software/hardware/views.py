"""Hardware ingestion endpoints, SSE live stream, polling fallback, and /api/health/."""
from __future__ import annotations

import json
import time

from django.db import close_old_connections
from django.http import JsonResponse, StreamingHttpResponse
from django.utils import timezone
from rest_framework import status
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView

from accounts.models import User
from bins.models import Bin
from waste.models import RecyclingSession
from waste.services import record_waste_event

from .auth import check_device_token
from .models import Alert, DeviceHealth
from .serializers import SensorReadingSerializer
from .services import (
    _resolve_alerts,
    _upsert_alert,
    build_health_payload,
    build_live_snapshot,
    process_and_store_sensor_reading,
)


class IdentifyUserAPIView(APIView):
    permission_classes = [AllowAny]

    def post(self, request):
        auth_err = check_device_token(request)
        if auth_err is not None:
            return auth_err

        device_id = str(request.data.get("device_id") or "").strip()
        phone_number = str(request.data.get("phone_number") or "").strip()
        auto_start_session = bool(request.data.get("auto_start_session", False))

        if not device_id or not phone_number:
            return Response(
                {"error": "device_id and phone_number are required"},
                status=status.HTTP_400_BAD_REQUEST,
            )

        try:
            bin_obj = Bin.objects.get(device_id=device_id)
        except Bin.DoesNotExist:
            return Response({"error": "Unknown device"}, status=status.HTTP_404_NOT_FOUND)

        try:
            user = User.objects.get(phone_number=phone_number)
        except User.DoesNotExist:
            return Response({"error": "Phone number not registered"}, status=status.HTTP_404_NOT_FOUND)

        session = RecyclingSession.objects.filter(
            user=user,
            bin=bin_obj,
            status="active",
        ).first()

        auto_started = False
        if session is None:
            if auto_start_session:
                RecyclingSession.objects.filter(user=user, status="active").update(status="completed")
                session = RecyclingSession.objects.create(
                    user=user,
                    bin=bin_obj,
                    status="active",
                )
                auto_started = True
            else:
                return Response(
                    {"authorized": False, "error": "No active recycling session for this machine"},
                    status=status.HTTP_403_FORBIDDEN,
                )

        bin_obj.status = "online"
        bin_obj.last_seen_at = timezone.now()
        bin_obj.save(update_fields=["status", "last_seen_at"])

        return Response(
            {
                "authorized": True,
                "auto_started": auto_started,
                "message": "User authorized",
                "user": {
                    "id": user.id,
                    "phone_number": user.phone_number,
                    "name": user.get_full_name(),
                    "points": user.points,
                },
                "bin": {
                    "id": bin_obj.id,
                    "name": bin_obj.name,
                    "device_id": bin_obj.device_id,
                },
                "session_id": session.id,
            }
        )


class EndSessionAPIView(APIView):
    permission_classes = [AllowAny]

    def post(self, request):
        auth_err = check_device_token(request)
        if auth_err is not None:
            return auth_err

        device_id = str(request.data.get("device_id") or "").strip()
        session_id = request.data.get("session_id")
        phone_number = str(request.data.get("phone_number") or "").strip()

        if not device_id:
            return Response({"error": "device_id is required"}, status=status.HTTP_400_BAD_REQUEST)

        try:
            bin_obj = Bin.objects.get(device_id=device_id)
        except Bin.DoesNotExist:
            return Response({"error": "Unknown device"}, status=status.HTTP_404_NOT_FOUND)

        qs = RecyclingSession.objects.filter(bin=bin_obj, status="active")
        if session_id is not None:
            qs = qs.filter(id=session_id)
        elif phone_number:
            qs = qs.filter(user__phone_number=phone_number)
        else:
            return Response(
                {"error": "session_id or phone_number is required"},
                status=status.HTTP_400_BAD_REQUEST,
            )

        closed = qs.update(status="completed")
        return Response({"message": "Session ended", "closed_sessions": closed}, status=status.HTTP_200_OK)


class HardwareWasteAPIView(APIView):
    permission_classes = [AllowAny]

    def post(self, request):
        auth_err = check_device_token(request)
        if auth_err is not None:
            return auth_err

        device_id = str(request.data.get("device_id") or "").strip()
        session_id = request.data.get("session_id")
        material = str(request.data.get("material") or "").strip().lower()
        confidence = request.data.get("confidence", 0.0)
        source = str(request.data.get("source") or "model").strip().lower()
        override_key = str(request.data.get("override_key") or "").strip()
        is_rejected = bool(request.data.get("is_rejected", False))
        award_points = bool(request.data.get("award_points", True))
        idem_key = (
            request.headers.get("X-Idempotency-Key")
            or request.data.get("idempotency_key")
            or ""
        ).strip()

        try:
            bin_obj = Bin.objects.get(device_id=device_id)
        except Bin.DoesNotExist:
            return Response({"error": "Unknown device"}, status=status.HTTP_404_NOT_FOUND)

        session = None
        if session_id is not None:
            try:
                session = RecyclingSession.objects.select_related("user").get(
                    id=session_id,
                    status="active",
                )
            except RecyclingSession.DoesNotExist:
                return Response(
                    {"error": "Invalid or inactive session"},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            if session.bin_id != bin_obj.id:
                return Response(
                    {"error": "Session does not belong to this device"},
                    status=status.HTTP_400_BAD_REQUEST,
                )

        try:
            outcome = record_waste_event(
                bin_obj=bin_obj,
                material=material,
                confidence=float(confidence),
                user=session.user if session else None,
                session=session,
                source=source,
                override_key=override_key,
                is_rejected=is_rejected,
                is_demo=bin_obj.is_demo,
                award_points=award_points,
                idempotency_key=idem_key or None,
            )
        except (ValueError, TypeError) as exc:
            return Response({"error": str(exc)}, status=status.HTTP_400_BAD_REQUEST)

        bin_obj.status = "online"
        bin_obj.last_seen_at = timezone.now()
        bin_obj.save(update_fields=["status", "last_seen_at"])

        http_status = status.HTTP_201_CREATED if outcome.created else status.HTTP_200_OK
        return Response(
            {
                "message": "Waste recorded successfully" if outcome.created else "Duplicate event ignored",
                "duplicate": not outcome.created,
                "transaction_id": outcome.transaction.id,
                "material": outcome.transaction.material,
                "confidence": outcome.transaction.confidence,
                "source": outcome.transaction.source,
                "is_rejected": outcome.transaction.is_rejected,
                "points_added": outcome.points_added,
                "total_points": outcome.total_points,
                "reason": outcome.reason,
            },
            status=http_status,
        )


class SensorReadingAPIView(APIView):
    permission_classes = [AllowAny]

    def post(self, request):
        auth_err = check_device_token(request)
        if auth_err is not None:
            return auth_err

        device_id = str(request.data.get("device_id") or "").strip()
        try:
            bin_obj = Bin.objects.get(device_id=device_id)
        except Bin.DoesNotExist:
            return Response({"error": "Unknown device"}, status=status.HTTP_404_NOT_FOUND)

        fills = {
            "paper": request.data.get("paper_fill"),
            "plastic": request.data.get("plastic_fill"),
            "metal": request.data.get("metal_fill"),
            "other": request.data.get("other_fill"),
        }
        raw_cm = request.data.get("raw_distances_cm") or {}
        comp_statuses = request.data.get("compartment_statuses") or {}

        reading = process_and_store_sensor_reading(
            bin_obj,
            fills=fills,
            raw_distances_cm=raw_cm if isinstance(raw_cm, dict) else {},
            compartment_statuses=comp_statuses if isinstance(comp_statuses, dict) else {},
            is_demo=bin_obj.is_demo,
        )
        return Response(SensorReadingSerializer(reading).data, status=status.HTTP_201_CREATED)


class HeartbeatAPIView(APIView):
    permission_classes = [AllowAny]

    def post(self, request):
        auth_err = check_device_token(request)
        if auth_err is not None:
            return auth_err

        device_id = str(request.data.get("device_id") or "").strip()
        try:
            bin_obj = Bin.objects.get(device_id=device_id)
        except Bin.DoesNotExist:
            return Response({"error": "Unknown device"}, status=status.HTTP_404_NOT_FOUND)

        now = timezone.now()
        health, _ = DeviceHealth.objects.get_or_create(bin=bin_obj)
        health.serial_connected = bool(request.data.get("serial_connected", health.serial_connected))
        health.serial_port = str(request.data.get("serial_port") or "")[:64]
        health.firmware_mode = str(request.data.get("firmware_mode") or "legacy")[:24]
        health.firmware_note = str(request.data.get("firmware_note") or "updates after each throw")[:160]
        health.camera_ok = bool(request.data.get("camera_ok", False))
        health.camera_report = str(request.data.get("camera_report") or "")[:255]
        health.model_loaded = bool(request.data.get("model_loaded", False))
        health.model_name = str(request.data.get("model_name") or "")[:80]
        health.cv_state = str(request.data.get("cv_state") or "UNKNOWN")[:32]
        health.is_stuck = bool(request.data.get("is_stuck", False))
        health.tuned_status = str(request.data.get("tuned_status") or "UNTUNED_CONSERVATIVE_DEFAULTS")[:64]
        health.upload_queue_depth = int(request.data.get("upload_queue_depth") or 0)
        health.spooled_events = int(request.data.get("spooled_events") or 0)
        health.last_heartbeat_at = now
        health.save()

        bin_obj.status = "online"
        bin_obj.last_seen_at = now
        bin_obj.save(update_fields=["status", "last_seen_at"])
        _resolve_alerts(bin_obj, "system", ["offline"])

        if health.is_stuck:
            _upsert_alert(
                bin_obj=bin_obj,
                compartment="system",
                alert_type="stuck",
                severity="critical",
                message=f"{bin_obj.name}: ITEM STUCK on plate — auto re-sort disabled; operator action needed",
                is_demo=bin_obj.is_demo,
            )
        else:
            _resolve_alerts(bin_obj, "system", ["stuck"])

        return Response({"ok": True, "server_time_utc": now.isoformat()}, status=status.HTTP_200_OK)


def live_state_json(request):
    """Polling fallback & initial payload for Admin Overview and Presentation View."""
    include_demo = request.GET.get("include_demo", "1") != "0"
    return JsonResponse(build_live_snapshot(include_demo=include_demo))


def live_sse_stream(request):
    """Server-Sent Events stream with heartbeat comments + client auto-reconnect (C15).

    Supports ?max_events=N (for deterministic automated testing of multiple concurrent tabs).
    """
    include_demo = request.GET.get("include_demo", "1") != "0"
    try:
        max_events = int(request.GET.get("max_events", "0") or 0)
    except ValueError:
        max_events = 0

    def event_generator():
        yield "retry: 3000\n\n"
        sent = 0
        last_hb = time.monotonic()
        while True:
            close_old_connections()
            payload = build_live_snapshot(include_demo=include_demo)
            yield f"event: state\ndata: {json.dumps(payload)}\n\n"
            sent += 1
            if max_events > 0 and sent >= max_events:
                break

            now = time.monotonic()
            if (now - last_hb) >= 10.0:
                last_hb = now
                yield f": heartbeat {int(now)}\n\n"

            time.sleep(2.0)

    response = StreamingHttpResponse(event_generator(), content_type="text/event-stream")
    response["Cache-Control"] = "no-cache"
    response["X-Accel-Buffering"] = "no"
    return response


def health_json(request):
    """Machine-readable /api/health/ endpoint."""
    return JsonResponse(build_health_payload())
