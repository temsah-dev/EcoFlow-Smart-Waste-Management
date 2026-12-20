from rest_framework import serializers
from .models import Bin


class BinSerializer(serializers.ModelSerializer):
    class Meta:
        model = Bin
        fields = [
            "id",
            "name",
            "device_id",
            "location",
            "status",
            "qr_code",
            "x_pos",
            "y_pos",
            "paper_empty_cm",
            "paper_full_cm",
            "plastic_empty_cm",
            "plastic_full_cm",
            "metal_empty_cm",
            "metal_full_cm",
            "other_empty_cm",
            "other_full_cm",
            "warning_threshold",
            "critical_threshold",
            "last_seen_at",
            "is_demo",
            "created_at",
        ]
        read_only_fields = ["id", "created_at", "last_seen_at"]
