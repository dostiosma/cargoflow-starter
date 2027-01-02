#!/usr/bin/env python3
"""Proxy temporal para verificar la secuencialidad de WF2 (M-12)."""

import json
import os
import re
import threading
import time
import uuid

from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import Request, urlopen


BACKEND = os.environ.get("BACKEND_URL", "http://backend:8000")
LOG_PATH = os.environ.get("M12_LOG_PATH", "/logs/requests-M12.jsonl")
LOG_LOCK = threading.Lock()
RISK_PATH = re.compile(r"^/api/shipments/([^/]+)/risk$")


def utc_now():
    return datetime.now(timezone.utc).isoformat()


def log_event(event, request_id, method, path, shipment_id, **extra):
    record = {
        "event": event,
        "request_id": request_id,
        "method": method,
        "path": path,
        "shipment_id": shipment_id,
        "timestamp_utc": utc_now(),
        "monotonic_ns": time.monotonic_ns(),
        **extra,
    }

    os.makedirs(os.path.dirname(LOG_PATH), exist_ok=True)
    with LOG_LOCK:
        with open(LOG_PATH, "a", encoding="utf-8") as logfile:
            logfile.write(json.dumps(record, ensure_ascii=False) + "\n")
            logfile.flush()


class M12ProxyHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        self.handle_proxy_request()

    def do_PATCH(self):
        self.handle_proxy_request()

    def handle_proxy_request(self):
        parsed = urlsplit(self.path)
        request_id = uuid.uuid4().hex
        shipment_match = RISK_PATH.fullmatch(parsed.path)
        shipment_id = shipment_match.group(1) if shipment_match else None

        is_list_get = (
            self.command == "GET"
            and parsed.path == "/api/shipments"
        )
        is_risk_patch = (
            self.command == "PATCH"
            and shipment_match is not None
        )

        started_ns = time.monotonic_ns()
        log_event(
            "start",
            request_id,
            self.command,
            self.path,
            shipment_id,
            started_monotonic_ns=started_ns,
        )

        status = 502
        response_ids = None

        try:
            if not (is_list_get or is_risk_patch):
                status = 404
                body = b'{"detail":"Ruta no habilitada en el proxy M-12"}'
                response_headers = {"Content-Type": "application/json"}
            else:
                content_length = int(self.headers.get("Content-Length", "0"))
                request_body = (
                    self.rfile.read(content_length) if content_length else None
                )

                forwarded_headers = {
                    key: value
                    for key, value in self.headers.items()
                    if key.lower() not in {
                        "host", "connection", "content-length",
                        "accept-encoding",
                    }
                }
                forwarded_headers["Accept-Encoding"] = "identity"

                upstream = Request(
                    BACKEND + self.path,
                    data=request_body,
                    headers=forwarded_headers,
                    method=self.command,
                )

                try:
                    with urlopen(upstream, timeout=60) as result:
                        status = result.status
                        response_headers = dict(result.headers.items())
                        body = result.read()
                except HTTPError as error:
                    status = error.code
                    response_headers = dict(error.headers.items())
                    body = error.read()

                if is_list_get and status == 200:
                    payload = json.loads(body.decode("utf-8"))

                    if not isinstance(payload, list) or len(payload) < 5:
                        raise ValueError(
                            "El GET real no devolvió al menos cinco Shipments."
                        )

                    selected = payload[:5]
                    response_ids = [
                        item.get("id") for item in selected
                    ]
                    body = json.dumps(
                        selected, ensure_ascii=False, separators=(",", ":")
                    ).encode("utf-8")
                    response_headers["Content-Type"] = "application/json"

            self.send_response(status)

            blocked_headers = {
                "connection", "content-length", "transfer-encoding",
                "server", "date", "content-encoding",
            }
            for key, value in response_headers.items():
                if key.lower() not in blocked_headers:
                    self.send_header(key, value)

            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        except (URLError, TimeoutError, OSError, ValueError, json.JSONDecodeError) as error:
            status = 502
            body = json.dumps({
                "detail": "Error en proxy M-12",
                "error": str(error),
            }).encode("utf-8")

            try:
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
            except OSError:
                pass

        finally:
            log_event(
                "finish",
                request_id,
                self.command,
                self.path,
                shipment_id,
                http_status=status,
                response_shipment_ids=response_ids,
            )

    def log_message(self, format_string, *args):
        # Evita registrar cabeceras o datos innecesarios en la consola.
        pass


class M12ThreadingHTTPServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True


if __name__ == "__main__":
    server = M12ThreadingHTTPServer(("0.0.0.0", 8090), M12ProxyHandler)
    print(f"Proxy M-12 escuchando en :8090; backend={BACKEND}", flush=True)
    server.serve_forever()
