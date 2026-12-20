import re

from django.conf import settings
from django.contrib.auth import authenticate, login, logout
from django.contrib.auth.decorators import login_required
from django.contrib.auth.password_validation import validate_password
from django.core.cache import cache
from django.core.exceptions import ValidationError
from django.shortcuts import redirect, render
from django.utils.http import url_has_allowed_host_and_scheme

from accounts.models import User
from bins.models import Bin
from waste.models import RecyclingSession, WasteTransaction

EGYPTIAN_PHONE_RE = re.compile(r"^01[0125]\d{8}$")


def _client_ip(request) -> str:
    xff = request.META.get("HTTP_X_FORWARDED_FOR")
    return xff.split(",")[0].strip() if xff else request.META.get("REMOTE_ADDR", "unknown")


def home(request):
    return render(request, "home.html")


@login_required
def student_dashboard(request):
    user = request.user
    active_session = (
        RecyclingSession.objects.filter(user=user, status="active")
        .select_related("bin")
        .first()
    )
    total_recycling = WasteTransaction.objects.filter(user=user, is_demo=False).count()
    total_points = user.points
    recent_transactions = (
        WasteTransaction.objects.filter(user=user, is_demo=False)
        .select_related("bin")
        .order_by("-created_at")[:5]
    )
    return render(
        request,
        "student/dashboard.html",
        {
            "active_session": active_session,
            "total_recycling": total_recycling,
            "total_points": total_points,
            "recent_transactions": recent_transactions,
        },
    )


@login_required(login_url="/login/")
def scan_bin(request):
    bin_id = request.GET.get("bin_id")
    if not bin_id:
        return render(request, "student/bin_detail.html", {"error": "No bin ID provided"})

    try:
        bin_obj = Bin.objects.get(id=bin_id)
    except (Bin.DoesNotExist, ValueError):
        return render(request, "student/bin_detail.html", {"error": "Bin not found"})

    return render(request, "student/bin_detail.html", {"bin": bin_obj})


@login_required(login_url="/login/")
def start_recycling(request, bin_id):
    if request.method != "POST":
        return redirect(f"/scan/?bin_id={bin_id}")

    try:
        bin_obj = Bin.objects.get(id=bin_id)
    except Bin.DoesNotExist:
        return redirect("/dashboard/")

    active_session = RecyclingSession.objects.filter(user=request.user, status="active").first()
    if active_session:
        return redirect("/dashboard/")

    RecyclingSession.objects.create(user=request.user, bin=bin_obj)
    return redirect("/dashboard/")


def login_page(request):
    if request.user.is_authenticated:
        if request.user.is_staff:
            return redirect("/admin-panel/")
        return redirect("/dashboard/")

    raw_next = request.GET.get("next") or request.POST.get("next") or "/dashboard/"
    next_url = (
        raw_next
        if url_has_allowed_host_and_scheme(raw_next, allowed_hosts={request.get_host()})
        else "/dashboard/"
    )

    if request.method == "POST":
        phone_number = (request.POST.get("phone_number") or "").strip()
        password = request.POST.get("password") or ""
        rl_key = f"rl:web_login:{_client_ip(request)}:{phone_number}"
        limit = int(getattr(settings, "ECOFLOW_LOGIN_RATE_LIMIT", 10))
        window = int(getattr(settings, "ECOFLOW_LOGIN_RATE_WINDOW_S", 300))

        if int(cache.get(rl_key, 0)) >= limit:
            return render(
                request,
                "accounts/login.html",
                {
                    "error": "Too many failed login attempts. Please wait a few minutes.",
                    "next_url": next_url,
                },
                status=429,
            )

        user = authenticate(request, phone_number=phone_number, password=password)
        if user is not None:
            cache.delete(rl_key)
            login(request, user)
            if user.is_staff:
                return redirect("/admin-panel/")
            return redirect(next_url)

        cache.set(rl_key, int(cache.get(rl_key, 0)) + 1, timeout=window)
        return render(
            request,
            "accounts/login.html",
            {"error": "Invalid phone number or password", "next_url": next_url},
            status=401,
        )

    return render(request, "accounts/login.html", {"next_url": next_url})


def register_page(request):
    if request.user.is_authenticated:
        return redirect("/dashboard/")

    if request.method == "POST":
        first_name = (request.POST.get("first_name") or "").strip()
        last_name = (request.POST.get("last_name") or "").strip()
        email = (request.POST.get("email") or "").strip()
        phone_number = (request.POST.get("phone_number") or "").strip()
        password = request.POST.get("password") or ""
        confirm_password = request.POST.get("confirm_password") or ""

        if not first_name or not last_name:
            return render(request, "accounts/register.html", {"error": "First and last name are required."})

        if not EGYPTIAN_PHONE_RE.fullmatch(phone_number):
            return render(
                request,
                "accounts/register.html",
                {"error": "Please enter a valid Egyptian phone number (11 digits: 01XXXXXXXXX)."},
            )

        if User.objects.filter(phone_number=phone_number).exists():
            return render(request, "accounts/register.html", {"error": "Phone number already exists."})

        if password != confirm_password:
            return render(request, "accounts/register.html", {"error": "Passwords do not match."})

        try:
            validate_password(password)
        except ValidationError as exc:
            return render(request, "accounts/register.html", {"error": " ".join(exc.messages)})

        user = User.objects.create_user(
            phone_number=phone_number,
            password=password,
            username=phone_number,
            first_name=first_name,
            last_name=last_name,
            email=email,
        )
        login(request, user)
        return redirect("/dashboard/")

    return render(request, "accounts/register.html")


def logout_page(request):
    if request.method == "POST":
        logout(request)
    return redirect("/")


@login_required(login_url="/login/")
def history(request):
    transactions = (
        WasteTransaction.objects.filter(user=request.user, is_demo=False)
        .select_related("bin", "session")
        .order_by("-created_at")
    )
    return render(request, "student/history.html", {"transactions": transactions})


@login_required(login_url="/login/")
def leaderboard(request):
    users = User.objects.filter(is_staff=False, is_active=True).order_by("-points", "first_name")
    return render(request, "student/leaderboard.html", {"users": users})
