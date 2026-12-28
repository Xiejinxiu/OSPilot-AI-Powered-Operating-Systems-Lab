import httpx
from fastapi import HTTPException

from ..config import get_settings

settings = get_settings()


def _headers() -> dict[str, str]:
    return {"X-Agent-Token": settings.agent_token}


def _base_url(node_id: str = "A") -> str:
    if node_id == "B" and settings.agent_url_b:
        return settings.agent_url_b
    if node_id not in {"A", "B"}:
        raise HTTPException(status_code=400, detail=f"unknown node: {node_id}")
    return settings.agent_url


def _request(
    method: str,
    path: str,
    json: dict | None = None,
    timeout: float = 30.0,
    node_id: str = "A",
    params: dict | None = None,
) -> dict:
    try:
        with httpx.Client(base_url=_base_url(node_id), timeout=timeout) as client:
            resp = client.request(method, path, json=json, headers=_headers(), params=params)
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
        if resp.status_code in {400, 403, 404, 409}:
            raise HTTPException(status_code=resp.status_code, detail=detail)
        raise HTTPException(status_code=502, detail=f"agent error {resp.status_code}: {detail}")
    return resp.json()


def agent_health(node_id: str = "A") -> bool:
    try:
        with httpx.Client(base_url=_base_url(node_id), timeout=settings.node_health_timeout_seconds) as client:
            resp = client.get("/healthz")
            return resp.status_code == 200
    except httpx.HTTPError:
        return False


def node_capacity(node_id: str = "A") -> dict:
    return _request("GET", "/v1/nodes/capacity", timeout=10.0, node_id=node_id)


def create_sandbox(payload: dict, node_id: str = "A") -> dict:
    return _request("POST", "/v1/sandboxes", payload, timeout=120.0, node_id=node_id)


def snapshot_sandbox(session_id: str, payload: dict | None = None, node_id: str = "A") -> dict:
    return _request("POST", f"/v1/sandboxes/{session_id}/snapshot", payload or {}, timeout=120.0, node_id=node_id)


def delete_sandbox(session_id: str, node_id: str = "A") -> dict:
    return _request("DELETE", f"/v1/sandboxes/{session_id}", timeout=60.0, node_id=node_id)


def resume_sandbox(session_id: str, payload: dict | None = None, node_id: str = "A") -> dict:
    return _request("POST", f"/v1/sandboxes/{session_id}/resume", payload or {}, timeout=120.0, node_id=node_id)


def stop_sandbox(session_id: str, node_id: str = "A") -> dict:
    return _request("POST", f"/v1/sandboxes/{session_id}/stop", timeout=60.0, node_id=node_id)


def disconnect_sandbox(
    session_id: str, node_id: str = "A", auth_jti: str | None = None
) -> dict:
    payload: dict = {}
    if auth_jti:
        payload["auth_jti"] = auth_jti
    return _request(
        "POST",
        f"/v1/sandboxes/{session_id}/disconnect",
        json=payload,
        timeout=30.0,
        node_id=node_id,
    )


def health_sandbox(session_id: str, node_id: str = "A") -> dict:
    return _request("GET", f"/v1/sandboxes/{session_id}/health", timeout=15.0, node_id=node_id)


def compile_sandbox(session_id: str, node_id: str = "A") -> dict:
    return _request("POST", f"/v1/sandboxes/{session_id}/compile", timeout=360.0, node_id=node_id)


def workspace_files(session_id: str, node_id: str = "A") -> dict:
    return _request("GET", f"/v1/sandboxes/{session_id}/files", timeout=30.0, node_id=node_id)


def read_workspace_file(session_id: str, path: str, node_id: str = "A") -> dict:
    return _request(
        "GET",
        f"/v1/sandboxes/{session_id}/file",
        timeout=30.0,
        node_id=node_id,
        params={"path": path},
    )


def write_workspace_file(session_id: str, path: str, content: str, node_id: str = "A") -> dict:
    return _request(
        "PUT",
        f"/v1/sandboxes/{session_id}/file",
        json={"path": path, "content": content},
        timeout=30.0,
        node_id=node_id,
    )


def run_sandbox(session_id: str, sample_id: str | None = None, node_id: str = "A") -> dict:
    payload: dict = {}
    if sample_id:
        payload["sample_id"] = sample_id
    return _request(
        "POST",
        f"/v1/sandboxes/{session_id}/run",
        json=payload,
        timeout=60.0,
        node_id=node_id,
    )


def reset_sandbox_workspace(session_id: str, node_id: str = "A") -> dict:
    return _request("POST", f"/v1/sandboxes/{session_id}/reset", timeout=120.0, node_id=node_id)


def grade_run(payload: dict, node_id: str = "A") -> dict:
    return _request("POST", "/v1/grade-runs", payload, timeout=600.0, node_id=node_id)


def golden_run(payload: dict, node_id: str = "A") -> dict:
    return _request("POST", "/v1/golden-runs", payload, timeout=600.0, node_id=node_id)
