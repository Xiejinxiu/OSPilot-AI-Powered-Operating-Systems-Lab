"""RFC 7807 style problem responses used by the application error handlers."""

import uuid
from http import HTTPStatus

from fastapi import Request
from fastapi.responses import JSONResponse


PROBLEM_CODES = {
    400: "bad_request",
    401: "unauthorized",
    403: "forbidden",
    404: "not_found",
    409: "conflict",
    422: "validation_error",
    429: "rate_limited",
    500: "internal_error",
}


def _problem_response(
    request: Request,
    status_code: int,
    detail,
    code: str | None = None,
    headers: dict[str, str] | None = None,
    request_id: str | None = None,
) -> JSONResponse:
    request_id = request_id or request.headers.get("x-request-id") or str(uuid.uuid4())
    try:
        title = HTTPStatus(status_code).phrase
    except ValueError:
        title = "Error"
    payload = {
        "type": "about:blank",
        "title": title,
        "status": status_code,
        "detail": detail,
        "instance": request.url.path,
        "code": code or PROBLEM_CODES.get(status_code, f"http_{status_code}"),
        "requestId": request_id,
    }
    response = JSONResponse(
        status_code=status_code,
        content=payload,
        media_type="application/problem+json",
        headers=headers,
    )
    response.headers["X-Request-Id"] = request_id
    return response
