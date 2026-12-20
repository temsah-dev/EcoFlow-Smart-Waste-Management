from django.db import models
from bins.models import Bin


class SensorReading(models.Model):
    STATUS_CHOICES = [
        ("ok", "OK"),
        ("no_data", "No Data"),
        ("possibly_full_blind_zone", "Possibly Full (Sensor Blind Zone)"),
        ("legacy_unreliable", "Legacy / Unreliable"),
    ]

    bin = models.ForeignKey(
        Bin,
        on_delete=models.CASCADE,
        related_name="sensor_readings",
    )

    # C6: Nullable so invalid readings store NULL ("no data"), NEVER 0% fill!
    plastic_fill = models.PositiveIntegerField(null=True, blank=True, default=None)
    paper_fill = models.PositiveIntegerField(null=True, blank=True, default=None)
    metal_fill = models.PositiveIntegerField(null=True, blank=True, default=None)
    other_fill = models.PositiveIntegerField(null=True, blank=True, default=None)

    # Raw filtered distances (cm) when available
    plastic_cm = models.FloatField(null=True, blank=True, default=None)
    paper_cm = models.FloatField(null=True, blank=True, default=None)
    metal_cm = models.FloatField(null=True, blank=True, default=None)
    other_cm = models.FloatField(null=True, blank=True, default=None)

    # Per-compartment validity / blind-zone status
    plastic_status = models.CharField(max_length=32, choices=STATUS_CHOICES, default="ok")
    paper_status = models.CharField(max_length=32, choices=STATUS_CHOICES, default="ok")
    metal_status = models.CharField(max_length=32, choices=STATUS_CHOICES, default="ok")
    other_status = models.CharField(max_length=32, choices=STATUS_CHOICES, default="no_data")

    is_demo = models.BooleanField(default=False)
    is_legacy_unreliable = models.BooleanField(default=False)

    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"{self.bin.name} - {self.created_at}"


class DeviceHealth(models.Model):
    bin = models.OneToOneField(
        Bin,
        on_delete=models.CASCADE,
        related_name="health",
    )
    serial_connected = models.BooleanField(default=False)
    serial_port = models.CharField(max_length=64, blank=True, default="")
    firmware_mode = models.CharField(max_length=24, default="legacy")
    firmware_note = models.CharField(max_length=160, default="updates after each throw")
    camera_ok = models.BooleanField(default=False)
    camera_report = models.CharField(max_length=255, blank=True, default="")
    model_loaded = models.BooleanField(default=False)
    model_name = models.CharField(max_length=80, blank=True, default="")
    cv_state = models.CharField(max_length=32, default="UNKNOWN")
    is_stuck = models.BooleanField(default=False)
    tuned_status = models.CharField(max_length=64, default="UNTUNED_CONSERVATIVE_DEFAULTS")
    upload_queue_depth = models.PositiveIntegerField(default=0)
    spooled_events = models.PositiveIntegerField(default=0)
    last_heartbeat_at = models.DateTimeField(null=True, blank=True)
    last_reading_at = models.DateTimeField(null=True, blank=True)
    extra_json = models.JSONField(default=dict, blank=True)

    def __str__(self):
        return f"Health({self.bin.device_id}: {self.cv_state})"


class Alert(models.Model):
    TYPE_CHOICES = [
        ("warning", "Fill Warning"),
        ("critical", "Fill Critical"),
        ("offline", "Bin Offline"),
        ("stuck", "Item Stuck on Plate"),
        ("blind_zone", "Sensor Blind Zone"),
    ]
    SEVERITY_CHOICES = [
        ("warning", "Warning"),
        ("critical", "Critical"),
    ]

    bin = models.ForeignKey(Bin, on_delete=models.CASCADE, related_name="alerts")
    compartment = models.CharField(max_length=24, default="system")
    alert_type = models.CharField(max_length=24, choices=TYPE_CHOICES)
    severity = models.CharField(max_length=16, choices=SEVERITY_CHOICES, default="warning")
    message = models.CharField(max_length=255)
    is_acknowledged = models.BooleanField(default=False)
    is_resolved = models.BooleanField(default=False)
    is_demo = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)
    acknowledged_at = models.DateTimeField(null=True, blank=True)
    resolved_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"[{self.severity.upper()}] {self.bin.device_id} {self.alert_type}: {self.message}"


class SystemSettings(models.Model):
    """Singleton admin-editable runtime configuration."""

    simulator_enabled = models.BooleanField(default=False)
    stale_timeout_seconds = models.PositiveIntegerField(default=60)

    # Single shared points table (C4)
    points_plastic = models.PositiveIntegerField(default=10)
    points_paper = models.PositiveIntegerField(default=5)
    points_metal = models.PositiveIntegerField(default=15)
    points_other = models.PositiveIntegerField(default=0)

    # Anti-cheat (Phase 5)
    daily_points_cap = models.PositiveIntegerField(default=200)
    points_cooldown_seconds = models.PositiveIntegerField(default=5)
    award_points_on_override = models.BooleanField(default=True)

    updated_at = models.DateTimeField(auto_now=True)

    @classmethod
    def load(cls) -> "SystemSettings":
        obj, _ = cls.objects.get_or_create(pk=1)
        return obj

    def points_map(self) -> dict[str, int]:
        return {
            "plastic": int(self.points_plastic),
            "paper": int(self.points_paper),
            "metal": int(self.points_metal),
            "other": int(self.points_other),
            "unknown": 0,
        }
