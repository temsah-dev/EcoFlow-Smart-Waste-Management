from django.conf import settings
from django.db import models
from bins.models import Bin


class RecyclingSession(models.Model):
    STATUS_CHOICES = [
        ("active", "Active"),
        ("completed", "Completed"),
        ("expired", "Expired"),
    ]

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="recycling_sessions",
    )

    bin = models.ForeignKey(
        Bin,
        on_delete=models.CASCADE,
        related_name="recycling_sessions",
    )

    status = models.CharField(
        max_length=20,
        choices=STATUS_CHOICES,
        default="active",
    )

    started_at = models.DateTimeField(auto_now_add=True)
    expires_at = models.DateTimeField(null=True, blank=True)

    def __str__(self):
        return f"{self.user.phone_number} - {self.bin.name}"


class WasteTransaction(models.Model):
    # C4: Real 'other' material added; 'unknown' preserved for legacy rows.
    MATERIAL_CHOICES = [
        ("plastic", "Plastic"),
        ("paper", "Paper"),
        ("metal", "Metal"),
        ("other", "Other"),
        ("unknown", "Unknown (Legacy)"),
    ]

    SOURCE_CHOICES = [
        ("model", "AI Model"),
        ("manual_override", "Manual Override"),
        ("keypad", "Keypad"),
        ("simulator", "Simulator (Demo)"),
    ]

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="waste_transactions",
        null=True,
        blank=True,
    )

    bin = models.ForeignKey(
        Bin,
        on_delete=models.CASCADE,
        related_name="waste_transactions",
    )

    session = models.ForeignKey(
        RecyclingSession,
        on_delete=models.CASCADE,
        related_name="waste_transactions",
        null=True,
        blank=True,
    )

    material = models.CharField(
        max_length=20,
        choices=MATERIAL_CHOICES,
    )

    confidence = models.FloatField(default=0.0)
    points = models.PositiveIntegerField(default=0)

    # Provenance, rejection, demo isolation, and idempotency (Rule 4, Rule 8, C14)
    source = models.CharField(max_length=24, choices=SOURCE_CHOICES, default="model")
    override_key = models.CharField(max_length=16, blank=True, default="")
    is_rejected = models.BooleanField(default=False)
    is_demo = models.BooleanField(default=False)
    idempotency_key = models.CharField(
        max_length=128,
        null=True,
        blank=True,
        unique=True,
    )

    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        who = self.user.phone_number if self.user else "anonymous"
        return f"{who} - {self.material} ({self.source})"
