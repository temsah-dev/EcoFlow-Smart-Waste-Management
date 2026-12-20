from django.urls import path
from .views import (
    EndSessionAPIView,
    HardwareWasteAPIView,
    HeartbeatAPIView,
    IdentifyUserAPIView,
    SensorReadingAPIView,
    health_json,
    live_sse_stream,
    live_state_json,
)

urlpatterns = [
    path("waste/", HardwareWasteAPIView.as_view(), name="api_hardware_waste"),
    path("sensors/", SensorReadingAPIView.as_view(), name="api_hardware_sensors"),
    path("identify-user/", IdentifyUserAPIView.as_view(), name="api_hardware_identify"),
    path("end-session/", EndSessionAPIView.as_view(), name="api_hardware_end_session"),
    path("heartbeat/", HeartbeatAPIView.as_view(), name="api_hardware_heartbeat"),
    path("live-state/", live_state_json, name="api_hardware_live_state"),
    path("stream/", live_sse_stream, name="api_hardware_stream"),
    path("health/", health_json, name="api_hardware_health"),
]
