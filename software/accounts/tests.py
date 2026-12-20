"""Phase 5 tests: password hashing, phone validation, login rate-limiting, open-redirect protection."""
from __future__ import annotations

import json
from django.core.cache import cache
from django.test import Client, TestCase, override_settings

from accounts.models import User


class StudentAuthHardeningTests(TestCase):
    def setUp(self):
        cache.clear()
        self.user = User.objects.create_user(
            phone_number="01055556666",
            password="StrongPass123!",
            username="01055556666",
            first_name="Sara",
            last_name="Ali",
        )

    def test_passwords_are_hashed_not_plaintext(self):
        self.assertTrue(self.user.password.startswith("pbkdf2_sha256$"))
        self.assertNotIn("StrongPass123!", self.user.password)

    def test_api_register_validates_egyptian_phone_and_hashes_password(self):
        c = Client()
        bad = c.post(
            "/api/accounts/register/",
            data=json.dumps(
                {"first_name": "A", "last_name": "B", "email": "a@b.com", "phone_number": "12345", "password": "ValidPassword1!"}
            ),
            content_type="application/json",
        )
        self.assertEqual(bad.status_code, 400)

        good = c.post(
            "/api/accounts/register/",
            data=json.dumps(
                {"first_name": "Omar", "last_name": "Nour", "email": "omar@u.edu", "phone_number": "01122334455", "password": "ValidPassword1!"}
            ),
            content_type="application/json",
        )
        self.assertEqual(good.status_code, 201)
        u = User.objects.get(phone_number="01122334455")
        self.assertTrue(u.password.startswith("pbkdf2_sha256$"))

    @override_settings(ECOFLOW_LOGIN_RATE_LIMIT=3, ECOFLOW_LOGIN_RATE_WINDOW_S=60)
    def test_login_rate_limiting_blocks_brute_force(self):
        c = Client()
        for _ in range(3):
            r = c.post("/login/", {"phone_number": "01055556666", "password": "wrong"})
            self.assertEqual(r.status_code, 401)
        blocked = c.post("/login/", {"phone_number": "01055556666", "password": "wrong"})
        self.assertEqual(blocked.status_code, 429)

    def test_open_redirect_on_next_param_is_blocked(self):
        c = Client()
        r = c.post("/login/", {"phone_number": "01055556666", "password": "StrongPass123!", "next": "https://evil.example/phish"})
        self.assertEqual(r.status_code, 302)
        self.assertEqual(r["Location"], "/dashboard/")
