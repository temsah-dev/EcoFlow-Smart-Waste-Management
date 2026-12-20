from django.contrib import admin
from django.urls import include, path

urlpatterns = [
    path("admin/", admin.site.urls),
    path("admin-panel/placement/", include("placement.urls")),
    path("", include("dashboard.urls")),
    path("api/accounts/", include("accounts.urls")),
    path("api/bins/", include("bins.urls")),
    path("api/waste/", include("waste.urls")),
    path("api/hardware/", include("hardware.urls")),
]
