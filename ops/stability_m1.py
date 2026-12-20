#!/usr/bin/env python3
"""M1 long-running health check.

Environment:
  STABILITY_BASE_URL            default http://127.0.0.1:8080
  STABILITY_DURATION_SECONDS    default 14400 (4 h)
  STABILITY_INTERVAL_SECONDS    default 30
  STABILITY_TERMINAL_SECONDS    default 300
  STABILITY_USERNAME            optional; if set with password, also checks terminal
  STABILITY_PASSWORD
"""

import http.cookiejar
import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone

BASE = os.environ.get("STABILITY_BASE_URL", "http://127.0.0.1:8080").rstrip("/")
DURATION = int(os.environ.get("STABILITY_DURATION_SECONDS", "14400"))
INTERVAL = int(os.environ.get("STABILITY_INTERVAL_SECONDS", "30"))
TERMINAL_INTERVAL = int(os.environ.get("STABILITY_TERMINAL_SECONDS", "300"))
USERNAME = os.environ.get("STABILITY_USERNAME", "")
PASSWORD = os.environ.get("STABILITY_PASSWORD", "")
CONTAINERS = ("ospilot-postgres", "ospilot-api", "ospilot-worker", "ospilot-agent", "ospilot-nginx")


def stamp() -> str:
    return datetime.now(timezone.utc).isoformat()


def log(message: str) -> None:
    print(f"{stamp()} {message}", flush=True)


def request_json(opener, method: str, path: str, payload=None, headers=None):
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    request_headers = {"Accept": "application/json"}
    if data is not None:
        request_headers["Content-Type"] = "application/json"
    if headers:
        request_headers.update(headers)
    request = urllib.request.Request(BASE + path, data=data, method=method, headers=request_headers)
    with opener.open(request, timeout=20) as response:
        body = response.read()
        if not body:
            return {}
        return json.loads(body.decode("utf-8"))


def check_health(opener) -> None:
    payload = request_json(opener, "GET", "/api/v1/healthz")
    if payload.get("status") != "ok":
        raise RuntimeError(f"health payload: {payload!r}")


def check_containers() -> None:
    for name in CONTAINERS:
        result = subprocess.run(
            ["docker", "inspect", "-f", "{{.State.Running}}", name],
            capture_output=True,
            text=True,
            timeout=15,
        )
        if result.returncode != 0 or result.stdout.strip() != "true":
            raise RuntimeError(f"container not running: {name}")


def check_terminal() -> dict:
    jar = http.cookiejar.CookieJar()
    opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))
    login = request_json(
        opener,
        "POST",
        "/api/v1/auth/login",
        {"username": USERNAME, "password": PASSWORD},
        headers={"Origin": BASE},
    )
    token = login["accessToken"]
    auth = {"Authorization": "Bearer " + token}
    assignments = request_json(opener, "GET", "/api/v1/assignments", headers=auth)
    if not assignments:
        raise RuntimeError("no assignments")
    assignment = request_json(opener, "GET", f"/api/v1/assignments/{assignments[0]['id']}", headers=auth)
    question = assignment["questions"][0]
    session = request_json(
        opener,
        "POST",
        f"/api/v1/assignment-questions/{question['assignmentQuestionId']}/sessions",
        {"mode": "terminal", "gdb": False},
        headers=auth,
    )
    request = urllib.request.Request(BASE + session["terminalUrl"])
    with opener.open(request, timeout=20) as response:
        body = response.read()
        status = response.status
    if status != 200 or b"<html" not in body:
        raise RuntimeError(f"terminal page status={status} bytes={len(body)}")
    return {"sessionId": session["id"], "generation": session["generation"], "bytes": len(body)}


def main() -> int:
    if bool(USERNAME) != bool(PASSWORD):
        log("STABILITY_USERNAME and STABILITY_PASSWORD must be provided together")
        return 2
    started = time.monotonic()
    deadline = started + DURATION
    last_terminal = 0.0
    checks = 0
    failures = 0
    terminal_checks = 0
    terminal_failures = 0
    log(
        f"stability start base={BASE} duration={DURATION}s interval={INTERVAL}s "
        f"terminal_interval={TERMINAL_INTERVAL}s terminal_user={USERNAME or 'disabled'}"
    )
    while time.monotonic() < deadline:
        checks += 1
        try:
            check_health(urllib.request.build_opener())
            check_containers()
            log("health=ok containers=ok")
        except Exception as exc:
            failures += 1
            log(f"health=fail error={exc}")

        now = time.monotonic()
        if USERNAME and (last_terminal == 0.0 or now - last_terminal >= TERMINAL_INTERVAL):
            terminal_checks += 1
            try:
                result = check_terminal()
                log(f"terminal=ok {json.dumps(result, ensure_ascii=False)}")
            except Exception as exc:
                terminal_failures += 1
                log(f"terminal=fail error={exc}")
            last_terminal = time.monotonic()

        remaining = deadline - time.monotonic()
        if remaining <= 0:
            break
        time.sleep(min(INTERVAL, remaining))

    elapsed = int(time.monotonic() - started)
    log(
        f"stability end elapsed={elapsed}s checks={checks} health_failures={failures} "
        f"terminal_checks={terminal_checks} terminal_failures={terminal_failures}"
    )
    return 0 if failures == 0 and terminal_failures == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
