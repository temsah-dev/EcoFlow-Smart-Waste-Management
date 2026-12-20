from django.conf import settings
from django.contrib.auth import authenticate, login, logout
from django.core.cache import cache
from rest_framework import status
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from .serializers import RegisterSerializer


def _client_ip(request) -> str:
    xff = request.META.get("HTTP_X_FORWARDED_FOR")
    return xff.split(",")[0].strip() if xff else request.META.get("REMOTE_ADDR", "unknown")


class RegisterAPIView(APIView):
    permission_classes = [AllowAny]

    def post(self, request):
        serializer = RegisterSerializer(data=request.data)
        if serializer.is_valid():
            user = serializer.save()
            return Response(
                {"message": "Registration successful", "user_id": user.id},
                status=status.HTTP_201_CREATED,
            )
        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)


class LoginAPIView(APIView):
    permission_classes = [AllowAny]

    def post(self, request):
        phone_number = str(request.data.get("phone_number") or "").strip()
        password = request.data.get("password") or ""
        rl_key = f"rl:api_login:{_client_ip(request)}:{phone_number}"
        limit = int(getattr(settings, "ECOFLOW_LOGIN_RATE_LIMIT", 10))
        window = int(getattr(settings, "ECOFLOW_LOGIN_RATE_WINDOW_S", 300))

        if int(cache.get(rl_key, 0)) >= limit:
            return Response(
                {"error": "Too many login attempts. Please wait and try again."},
                status=status.HTTP_429_TOO_MANY_REQUESTS,
            )

        user = authenticate(request, phone_number=phone_number, password=password)
        if user is None:
            cache.set(rl_key, int(cache.get(rl_key, 0)) + 1, timeout=window)
            return Response(
                {"error": "Invalid phone number or password"},
                status=status.HTTP_401_UNAUTHORIZED,
            )

        cache.delete(rl_key)
        login(request, user)
        return Response(
            {
                "message": "Login successful",
                "user": {
                    "id": user.id,
                    "phone_number": user.phone_number,
                    "name": user.get_full_name(),
                    "email": user.email,
                    "points": user.points,
                    "is_staff": user.is_staff,
                },
            }
        )


class LogoutAPIView(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request):
        logout(request)
        return Response({"message": "Logout successful"})


class MeAPIView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        user = request.user
        return Response(
            {
                "id": user.id,
                "phone_number": user.phone_number,
                "name": user.get_full_name(),
                "email": user.email,
                "points": user.points,
                "is_staff": user.is_staff,
            }
        )
