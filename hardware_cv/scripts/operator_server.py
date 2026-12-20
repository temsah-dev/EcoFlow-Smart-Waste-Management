"""Local-only (127.0.0.1) token-authenticated operator HTTP server for the CV bridge (C9).

Provides a reliable server-side control channel for the Django Admin Operator page
when the OpenCV window does not have OS keyboard focus.
"""
from __future__ import annotations

import hmac
import json
import logging
import queue
import threading
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Callable

logger = logging.getLogger("ecoflow.operator_server")

VALID_OPERATOR_ACTIONS: set[str] = {
    "force_sort",
    "manual_paper",
    "manual_metal",
    "manual_plastic",
    "manual_other",
    "rebaseline",
    "reset",
}


class OperatorControlServer:
    """Loopback-only HTTP server exposing GET /status and POST /action."""

    def __init__(
        self,
        *,
        host: str = "127.0.0.1",
        port: int = 8765,
        token: str = "",
        status_provider: Callable[[], dict[str, Any]],
        action_queue: queue.Queue[dict[str, Any]],
    ) -> None:
        if host not in ("127.0.0.1", "localhost", "::1"):
            raise ValueError(f"Operator server MUST bind to loopback only, got {host!r}")
        self.host = host
        self.port = int(port)
        self.token = token
        self.status_provider = status_provider
        self.action_queue = action_queue

        self._httpd: ThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None

    def _is_authorized(self, headers: Any) -> bool:
        if not self.token:
            return False
        provided = (headers.get("X-Operator-Token") or "").strip()
        if not provided:
            auth = (headers.get("Authorization") or "").strip()
            if auth.lower().startswith("bearer "):
                provided = auth[7:].strip()
        if not provided:
            return False
        return hmac.compare_digest(provided, self.token)

    def start(self) -> int:
        """Start the background server and return the actual bound port."""
        parent = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
                logger.debug("OperatorHTTP %s", format % args)

            def _send_json(self, status_code: int, payload: dict[str, Any]) -> None:
                raw = json.dumps(payload).encode("utf-8")
                self.send_response(status_code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def do_GET(self) -> None:  # noqa: N802
                if self.path.rstrip("/") != "/status":
                    self._send_json(HTTPStatus.NOT_FOUND, {"error": "Not found"})
                    return
                if not parent.token:
                    self._send_json(
                        HTTPStatus.SERVICE_UNAVAILABLE,
                        {"error": "ECOFLOW_OPERATOR_TOKEN is not configured"},
                    )
                    return
                if not parent._is_authorized(self.headers):
                    self._send_json(HTTPStatus.UNAUTHORIZED, {"error": "Invalid operator token"})
                    return
                self._send_json(HTTPStatus.OK, parent.status_provider())

            def do_POST(self) -> None:  # noqa: N802
                if self.path.rstrip("/") != "/action":
                    self._send_json(HTTPStatus.NOT_FOUND, {"error": "Not found"})
                    return
                if not parent.token:
                    self._send_json(
                        HTTPStatus.SERVICE_UNAVAILABLE,
                        {"error": "ECOFLOW_OPERATOR_TOKEN is not configured"},
                    )
                    return
                if not parent._is_authorized(self.headers):
                    self._send_json(HTTPStatus.UNAUTHORIZED, {"error": "Invalid operator token"})
                    return

                length = int(self.headers.get("Content-Length", "0") or 0)
                if length <= 0 or length > 8192:
                    self._send_json(HTTPStatus.BAD_REQUEST, {"error": "Invalid request body size"})
                    return

                try:
                    data = json.loads(self.rfile.read(length).decode("utf-8"))
                except Exception:
                    self._send_json(HTTPStatus.BAD_REQUEST, {"error": "Invalid JSON"})
                    return

                action = str(data.get("action", "")).strip().lower()
                if action not in VALID_OPERATOR_ACTIONS:
                    self._send_json(
                        HTTPStatus.BAD_REQUEST,
                        {
                            "error": f"Unsupported action {action!r}",
                            "valid_actions": sorted(VALID_OPERATOR_ACTIONS),
                        },
                    )
                    return

                try:
                    parent.action_queue.put_nowait(
                        {"action": action, "actor": str(data.get("actor", "admin_web"))}
                    )
                except queue.Full:
                    self._send_json(HTTPStatus.TOO_MANY_REQUESTS, {"error": "Action queue full"})
                    return

                self._send_json(HTTPStatus.ACCEPTED, {"accepted": True, "action": action})

        self._httpd = ThreadingHTTPServer((self.host, self.port), Handler)
        actual_port = int(self._httpd.server_address[1])
        self._thread = threading.Thread(
            target=self._httpd.serve_forever,
            name="ecoflow-operator-http",
            daemon=True,
        )
        self._thread.start()
        logger.info(
            "Operator HTTP server listening on http://%s:%d (token %s)",
            self.host,
            actual_port,
            "SET" if self.token else "UNSET (requests blocked)",
        )
        return actual_port

    def stop(self) -> None:
        if self._httpd is not None:
            self._httpd.shutdown()
            self._httpd.server_close()
            self._httpd = None
        if self._thread is not None and self._thread.is_alive():
            self._thread.join(timeout=1.5)
            self._thread = None
