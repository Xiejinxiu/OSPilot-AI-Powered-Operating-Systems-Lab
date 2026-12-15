#!/usr/bin/env python3
"""Local Alertmanager webhook sink.

Every alert batch is appended to ALERT_LOG as one JSON line. If
ALERT_WEBHOOK_URL is configured, the raw Alertmanager JSON is also POSTed to
that external receiver. The external receiver remains an operational
configuration item; this process is the fail-safe local record.
"""

import json
import os
import time
import urllib.request
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

LISTEN_HOST = "127.0.0.1"
LISTEN_PORT = int(os.environ.get("ALERT_SINK_PORT", "9095"))
LOG_PATH = os.environ.get("ALERT_LOG", "/var/log/ospilot/alerts.jsonl")
WEBHOOK_URL = os.environ.get("ALERT_WEBHOOK_URL", "").strip()


class Handler(BaseHTTPRequestHandler):
    server_version = "OSPilotAlertSink/1.0"

    def do_POST(self) -> None:  # noqa: N802
        length = int(self.headers.get("Content-Length", "0") or "0")
        raw = self.rfile.read(min(length, 2 * 1024 * 1024))
        try:
            payload = json.loads(raw.decode("utf-8"))
        except Exception:
            payload = {"raw": raw.decode("utf-8", errors="replace")[:20000]}
        record = {
            "receivedAt": datetime.now(timezone.utc).isoformat(),
            "path": self.path,
            "forwarded": False,
            "payload": payload,
        }
        if WEBHOOK_URL:
            try:
                request = urllib.request.Request(
                    WEBHOOK_URL,
                    data=json.dumps(payload).encode("utf-8"),
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                with urllib.request.urlopen(request, timeout=5) as response:
                    record["forwarded"] = True
                    record["forwardStatus"] = response.status
            except Exception as exc:  # keep the local record even when forwarding fails
                record["forwardError"] = str(exc)[:300]
        try:
            os.makedirs(os.path.dirname(LOG_PATH), exist_ok=True)
            with open(LOG_PATH, "a", encoding="utf-8") as handle:
                handle.write(json.dumps(record, ensure_ascii=False) + "\n")
        except Exception as exc:  # still acknowledge so Alertmanager does not replay forever
            record["logError"] = str(exc)[:300]
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(json.dumps({"ok": True, "forwarded": record["forwarded"]}).encode("utf-8"))

    def log_message(self, fmt: str, *args) -> None:
        print(f"{time.strftime('%Y-%m-%dT%H:%M:%S')} {fmt % args}", flush=True)


if __name__ == "__main__":
    os.makedirs(os.path.dirname(LOG_PATH), exist_ok=True)
    ThreadingHTTPServer((LISTEN_HOST, LISTEN_PORT), Handler).serve_forever()
