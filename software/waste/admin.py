from django.contrib import admin

from .models import RecyclingSession, WasteTransaction


@admin.register(RecyclingSession)
class RecyclingSessionAdmin(admin.ModelAdmin):
    list_display = (
        "user",
        "bin",
        "status",
        "started_at",
        "expires_at",
    )

    search_fields = (
        "user__phone_number",
        "bin__name",
        "bin__device_id",
    )

    list_filter = (
        "status",
        "bin",
    )

    ordering = ("-started_at",)


@admin.register(WasteTransaction)
class WasteTransactionAdmin(admin.ModelAdmin):
    list_display = (
        "user",
        "bin",
        "session",
        "material",
        "confidence",
        "points",
        "created_at",
    )

    search_fields = (
        "user__phone_number",
        "bin__name",
        "bin__device_id",
        "material",
    )

    list_filter = (
        "material",
        "bin",
    )

    ordering = ("-created_at",)