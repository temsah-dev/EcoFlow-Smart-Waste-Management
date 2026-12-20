from django.urls import path

from .admin_views import (
    admin_alerts,
    admin_composition,
    admin_export_events_csv,
    admin_export_readings_csv,
    admin_history,
    admin_login_page,
    admin_operator,
    admin_overview,
    admin_presentation_live,
    admin_settings,
    admin_students,
    health_page,
)
from .views import (
    history,
    home,
    leaderboard,
    login_page,
    logout_page,
    register_page,
    scan_bin,
    start_recycling,
    student_dashboard,
)

urlpatterns = [
    # Student & public site
    path("", home, name="home"),
    path("dashboard/", student_dashboard, name="student_dashboard"),
    path("scan/", scan_bin, name="scan_bin"),
    path("history/", history, name="history"),
    path("leaderboard/", leaderboard, name="leaderboard"),
    path("login/", login_page, name="login_page"),
    path("register/", register_page, name="register_page"),
    path("logout/", logout_page, name="logout_page"),
    path("recycling/start/<int:bin_id>/", start_recycling, name="start_recycling"),

    # Health check (public HTML + ?format=json)
    path("health/", health_page, name="health_page"),

    # Admin Panel (staff-only)
    path("admin-panel/login/", admin_login_page, name="admin_login"),
    path("admin-panel/", admin_overview, name="admin_overview"),
    path("admin-panel/live/", admin_presentation_live, name="admin_presentation_live"),
    path("admin-panel/alerts/", admin_alerts, name="admin_alerts"),
    path("admin-panel/operator/", admin_operator, name="admin_operator"),
    path("admin-panel/history/", admin_history, name="admin_history"),
    path("admin-panel/composition/", admin_composition, name="admin_composition"),
    path("admin-panel/settings/", admin_settings, name="admin_settings"),
    path("admin-panel/students/", admin_students, name="admin_students"),
    path("admin-panel/export/events.csv", admin_export_events_csv, name="admin_export_events_csv"),
    path("admin-panel/export/readings.csv", admin_export_readings_csv, name="admin_export_readings_csv"),
]
