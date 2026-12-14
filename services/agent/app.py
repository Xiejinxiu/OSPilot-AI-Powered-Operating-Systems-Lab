import asyncio
import hashlib
import json
import os
import re
import secrets
import shutil
import socket
import subprocess
import tempfile
import time
import uuid
from pathlib import Path
from typing import Optional

import docker
import httpx
import websockets
from docker.errors import DockerException, NotFound
from fastapi import Depends, FastAPI, Header, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import Response
from pydantic import BaseModel, Field

app = FastAPI(title="OSPilot sandbox-agent", version="1.5.2")

AGENT_TOKEN = os.environ.get("AGENT_TOKEN", "change-me")
DATA_ROOT = Path(os.environ.get("DATA_ROOT", "/data/oslab"))
LABS_ROOT = Path(os.environ.get("LABS_ROOT", str(DATA_ROOT / "labs")))
SNAPSHOTS_ROOT = Path(os.environ.get("SNAPSHOTS_ROOT", str(DATA_ROOT / "snapshots")))
WORKSPACE_ROOT = Path(os.environ.get("WORKSPACE_ROOT", str(DATA_ROOT / "ws")))
TERMINAL_IMAGE = os.environ.get("TERMINAL_IMAGE", "ospilot-toolchain:dev")
INTERNAL_NETWORK = os.environ.get("INTERNAL_NETWORK", "ospilot-internal")
SANDBOX_NETWORK = os.environ.get("SANDBOX_NETWORK", "ospilot-sandbox")
SANDBOX_SUBNET = os.environ.get("SANDBOX_SUBNET", "172.30.0.0/24")
CONTROL_NETWORK = os.environ.get("CONTROL_NETWORK", "ospilot_default")
TERMINAL_MEMORY = os.environ.get("TERMINAL_MEMORY", "350m")
TERMINAL_CPUS = float(os.environ.get("TERMINAL_CPUS", "0.3"))
GRADER_MEMORY = os.environ.get("GRADER_MEMORY", "512m")
GRADER_CPUS = float(os.environ.get("GRADER_CPUS", "0.5"))
GRADER_TIMEOUT = int(os.environ.get("GRADER_TIMEOUT", "240"))

client = docker.from_env()
UUID_RE = re.compile(r"^[0-9a-fA-F-]{36}$")


class SandboxCreate(BaseModel):
    session_id: str
    user_id: str
    assignment_question_id: str
    question_version_id: str
    mode: str = "terminal"
    gdb: bool = False


class SnapshotRequest(BaseModel):
    pass


class GradeRequest(BaseModel):
    run_id: str
    snapshot_sha256: str
    question_version_id: str
    max_score: int = 100


def require_token(x_agent_token: Optional[str] = Header(default=None, alias="X-Agent-Token")):
    if not x_agent_token or x_agent_token != AGENT_TOKEN:
        raise HTTPException(status_code=401, detail="invalid agent token")


def validate_uuid(value: str, label: str) -> str:
    if not UUID_RE.match(value):
        raise HTTPException(status_code=400, detail=f"invalid {label}")
    return value


def ensure_network() -> None:
    try:
        client.networks.get(SANDBOX_NETWORK)
    except NotFound:
        client.networks.create(
            SANDBOX_NETWORK,
            driver="bridge",
            internal=False,
            options={
                "com.docker.network.bridge.enable_icc": "false",
                "com.docker.network.bridge.enable_ip_masquerade": "false",
            },
            ipam={"Driver": "default", "Config": [{"Subnet": SANDBOX_SUBNET}]},
        )


def control_gateway() -> str:
    last_error = None
    for name in (CONTROL_NETWORK, "ospilot_default", "bridge"):
        try:
            network = client.networks.get(name)
            configs = (network.attrs.get("IPAM") or {}).get("Config") or []
            for config in configs:
                if config.get("Gateway"):
                    return str(config["Gateway"])
        except Exception as exc:
            last_error = exc
    raise HTTPException(status_code=500, detail=f"control gateway unavailable: {last_error}")


def terminal_bind(container) -> tuple[str, int]:
    container.reload()
    ports = (container.attrs.get("NetworkSettings") or {}).get("Ports") or {}
    bindings = ports.get("7681/tcp") or []
    if not bindings:
        raise HTTPException(status_code=503, detail="terminal port not published")
    host_ip = bindings[0].get("HostIp") or control_gateway()
    host_port = bindings[0].get("HostPort")
    if not host_port:
        raise HTTPException(status_code=503, detail="terminal host port missing")
    return str(host_ip), int(host_port)


def workspace_path(user_id: str, assignment_question_id: str) -> Path:
    return WORKSPACE_ROOT / user_id / assignment_question_id


def chown_tree(path: Path, uid: int = 1000, gid: int = 1000) -> None:
    os.chown(path, uid, gid)
    for root, dirs, files in os.walk(path):
        for name in dirs:
            os.chown(os.path.join(root, name), uid, gid)
        for name in files:
            os.chown(os.path.join(root, name), uid, gid)


def prepare_workspace(user_id: str, assignment_question_id: str, question_version_id: str) -> Path:
    ws = workspace_path(user_id, assignment_question_id)
    ws.mkdir(parents=True, exist_ok=True)
    os.chown(WORKSPACE_ROOT / user_id, 1000, 1000)
    os.chown(ws, 1000, 1000)
    if not any(ws.iterdir()):
        public_dir = LABS_ROOT / question_version_id / "public"
        if public_dir.exists():
            shutil.copytree(public_dir, ws, dirs_exist_ok=True)
    chown_tree(ws)
    return ws


def find_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def container_name(session_id: str) -> str:
    return f"ospilot-session-{session_id}"


def get_sandbox_container(session_id: str):
    try:
        return client.containers.get(container_name(session_id))
    except NotFound:
        return None


_activity: dict[str, float] = {}


def mark_activity(session_id: str) -> None:
    _activity[session_id] = time.time()


def last_activity(session_id: str) -> float:
    value = _activity.get(session_id)
    if value is None:
        value = time.time()
        _activity[session_id] = value
    return value


@app.get("/healthz")
def healthz() -> dict:
    return {"status": "ok", "node": os.environ.get("NODE_ID", "A")}


@app.post("/v1/sandboxes", dependencies=[Depends(require_token)])
def create_sandbox(payload: SandboxCreate) -> dict:
    sid = validate_uuid(payload.session_id, "session_id")
    uid = validate_uuid(payload.user_id, "user_id")
    aqid = validate_uuid(payload.assignment_question_id, "assignment_question_id")
    qvid = validate_uuid(payload.question_version_id, "question_version_id")
    if payload.mode != "terminal":
        raise HTTPException(status_code=501, detail="only terminal mode is available in M1")
    ensure_network()
    ws = prepare_workspace(uid, aqid, qvid)
    existing = get_sandbox_container(sid)
    if existing is not None:
        existing.remove(force=True)
    publish_host = control_gateway()
    port = find_free_port()
    caps = ["SYS_PTRACE"] if payload.gdb else []
    command = [
        "ttyd",
        "--writable",
        "--base-path",
        f"/terminal/{sid}",
        "--port",
        "7681",
        "/bin/bash",
        "-l",
    ]
    env = {"HOME": "/workspace", "TERM": "xterm-256color"}
    container = client.containers.run(
        TERMINAL_IMAGE,
        command=command,
        name=container_name(sid),
        detach=True,
        user="1000:1000",
        working_dir="/workspace",
        environment=env,
        volumes={str(ws): {"bind": "/workspace", "mode": "rw"}},
        tmpfs={"/tmp": "rw,noexec,nosuid,size=64m,mode=1777"},
        ports={"7681/tcp": (publish_host, port)},
        network=SANDBOX_NETWORK,
        read_only=True,
        cap_drop=["ALL"],
        cap_add=caps,
        security_opt=["no-new-privileges:true"],
        pids_limit=128,
        mem_limit=TERMINAL_MEMORY,
        nano_cpus=int(TERMINAL_CPUS * 1_000_000_000),
        labels={
            "ospilot.session_id": sid,
            "ospilot.user_id": uid,
            "ospilot.assignment_question_id": aqid,
            "ospilot.question_version_id": qvid,
            "ospilot.workspace_path": str(ws),
        },
        init=True,
        auto_remove=False,
        restart_policy={"Name": "unless-stopped"},
    )
    try:
        container.reload()
        bindings = ((container.attrs.get("NetworkSettings") or {}).get("Ports") or {}).get("7681/tcp") or []
        if not bindings or not bindings[0].get("HostPort"):
            raise HTTPException(status_code=500, detail="terminal port missing")
    except Exception:
        container.remove(force=True)
        raise
    mark_activity(sid)
    return {
        "container_id": container.id,
        "host_port": port,
        "status": "running",
        "profile_digest": getattr(container.image, "id", ""),
    }


@app.post("/v1/sandboxes/{session_id}/snapshot", dependencies=[Depends(require_token)])
def snapshot_sandbox(session_id: str, payload: SnapshotRequest | None = None) -> dict:
    sid = validate_uuid(session_id, "session_id")
    container = get_sandbox_container(sid)
    if container is None:
        raise HTTPException(status_code=404, detail="sandbox not found")
    labels = container.labels or {}
    ws_text = labels.get("ospilot.workspace_path")
    if not ws_text:
        raise HTTPException(status_code=500, detail="workspace label missing")
    ws = Path(ws_text).resolve()
    root = WORKSPACE_ROOT.resolve()
    if root not in ws.parents:
        raise HTTPException(status_code=400, detail="invalid workspace")
    SNAPSHOTS_ROOT.mkdir(parents=True, exist_ok=True)
    (SNAPSHOTS_ROOT / "reliable").mkdir(parents=True, exist_ok=True)
    tmp_path = SNAPSHOTS_ROOT / f".{sid}.{secrets.token_hex(8)}.tar.zst.tmp"
    manifest: list[dict] = []
    try:
        for dirpath, dirnames, filenames in os.walk(ws):
            dirnames.sort()
            for filename in sorted(filenames):
                full = Path(dirpath) / filename
                rel = full.relative_to(ws).as_posix()
                if full.is_symlink():
                    target = os.readlink(full)
                    if os.path.isabs(target) or ".." in Path(target).parts:
                        raise HTTPException(status_code=400, detail="invalid symlink in workspace")
                size = full.stat().st_size
                h = hashlib.sha256()
                with full.open("rb") as fh:
                    for chunk in iter(lambda: fh.read(1024 * 1024), b""):
                        h.update(chunk)
                manifest.append({"path": rel, "size": size, "sha256": h.hexdigest()})
        container.pause()
        try:
            result = subprocess.run(
                [
                    "tar",
                    "--sort=name",
                    "--mtime=@0",
                    "--owner=0",
                    "--group=0",
                    "--numeric-owner",
                    "--zstd",
                    "-cf",
                    str(tmp_path),
                    "-C",
                    str(ws),
                    ".",
                ],
                capture_output=True,
                timeout=120,
            )
            if result.returncode != 0:
                raise HTTPException(status_code=500, detail=f"tar failed: {result.stderr.decode(errors='replace')[:300]}")
        finally:
            container.unpause()
        sha = hashlib.sha256()
        size = 0
        with tmp_path.open("rb") as fh:
            for chunk in iter(lambda: fh.read(1024 * 1024), b""):
                sha.update(chunk)
                size += len(chunk)
        digest = sha.hexdigest()
        final_path = SNAPSHOTS_ROOT / f"{digest}.tar.zst"
        os.replace(tmp_path, final_path)
        with final_path.open("rb") as fh:
            os.fsync(fh.fileno())
        reliable_path = SNAPSHOTS_ROOT / "reliable" / f"{digest}.tar.zst"
        shutil.copyfile(final_path, reliable_path)
        with reliable_path.open("rb") as fh:
            os.fsync(fh.fileno())
        return {
            "sha256": digest,
            "size": size,
            "manifest": {"files": manifest},
            "storage_key": str(final_path),
            "reliable_key": str(reliable_path),
            "reliable_status": "ok",
        }
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"snapshot failed: {str(exc)[:300]}")
    finally:
        if tmp_path.exists():
            tmp_path.unlink(missing_ok=True)


@app.post("/v1/sandboxes/{session_id}/resume", dependencies=[Depends(require_token)])
def resume_sandbox(session_id: str, payload: SnapshotRequest | None = None) -> dict:
    sid = validate_uuid(session_id, "session_id")
    container = get_sandbox_container(sid)
    if container is None:
        raise HTTPException(status_code=404, detail="sandbox not found")
    container.reload()
    if container.status != "running":
        container.start()
    mark_activity(sid)
    return {"status": "running"}


@app.post("/v1/sandboxes/{session_id}/stop", dependencies=[Depends(require_token)])
def stop_sandbox(session_id: str) -> dict:
    sid = validate_uuid(session_id, "session_id")
    container = get_sandbox_container(sid)
    if container is None:
        raise HTTPException(status_code=404, detail="sandbox not found")
    container.reload()
    if container.status == "running":
        container.stop(timeout=10)
    _activity.pop(sid, None)
    return {"status": "stopped"}


@app.get("/v1/sandboxes/{session_id}/health", dependencies=[Depends(require_token)])
def sandbox_health(session_id: str) -> dict:
    sid = validate_uuid(session_id, "session_id")
    container = get_sandbox_container(sid)
    if container is None:
        raise HTTPException(status_code=404, detail="sandbox not found")
    container.reload()
    return {"status": container.status, "id": container.id, "last_activity_at": last_activity(sid)}


@app.delete("/v1/sandboxes/{session_id}", dependencies=[Depends(require_token)])
def delete_sandbox(session_id: str) -> dict:
    sid = validate_uuid(session_id, "session_id")
    container = get_sandbox_container(sid)
    if container is not None:
        container.remove(force=True)
    _activity.pop(sid, None)
    return {"ok": True}


@app.api_route("/terminal/{session_id}/", methods=["GET", "HEAD", "POST", "PUT", "PATCH", "DELETE"])
@app.api_route("/terminal/{session_id}/{path:path}", methods=["GET", "HEAD", "POST", "PUT", "PATCH", "DELETE"])
async def terminal_http(session_id: str, request: Request, path: str = ""):
    sid = validate_uuid(session_id, "session_id")
    mark_activity(sid)
    container = get_sandbox_container(sid)
    if container is None:
        raise HTTPException(status_code=503, detail="terminal unavailable")
    host_ip, host_port = terminal_bind(container)
    target = f"http://{host_ip}:{host_port}{request.url.path}"
    if request.url.query:
        target += "?" + request.url.query
    headers = {}
    skip = {
        "host",
        "connection",
        "content-length",
        "transfer-encoding",
        "upgrade",
        "proxy-connection",
        "authorization",
        "cookie",
        "accept-encoding",
    }
    for key, value in request.headers.items():
        if key.lower() not in skip:
            headers[key] = value
    try:
        async with httpx.AsyncClient(timeout=30.0, follow_redirects=False) as client:
            resp = await client.request(
                request.method,
                target,
                headers=headers,
                content=await request.body(),
            )
    except httpx.HTTPError as exc:
        raise HTTPException(status_code=502, detail=f"terminal upstream error: {exc}") from exc
    response_headers = {}
    response_skip = {
        "content-encoding",
        "content-length",
        "transfer-encoding",
        "connection",
        "keep-alive",
        "proxy-authenticate",
        "proxy-authorization",
        "te",
        "trailer",
        "upgrade",
        "set-cookie",
    }
    for key, value in resp.headers.items():
        if key.lower() not in response_skip:
            response_headers[key] = value
    return Response(content=resp.content, status_code=resp.status_code, headers=response_headers)


@app.websocket("/terminal/{session_id}/ws")
async def terminal_ws(websocket: WebSocket, session_id: str):
    try:
        sid = validate_uuid(session_id, "session_id")
    except HTTPException:
        await websocket.close(code=1011)
        return
    mark_activity(sid)
    container = get_sandbox_container(sid)
    if container is None:
        await websocket.close(code=1011)
        return
    try:
        host_ip, host_port = terminal_bind(container)
    except HTTPException:
        await websocket.close(code=1011)
        return
    requested = [part.strip() for part in websocket.headers.get("sec-websocket-protocol", "").split(",") if part.strip()]
    target = f"ws://{host_ip}:{host_port}{websocket.url.path}"
    if websocket.url.query:
        target += "?" + websocket.url.query
    try:
        async with websockets.connect(target, subprotocols=requested or None, max_size=None) as upstream:
            await websocket.accept(subprotocol=upstream.subprotocol)

            async def client_to_upstream():
                while True:
                    message = await websocket.receive()
                    if message["type"] == "websocket.disconnect":
                        return
                    mark_activity(sid)
                    if message.get("text") is not None:
                        await upstream.send(message["text"])
                    elif message.get("bytes") is not None:
                        await upstream.send(message["bytes"])

            async def upstream_to_client():
                async for message in upstream:
                    mark_activity(sid)
                    if isinstance(message, bytes):
                        await websocket.send_bytes(message)
                    else:
                        await websocket.send_text(message)

            tasks = [asyncio.create_task(client_to_upstream()), asyncio.create_task(upstream_to_client())]
            done, pending = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
            for task in pending:
                task.cancel()
            await asyncio.gather(*pending, return_exceptions=True)
            for task in done:
                try:
                    task.result()
                except Exception:
                    pass
    except WebSocketDisconnect:
        pass
    except Exception:
        try:
            await websocket.close(code=1011)
        except Exception:
            pass


@app.post("/v1/grade-runs", dependencies=[Depends(require_token)])
def grade_run(payload: GradeRequest) -> dict:
    run_id = validate_uuid(payload.run_id, "run_id")
    sha = payload.snapshot_sha256
    if not re.fullmatch(r"[0-9a-f]{64}", sha):
        raise HTTPException(status_code=400, detail="invalid snapshot sha256")
    validate_uuid(payload.question_version_id, "question_version_id")
    snapshot = SNAPSHOTS_ROOT / f"{sha}.tar.zst"
    lab = LABS_ROOT / payload.question_version_id
    if not snapshot.exists():
        raise HTTPException(status_code=404, detail="snapshot artifact not found")
    if not lab.exists():
        raise HTTPException(status_code=404, detail="question package not found")
    name = f"ospilot-grade-{run_id}"
    try:
        old = client.containers.get(name)
        old.remove(force=True)
    except NotFound:
        pass
    container = client.containers.create(
        TERMINAL_IMAGE,
        command=["python3", "/opt/ospilot/grade.py"],
        name=name,
        user="1000:1000",
        working_dir="/work",
        environment={
            "SNAPSHOT_PATH": "/input/snapshot.tar.zst",
            "LAB_PATH": "/lab",
            "MAX_SCORE": str(payload.max_score),
            "HOME": "/work",
        },
        volumes={
            str(snapshot): {"bind": "/input/snapshot.tar.zst", "mode": "ro"},
            str(lab): {"bind": "/lab", "mode": "ro"},
        },
        tmpfs={"/tmp": "rw,noexec,nosuid,size=64m,mode=1777", "/work": "rw,exec,nosuid,size=512m,mode=1777"},
        network_mode="none",
        read_only=True,
        cap_drop=["ALL"],
        security_opt=["no-new-privileges:true"],
        pids_limit=64,
        mem_limit=GRADER_MEMORY,
        nano_cpus=int(GRADER_CPUS * 1_000_000_000),
        labels={"ospilot.run_id": run_id, "ospilot.kind": "grade"},
    )
    timed_out = False
    exit_code = None
    try:
        container.start()
        try:
            result = container.wait(timeout=GRADER_TIMEOUT)
            exit_code = int(result.get("StatusCode", 1))
        except Exception:
            timed_out = True
            try:
                container.kill()
            except Exception:
                pass
        stdout = container.logs(stdout=True, stderr=False).decode("utf-8", errors="replace")[:200_000]
        stderr = container.logs(stdout=False, stderr=True).decode("utf-8", errors="replace")[:20_000]
        parsed = None
        try:
            parsed = json.loads(stdout.strip()) if stdout.strip() else None
        except Exception:
            parsed = None
        return {
            "exit_code": exit_code,
            "timed_out": timed_out,
            "stdout": stdout,
            "stderr": stderr,
            "result": parsed,
        }
    finally:
        try:
            container.remove(force=True)
        except Exception:
            pass
