from django.urls import path
from .views import (
    BinListCreateAPIView,
    BinDetailAPIView,
)

urlpatterns = [
    path("", BinListCreateAPIView.as_view()),
    path("<int:pk>/", BinDetailAPIView.as_view()),
]