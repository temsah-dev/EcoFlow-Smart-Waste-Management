from django.urls import path

from .views import (
    RecyclingSessionAPIView,
    receive_waste_result,
)

urlpatterns = [
    path(
        "sessions/",
        RecyclingSessionAPIView.as_view(),
        name="recycling_sessions"
    ),

    path(
        "receive-result/",
        receive_waste_result,
        name="receive_waste_result"
    ),
]