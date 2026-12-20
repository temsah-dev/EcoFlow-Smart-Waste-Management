from django.contrib import admin

from .models import Bin


@admin.register(Bin)
class BinAdmin(admin.ModelAdmin):
    list_display = (
        "name",
        "device_id",
        "location",
        "status",
        "created_at",
    )

    search_fields = (
        "name",
        "device_id",
        "location",
    )

    list_filter = (
        "status",
    )

    ordering = ("-created_at",)