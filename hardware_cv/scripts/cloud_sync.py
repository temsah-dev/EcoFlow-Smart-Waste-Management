"""Lightweight background sync pushing EcoFlow 4-bin levels, active ID, and logs to the live cloud dashboard."""
from __future__ import annotations

import json
import logging
import threading
import urllib.error
import urllib.request
from typing import Any, Callable

logger = logging.getLogger("ecoflow.cloud")

DEFAULT_CLOUD_URL = "https://ecoflow.abdogames365.workers.dev"
DEFAULT_NETLIFY_URL = DEFAULT_CLOUD_URL
DEFAULT_SYNC_TOKEN = "ecoflow-cloud-sync-2026"


def _http_json(
    url: str,
    *,
    method: str = "GET",
    payload: dict[str, Any] | None = None,
    token: str = "",
    timeout: float = 10.0,
) -> tuple[int | None, dict[str, Any]]:
    headers = {"Accept": "application/json", "User-Agent": "EcoFlow-SWMS/2.0"}
    if token:
        headers["X-EcoFlow-Token"] = token
    data_bytes = None
    if payload is not None:
        headers["Content-Type"] = "application/json"
        data_bytes = json.dumps(payload, ensure_ascii=False).encode("utf-8")

    req = urllib.request.Request(url=url, data=data_bytes, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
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
        return None, {"error": str(exc)}


class NetlifyStatePusher:
    """Non-blocking background sync from local BasicDashboardStore -> Netlify /api/push."""

    def __init__(
        self,
        *,
        netlify_url: str,
        store: Any,
        status_provider: Callable[[], dict[str, Any]],
        token: str = DEFAULT_SYNC_TOKEN,
        interval_s: float = 2.0,
    ) -> None:
        self.netlify_url = netlify_url.rstrip("/")
        self.store = store
        self.status_provider = status_provider
        self.token = token
        self.interval_s = max(1.0, float(interval_s))

        self._stop = threading.Event()
        self._wake = threading.Event()
        self._thread: threading.Thread | None = None
        self._last_reset_bins_at: int = 0
        self._last_clear_logs_at: int = 0
        self.connected: bool = False
        self.last_error: str = ""

    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(
            target=self._run, name="ecoflow-cloud-sync", daemon=True
        )
        self._thread.start()
        logger.info("Online Cloud sync active -> %s", self.netlify_url)

    def trigger_now(self) -> None:
        self._wake.set()

    def stop(self) -> None:
        self._stop.set()
        self._wake.set()
        if self._thread is not None and self._thread.is_alive():
            self._thread.join(timeout=2.0)

    def _seed_control_timestamps(self) -> None:
        code, data = _http_json(f"{self.netlify_url}/api/state", method="GET", timeout=6.0)
        if code == 200 and isinstance(data, dict):
            self._last_reset_bins_at = int(data.get("reset_bins_at") or 0)
            self._last_clear_logs_at = int(data.get("clear_logs_at") or 0)

    def _push_once(self) -> None:
        snapshot = self.store.build_snapshot(self.status_provider())
        code, resp = _http_json(
            f"{self.netlify_url}/api/push",
            method="POST",
            payload=snapshot,
            token=self.token,
            timeout=8.0,
        )
        if code == 200:
            if not self.connected:
                logger.info("Connected to live online site: %s", self.netlify_url)
            self.connected = True
            self.last_error = ""
            remote_reset = int(resp.get("reset_bins_at") or 0)
            remote_clear = int(resp.get("clear_logs_at") or 0)
            if remote_reset > self._last_reset_bins_at:
                self._last_reset_bins_at = remote_reset
                logger.info("Remote Reset Bins requested from Online UI -> resetting to 0%%")
                self.store.reset_bins()
            if remote_clear > self._last_clear_logs_at:
                self._last_clear_logs_at = remote_clear
                logger.info("Remote Clear Logs requested from Online UI -> clearing logs")
                self.store.clear_logs()
        else:
            self.connected = False
            self.last_error = str(resp.get("error", f"HTTP {code}"))

    def _run(self) -> None:
        self._seed_control_timestamps()
        while not self._stop.is_set():
            try:
                self._push_once()
            except Exception as exc:
                self.connected = False
                self.last_error = str(exc)
            self._wake.wait(timeout=self.interval_s)
            self._wake.clear()
