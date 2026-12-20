"""Non-blocking reliable backend uploader with bounded queue, JSONL offline spool,
exponential backoff retry, idempotency keys, and X-Device-Token auth (C12, C14).
"""
from __future__ import annotations

import json
import logging
import queue
import threading
import time
import urllib.error
import urllib.request
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from cv_config import BackendConfig, CV_ROOT

logger = logging.getLogger("ecoflow.uploader")


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


class EventAuditLogger:
    """Append-only local JSONL audit log for sorts, rejections, and manual overrides."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self._lock = threading.Lock()

    def record(self, event: dict[str, Any]) -> None:
        payload = {"ts_utc": utc_now_iso(), **event}
        line = json.dumps(payload, ensure_ascii=False)
        with self._lock:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with self.path.open("a", encoding="utf-8") as fh:
                fh.write(line + "\n")


class ReliableBackendClient:
    """HTTP JSON client + background bounded queue + persistent JSONL offline spool."""

    def __init__(
        self,
        cfg: BackendConfig,
        *,
        spool_path: Path | None = None,
        post_fn: Any = None,
        start_worker: bool = True,
    ) -> None:
        self.cfg = cfg
        self.api_base = cfg.api_base.rstrip("/")
        self.device_id = cfg.device_id
        self.device_token = cfg.device_token
        self.timeout = float(cfg.timeout_s)
        self._post_fn = post_fn

        self.spool_path = spool_path or (CV_ROOT / cfg.spool_file)
        self._spool_lock = threading.Lock()
        self._queue: queue.Queue[dict[str, Any]] = queue.Queue(maxsize=max(10, int(cfg.queue_max_size)))
        self._stop_event = threading.Event()
        self._worker: threading.Thread | None = None

        self.last_status_text: str = "BACKEND READY"
        self.last_success_at: float | None = None
        self.consecutive_failures: int = 0
        self.dropped_count: int = 0
        self.sent_count: int = 0

        # Load any previously spooled offline events on startup
        self._load_spool_into_queue()

        if start_worker:
            self._worker = threading.Thread(target=self._run_worker, name="ecoflow-uploader", daemon=True)
            self._worker.start()

    def _headers(self, idempotency_key: str | None = None) -> dict[str, str]:
        headers = {"Content-Type": "application/json"}
        if self.device_token:
            headers["X-Device-Token"] = self.device_token
        if idempotency_key:
            headers["X-Idempotency-Key"] = idempotency_key
        return headers

    def post_sync(
        self,
        endpoint: str,
        payload: dict[str, Any],
        idempotency_key: str | None = None,
    ) -> tuple[int | None, dict[str, Any]]:
        """Execute a single HTTP POST synchronously."""
        if self._post_fn is not None:
            return self._post_fn(endpoint, payload, self._headers(idempotency_key))

        url = f"{self.api_base}/{endpoint.lstrip('/')}"
        body = json.dumps(payload).encode("utf-8")
        req = urllib.request.Request(
            url=url,
            data=body,
            headers=self._headers(idempotency_key),
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                raw = resp.read().decode("utf-8", errors="replace")
                return resp.status, json.loads(raw) if raw else {}
        except urllib.error.HTTPError as exc:
            raw = exc.read().decode("utf-8", errors="replace")
            try:
                parsed = json.loads(raw) if raw else {"error": str(exc)}
            except json.JSONDecodeError:
                parsed = {"error": raw or str(exc)}
            return exc.code, parsed
        except Exception as exc:
            return None, {"error": f"Connection failed: {exc}"}

    # ---------- Persistent JSONL Spool ----------

    def _append_spool(self, item: dict[str, Any]) -> None:
        with self._spool_lock:
            self.spool_path.parent.mkdir(parents=True, exist_ok=True)
            with self.spool_path.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(item, ensure_ascii=False) + "\n")

    def _rewrite_spool(self, items: list[dict[str, Any]]) -> None:
        with self._spool_lock:
            if not items:
                if self.spool_path.is_file():
                    self.spool_path.unlink(missing_ok=True)
                return
            self.spool_path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.spool_path.with_suffix(".tmp")
            with tmp.open("w", encoding="utf-8") as fh:
                for it in items:
                    fh.write(json.dumps(it, ensure_ascii=False) + "\n")
            tmp.replace(self.spool_path)

    def _read_spool(self) -> list[dict[str, Any]]:
        with self._spool_lock:
            if not self.spool_path.is_file():
                return []
            items: list[dict[str, Any]] = []
            for line in self.spool_path.read_text(encoding="utf-8", errors="replace").splitlines():
                line = line.strip()
                if not line:
                    continue
                try:
                    obj = json.loads(line)
                    if isinstance(obj, dict) and "endpoint" in obj and "payload" in obj:
                        items.append(obj)
                except json.JSONDecodeError:
                    continue
            return items

    def _load_spool_into_queue(self) -> None:
        items = self._read_spool()
        if not items:
            return
        remaining: list[dict[str, Any]] = []
        for it in items:
            try:
                self._queue.put_nowait(it)
            except queue.Full:
                remaining.append(it)
        self._rewrite_spool(remaining)
        logger.info("Loaded %d spooled offline event(s) for replay.", len(items) - len(remaining))

    def spooled_count(self) -> int:
        return len(self._read_spool())

    @property
    def queue_depth(self) -> int:
        return self._queue.qsize()

    # ---------- Enqueue & Background Delivery ----------

    def enqueue(
        self,
        endpoint: str,
        payload: dict[str, Any],
        *,
        idempotency_key: str | None = None,
        durable: bool = True,
    ) -> str:
        """Non-blocking enqueue of an upload event. Spools to disk if queue is full."""
        idem_key = idempotency_key or str(uuid.uuid4())
        enriched = dict(payload)
        enriched.setdefault("device_id", self.device_id)
        enriched["idempotency_key"] = idem_key
        enriched.setdefault("client_timestamp", utc_now_iso())

        item = {
            "endpoint": endpoint,
            "payload": enriched,
            "idempotency_key": idem_key,
            "durable": durable,
        }
        try:
            self._queue.put_nowait(item)
        except queue.Full:
            if durable:
                self._append_spool(item)
            else:
                self.dropped_count += 1
        return idem_key

    def deliver_one(self, item: dict[str, Any]) -> bool:
        """Deliver a single queued event; returns True if done (2xx or permanent 4xx)."""
        code, data = self.post_sync(
            item["endpoint"],
            item["payload"],
            idempotency_key=item.get("idempotency_key"),
        )
        if code is not None and 200 <= code < 300:
            self.sent_count += 1
            self.consecutive_failures = 0
            self.last_success_at = time.monotonic()
            if "points_added" in data:
                self.last_status_text = (
                    f"SYNCED +{data.get('points_added', 0)} PTS "
                    f"(TOTAL: {data.get('total_points', '?')})"
                )
            else:
                self.last_status_text = f"SYNCED {item['endpoint']} ({code})"
            return True

        # Permanent client error (400/401/403/404) should NOT retry forever
        if code is not None and 400 <= code < 500 and code != 429:
            logger.warning(
                "Permanent HTTP %s for %s (key=%s): %s",
                code,
                item["endpoint"],
                item.get("idempotency_key"),
                data,
            )
            self.last_status_text = f"HTTP {code}: {data.get('error', 'rejected')}"
            return True

        # Transient network failure or 5xx/429 -> keep durable item for retry
        self.consecutive_failures += 1
        self.last_status_text = f"OFFLINE/RETRYING ({code or 'net'})"
        return False

    def flush_once(self) -> int:
        """Synchronously attempt to deliver all currently queued + spooled events once (useful for tests)."""
        self._load_spool_into_queue()
        delivered = 0
        retry_later: list[dict[str, Any]] = []
        while True:
            try:
                item = self._queue.get_nowait()
            except queue.Empty:
                break
            if self.deliver_one(item):
                delivered += 1
            elif item.get("durable", True):
                retry_later.append(item)
        for item in retry_later:
            self._append_spool(item)
        return delivered

    def _run_worker(self) -> None:
        backoff = float(self.cfg.retry_initial_backoff_s)
        max_backoff = float(self.cfg.retry_max_backoff_s)
        while not self._stop_event.is_set():
            try:
                item = self._queue.get(timeout=0.5)
            except queue.Empty:
                # Periodically replay spooled offline events when idle
                if self.spooled_count() > 0:
                    self._load_spool_into_queue()
                continue

            ok = self.deliver_one(item)
            if ok:
                backoff = float(self.cfg.retry_initial_backoff_s)
            else:
                if item.get("durable", True):
                    self._append_spool(item)
                self._stop_event.wait(timeout=backoff)
                backoff = min(max_backoff, backoff * 2.0)

    def stop(self, drain_timeout_s: float = 2.0) -> None:
        self._stop_event.set()
        if self._worker is not None and self._worker.is_alive():
            self._worker.join(timeout=drain_timeout_s)
        # Persist any undelivered durable events remaining in memory to disk spool
        leftover: list[dict[str, Any]] = []
        while True:
            try:
                item = self._queue.get_nowait()
                if item.get("durable", True):
                    leftover.append(item)
            except queue.Empty:
                break
        if leftover:
            existing = self._read_spool()
            self._rewrite_spool(existing + leftover)

    # ---------- High-Level EcoFlow Hardware API Helpers ----------

    def identify_user_sync(
        self,
        phone_number: str,
        auto_start_session: bool = True,
    ) -> tuple[int | None, dict[str, Any]]:
        return self.post_sync(
            "hardware/identify-user/",
            {
                "device_id": self.device_id,
                "phone_number": phone_number,
                "auto_start_session": auto_start_session,
            },
        )

    def enqueue_waste(
        self,
        *,
        session_id: int | None,
        material: str,
        confidence: float,
        source: str = "model",
        override_key: str | None = None,
        is_rejected: bool = False,
        award_points: bool = True,
    ) -> str:
        payload: dict[str, Any] = {
            "device_id": self.device_id,
            "session_id": session_id,
            "material": material,
            "confidence": round(float(confidence), 4),
            "source": source,
            "override_key": override_key or "",
            "is_rejected": bool(is_rejected),
            "award_points": bool(award_points),
        }
        return self.enqueue("hardware/waste/", payload, durable=True)

    def enqueue_sensors(
        self,
        *,
        paper_fill: int | None,
        plastic_fill: int | None,
        metal_fill: int | None,
        other_fill: int | None,
        raw_distances_cm: dict[str, float | None] | None = None,
        compartment_statuses: dict[str, str] | None = None,
    ) -> str:
        payload: dict[str, Any] = {
            "device_id": self.device_id,
            "paper_fill": paper_fill,
            "plastic_fill": plastic_fill,
            "metal_fill": metal_fill,
            "other_fill": other_fill,
            "raw_distances_cm": raw_distances_cm or {},
            "compartment_statuses": compartment_statuses or {},
        }
        return self.enqueue("hardware/sensors/", payload, durable=False)

    def enqueue_end_session(
        self,
        *,
        session_id: int | None = None,
        phone_number: str | None = None,
    ) -> str:
        payload: dict[str, Any] = {"device_id": self.device_id}
        if session_id is not None:
            payload["session_id"] = session_id
        if phone_number:
            payload["phone_number"] = phone_number
        return self.enqueue("hardware/end-session/", payload, durable=True)

    def enqueue_heartbeat(self, health_snapshot: dict[str, Any]) -> str:
        payload = {"device_id": self.device_id, **health_snapshot}
        return self.enqueue("hardware/heartbeat/", payload, durable=False)
