"""HTTP-level Idempotency-Key support for every API write.

The header is optional for backwards compatibility.  When it is present, the
first response is persisted and later requests with the same key and body replay
that response.  PostgreSQL advisory locks serialize concurrent retries.
"""
from __future__ import annotations

import hashlib
import json
import logging
import re
import uuid
from datetime import datetime, timedelta, timezone

from sqlalchemy import text
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from .config import get_settings
from .db import SessionLocal
from .models import IdempotencyRecord
from .security import decode_jwt

logger = logging.getLogger("ospilot.idempotency")
settings = get_settings()
WRITE_METHODS = {"POST", "PUT", "PATCH", "DELETE"}
JSON_TYPES = ("application/json", "application/problem+json")
# Responses that contain one-time credentials must never be persisted or
# replayed by the generic HTTP idempotency cache.  The auth prefix also keeps
# login/refresh/logout/change-password out of the cache.
_NEVER_CACHED_PATHS = (
    re.compile(r"^/api/v1/users/[^/]+/reset-password$"),
    re.compile(r"^/api/v1/admin/users$"),
    re.compile(r"^/api/v1/admin/users/import$"),
    re.compile(r"^/api/v1/courses/[^/]+/roster/import$"),
    re.compile(r"^/api/v1/courses/[^/]+/roster/students$"),
    re.compile(r"^/api/v1/courses/[^/]+/invites$"),
)
_SENSITIVE_RESPONSE_KEYS = {
    "temporaryPassword",
    "initialPassword",
    "temporary_password",
    "initial_password",
    "accessToken",
    "refreshToken",
    "password",
    "inviteUrl",
    "inviteToken",
}


def _never_cache_path(path: str) -> bool:
    if path.startswith("/api/v1/auth/"):
        return True
    return any(pattern.match(path) for pattern in _NEVER_CACHED_PATHS)


def _contains_sensitive_key(value: object) -> bool:
    """Defense in depth: skip caching any JSON response with credential fields."""
    if isinstance(value, dict):
        for key, child in value.items():
            if str(key) in _SENSITIVE_RESPONSE_KEYS or _contains_sensitive_key(child):
                return True
        return False
    if isinstance(value, list):
        return any(_contains_sensitive_key(item) for item in value)
    return False


def _header(scope: Scope, name: bytes) -> str:
    for key, value in scope.get("headers", []):
        if key.lower() == name:
            return value.decode("latin-1")
    return ""


def _user_id(scope: Scope) -> uuid.UUID | None:
    auth = _header(scope, b"authorization")
    if not auth.lower().startswith("bearer "):
        return None
    token = auth[7:].strip()
    try:
        claims = decode_jwt(token)
        return uuid.UUID(str(claims.get("sub")))
    except Exception:
        return None


def _body_receiver(body: bytes, receive: Receive) -> Receive:
    sent = False

    async def replay_receive() -> Message:
        nonlocal sent
        if not sent:
            sent = True
            return {"type": "http.request", "body": body, "more_body": False}
        return await receive()

    return replay_receive


async def _send_json(
    send: Send,
    status_code: int,
    payload: dict,
    content_type: str = "application/json",
    replay: bool = False,
) -> None:
    body = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    headers = [
        (b"content-type", content_type.encode("latin-1")),
        (b"content-length", str(len(body)).encode("ascii")),
    ]
    if replay:
        headers.append((b"x-idempotent-replay", b"true"))
    await send({"type": "http.response.start", "status": status_code, "headers": headers})
    await send({"type": "http.response.body", "body": body})


class IdempotencyMiddleware:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        method = scope.get("method", "").upper()
        path = scope.get("path", "")
        key = _header(scope, b"idempotency-key").strip()
        if (
            method not in WRITE_METHODS
            or not key
            or not path.startswith("/api/v1/")
            or _never_cache_path(path)
        ):
            await self.app(scope, receive, send)
            return
        if len(key) > 128:
            await _send_json(
                send,
                400,
                {
                    "type": "about:blank",
                    "title": "Bad Request",
                    "status": 400,
                    "detail": "Idempotency-Key is too long",
                    "code": "bad_request",
                },
                "application/problem+json",
            )
            return

        chunks: list[bytes] = []
        while True:
            message = await receive()
            if message["type"] == "http.request":
                chunks.append(message.get("body", b""))
                if not message.get("more_body", False):
                    break
            else:
                # Client disconnected before sending a full body.
                await self.app(scope, receive, send)
                return
        body = b"".join(chunks)
        downstream_receive = _body_receiver(body, receive)
        user_id = _user_id(scope)
        if user_id is None:
            # The endpoint will reject an unauthenticated request.  Keys only
            # need to be stable once a user is authenticated.
            await self.app(scope, downstream_receive, send)
            return
        request_hash = hashlib.sha256(
            json.dumps(
                {
                    "method": method,
                    "path": path,
                    "query": scope.get("query_string", b"").decode("latin-1"),
                    "body": body.hex(),
                    "userId": str(user_id),
                },
                sort_keys=True,
                separators=(",", ":"),
            ).encode("utf-8")
        ).hexdigest()
        scope_key = f"user:{user_id}|{method}|{path}"
        lock_key = int.from_bytes(
            hashlib.sha256((scope_key + key).encode("utf-8")).digest()[:8],
            "big",
            signed=True,
        )
        db = SessionLocal()
        try:
            db.execute(text("SELECT pg_advisory_lock(:key)"), {"key": lock_key})
            record = (
                db.query(IdempotencyRecord)
                .filter(
                    IdempotencyRecord.user_id == user_id,
                    IdempotencyRecord.scope == scope_key,
                    IdempotencyRecord.key == key,
                )
                .first()
            )
            if record is not None:
                if record.request_hash != request_hash:
                    await _send_json(
                        send,
                        409,
                        {
                            "type": "about:blank",
                            "title": "Conflict",
                            "status": 409,
                            "detail": "Idempotency-Key was already used with a different request",
                            "code": "idempotency_conflict",
                            "instance": path,
                        },
                        "application/problem+json",
                    )
                    return
                await _send_json(
                    send,
                    record.status_code,
                    record.response,
                    record.content_type,
                    replay=True,
                )
                return

            sent_start = False
            status_code = 500
            response_headers: list[tuple[bytes, bytes]] = []
            response_chunks: list[bytes] = []

            async def capture_send(message: Message) -> None:
                nonlocal sent_start, status_code, response_headers
                if message["type"] == "http.response.start":
                    sent_start = True
                    status_code = int(message["status"])
                    response_headers = list(message.get("headers", []))
                elif message["type"] == "http.response.body":
                    response_chunks.append(message.get("body", b""))
                await send(message)

            await self.app(scope, downstream_receive, capture_send)

            if status_code < 500 and status_code not in (401, 403) and sent_start:
                content_type = ""
                for header, value in response_headers:
                    if header.lower() == b"content-type":
                        content_type = value.decode("latin-1").split(";", 1)[0].strip().lower()
                        break
                if content_type in JSON_TYPES:
                    try:
                        payload = json.loads(b"".join(response_chunks).decode("utf-8"))
                    except Exception:
                        payload = None
                    if payload is not None:
                        if _contains_sensitive_key(payload):
                            # Fail closed: a future endpoint that starts
                            # returning a one-time credential must not silently
                            # start persisting it in idempotency_records.
                            logger.warning(
                                "idempotency response not stored: credential field present path=%s",
                                path,
                            )
                        else:
                            db.add(
                                IdempotencyRecord(
                                    user_id=user_id,
                                    scope=scope_key,
                                    key=key,
                                    request_hash=request_hash,
                                    status_code=status_code,
                                    content_type=content_type,
                                    response=payload,
                                    expires_at=datetime.now(timezone.utc) + timedelta(hours=24),
                                )
                            )
                            try:
                                db.commit()
                            except Exception:
                                db.rollback()
                                logger.exception("failed to persist idempotency response")
        finally:
            try:
                db.execute(text("SELECT pg_advisory_unlock(:key)"), {"key": lock_key})
            except Exception:
                pass
            db.close()
