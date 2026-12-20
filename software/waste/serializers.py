from rest_framework import serializers
from .models import RecyclingSession, WasteTransaction


class RecyclingSessionSerializer(serializers.ModelSerializer):
    class Meta:
        model = RecyclingSession
        fields = [
            "id",
            "user",
            "bin",
            "status",
            "started_at",
            "expires_at",
        ]
        read_only_fields = ["id", "started_at"]


class WasteTransactionSerializer(serializers.ModelSerializer):
    class Meta:
        model = WasteTransaction
        fields = [
            "id",
            "user",
            "bin",
            "session",
            "material",
            "confidence",
            "points",
            "created_at",
        ]
        read_only_fields = [
            "id",
            "user",
            "points",
            "created_at",
        ]