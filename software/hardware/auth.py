"""Device token authentication for hardware ingestion endpoints (C12)."""
from __future__ import annotations

import hmac
from django.conf import settings
from rest_framework import status
from rest_framework.response import Response


def check_device_token(request) -> Response | None:
    """Validate X-Device-Token when ECOFLOW_REQUIRE_DEVICE_TOKEN is enabled."""
    if not getattr(settings, "ECOFLOW_REQUIRE_DEVICE_TOKEN", True):
        return None

    expected = getattr(settings, "ECOFLOW_DEVICE_TOKEN", "").strip()
    if not expected:
        return Response(
            {
                "error": (
                    "Hardware API requires ECOFLOW_DEVICE_TOKEN in .env "
                    "(or set ECOFLOW_REQUIRE_DEVICE_TOKEN=false for local dev)."
                )
            },
            status=status.HTTP_503_SERVICE_UNAVAILABLE,
        )

    provided = (
        request.headers.get("X-Device-Token")
        or request.META.get("HTTP_X_DEVICE_TOKEN")
        or ""
    ).strip()

    if not provided or not hmac.compare_digest(provided, expected):
        return Response(
            {"error": "Unauthorized device token"},
            status=status.HTTP_401_UNAUTHORIZED,
        )
    return None
