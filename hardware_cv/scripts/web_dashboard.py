"""Lightweight, zero-dependency Basic Website for EcoFlow SWMS.

Shows ONLY what is needed:
1. Active User ID & current sorting step (Waiting for ID -> Put Waste -> AI Sorting -> Throw)
2. 4 Visual Baskets/Bins with live fill level (%) and ultrasonic distance (cm) from the 4 sensors
3. Live Logs table (persisted to JSONL)

100% offline, zero login walls, zero Django overhead.
"""
from __future__ import annotations

import json
import logging
import queue
import threading
import time
from collections import deque
from datetime import datetime
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Callable

logger = logging.getLogger("ecoflow.web")

COMPARTMENTS: tuple[tuple[str, str, str, int], ...] = (
    ("paper", "Paper", "ورق", 1),
    ("plastic", "Plastic", "بلاستيك", 2),
    ("metal", "Metal", "معدن", 3),
    ("other", "Other", "أخرى", 4),
)


class BasicDashboardStore:
    """Thread-safe live state for the 4 ultrasonic sensors, +8%/item fill tracking, active ID, and persistent logs."""

    ITEM_FILL_STEP_PCT: int = 8

    def __init__(self, log_file: Path, max_logs: int = 300) -> None:
        self.log_file = Path(log_file)
        self.bins_state_file = self.log_file.parent / "basic_web_bins.json"
        self.max_logs = max_logs
        self._lock = threading.Lock()
        self._next_log_id = 1
        self._logs: deque[dict[str, Any]] = deque(maxlen=max_logs)

        self._bins: dict[str, dict[str, Any]] = {
            key: {
                "key": key,
                "label": label,
                "label_ar": label_ar,
                "sensor_index": idx,
                "fill_percent": 0,
                "sensor_fill_percent": None,
                "item_fill_percent": 0,
                "item_count": 0,
                "distance_cm": None,
                "status": "ok",
                "sensor_status": "no_data",
            }
            for key, label, label_ar, idx in COMPARTMENTS
        }
        self._last_sensor_update: str | None = None
        self._last_classification: dict[str, Any] | None = None
        self._load_existing_logs()
        self._load_bin_counts()

    def _load_bin_counts(self) -> None:
        if not self.bins_state_file.is_file():
            return
        try:
            raw = json.loads(self.bins_state_file.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                for key, _, _, _ in COMPARTMENTS:
                    saved = raw.get(key)
                    if isinstance(saved, dict):
                        cnt = max(0, int(saved.get("item_count", 0)))
                        fill = max(0, min(100, int(saved.get("item_fill_percent", cnt * self.ITEM_FILL_STEP_PCT))))
                        self._bins[key]["item_count"] = cnt
                        self._bins[key]["item_fill_percent"] = fill
                        self._bins[key]["fill_percent"] = fill
        except Exception as exc:
            logger.warning("Could not load bin state from %s: %s", self.bins_state_file, exc)

    def _save_bin_counts_locked(self) -> None:
        payload = {
            key: {
                "item_count": self._bins[key]["item_count"],
                "item_fill_percent": self._bins[key]["item_fill_percent"],
            }
            for key, _, _, _ in COMPARTMENTS
        }
        try:
            self.bins_state_file.parent.mkdir(parents=True, exist_ok=True)
            self.bins_state_file.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        except Exception as exc:
            logger.warning("Could not save bin state to %s: %s", self.bins_state_file, exc)

    def _recompute_bin_locked(self, key: str) -> None:
        b = self._bins[key]
        s_fill = b["sensor_fill_percent"]
        i_fill = int(b["item_fill_percent"])
        s_st = b["sensor_status"]
        if s_st == "possibly_full_blind_zone":
            b["fill_percent"] = 100
            b["status"] = "possibly_full_blind_zone"
        elif s_fill is not None:
            b["fill_percent"] = max(int(s_fill), i_fill)
            b["status"] = "ok"
        else:
            b["fill_percent"] = i_fill
            b["status"] = "ok" if i_fill > 0 else "no_data"

    def record_sorted_item(self, material: str, *, step_pct: int | None = None) -> int:
        """Increment the matching basket's fill level by +8% (capped at 100%) when an item drops in."""
        key = str(material or "").strip().lower()
        if key not in self._bins:
            key = "other"
        inc = self.ITEM_FILL_STEP_PCT if step_pct is None else int(step_pct)
        with self._lock:
            b = self._bins[key]
            b["item_count"] = int(b["item_count"]) + 1
            b["item_fill_percent"] = min(100, int(b["item_fill_percent"]) + inc)
            self._recompute_bin_locked(key)
            self._save_bin_counts_locked()
            return int(b["fill_percent"])

    def reset_bins(self) -> None:
        """Reset all 4 basket item counters and estimated fills back to 0%."""
        with self._lock:
            for key, _, _, _ in COMPARTMENTS:
                self._bins[key]["item_count"] = 0
                self._bins[key]["item_fill_percent"] = 0
                self._recompute_bin_locked(key)
            self._save_bin_counts_locked()
        self.add_log("system", "All 4 baskets reset to 0%")

    def _load_existing_logs(self) -> None:
        if not self.log_file.is_file():
            return
        try:
            lines = self.log_file.read_text(encoding="utf-8", errors="replace").splitlines()
            for raw in lines[-self.max_logs :]:
                raw = raw.strip()
                if not raw:
                    continue
                try:
                    entry = json.loads(raw)
                except json.JSONDecodeError:
                    continue
                if isinstance(entry, dict):
                    entry_id = int(entry.get("id", self._next_log_id))
                    entry["id"] = entry_id
                    self._next_log_id = max(self._next_log_id, entry_id + 1)
                    self._logs.append(entry)
        except Exception as exc:
            logger.warning("Could not load existing logs from %s: %s", self.log_file, exc)

    def add_log(
        self,
        category: str,
        message: str,
        *,
        user_id: str | None = None,
        material: str | None = None,
        confidence: float | None = None,
        command: str | None = None,
    ) -> dict[str, Any]:
        now = datetime.now()
        with self._lock:
            entry = {
                "id": self._next_log_id,
                "time": now.strftime("%H:%M:%S"),
                "date": now.strftime("%Y-%m-%d"),
                "timestamp": now.isoformat(timespec="seconds"),
                "category": category,
                "user_id": user_id or "-",
                "material": material or "",
                "confidence": round(float(confidence) * 100.0, 1) if confidence is not None else None,
                "command": command or "",
                "message": message,
            }
            self._next_log_id += 1
            self._logs.append(entry)
            if category == "sort" and material:
                self._last_classification = {
                    "material": material,
                    "confidence": entry["confidence"],
                    "command": command or "",
                    "time": entry["time"],
                    "user_id": user_id or "-",
                }

        try:
            self.log_file.parent.mkdir(parents=True, exist_ok=True)
            with self.log_file.open("a", encoding="utf-8") as f:
                f.write(json.dumps(entry, ensure_ascii=False) + "\n")
        except Exception as exc:
            logger.warning("Failed to append log to %s: %s", self.log_file, exc)
        return entry

    def update_sensors(
        self,
        fills: dict[str, int | None],
        raw_distances_cm: dict[str, float | None],
        statuses: dict[str, str],
        *,
        log_event: bool = False,
        user_id: str | None = None,
    ) -> None:
        now_str = datetime.now().strftime("%H:%M:%S")
        summary_parts: list[str] = []
        with self._lock:
            for key, label, _, _ in COMPARTMENTS:
                fill_val = fills.get(key)
                cm_val = raw_distances_cm.get(key)
                st_val = statuses.get(key, "no_data")
                self._bins[key]["sensor_fill_percent"] = fill_val
                self._bins[key]["distance_cm"] = round(float(cm_val), 1) if cm_val is not None else None
                self._bins[key]["sensor_status"] = st_val
                self._recompute_bin_locked(key)
                eff_fill = self._bins[key]["fill_percent"]
                if st_val == "possibly_full_blind_zone":
                    summary_parts.append(f"{label}: FULL?")
                elif cm_val is not None:
                    summary_parts.append(f"{label}: {eff_fill}% ({cm_val:.1f}cm)")
                else:
                    summary_parts.append(f"{label}: {eff_fill}%")
            self._last_sensor_update = now_str

        if log_event:
            self.add_log("sensor", " | ".join(summary_parts), user_id=user_id)

    def clear_logs(self) -> None:
        with self._lock:
            self._logs.clear()
            self._next_log_id = 1
        try:
            self.log_file.parent.mkdir(parents=True, exist_ok=True)
            self.log_file.write_text("", encoding="utf-8")
        except Exception as exc:
            logger.warning("Failed to clear log file %s: %s", self.log_file, exc)

    def build_snapshot(self, live_status: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            bins_list = [dict(self._bins[key]) for key, _, _, _ in COMPARTMENTS]
            logs_list = list(reversed(self._logs))
            last_sensor_update = self._last_sensor_update
            last_cls = dict(self._last_classification) if self._last_classification else None

        return {
            "server_time": datetime.now().strftime("%H:%M:%S"),
            "active_user_id": live_status.get("active_phone"),
            "cv_state": live_status.get("cv_state", "IDLE"),
            "status_message": live_status.get("status_message", ""),
            "serial_connected": bool(live_status.get("serial_connected", False)),
            "serial_port": live_status.get("serial_port") or "",
            "firmware_mode": live_status.get("firmware_mode") or "unknown",
            "camera_ok": bool(live_status.get("camera_ok", False)),
            "has_baseline": bool(live_status.get("has_baseline", False)),
            "require_user_id": bool(live_status.get("require_user_id", True)),
            "last_sensor_update": last_sensor_update,
            "last_classification": last_cls,
            "bins": bins_list,
            "logs": logs_list,
        }


DASHBOARD_HTML = r"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0">
  <title>EcoFlow — 4 Bins &amp; Logs Monitor</title>
  <style>
    :root {
      --bg: #0f172a;
      --card: #1e293b;
      --card-border: #334155;
      --text: #f8fafc;
      --muted: #94a3b8;
      --green: #22c55e;
      --amber: #f59e0b;
      --red: #ef4444;
      --blue: #3b82f6;
      --purple: #a855f7;
    }
    * { box-sizing: border-box; margin: 0; padding: 0; }
    body {
      font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
      background: var(--bg);
      color: var(--text);
      min-height: 100vh;
      padding: 20px;
    }
    .container {
      max-width: 1120px;
      margin: 0 auto;
      display: flex;
      flex-direction: column;
      gap: 20px;
    }

    /* Header */
    .header {
      display: flex;
      justify-content: space-between;
      align-items: center;
      flex-wrap: wrap;
      gap: 12px;
      background: var(--card);
      border: 1px solid var(--card-border);
      border-radius: 14px;
      padding: 16px 20px;
    }
    .brand {
      display: flex;
      align-items: center;
      gap: 12px;
    }
    .brand-icon {
      width: 42px;
      height: 42px;
      border-radius: 10px;
      background: linear-gradient(135deg, #10b981, #059669);
      display: flex;
      align-items: center;
      justify-content: center;
      font-size: 22px;
      font-weight: 700;
    }
    .brand h1 { font-size: 1.25rem; font-weight: 700; }
    .brand p { font-size: 0.85rem; color: var(--muted); }

    .status-pills {
      display: flex;
      flex-wrap: wrap;
      gap: 8px;
      align-items: center;
    }
    .pill {
      display: inline-flex;
      align-items: center;
      gap: 6px;
      padding: 6px 12px;
      border-radius: 999px;
      font-size: 0.82rem;
      font-weight: 600;
      background: #0f172a;
      border: 1px solid var(--card-border);
      color: var(--text);
    }
    .dot {
      width: 8px;
      height: 8px;
      border-radius: 50%;
      background: var(--muted);
    }
    .dot.ok { background: var(--green); box-shadow: 0 0 8px var(--green); }
    .dot.warn { background: var(--amber); }
    .dot.err { background: var(--red); }

    /* Flow Banner (ID -> Put Waste -> AI Sort) */
    .flow-bar {
      background: var(--card);
      border: 1px solid var(--card-border);
      border-radius: 14px;
      padding: 14px 20px;
      display: flex;
      justify-content: space-between;
      align-items: center;
      flex-wrap: wrap;
      gap: 12px;
    }
    .flow-left {
      display: flex;
      align-items: center;
      gap: 16px;
      flex-wrap: wrap;
    }
    .id-box {
      background: #0f172a;
      border: 1px solid var(--card-border);
      border-radius: 10px;
      padding: 8px 14px;
      min-width: 170px;
    }
    .id-label { font-size: 0.72rem; color: var(--muted); text-transform: uppercase; letter-spacing: 0.05em; }
    .id-val { font-size: 1.15rem; font-weight: 700; color: #38bdf8; margin-top: 2px; }
    .id-val.waiting { color: var(--amber); font-size: 0.95rem; }

    .step-info .step-title { font-size: 0.95rem; font-weight: 700; color: #e2e8f0; }
    .step-info .step-sub { font-size: 0.82rem; color: var(--muted); margin-top: 2px; }

    /* 4 Visual Baskets Grid */
    .bins-grid {
      display: grid;
      grid-template-columns: repeat(4, 1fr);
      gap: 16px;
    }
    @media (max-width: 900px) {
      .bins-grid { grid-template-columns: repeat(2, 1fr); }
    }
    @media (max-width: 520px) {
      .bins-grid { grid-template-columns: 1fr; }
    }

    .bin-card {
      background: var(--card);
      border: 1px solid var(--card-border);
      border-radius: 16px;
      padding: 18px 16px;
      display: flex;
      flex-direction: column;
      align-items: center;
      gap: 12px;
      transition: border-color 0.25s, transform 0.2s;
    }
    .bin-card.bin-full {
      border-color: var(--red);
      box-shadow: 0 0 18px rgba(239, 68, 68, 0.22);
    }
    .bin-header {
      width: 100%;
      display: flex;
      justify-content: space-between;
      align-items: baseline;
    }
    .bin-name { font-size: 1.05rem; font-weight: 700; }
    .bin-ar { font-size: 0.85rem; color: var(--muted); }
    .sensor-tag {
      font-size: 0.72rem;
      color: var(--muted);
      background: #0f172a;
      padding: 2px 8px;
      border-radius: 999px;
      border: 1px solid var(--card-border);
    }

    /* Visual Trash Basket Shape */
    .basket-visual {
      position: relative;
      width: 124px;
      height: 168px;
      display: flex;
      flex-direction: column;
      align-items: center;
    }
    .basket-handle {
      width: 36px;
      height: 8px;
      border: 3px solid #64748b;
      border-bottom: none;
      border-radius: 6px 6px 0 0;
    }
    .basket-lid {
      width: 124px;
      height: 12px;
      background: #475569;
      border-radius: 6px;
      margin-bottom: 4px;
      box-shadow: 0 2px 4px rgba(0, 0, 0, 0.35);
    }
    .basket-body {
      position: relative;
      width: 108px;
      height: 142px;
      background: #0b1220;
      border: 3px solid #475569;
      border-top: 2px solid #64748b;
      border-radius: 4px 4px 16px 16px;
      overflow: hidden;
      display: flex;
      align-items: center;
      justify-content: center;
    }
    .basket-fill {
      position: absolute;
      left: 0;
      right: 0;
      bottom: 0;
      height: 0%;
      transition: height 0.55s cubic-bezier(0.22, 1, 0.36, 1), background-color 0.35s;
      opacity: 0.88;
    }
    .basket-fill::before {
      content: "";
      position: absolute;
      top: 0;
      left: 0;
      right: 0;
      height: 4px;
      background: rgba(255, 255, 255, 0.35);
    }
    .basket-ticks {
      position: absolute;
      inset: 0;
      pointer-events: none;
      background-image:
        linear-gradient(to bottom, transparent 24.5%, rgba(255,255,255,0.12) 25%, transparent 25.5%),
        linear-gradient(to bottom, transparent 49.5%, rgba(255,255,255,0.16) 50%, transparent 50.5%),
        linear-gradient(to bottom, transparent 74.5%, rgba(255,255,255,0.12) 75%, transparent 75.5%);
    }
    .basket-pct {
      position: relative;
      z-index: 2;
      font-size: 1.55rem;
      font-weight: 800;
      text-shadow: 0 2px 6px rgba(0, 0, 0, 0.85);
      color: #ffffff;
    }

    .fill-paper { background: linear-gradient(180deg, #60a5fa, #2563eb); }
    .fill-plastic { background: linear-gradient(180deg, #fbbf24, #d97706); }
    .fill-metal { background: linear-gradient(180deg, #34d399, #059669); }
    .fill-other { background: linear-gradient(180deg, #c084fc, #7c3aed); }
    .fill-warn { background: linear-gradient(180deg, #fb923c, #ea580c); }
    .fill-full { background: linear-gradient(180deg, #f87171, #dc2626); }

    .bin-meta {
      width: 100%;
      display: flex;
      justify-content: space-between;
      align-items: center;
      font-size: 0.82rem;
      color: var(--muted);
      padding-top: 4px;
      border-top: 1px solid rgba(148, 163, 184, 0.14);
    }
    .status-badge {
      padding: 2px 8px;
      border-radius: 6px;
      font-size: 0.72rem;
      font-weight: 700;
      text-transform: uppercase;
    }
    .st-ok { background: rgba(34, 197, 94, 0.15); color: #4ade80; }
    .st-warn { background: rgba(245, 158, 11, 0.18); color: #fbbf24; }
    .st-full { background: rgba(239, 68, 68, 0.22); color: #f87171; animation: pulse 1.4s infinite; }
    .st-nodata { background: rgba(148, 163, 184, 0.14); color: #94a3b8; }

    @keyframes pulse {
      0%, 100% { opacity: 1; }
      50% { opacity: 0.55; }
    }

    /* Logs Card */
    .logs-card {
      background: var(--card);
      border: 1px solid var(--card-border);
      border-radius: 16px;
      overflow: hidden;
    }
    .logs-header {
      display: flex;
      justify-content: space-between;
      align-items: center;
      flex-wrap: wrap;
      gap: 10px;
      padding: 14px 18px;
      border-bottom: 1px solid var(--card-border);
    }
    .logs-header h2 { font-size: 1.05rem; font-weight: 700; }
    .logs-controls {
      display: flex;
      gap: 8px;
      flex-wrap: wrap;
      align-items: center;
    }
    .btn {
      background: #0f172a;
      color: var(--text);
      border: 1px solid var(--card-border);
      border-radius: 8px;
      padding: 6px 12px;
      font-size: 0.8rem;
      font-weight: 600;
      cursor: pointer;
      transition: background 0.15s, border-color 0.15s;
    }
    .btn:hover { background: #334155; }
    .btn.active { background: #2563eb; border-color: #3b82f6; color: #fff; }
    .btn-danger:hover { background: #991b1b; border-color: #ef4444; }

    .logs-table-wrap {
      max-height: 360px;
      overflow-y: auto;
    }
    table {
      width: 100%;
      border-collapse: collapse;
      font-size: 0.86rem;
    }
    thead th {
      position: sticky;
      top: 0;
      background: #162032;
      color: var(--muted);
      text-align: left;
      padding: 10px 14px;
      font-size: 0.76rem;
      text-transform: uppercase;
      letter-spacing: 0.04em;
      border-bottom: 1px solid var(--card-border);
    }
    tbody td {
      padding: 10px 14px;
      border-bottom: 1px solid rgba(51, 65, 85, 0.55);
      vertical-align: middle;
    }
    tbody tr:hover { background: rgba(255, 255, 255, 0.03); }
    .cat-tag {
      display: inline-block;
      padding: 2px 8px;
      border-radius: 6px;
      font-size: 0.72rem;
      font-weight: 700;
      text-transform: uppercase;
    }
    .cat-sort { background: rgba(34, 197, 94, 0.16); color: #4ade80; }
    .cat-id { background: rgba(56, 189, 248, 0.16); color: #38bdf8; }
    .cat-sensor { background: rgba(245, 158, 11, 0.16); color: #fbbf24; }
    .cat-system { background: rgba(148, 163, 184, 0.16); color: #cbd5e1; }
    .empty-logs {
      text-align: center;
      padding: 28px;
      color: var(--muted);
    }
  </style>
</head>
<body>
  <div class="container">
    <header class="header">
      <div class="brand">
        <div class="brand-icon">&#9851;</div>
        <div>
          <h1>EcoFlow Smart Waste Monitor</h1>
          <p>Live 4-Bin Sensor Levels &amp; Sorting Logs</p>
        </div>
      </div>
      <div class="status-pills">
        <div class="pill"><span id="conn-dot" class="dot"></span><span id="conn-txt">Connecting...</span></div>
        <div class="pill"><span id="ard-dot" class="dot"></span><span id="ard-txt">Arduino: --</span></div>
        <div class="pill"><span id="cam-dot" class="dot"></span><span id="cam-txt">Camera: --</span></div>
      </div>
    </header>

    <section class="flow-bar">
      <div class="flow-left">
        <div class="id-box">
          <div class="id-label">Active User ID (LCD)</div>
          <div id="user-id" class="id-val waiting">Waiting for ID...</div>
        </div>
        <div class="step-info">
          <div id="cv-state" class="step-title">STATE: IDLE</div>
          <div id="cv-msg" class="step-sub">Enter ID on screen, place waste, AI classifies &amp; sorts</div>
        </div>
      </div>
      <div class="logs-controls">
        <span id="sensor-time" style="font-size:0.78rem; color:var(--muted);">Sensors: --</span>
        <button class="btn" id="btn-poll" type="button">Read 4 Sensors</button>
        <button class="btn btn-danger" id="btn-reset-bins" type="button">Reset Bins (0%)</button>
      </div>
    </section>

    <section class="bins-grid" id="bins-grid"></section>

    <section class="logs-card">
      <div class="logs-header">
        <h2>Logs (<span id="log-count">0</span>)</h2>
        <div class="logs-controls">
          <button class="btn active" data-filter="all" type="button">All</button>
          <button class="btn" data-filter="sort" type="button">AI Sort</button>
          <button class="btn" data-filter="id" type="button">User ID</button>
          <button class="btn" data-filter="sensor" type="button">Sensors</button>
          <button class="btn btn-danger" id="btn-clear" type="button">Clear Logs</button>
        </div>
      </div>
      <div class="logs-table-wrap">
        <table>
          <thead>
            <tr>
              <th style="width:92px;">Time</th>
              <th style="width:96px;">Type</th>
              <th style="width:130px;">User ID</th>
              <th>Details</th>
            </tr>
          </thead>
          <tbody id="logs-body">
            <tr><td colspan="4" class="empty-logs">Waiting for events...</td></tr>
          </tbody>
        </table>
      </div>
    </section>
  </div>

  <script>
    (function () {
      var activeFilter = "all";
      var latestData = null;

      function esc(v) {
        return String(v == null ? "" : v)
          .replace(/&/g, "&amp;")
          .replace(/</g, "&lt;")
          .replace(/>/g, "&gt;")
          .replace(/"/g, "&quot;");
      }

      function renderBins(bins) {
        var grid = document.getElementById("bins-grid");
        grid.innerHTML = (bins || []).map(function (b) {
          var pct = b.fill_percent;
          var st = b.status || "no_data";
          var isBlindFull = st === "possibly_full_blind_zone";
          var isFull = isBlindFull || (pct !== null && pct >= 85);
          var isWarn = !isFull && (pct !== null && pct >= 60);

          var fillHeight = isBlindFull ? 100 : (pct !== null ? Math.max(0, Math.min(100, pct)) : 0);
          var pctText = isBlindFull ? "FULL" : (pct !== null ? (pct + "%") : "--");
          var fillClass = isFull ? "fill-full" : (isWarn ? "fill-warn" : ("fill-" + b.key));

          var stClass = "st-nodata";
          var stLabel = "NO SIGNAL";
          if (isBlindFull) { stClass = "st-full"; stLabel = "FULL (CLOSE)"; }
          else if (isFull) { stClass = "st-full"; stLabel = "FULL"; }
          else if (isWarn) { stClass = "st-warn"; stLabel = "FILLING"; }
          else if (pct !== null) { stClass = "st-ok"; stLabel = "OK"; }

          var cmText = b.distance_cm !== null && b.distance_cm !== undefined
            ? (Number(b.distance_cm).toFixed(1) + " cm" + (b.item_count > 0 ? (" • " + b.item_count + "x") : ""))
            : (b.item_count > 0 ? (b.item_count + " items (+8% each)") : "Sensor standby");

          return (
            '<div class="bin-card ' + (isFull ? 'bin-full' : '') + '">' +
              '<div class="bin-header">' +
                '<div><span class="bin-name">' + esc(b.label) + '</span> <span class="bin-ar">' + esc(b.label_ar) + '</span></div>' +
                '<span class="sensor-tag">S' + esc(b.sensor_index) + '</span>' +
              '</div>' +
              '<div class="basket-visual">' +
                '<div class="basket-handle"></div>' +
                '<div class="basket-lid"></div>' +
                '<div class="basket-body">' +
                  '<div class="basket-fill ' + fillClass + '" style="height:' + fillHeight + '%;"></div>' +
                  '<div class="basket-ticks"></div>' +
                  '<div class="basket-pct">' + esc(pctText) + '</div>' +
                '</div>' +
              '</div>' +
              '<div class="bin-meta">' +
                '<span>' + esc(cmText) + '</span>' +
                '<span class="status-badge ' + stClass + '">' + esc(stLabel) + '</span>' +
              '</div>' +
            '</div>'
          );
        }).join("");
      }

      function renderLogs(logs) {
        var filtered = (logs || []).filter(function (row) {
          return activeFilter === "all" || row.category === activeFilter;
        });
        document.getElementById("log-count").textContent = String(filtered.length);
        var body = document.getElementById("logs-body");
        if (filtered.length === 0) {
          body.innerHTML = '<tr><td colspan="4" class="empty-logs">No logs yet.</td></tr>';
          return;
        }
        body.innerHTML = filtered.slice(0, 150).map(function (r) {
          var cat = r.category || "system";
          var catLabel = cat === "sort" ? "AI SORT" : (cat === "id" ? "USER ID" : (cat === "sensor" ? "SENSORS" : "SYSTEM"));
          return (
            '<tr>' +
              '<td style="font-family:monospace; color:#cbd5e1;">' + esc(r.time) + '</td>' +
              '<td><span class="cat-tag cat-' + esc(cat) + '">' + esc(catLabel) + '</span></td>' +
              '<td style="font-weight:600; color:#e2e8f0;">' + esc(r.user_id || "-") + '</td>' +
              '<td>' + esc(r.message) + '</td>' +
            '</tr>'
          );
        }).join("");
      }

      function renderAll(data) {
        latestData = data;
        document.getElementById("conn-dot").className = "dot ok";
        document.getElementById("conn-txt").textContent = "LIVE (" + (data.server_time || "--") + ")";

        var ardDot = document.getElementById("ard-dot");
        var ardTxt = document.getElementById("ard-txt");
        if (data.serial_connected) {
          ardDot.className = "dot ok";
          ardTxt.textContent = "Arduino: " + (data.serial_port || "Connected");
        } else {
          ardDot.className = "dot err";
          ardTxt.textContent = "Arduino: Disconnected";
        }

        var camDot = document.getElementById("cam-dot");
        var camTxt = document.getElementById("cam-txt");
        if (data.camera_ok) {
          camDot.className = "dot ok";
          camTxt.textContent = data.has_baseline ? "Camera: Ready" : "Camera: Press [B] Empty";
        } else {
          camDot.className = "dot warn";
          camTxt.textContent = "Camera: Standby";
        }

        var uidEl = document.getElementById("user-id");
        if (data.active_user_id) {
          uidEl.className = "id-val";
          uidEl.textContent = data.active_user_id;
        } else {
          uidEl.className = "id-val waiting";
          uidEl.textContent = data.require_user_id ? "Waiting for ID on LCD..." : "No ID required";
        }

        document.getElementById("cv-state").textContent = "STEP: " + (data.cv_state || "IDLE");
        document.getElementById("cv-msg").textContent = data.status_message || "";
        document.getElementById("sensor-time").textContent = data.last_sensor_update
          ? ("Last sensor read: " + data.last_sensor_update)
          : "Sensors: waiting for reading...";

        renderBins(data.bins);
        renderLogs(data.logs);
      }

      function poll() {
        fetch("/api/state", { cache: "no-store" })
          .then(function (r) { return r.json(); })
          .then(renderAll)
          .catch(function () {
            document.getElementById("conn-dot").className = "dot err";
            document.getElementById("conn-txt").textContent = "Disconnected";
          });
      }

      document.querySelectorAll("[data-filter]").forEach(function (btn) {
        btn.addEventListener("click", function () {
          document.querySelectorAll("[data-filter]").forEach(function (b) { b.classList.remove("active"); });
          btn.classList.add("active");
          activeFilter = btn.getAttribute("data-filter");
          if (latestData) renderLogs(latestData.logs);
        });
      });

      document.getElementById("btn-poll").addEventListener("click", function () {
        fetch("/api/poll-sensors", { method: "POST" }).then(poll);
      });

      document.getElementById("btn-reset-bins").addEventListener("click", function () {
        if (!confirm("Reset all 4 baskets back to 0%?")) return;
        fetch("/api/reset-bins", { method: "POST" }).then(poll);
      });

      document.getElementById("btn-clear").addEventListener("click", function () {
        if (!confirm("Clear all logs?")) return;
        fetch("/api/clear-logs", { method: "POST" }).then(poll);
      });

      poll();
      setInterval(poll, 1000);
    })();
  </script>
</body>
</html>
"""


class BasicWebDashboardServer:
    """Embedded lightweight HTTP server exposing the basic 4-bin + logs website."""

    def __init__(
        self,
        *,
        host: str = "0.0.0.0",
        port: int = 8000,
        store: BasicDashboardStore,
        status_provider: Callable[[], dict[str, Any]],
        action_queue: queue.Queue[dict[str, Any]] | None = None,
    ) -> None:
        self.host = host
        self.port = int(port)
        self.store = store
        self.status_provider = status_provider
        self.action_queue = action_queue
        self._httpd: ThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None

    def start(self) -> int:
        parent = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
                logger.debug("BasicWeb %s", format % args)

            def _send_bytes(self, status_code: int, content_type: str, body: bytes) -> None:
                self.send_response(status_code)
                self.send_header("Content-Type", content_type)
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self) -> None:  # noqa: N802
                path = self.path.split("?", 1)[0].rstrip("/") or "/"
                if path == "/":
                    self._send_bytes(
                        HTTPStatus.OK,
                        "text/html; charset=utf-8",
                        DASHBOARD_HTML.encode("utf-8"),
                    )
                    return
                if path == "/api/state":
                    snapshot = parent.store.build_snapshot(parent.status_provider())
                    self._send_bytes(
                        HTTPStatus.OK,
                        "application/json; charset=utf-8",
                        json.dumps(snapshot, ensure_ascii=False).encode("utf-8"),
                    )
                    return
                self._send_bytes(HTTPStatus.NOT_FOUND, "application/json", b'{"error":"Not found"}')

            def do_POST(self) -> None:  # noqa: N802
                path = self.path.split("?", 1)[0].rstrip("/")
                if path == "/api/clear-logs":
                    parent.store.clear_logs()
                    self._send_bytes(HTTPStatus.OK, "application/json", b'{"ok":true}')
                    return
                if path == "/api/reset-bins":
                    parent.store.reset_bins()
                    self._send_bytes(HTTPStatus.OK, "application/json", b'{"ok":true}')
                    return
                if path == "/api/poll-sensors":
                    if parent.action_queue is not None:
                        try:
                            parent.action_queue.put_nowait({"action": "poll_sensors", "actor": "basic_web"})
                        except queue.Full:
                            pass
                    self._send_bytes(HTTPStatus.OK, "application/json", b'{"ok":true}')
                    return
                self._send_bytes(HTTPStatus.NOT_FOUND, "application/json", b'{"error":"Not found"}')

        self._httpd = ThreadingHTTPServer((self.host, self.port), Handler)
        actual_port = int(self._httpd.server_address[1])
        self._thread = threading.Thread(
            target=self._httpd.serve_forever,
            name="ecoflow-basic-web",
            daemon=True,
        )
        self._thread.start()
        logger.info("Basic Web Dashboard running at http://127.0.0.1:%d", actual_port)
        return actual_port

    def stop(self) -> None:
        if self._httpd is not None:
            self._httpd.shutdown()
            self._httpd.server_close()
            self._httpd = None
        if self._thread is not None and self._thread.is_alive():
            self._thread.join(timeout=1.5)
            self._thread = None
