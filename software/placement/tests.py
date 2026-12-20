"""Phase 4 tests: p-median solver, KDE heatmap, recommendation scoring formulas, and placement admin API."""
from __future__ import annotations

import json
from django.test import Client, TestCase

from accounts.models import User
from placement.engine import (
    PlacementError,
    compute_kde_heatmap,
    score_bin_recommendation,
    solve_p_median,
)
from placement.models import CampusObject, CampusRoad


class PlacementEngineTests(TestCase):
    def test_p_median_exact_solver_places_bins_on_roads(self):
        objs = [
            {"id": 1, "type": "gate", "x": 0.0, "y": 0.0, "weight": 2.0},
            {"id": 2, "type": "cafeteria", "x": 100.0, "y": 0.0, "weight": 8.0},
            {"id": 3, "type": "library", "x": 200.0, "y": 0.0, "weight": 4.0},
        ]
        roads = [
            {"id": 10, "from_object_id": 1, "to_object_id": 2, "length_m": 100.0},
            {"id": 11, "from_object_id": 2, "to_object_id": 3, "length_m": 100.0},
        ]
        res = solve_p_median(objs, roads, k=2)
        self.assertEqual(res["method_used"], "p-median-exact")
        self.assertEqual(len(res["bins"]), 2)
        self.assertGreaterEqual(res["avg_walk_distance_m"], 0.0)
        for b in res["bins"]:
            self.assertIn(b["on_road_id"], (10, 11))

    def test_disconnected_object_raises_clear_error(self):
        objs = [
            {"id": 1, "type": "gate", "x": 0.0, "y": 0.0, "weight": 2.0},
            {"id": 2, "type": "cafeteria", "x": 50.0, "y": 0.0, "weight": 8.0},
            {"id": 3, "type": "library", "x": 150.0, "y": 50.0, "weight": 4.0},
        ]
        roads = [{"id": 1, "from_object_id": 1, "to_object_id": 2, "length_m": 50.0}]
        with self.assertRaises(PlacementError):
            solve_p_median(objs, roads, k=1)

    def test_kde_heatmap_generates_normalized_points(self):
        objs = [
            {"x": 10.0, "y": 10.0, "weight": 5.0},
            {"x": 50.0, "y": 10.0, "weight": 8.0},
            {"x": 30.0, "y": 40.0, "weight": 6.0},
        ]
        pts = compute_kde_heatmap(objs)
        self.assertGreater(len(pts), 10)
        self.assertTrue(all(0.0 < p["intensity"] <= 1.0 for p in pts))

    def test_recommendation_scoring_all_branches(self):
        add = score_bin_recommendation(items_per_day=55.0, fill_rate_pct_hr=11.0, overflow_events_7d=4, current_max_fill=88)
        self.assertEqual(add["action"], "ADD A BIN HERE")
        self.assertGreaterEqual(add["scores"]["add_bin"], 0.65)

        freq = score_bin_recommendation(items_per_day=20.0, fill_rate_pct_hr=7.5, overflow_events_7d=0, current_max_fill=50)
        self.assertEqual(freq["action"], "INCREASE COLLECTION FREQUENCY")

        reloc = score_bin_recommendation(items_per_day=1.5, fill_rate_pct_hr=0.4, overflow_events_7d=0, current_max_fill=12)
        self.assertEqual(reloc["action"], "RELOCATE / REMOVE")

        keep = score_bin_recommendation(items_per_day=12.0, fill_rate_pct_hr=2.5, overflow_events_7d=0, current_max_fill=35)
        self.assertEqual(keep["action"], "KEEP AS IS")

    def test_placement_admin_page_and_api_require_staff(self):
        admin = User.objects.create_superuser(phone_number="01099997777", password="AdminPass123!", username="01099997777")
        c = Client()
        self.assertEqual(c.get("/admin-panel/placement/").status_code, 302)

        c.login(phone_number="01099997777", password="AdminPass123!")
        r = c.get("/admin-panel/placement/")
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "ASSUMED (Admin-Set)")

        r1 = c.post("/admin-panel/placement/api/objects/", data=json.dumps({"type": "cafeteria", "x": 100, "y": 100}), content_type="application/json")
        r2 = c.post("/admin-panel/placement/api/objects/", data=json.dumps({"type": "library", "x": 220, "y": 100}), content_type="application/json")
        self.assertEqual(r1.status_code, 201)
        self.assertEqual(r2.status_code, 201)
        o1, o2 = r1.json()["id"], r2.json()["id"]
        rr = c.post(
            "/admin-panel/placement/api/roads/",
            data=json.dumps({"from_object_id": o1, "to_object_id": o2, "length_m": 60}),
            content_type="application/json",
        )
        self.assertEqual(rr.status_code, 201)
        ro = c.post("/admin-panel/placement/api/optimize/", data=json.dumps({"k": 1}), content_type="application/json")
        self.assertEqual(ro.status_code, 200)
        self.assertEqual(ro.json()["method_used"], "p-median-exact")
