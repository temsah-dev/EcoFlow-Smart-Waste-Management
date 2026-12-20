from django.db import models


class Bin(models.Model):
    STATUS_CHOICES = [
        ("online", "Online"),
        ("offline", "Offline"),
        ("maintenance", "Maintenance"),
    ]

    name = models.CharField(max_length=100)
    device_id = models.CharField(max_length=100, unique=True)
    location = models.CharField(max_length=255)
    status = models.CharField(
        max_length=20,
        choices=STATUS_CHOICES,
        default="offline",
    )
    qr_code = models.CharField(max_length=255, blank=True)

    # 2D schematic campus grid coordinates in meters (Phase 4)
    x_pos = models.FloatField(null=True, blank=True)
    y_pos = models.FloatField(null=True, blank=True)

    # Per-compartment ultrasonic calibration (cm): empty distance vs full distance
    paper_empty_cm = models.FloatField(default=40.0)
    paper_full_cm = models.FloatField(default=5.0)
    plastic_empty_cm = models.FloatField(default=40.0)
    plastic_full_cm = models.FloatField(default=5.0)
    metal_empty_cm = models.FloatField(default=40.0)
    metal_full_cm = models.FloatField(default=5.0)
    other_empty_cm = models.FloatField(default=40.0)
    other_full_cm = models.FloatField(default=5.0)

    # Alert thresholds (%)
    warning_threshold = models.PositiveIntegerField(default=70)
    critical_threshold = models.PositiveIntegerField(default=90)

    # Telemetry & provenance
    last_seen_at = models.DateTimeField(null=True, blank=True)
    is_demo = models.BooleanField(default=False)

    created_at = models.DateTimeField(auto_now_add=True)

    def get_calibration(self, compartment: str) -> tuple[float, float]:
        comp = compartment.lower()
        return (
            float(getattr(self, f"{comp}_empty_cm", 40.0)),
            float(getattr(self, f"{comp}_full_cm", 5.0)),
        )

    def has_blind_zone_warning(self) -> bool:
        return any(
            getattr(self, f"{c}_full_cm") < 5.0
            for c in ("paper", "plastic", "metal", "other")
        )

    def __str__(self):
        return f"{self.name} ({self.device_id})"
