import httpx
from fastapi import HTTPException

from .config import get_settings

settings = get_settings()


def _headers() -> dict[str, str]:
    return {"X-Agent-Token": settings.agent_token}


def _request(method: str, path: str, json: dict | None = None, timeout: float = 30.0) -> dict:
    try:
        with httpx.Client(base_url=settings.agent_url, timeout=timeout) as client:
            resp = client.request(method, path, json=json, headers=_headers())
    except httpx.HTTPError as exc:
        raise HTTPException(status_code=503, detail=f"agent unavailable: {exc}") from exc
    if resp.status_code >= 400:
        detail = resp.text[:1000]
        try:
            body = resp.json()
            if isinstance(body, dict) and body.get("detail") is not None:
                detail = str(body["detail"])
        except Exception:
            pass
        if resp.status_code in {400, 409}:
            raise HTTPException(status_code=resp.status_code, detail=detail)
        raise HTTPException(status_code=502, detail=f"agent error {resp.status_code}: {detail}")
    return resp.json()


def create_sandbox(payload: dict) -> dict:
    return _request("POST", "/v1/sandboxes", payload, timeout=120.0)


def snapshot_sandbox(session_id: str, payload: dict | None = None) -> dict:
    return _request("POST", f"/v1/sandboxes/{session_id}/snapshot", payload or {}, timeout=120.0)


def delete_sandbox(session_id: str) -> dict:
    return _request("DELETE", f"/v1/sandboxes/{session_id}", timeout=60.0)


def resume_sandbox(session_id: str, payload: dict | None = None) -> dict:
    return _request("POST", f"/v1/sandboxes/{session_id}/resume", payload or {}, timeout=120.0)


def stop_sandbox(session_id: str) -> dict:
    return _request("POST", f"/v1/sandboxes/{session_id}/stop", timeout=60.0)


def health_sandbox(session_id: str) -> dict:
    return _request("GET", f"/v1/sandboxes/{session_id}/health", timeout=15.0)


def grade_run(payload: dict) -> dict:
    return _request("POST", "/v1/grade-runs", payload, timeout=600.0)
