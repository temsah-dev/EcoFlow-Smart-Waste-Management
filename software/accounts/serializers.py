import re
from django.contrib.auth.password_validation import validate_password
from rest_framework import serializers
from .models import User

EGYPTIAN_PHONE_RE = re.compile(r"^01[0125]\d{8}$")


class RegisterSerializer(serializers.ModelSerializer):
    password = serializers.CharField(write_only=True, min_length=6)

    class Meta:
        model = User
        fields = [
            "first_name",
            "last_name",
            "email",
            "phone_number",
            "password",
        ]

    def validate_phone_number(self, value: str) -> str:
        cleaned = (value or "").strip()
        if not EGYPTIAN_PHONE_RE.fullmatch(cleaned):
            raise serializers.ValidationError("Enter a valid 11-digit Egyptian phone number (01XXXXXXXXX).")
        return cleaned

    def validate_password(self, value: str) -> str:
        validate_password(value)
        return value

    def create(self, validated_data):
        password = validated_data.pop("password")
        return User.objects.create_user(
            password=password,
            username=validated_data["phone_number"],
            **validated_data,
        )
