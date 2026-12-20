from django.contrib import admin
from django.contrib.auth.admin import UserAdmin

from .models import User


@admin.register(User)
class CustomUserAdmin(UserAdmin):
    model = User

    list_display = (
        "phone_number",
        "first_name",
        "last_name",
        "points",
        "is_staff",
        "is_active",
    )

    search_fields = (
        "phone_number",
        "first_name",
        "last_name",
    )

    list_filter = (
        "is_staff",
        "is_active",
    )

    ordering = ("phone_number",)

    fieldsets = UserAdmin.fieldsets + (
        ("EcoFlow Information", {
            "fields": ("phone_number", "points"),
        }),
    )

    add_fieldsets = UserAdmin.add_fieldsets + (
        ("EcoFlow Information", {
            "fields": ("phone_number", "points"),
        }),
    )