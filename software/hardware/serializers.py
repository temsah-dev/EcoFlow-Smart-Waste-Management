from rest_framework import serializers
from .models import Alert, DeviceHealth, SensorReading


class SensorReadingSerializer(serializers.ModelSerializer):
    class Meta:
        model = SensorReading
        fields = [
            "id",
            "bin",
            "plastic_fill",
            "paper_fill",
            "metal_fill",
            "other_fill",
            "plastic_cm",
            "paper_cm",
            "metal_cm",
            "other_cm",
            "plastic_status",
            "paper_status",
            "metal_status",
            "other_status",
            "is_demo",
            "is_legacy_unreliable",
            "created_at",
        ]
        read_only_fields = ["id", "created_at"]


class AlertSerializer(serializers.ModelSerializer):
    bin_name = serializers.CharField(source="bin.name", read_only=True)

    class Meta:
        model = Alert
        fields = [
            "id",
            "bin",
            "bin_name",
            "compartment",
            "alert_type",
            "severity",
            "message",
            "is_acknowledged",
            "is_resolved",
            "is_demo",
            "created_at",
        ]


class DeviceHealthSerializer(serializers.ModelSerializer):
    class Meta:
        model = DeviceHealth
        fields = "__all__"
