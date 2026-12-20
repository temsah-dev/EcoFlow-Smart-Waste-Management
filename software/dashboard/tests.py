"""Phase 3 tests: Admin auth isolation, all admin pages, CSV export, /health, Presentation View."""
from __future__ import annotations

from django.test import Client, TestCase

from accounts.models import User
from bins.models import Bin
from hardware.models import Alert
from hardware.services import process_and_store_sensor_reading
from waste.services import record_waste_event


class AdminPanelTests(TestCase):
    def setUp(self):
        self.student = User.objects.create_user(
            phone_number="01011112222", password="StudentPass1!", username="01011112222"
        )
        self.admin = User.objects.create_superuser(
            phone_number="01099998888", password="AdminPass123!", username="01099998888"
        )
        self.bin = Bin.objects.create(name="Main Bin", device_id="main-bin", location="Gate")
        process_and_store_sensor_reading(
            self.bin, raw_distances_cm={"paper": 10.0, "plastic": 20.0, "metal": 30.0, "other": -1.0}
        )
        record_waste_event(bin_obj=self.bin, material="paper", confidence=0.91, user=self.student, source="model")
        record_waste_event(
            bin_obj=self.bin, material="metal", confidence=1.0, user=self.student, source="manual_override", override_key="M"
        )

    def test_student_cannot_access_admin_panel(self):
        c = Client()
        c.login(phone_number="01011112222", password="StudentPass1!")
        for path in ("/admin-panel/", "/admin-panel/operator/", "/admin-panel/settings/", "/admin-panel/live/"):
            resp = c.get(path)
            self.assertEqual(resp.status_code, 302, f"Student should be redirected from {path}")
            self.assertIn("/admin-panel/login/", resp["Location"])

    def test_admin_can_access_all_sections_and_exports(self):
        c = Client()
        resp_login = c.post("/admin-panel/login/", {"phone_number": "01099998888", "password": "AdminPass123!"})
        self.assertEqual(resp_login.status_code, 302)

        for path in (
            "/admin-panel/",
            "/admin-panel/live/",
            "/admin-panel/alerts/",
            "/admin-panel/operator/",
            "/admin-panel/history/",
            "/admin-panel/composition/",
            "/admin-panel/settings/",
            "/admin-panel/students/",
            "/health/",
            "/health/?format=json",
        ):
            r = c.get(path)
            self.assertEqual(r.status_code, 200, f"Expected 200 for {path}, got {r.status_code}")

        # Verify composition excludes manual_override from model confidence (91.0%, NOT 95.5%)
        comp = c.get("/admin-panel/composition/")
        self.assertContains(comp, "91.0%")
        self.assertContains(comp, "NOT live webcam accuracy")

        # Verify CSV exports
        csv_ev = c.get("/admin-panel/export/events.csv")
        self.assertEqual(csv_ev.status_code, 200)
        self.assertIn(b"manual_override", csv_ev.content)

        csv_sr = c.get("/admin-panel/export/readings.csv")
        self.assertEqual(csv_sr.status_code, 200)
        self.assertIn(b"paper_fill_pct", csv_sr.content)

        # Verify alert ack & resolve
        alert = Alert.objects.first()
        self.assertIsNotNone(alert)
        r_ack = c.post("/admin-panel/alerts/", {"alert_id": alert.id, "action": "ack"})
        self.assertEqual(r_ack.status_code, 302)
        alert.refresh_from_db()
        self.assertTrue(alert.is_acknowledged)
        r_res = c.post("/admin-panel/alerts/", {"alert_id": alert.id, "action": "resolve"})
        self.assertEqual(r_res.status_code, 302)
        alert.refresh_from_db()
        self.assertTrue(alert.is_resolved)
