"""Ported 2D Schematic Grid p-median Optimizer, KDE Heatmap, & Transparent Telemetry Analytics.

Ported cleanly from `x/final/map-optimization (3)/map-optimization/backend`
(reference folder left 100% untouched) with:
- Discretized road candidate network (every 5 m) using NetworkX
- Exact PuLP CBC p-median solver + snapped weighted k-means fallback
- Weighted Gaussian KDE heatmap (meters, zero GPS/internet dependency)
- Per-bin telemetry metrics & transparent visible recommendation scoring formulas (C16)
"""
from __future__ import annotations

import logging
import math
import time
from collections import Counter
from datetime import timedelta
from typing import Any

import networkx as nx
import numpy as np
import pulp
from django.utils import timezone

from bins.models import Bin
from hardware.models import SensorReading
from waste.models import WasteTransaction

logger = logging.getLogger("ecoflow.placement")

ROAD_SAMPLE_INTERVAL_M = 5.0
OPTIMIZE_TIMEOUT_SECONDS = 15
KMEANS_FALLBACK_CANDIDATE_THRESHOLD = 500
HEATMAP_MIN_POINTS = 3
HEATMAP_BANDWIDTH_METERS = 18.0
HEATMAP_GRID_SIZE = 32


class PlacementError(ValueError):
    pass


# ---------- 1. Discretized Road Network + p-Median Optimizer (ported from x\final) ----------

def build_network(objects: list[dict[str, Any]], roads: list[dict[str, Any]]) -> nx.Graph:
    G = nx.Graph()
    obj_by_id = {o["id"]: o for o in objects}
    for o in objects:
        G.add_node(
            f"obj_{o['id']}",
            x=float(o["x"]),
            y=float(o["y"]),
            weight=float(o["weight"]),
            is_candidate=False,
            object_id=o["id"],
        )

    for r in roads:
        a = obj_by_id.get(r["from_object_id"])
        b = obj_by_id.get(r["to_object_id"])
        if a is None or b is None:
            continue
        length = float(r["length_m"])
        n_segments = max(2, math.floor(length / ROAD_SAMPLE_INTERVAL_M))
        prev_node = f"obj_{a['id']}"
        seg_len = length / float(n_segments)

        for i in range(1, n_segments):
            t = i / float(n_segments)
            x = float(a["x"]) + t * (float(b["x"]) - float(a["x"]))
            y = float(a["y"]) + t * (float(b["y"]) - float(a["y"]))
            node_id = f"road_{r['id']}_{i}"
            G.add_node(node_id, x=x, y=y, weight=0.0, is_candidate=True, road_id=r["id"])
            G.add_edge(prev_node, node_id, length=seg_len)
            prev_node = node_id

        G.add_edge(prev_node, f"obj_{b['id']}", length=seg_len)
    return G


def demand_nodes(G: nx.Graph) -> list[str]:
    return [n for n, d in G.nodes(data=True) if not d["is_candidate"] and d["weight"] > 0]


def candidate_nodes(G: nx.Graph) -> list[str]:
    return [n for n, d in G.nodes(data=True) if d["is_candidate"]]


def _snap_to_nearest_road_point(x: float, y: float, roads_geom: list[dict[str, Any]]) -> tuple[float, float, int | None]:
    best = (x, y)
    best_dist = float("inf")
    best_road_id = None
    for r in roads_geom:
        ax, ay, bx, by = r["ax"], r["ay"], r["bx"], r["by"]
        dx, dy = bx - ax, by - ay
        seg_len2 = dx * dx + dy * dy
        t = 0.0 if seg_len2 == 0 else max(0.0, min(1.0, ((x - ax) * dx + (y - ay) * dy) / seg_len2))
        px, py = ax + t * dx, ay + t * dy
        d = math.hypot(x - px, y - py)
        if d < best_dist:
            best_dist = d
            best = (px, py)
            best_road_id = r["id"]
    return best[0], best[1], best_road_id


def _weighted_kmeans_snapped(objects: list[dict[str, Any]], roads: list[dict[str, Any]], k: int, seed: int = 42):
    demand_objs = [o for o in objects if float(o["weight"]) > 0]
    coords = np.array([[float(o["x"]), float(o["y"])] for o in demand_objs])
    w = np.array([float(o["weight"]) for o in demand_objs], dtype=float)
    n = len(demand_objs)
    k = min(k, n)

    rng = np.random.default_rng(seed)
    centers = coords[rng.choice(n, size=k, replace=False)].copy()
    for _ in range(50):
        d = np.linalg.norm(coords[:, None, :] - centers[None, :, :], axis=2)
        assign = np.argmin(d, axis=1)
        new_centers = centers.copy()
        for c in range(k):
            mask = assign == c
            if mask.sum() > 0:
                new_centers[c] = np.average(coords[mask], axis=0, weights=w[mask])
        if np.allclose(new_centers, centers):
            break
        centers = new_centers

    d = np.linalg.norm(coords[:, None, :] - centers[None, :, :], axis=2)
    assign = np.argmin(d, axis=1)
    avg_dist = float(np.average(d[np.arange(n), assign], weights=w))

    obj_by_id = {o["id"]: o for o in objects}
    roads_geom = [
        {
            "id": r["id"],
            "ax": float(obj_by_id[r["from_object_id"]]["x"]),
            "ay": float(obj_by_id[r["from_object_id"]]["y"]),
            "bx": float(obj_by_id[r["to_object_id"]]["x"]),
            "by": float(obj_by_id[r["to_object_id"]]["y"]),
        }
        for r in roads
        if r["from_object_id"] in obj_by_id and r["to_object_id"] in obj_by_id
    ]
    bins = []
    for cx, cy in centers:
        sx, sy, rid = _snap_to_nearest_road_point(float(cx), float(cy), roads_geom)
        bins.append({"x": round(sx, 2), "y": round(sy, 2), "on_road_id": rid})
    return bins, round(avg_dist, 2)


def solve_p_median(objects: list[dict[str, Any]], roads: list[dict[str, Any]], k: int) -> dict[str, Any]:
    if not isinstance(k, int) or isinstance(k, bool) or k <= 0:
        raise PlacementError("k must be a positive integer")
    if not roads:
        raise PlacementError("Draw at least one road connecting campus locations before optimizing.")

    G = build_network(objects, roads)
    demand = demand_nodes(G)
    candidates = candidate_nodes(G)

    if not demand:
        raise PlacementError("Add at least one campus location with assumed demand weight > 0.")
    if not candidates:
        raise PlacementError("No candidate points on roads available.")
    if k > len(candidates):
        raise PlacementError(f"k={k} exceeds available road candidate points ({len(candidates)}).")

    if len(candidates) > KMEANS_FALLBACK_CANDIDATE_THRESHOLD:
        bins, avg_d = _weighted_kmeans_snapped(objects, roads, k)
        return {"bins": bins, "avg_walk_distance_m": avg_d, "method_used": "kmeans-large-n"}

    n_d, n_c = len(demand), len(candidates)
    dist = np.zeros((n_d, n_c))
    for i, dn in enumerate(demand):
        lengths = nx.single_source_dijkstra_path_length(G, dn, weight="length")
        for j, cn in enumerate(candidates):
            dist[i, j] = lengths.get(cn, float("inf"))

    if np.isinf(dist).any():
        raise PlacementError("Every campus location with weight > 0 must be connected by a road before optimizing.")

    weights = [float(G.nodes[dn]["weight"]) for dn in demand]
    prob = pulp.LpProblem("ecoflow_p_median", pulp.LpMinimize)
    x = {j: pulp.LpVariable(f"open_{j}", cat="Binary") for j in range(n_c)}
    y = {
        i: {j: pulp.LpVariable(f"assign_{i}_{j}", cat="Binary") for j in range(n_c)}
        for i in range(n_d)
    }

    prob += pulp.lpSum(weights[i] * dist[i][j] * y[i][j] for i in range(n_d) for j in range(n_c))
    prob += pulp.lpSum(x[j] for j in range(n_c)) == k
    for i in range(n_d):
        prob += pulp.lpSum(y[i][j] for j in range(n_c)) == 1
        for j in range(n_c):
            prob += y[i][j] <= x[j]

    start = time.monotonic()
    try:
        solver = pulp.PULP_CBC_CMD(msg=False, timeLimit=OPTIMIZE_TIMEOUT_SECONDS)
        prob.solve(solver)
    except Exception as exc:
        logger.warning("PuLP solve failed (%s); using snapped k-means fallback.", exc)
        bins, avg_d = _weighted_kmeans_snapped(objects, roads, k)
        return {"bins": bins, "avg_walk_distance_m": avg_d, "method_used": "kmeans-fallback"}

    if pulp.LpStatus[prob.status] != "Optimal" or (time.monotonic() - start) > OPTIMIZE_TIMEOUT_SECONDS:
        bins, avg_d = _weighted_kmeans_snapped(objects, roads, k)
        return {"bins": bins, "avg_walk_distance_m": avg_d, "method_used": "kmeans-fallback"}

    chosen = [j for j in range(n_c) if (pulp.value(x[j]) or 0) > 0.5]
    total_weighted = 0.0
    for i in range(n_d):
        best_d = min(dist[i][j] for j in chosen)
        total_weighted += weights[i] * best_d
    avg_dist = total_weighted / sum(weights) if sum(weights) > 0 else 0.0

    bins = []
    for j in chosen:
        nd = G.nodes[candidates[j]]
        bins.append({"x": round(float(nd["x"]), 2), "y": round(float(nd["y"]), 2), "on_road_id": nd.get("road_id")})

    return {
        "bins": bins,
        "avg_walk_distance_m": round(avg_dist, 2),
        "method_used": "p-median-exact",
    }


def compute_kde_heatmap(objects: list[dict[str, Any]], bandwidth_m: float = HEATMAP_BANDWIDTH_METERS, grid_size: int = HEATMAP_GRID_SIZE) -> list[dict[str, float]]:
    weighted = [o for o in objects if float(o["weight"]) > 0]
    if len(weighted) < HEATMAP_MIN_POINTS:
        raise PlacementError(f"Need at least {HEATMAP_MIN_POINTS} campus objects with weight > 0 for heatmap.")

    xs = np.array([float(o["x"]) for o in weighted])
    ys = np.array([float(o["y"]) for o in weighted])
    ws = np.array([float(o["weight"]) for o in weighted], dtype=float)
    ws = ws / ws.max() if ws.max() > 0 else ws

    x_min, x_max = xs.min() - 2 * bandwidth_m, xs.max() + 2 * bandwidth_m
    y_min, y_max = ys.min() - 2 * bandwidth_m, ys.max() + 2 * bandwidth_m
    gx, gy = np.meshgrid(np.linspace(x_min, x_max, grid_size), np.linspace(y_min, y_max, grid_size))
    gx_f, gy_f = gx.ravel(), gy.ravel()

    density = np.zeros(len(gx_f))
    for xi, yi, wi in zip(xs, ys, ws):
        density += wi * np.exp(-0.5 * ((gx_f - xi) ** 2 + (gy_f - yi) ** 2) / (bandwidth_m ** 2))
    if density.max() > 0:
        density /= density.max()

    return [
        {"x": round(float(gx_f[i]), 2), "y": round(float(gy_f[i]), 2), "intensity": round(float(density[i]), 3)}
        for i in range(len(density))
        if density[i] >= 0.08
    ]


# ---------- 2. Transparent Telemetry-Based Recommendation Scoring (C16) ----------

RECOMMENDATION_FORMULAS = {
    "add_bin": (
        "Add-Bin Score = 0.45 * min(1, fill_rate_pct_hr / 10) + "
        "0.35 * min(1, overflow_events_7d / 3) + 0.20 * min(1, items_per_day / 50). "
        "Triggered when score >= 0.65."
    ),
    "increase_collection": (
        "Collection-Frequency Score = 0.60 * min(1, fill_rate_pct_hr / 8) + "
        "0.40 * (1 if hours_to_critical <= 12 else 0). Triggered when score >= 0.55 and Add-Bin < 0.65."
    ),
    "relocate_remove": (
        "Underuse Score = 1.0 - min(1, items_per_day / 10). "
        "Triggered when items_per_day < 4.0 and fill_rate_pct_hr < 1.5."
    ),
}


def score_bin_recommendation(
    *,
    items_per_day: float,
    fill_rate_pct_hr: float,
    overflow_events_7d: int,
    current_max_fill: int | None,
) -> dict[str, Any]:
    """Pure, deterministic, unit-testable recommendation scorer with full transparency."""
    add_score = (
        0.45 * min(1.0, fill_rate_pct_hr / 10.0)
        + 0.35 * min(1.0, overflow_events_7d / 3.0)
        + 0.20 * min(1.0, items_per_day / 50.0)
    )
    hours_to_critical = (
        round((90.0 - float(current_max_fill or 0)) / fill_rate_pct_hr, 1)
        if fill_rate_pct_hr > 0.1
        else None
    )
    freq_score = 0.60 * min(1.0, fill_rate_pct_hr / 8.0) + (
        0.40 if (hours_to_critical is not None and hours_to_critical <= 12.0) else 0.0
    )
    underuse_score = 1.0 - min(1.0, items_per_day / 10.0)

    if add_score >= 0.65:
        action = "ADD A BIN HERE"
        badge = "crit"
        reason = (
            f"High demand: {fill_rate_pct_hr:.1f}%/hr fill rate, {overflow_events_7d} overflow(s) in 7d, "
            f"{items_per_day:.1f} items/day (Add-Bin score {add_score:.2f} >= 0.65)."
        )
    elif freq_score >= 0.55:
        action = "INCREASE COLLECTION FREQUENCY"
        badge = "warn"
        reason = (
            f"Predictable fast fill: {fill_rate_pct_hr:.1f}%/hr "
            f"(~{hours_to_critical}h to 90% critical; score {freq_score:.2f} >= 0.55)."
        )
    elif items_per_day < 4.0 and fill_rate_pct_hr < 1.5:
        action = "RELOCATE / REMOVE"
        badge = "nodata"
        reason = (
            f"Very low utilization: {items_per_day:.1f} items/day and {fill_rate_pct_hr:.1f}%/hr fill rate "
            f"(Underuse score {underuse_score:.2f})."
        )
    else:
        action = "KEEP AS IS"
        badge = "ok"
        reason = (
            f"Balanced load: {items_per_day:.1f} items/day, {fill_rate_pct_hr:.1f}%/hr fill rate "
            f"(Add={add_score:.2f}, Freq={freq_score:.2f})."
        )

    return {
        "action": action,
        "badge": badge,
        "reason": reason,
        "scores": {
            "add_bin": round(add_score, 3),
            "increase_collection": round(freq_score, 3),
            "underuse": round(underuse_score, 3),
        },
        "hours_to_critical": hours_to_critical,
    }


def compute_location_analytics(days: int = 7) -> dict[str, Any]:
    """Compute per-bin telemetry analytics, recommendations, and suggested collection order."""
    now = timezone.now()
    since = now - timedelta(days=days)
    rows: list[dict[str, Any]] = []

    for b in Bin.objects.all().order_by("is_demo", "id"):
        txs = list(WasteTransaction.objects.filter(bin=b, created_at__gte=since))
        total_items = len(txs)
        items_per_day = round(total_items / float(max(1, days)), 2)
        rejected = sum(1 for t in txs if t.is_rejected)
        rejected_share_pct = round(100.0 * rejected / total_items, 1) if total_items else 0.0

        hours = Counter(t.created_at.hour for t in txs)
        peak_hour = f"{hours.most_common(1)[0][0]:02d}:00" if hours else "N/A"

        readings = list(
            SensorReading.objects.filter(
                bin=b, is_legacy_unreliable=False, created_at__gte=since
            ).order_by("created_at")
        )

        # Compute positive fill rate (% per hour) across consecutive readings (ignoring post-emptying drops)
        rates: list[float] = []
        overflow_events = 0
        prev_max: int | None = None
        prev_t = None
        current_max_fill: int | None = None

        for r in readings:
            vals = [v for v in (r.paper_fill, r.plastic_fill, r.metal_fill, r.other_fill) if v is not None]
            if not vals:
                continue
            cur_max = max(vals)
            current_max_fill = cur_max
            if cur_max >= b.critical_threshold and (prev_max is None or prev_max < b.critical_threshold):
                overflow_events += 1
            if prev_max is not None and prev_t is not None:
                dt_hr = (r.created_at - prev_t).total_seconds() / 3600.0
                if dt_hr >= 0.05 and cur_max >= prev_max:
                    rates.append((cur_max - prev_max) / dt_hr)
            prev_max = cur_max
            prev_t = r.created_at

        fill_rate = round(float(np.mean(rates)), 2) if rates else 0.0
        rec = score_bin_recommendation(
            items_per_day=items_per_day,
            fill_rate_pct_hr=fill_rate,
            overflow_events_7d=overflow_events,
            current_max_fill=current_max_fill,
        )

        rows.append(
            {
                "bin": b,
                "data_source_label": "DEMO DATA (seeded)" if b.is_demo else "MEASURED (LIVE)",
                "is_demo": b.is_demo,
                "total_items_7d": total_items,
                "items_per_day": items_per_day,
                "fill_rate_pct_hr": fill_rate,
                "peak_hour": peak_hour,
                "rejected_share_pct": rejected_share_pct,
                "overflow_events_7d": overflow_events,
                "current_max_fill": current_max_fill,
                "recommendation": rec,
            }
        )

    # Suggested collection order: highest current max fill % first
    collection_order = sorted(
        [r for r in rows if r["current_max_fill"] is not None],
        key=lambda r: r["current_max_fill"],
        reverse=True,
    )

    return {
        "rows": rows,
        "collection_order": collection_order,
        "formulas": RECOMMENDATION_FORMULAS,
    }
