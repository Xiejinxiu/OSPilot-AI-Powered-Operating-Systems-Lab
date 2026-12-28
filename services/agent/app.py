import asyncio
import hashlib
import hmac
import json
import os
import re
import secrets
import shlex
import shutil
import socket
import subprocess
import tempfile
import threading
import time
import uuid
from pathlib import Path, PurePosixPath
from typing import Optional

import docker
import httpx
import websockets
import yaml
from docker.errors import DockerException, NotFound

from capacity import build_capacity_payload
from snapshot import InvalidSnapshotError, capture_snapshot_window
from ws_registry import WebSocketRegistry
from docker.types import Ulimit
from fastapi import Depends, FastAPI, Header, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import Response
from pydantic import BaseModel, Field

app = FastAPI(title="OSPilot sandbox-agent", version="1.5.2")

AGENT_TOKEN = os.environ.get("AGENT_TOKEN", "change-me")
if (
    len(AGENT_TOKEN) < 32
    or AGENT_TOKEN.lower().startswith(("change-me", "replace-with-"))
):
    raise RuntimeError("AGENT_TOKEN must be set to a strong random value (at least 32 characters)")
DATA_ROOT = Path(os.environ.get("DATA_ROOT", "/data/oslab"))
LABS_ROOT = Path(os.environ.get("LABS_ROOT", str(DATA_ROOT / "labs")))
SNAPSHOTS_ROOT = Path(os.environ.get("SNAPSHOTS_ROOT", str(DATA_ROOT / "snapshots")))
WORKSPACE_ROOT = Path(os.environ.get("WORKSPACE_ROOT", str(DATA_ROOT / "ws")))
# Golden snapshots are bind-mounted by the Docker daemon.  They must live on
# the shared data mount (not in this container's /tmp), otherwise the daemon
# resolves a different path on the host and creates a directory instead of
# mounting the archive.
GOLDEN_TMP_ROOT = Path(os.environ.get("GOLDEN_TMP_ROOT", str(DATA_ROOT / "tmp" / "golden")))
GOLDEN_TMP_TTL_SECONDS = int(os.environ.get("GOLDEN_TMP_TTL_SECONDS", "7200"))
TERMINAL_IMAGE = os.environ.get("TERMINAL_IMAGE", "ospilot-toolchain:dev")
IDE_IMAGE = os.environ.get("IDE_IMAGE", "ospilot-ide:dev")
IDE_QUOTA = int(os.environ.get("IDE_QUOTA", "4"))
NODE_SESSION_CAPACITY = int(os.environ.get("NODE_SESSION_CAPACITY", "30"))
IDE_MEMORY = os.environ.get("IDE_MEMORY", "1g")
IDE_CPUS = float(os.environ.get("IDE_CPUS", "0.6"))
INTERNAL_NETWORK = os.environ.get("INTERNAL_NETWORK", "ospilot-internal")
SANDBOX_NETWORK = os.environ.get("SANDBOX_NETWORK", "ospilot-sandbox")
SANDBOX_SUBNET = os.environ.get("SANDBOX_SUBNET", "172.30.0.0/24")
CONTROL_NETWORK = os.environ.get("CONTROL_NETWORK", "ospilot_default")
TERMINAL_MEMORY = os.environ.get("TERMINAL_MEMORY", "350m")
TERMINAL_CPUS = float(os.environ.get("TERMINAL_CPUS", "0.3"))
GRADER_MEMORY = os.environ.get("GRADER_MEMORY", "512m")
GRADER_CPUS = float(os.environ.get("GRADER_CPUS", "0.5"))
GRADER_TIMEOUT = int(os.environ.get("GRADER_TIMEOUT", "240"))
SANDBOX_FSIZE_BYTES = int(os.environ.get("SANDBOX_FSIZE_BYTES", str(128 * 1024 * 1024)))
FSIZE_ULIMITS = [Ulimit(name="fsize", soft=SANDBOX_FSIZE_BYTES, hard=SANDBOX_FSIZE_BYTES)]

_origin_text = os.environ.get("ALLOWED_ORIGINS") or os.environ.get("PUBLIC_ORIGIN") or ""
ALLOWED_ORIGINS = {item.strip().rstrip("/") for item in _origin_text.split(",") if item.strip()}
ALLOWED_ORIGINS.update(
    {
        "http://127.0.0.1:8080",
        "http://localhost:8080",
        "http://127.0.0.1:18080",
        "http://localhost:18080",
    }
)

client = docker.from_env()
UUID_RE = re.compile(r"^[0-9a-fA-F-]{36}$")
IMAGE_DIGEST_RE = re.compile(r"^[0-9a-f]{64}$")
IDE_LOCK = threading.Lock()
SNAPSHOT_LOCK = threading.Lock()
WS_REGISTRY = WebSocketRegistry()


def normalize_image_digest(value: str) -> str:
    return value[7:] if value.startswith("sha256:") else value


IMAGE_REF_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/:@-]{0,511}$")


def safe_image_ref(value: str, fallback: str, label: str = "image") -> str:
    candidate = (value or fallback).strip()
    if not IMAGE_REF_RE.fullmatch(candidate):
        raise HTTPException(status_code=400, detail=f"invalid {label} reference")
    return candidate


TERMINAL_PORT = 7681
IDE_PORT = 8443
MAKEFILE_VARIANTS = {"GNUmakefile", "makefile", "Makefile"}


class SandboxCreate(BaseModel):
    session_id: str
    user_id: str
    assignment_question_id: str
    question_version_id: str
    mode: str = "terminal"
    gdb: bool = False
    terminal_image: str = ""
    ide_image: str = ""


class SnapshotRequest(BaseModel):
    pass


class WorkspaceFileWriteRequest(BaseModel):
    path: str = Field(min_length=1, max_length=512)
    content: str = Field(max_length=2_000_000)


class SandboxRunRequest(BaseModel):
    sample_id: Optional[str] = Field(default=None, max_length=128)


class GradeRequest(BaseModel):
    run_id: str
    snapshot_sha256: str
    question_version_id: str
    max_score: int = 100
    params_seed: str = Field(default="", max_length=128)
    expected_image_digest: str = ""
    toolchain_image: str = ""
    assignment_question_id: str = ""
    assignment_question_version_id: str = ""
    rubric_version: str = ""


class GoldenRequest(BaseModel):
    question_version_id: str
    max_score: int = 100
    params_seed: str = ""
    toolchain_image: str = ""


class DisconnectRequest(BaseModel):
    # Empty/omitted means every proxied socket of the sandbox (logout-all,
    # password reset, node teardown).  A jti limits it to one AuthSession.
    auth_jti: Optional[str] = Field(default=None, max_length=128)


def require_token(x_agent_token: Optional[str] = Header(default=None, alias="X-Agent-Token")):
    if not x_agent_token or not hmac.compare_digest(x_agent_token, AGENT_TOKEN):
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


def published_bind(container, container_port: int) -> tuple[str, int]:
    container.reload()
    ports = (container.attrs.get("NetworkSettings") or {}).get("Ports") or {}
    bindings = ports.get(f"{container_port}/tcp") or []
    if not bindings:
        raise HTTPException(status_code=503, detail="sandbox port not published")
    host_ip = bindings[0].get("HostIp") or control_gateway()
    host_port = bindings[0].get("HostPort")
    if not host_port:
        raise HTTPException(status_code=503, detail="sandbox host port missing")
    return str(host_ip), int(host_port)


def terminal_bind(container) -> tuple[str, int]:
    return published_bind(container, TERMINAL_PORT)


def ide_bind(container) -> tuple[str, int]:
    return published_bind(container, IDE_PORT)


def ide_quota_used() -> int:
    containers = client.containers.list(all=True, filters={"label": "ospilot.mode=ide"})
    return sum(1 for container in containers if container.status in {"running", "paused", "restarting"})


def wait_for_port(host: str, port: int, timeout: float = 30.0) -> None:
    deadline = time.time() + timeout
    last_error = None
    while time.time() < deadline:
        try:
            with socket.create_connection((host, port), timeout=1.0):
                return
        except OSError as exc:
            last_error = exc
            time.sleep(0.2)
    raise HTTPException(status_code=503, detail=f"sandbox did not become ready: {last_error}")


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


MAX_EDIT_FILE_BYTES = 1_000_000
MAX_PREVIEW_RUN_SECONDS = 10


def workspace_for_container(container) -> tuple[Path, dict, str]:
    labels = container.labels or {}
    ws_text = labels.get("ospilot.workspace_path")
    qvid = str(labels.get("ospilot.question_version_id", ""))
    if not ws_text:
        raise HTTPException(status_code=500, detail="workspace label missing")
    validate_uuid(qvid, "question_version_id")
    ws = Path(ws_text).resolve()
    root = WORKSPACE_ROOT.resolve()
    if ws == root or root not in ws.parents:
        raise HTTPException(status_code=400, detail="invalid workspace")
    return ws, labels, qvid


def load_question_manifest(question_version_id: str) -> dict:
    manifest_path = LABS_ROOT / question_version_id / "question.yaml"
    if not manifest_path.is_file():
        raise HTTPException(status_code=404, detail="question package not found")
    try:
        manifest = yaml.safe_load(manifest_path.read_text(encoding="utf-8"))
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"question.yaml is invalid: {exc}") from exc
    if not isinstance(manifest, dict):
        raise HTTPException(status_code=400, detail="question.yaml is invalid")
    return manifest


def workspace_relative_path(value: str) -> str:
    raw = str(value or "").strip()
    if not raw or "\x00" in raw or "\\" in raw or raw.startswith("/"):
        raise HTTPException(status_code=400, detail="invalid workspace path")
    pure = PurePosixPath(raw)
    if not pure.parts or any(part in {"", ".", ".."} for part in pure.parts):
        raise HTTPException(status_code=400, detail="invalid workspace path")
    return pure.as_posix()


def workspace_target(ws: Path, value: str) -> tuple[Path, str]:
    rel = workspace_relative_path(value)
    target = (ws / rel).resolve()
    if target != ws and ws not in target.parents:
        raise HTTPException(status_code=400, detail="invalid workspace path")
    current = ws
    for part in PurePosixPath(rel).parts:
        current = current / part
        if current.is_symlink():
            raise HTTPException(status_code=400, detail="symlinks are not allowed")
    return target, rel


def workspace_file_read_only(manifest: dict, rel_path: str) -> bool:
    pure = PurePosixPath(rel_path)
    build = manifest.get("build") if isinstance(manifest.get("build"), dict) else {}
    if pure.name in MAKEFILE_VARIANTS and not bool(build.get("student_may_change_makefile", False)):
        return True
    if pure.as_posix() == "README.md":
        return True
    if pure.parts and pure.parts[0] == "samples":
        return True
    return False


def build_workspace_tree(ws: Path, manifest: dict) -> list[dict]:
    build = manifest.get("build") if isinstance(manifest.get("build"), dict) else {}
    binary_name = str(build.get("binary") or "sched")
    skip_names = {".git", "__pycache__", binary_name, binary_name + ".exe"}

    def walk(directory: Path) -> list[dict]:
        entries: list[dict] = []
        try:
            children = list(directory.iterdir())
        except OSError:
            return entries
        children.sort(key=lambda item: (0 if item.is_dir() else 1, item.name.lower()))
        for child in children:
            if child.is_symlink() or child.name.startswith("."):
                continue
            if child.is_dir():
                if child.name in skip_names:
                    continue
                rel = child.relative_to(ws).as_posix()
                entries.append(
                    {
                        "name": child.name,
                        "path": rel,
                        "type": "dir",
                        "readOnly": False,
                        "children": walk(child),
                    }
                )
            elif child.is_file():
                if child.name in skip_names or child.suffix in {".o", ".a", ".so"}:
                    continue
                rel = child.relative_to(ws).as_posix()
                entries.append(
                    {
                        "name": child.name,
                        "path": rel,
                        "type": "file",
                        "readOnly": workspace_file_read_only(manifest, rel),
                        "size": child.stat().st_size,
                    }
                )
        return entries

    return walk(ws)


def read_workspace_text(target: Path) -> str:
    if not target.is_file():
        raise HTTPException(status_code=404, detail="file not found")
    if target.stat().st_size > MAX_EDIT_FILE_BYTES:
        raise HTTPException(status_code=400, detail="file is too large to edit")
    data = target.read_bytes()
    if b"\x00" in data:
        raise HTTPException(status_code=400, detail="binary files are not editable")
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise HTTPException(status_code=400, detail="file is not valid UTF-8") from exc


def write_workspace_text(target: Path, manifest: dict, rel_path: str, content: str) -> int:
    if not target.is_file():
        raise HTTPException(status_code=404, detail="file not found")
    if workspace_file_read_only(manifest, rel_path):
        raise HTTPException(status_code=403, detail="file is read-only")
    encoded = content.encode("utf-8")
    if len(encoded) > MAX_EDIT_FILE_BYTES:
        raise HTTPException(status_code=400, detail="file is too large to edit")
    tmp = target.with_name(f".{target.name}.{secrets.token_hex(6)}.tmp")
    try:
        tmp.write_bytes(encoded)
        os.chmod(tmp, 0o644)
        os.chown(tmp, 1000, 1000)
        os.replace(tmp, target)
    finally:
        if tmp.exists():
            tmp.unlink(missing_ok=True)
    return len(encoded)


def reset_workspace_contents(ws: Path, question_version_id: str) -> None:
    public_dir = LABS_ROOT / question_version_id / "public"
    if not public_dir.is_dir():
        raise HTTPException(status_code=400, detail="question public directory is missing")
    for child in list(ws.iterdir()):
        if child.is_symlink() or child.is_file():
            child.unlink(missing_ok=True)
        else:
            shutil.rmtree(child, ignore_errors=False)
    shutil.copytree(public_dir, ws, dirs_exist_ok=True)
    chown_tree(ws)


def sample_command(manifest: dict, sample_id: Optional[str]) -> tuple[Optional[dict], list[str], Optional[str]]:
    samples = manifest.get("samples") if isinstance(manifest.get("samples"), list) else []
    sample = None
    if sample_id:
        sample = next((item for item in samples if isinstance(item, dict) and str(item.get("id")) == sample_id), None)
        if sample is None:
            raise HTTPException(status_code=404, detail="sample not found")
    elif samples and isinstance(samples[0], dict):
        sample = samples[0]
    config = sample.get("config") if sample and isinstance(sample.get("config"), dict) else {}
    args: list[str] = []
    argv = config.get("argv")
    if isinstance(argv, list) and argv:
        args = [str(item) for item in argv]
    elif config.get("policy") is not None:
        args = [str(config["policy"])]
        if config.get("quantum") is not None:
            args.append(str(config["quantum"]))
    input_path = None
    if sample and sample.get("input"):
        input_path = workspace_relative_path(str(sample["input"]))
    return sample, args, input_path


def run_preview_command(container, ws: Path, manifest: dict, sample_id: Optional[str]) -> dict:
    build = manifest.get("build") if isinstance(manifest.get("build"), dict) else {}
    binary_name = str(build.get("binary") or "sched")
    if not binary_name or PurePosixPath(binary_name).name != binary_name or binary_name in {".", ".."}:
        raise HTTPException(status_code=400, detail="invalid program name")
    binary = ws / binary_name
    if not binary.is_file() or not os.access(binary, os.X_OK):
        raise HTTPException(status_code=409, detail="program is not built")

    sample, args, input_path = sample_command(manifest, sample_id)
    command = "exec " + shlex.quote("./" + binary_name)
    if args:
        command += " " + " ".join(shlex.quote(item) for item in args)
    if input_path:
        target, _ = workspace_target(ws, input_path)
        if not target.is_file():
            raise HTTPException(status_code=409, detail="sample input not found")
        command += " < " + shlex.quote(input_path)

    timeout_s = MAX_PREVIEW_RUN_SECONDS
    try:
        result = container.exec_run(
            ["timeout", f"{timeout_s}s", "sh", "-c", command],
            user="1000:1000",
            workdir="/workspace",
            environment={"HOME": "/workspace"},
            demux=True,
        )
    except DockerException as exc:
        raise HTTPException(status_code=503, detail="sandbox exec failed") from exc
    exit_code = result.exit_code
    output = result.output
    if isinstance(output, tuple):
        stdout_bytes, stderr_bytes = output
    else:
        stdout_bytes, stderr_bytes = output, b""
    mark_activity(str((container.labels or {}).get("ospilot.session_id", "")))
    return {
        "sample_id": str(sample.get("id")) if sample and sample.get("id") is not None else None,
        "command": command,
        "args": args,
        "input": input_path,
        "exit_code": exit_code,
        "timed_out": exit_code == 124,
        "timeout_seconds": timeout_s,
        "stdout": (stdout_bytes or b"").decode("utf-8", errors="replace")[:65536],
        "stderr": (stderr_bytes or b"").decode("utf-8", errors="replace")[:65536],
    }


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


@app.get("/v1/nodes/capacity", dependencies=[Depends(require_token)])
def node_capacity() -> dict:
    containers = client.containers.list(all=True, filters={"label": "ospilot.session_id"})
    return build_capacity_payload(
        node_id=os.environ.get("NODE_ID", "A"),
        capacity=NODE_SESSION_CAPACITY,
        containers=containers,
        ide_quota=IDE_QUOTA,
        heartbeat=int(time.time()),
    )


@app.post("/v1/sandboxes", dependencies=[Depends(require_token)])
def create_sandbox(payload: SandboxCreate) -> dict:
    sid = validate_uuid(payload.session_id, "session_id")
    uid = validate_uuid(payload.user_id, "user_id")
    aqid = validate_uuid(payload.assignment_question_id, "assignment_question_id")
    qvid = validate_uuid(payload.question_version_id, "question_version_id")
    if payload.mode not in ("terminal", "ide"):
        raise HTTPException(status_code=400, detail="invalid sandbox mode")
    terminal_image = safe_image_ref(payload.terminal_image, TERMINAL_IMAGE, "terminal image")
    ide_image = safe_image_ref(payload.ide_image, IDE_IMAGE, "ide image")
    ensure_network()
    ws = prepare_workspace(uid, aqid, qvid)
    publish_host = control_gateway()
    port = find_free_port()
    caps = ["SYS_PTRACE"] if payload.gdb else []

    def launch(image, command, env, tmpfs, pids_limit, mem_limit, cpus, container_port, ulimits):
        return client.containers.run(
            image,
            command=command,
            name=container_name(sid),
            detach=True,
            user="1000:1000",
            working_dir="/workspace",
            environment=env,
            volumes={str(ws): {"bind": "/workspace", "mode": "rw"}},
            tmpfs=tmpfs,
            ports={f"{container_port}/tcp": (publish_host, port)},
            network=SANDBOX_NETWORK,
            read_only=True,
            cap_drop=["ALL"],
            cap_add=caps,
            security_opt=["no-new-privileges:true"],
            pids_limit=pids_limit,
            mem_limit=mem_limit,
            memswap_limit=mem_limit,
            ulimits=ulimits,
            nano_cpus=int(cpus * 1_000_000_000),
            labels={
                "ospilot.session_id": sid,
                "ospilot.user_id": uid,
                "ospilot.assignment_question_id": aqid,
                "ospilot.question_version_id": qvid,
                "ospilot.workspace_path": str(ws),
                "ospilot.mode": payload.mode,
            },
            init=True,
            auto_remove=False,
            restart_policy={"Name": "unless-stopped"},
        )

    if payload.mode == "terminal":
        existing = get_sandbox_container(sid)
        if existing is not None:
            existing.remove(force=True)
        command = [
            "ttyd",
            "--writable",
            "--base-path",
            f"/terminal/{sid}",
            "--port",
            str(TERMINAL_PORT),
            "/bin/bash",
            "-l",
        ]
        env = {"HOME": "/workspace", "TERM": "xterm-256color"}
        tmpfs = {"/tmp": "rw,noexec,nosuid,size=64m,mode=1777"}
        container = launch(
            terminal_image,
            command,
            env,
            tmpfs,
            128,
            TERMINAL_MEMORY,
            TERMINAL_CPUS,
            TERMINAL_PORT,
            FSIZE_ULIMITS,
        )
    else:
        with IDE_LOCK:
            existing = get_sandbox_container(sid)
            if existing is not None and (existing.labels or {}).get("ospilot.mode") == "ide":
                existing.remove(force=True)
                existing = None
            if ide_quota_used() >= IDE_QUOTA:
                raise HTTPException(status_code=409, detail="IDE_QUOTA_EXHAUSTED")
            if existing is not None:
                existing.remove(force=True)
            command = [
                "code-server",
                "--bind-addr",
                f"0.0.0.0:{IDE_PORT}",
                "--auth",
                "none",
                "--trusted-origins",
                "*",
                "--disable-telemetry",
                "--disable-update-check",
                "--disable-workspace-trust",
                "--user-data-dir",
                "/ide-data/user-data",
                "--extensions-dir",
                "/ide-data/extensions",
                "/workspace",
            ]
            env = {
                "HOME": "/ide-data/home",
                "XDG_CONFIG_HOME": "/ide-data/config",
                "XDG_DATA_HOME": "/ide-data/data",
                "XDG_CACHE_HOME": "/ide-data/cache",
                "TERM": "xterm-256color",
            }
            tmpfs = {
                "/tmp": "rw,noexec,nosuid,size=64m,mode=1777",
                "/ide-data": "rw,exec,nosuid,size=256m,mode=1777",
            }
            container = launch(
                ide_image,
                command,
                env,
                tmpfs,
                256,
                IDE_MEMORY,
                IDE_CPUS,
                IDE_PORT,
                FSIZE_ULIMITS,
            )
    try:
        container.reload()
        target_port = IDE_PORT if payload.mode == "ide" else TERMINAL_PORT
        bindings = ((container.attrs.get("NetworkSettings") or {}).get("Ports") or {}).get(
            f"{target_port}/tcp"
        ) or []
        if not bindings or not bindings[0].get("HostPort"):
            raise HTTPException(status_code=500, detail="sandbox port missing")
        if payload.mode == "ide":
            wait_for_port(publish_host, port, timeout=30.0)
    except Exception:
        container.remove(force=True)
        raise
    mark_activity(sid)
    return {
        "container_id": container.id,
        "host_port": port,
        "status": "running",
        "mode": payload.mode,
        "profile_digest": getattr(container.image, "id", ""),
    }


@app.post("/v1/sandboxes/{session_id}/compile", dependencies=[Depends(require_token)])
def compile_sandbox(session_id: str) -> dict:
    sid = validate_uuid(session_id, "session_id")
    container = get_sandbox_container(sid)
    if container is None:
        raise HTTPException(status_code=404, detail="sandbox not found")
    qvid = str((container.labels or {}).get("ospilot.question_version_id", ""))
    validate_uuid(qvid, "question_version_id")
    manifest_path = LABS_ROOT / qvid / "question.yaml"
    if not manifest_path.is_file():
        raise HTTPException(status_code=404, detail="question package not found")
    try:
        manifest = yaml.safe_load(manifest_path.read_text(encoding="utf-8"))
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"question.yaml is invalid: {exc}") from exc
    build = (manifest.get("build") or {}) if isinstance(manifest, dict) else {}
    command = build.get("cmd") or ["make"]
    if not isinstance(command, list) or not command or not all(isinstance(part, str) and part for part in command):
        raise HTTPException(status_code=400, detail="question build command is invalid")
    try:
        timeout_s = max(1, min(int(build.get("timeout_s") or 60), 300))
    except (TypeError, ValueError):
        timeout_s = 60
    # This is a fixed platform verb executing the teacher-authored build
    # command, not an arbitrary shell API.  The student never supplies argv.
    exec_command = ["timeout", f"{timeout_s}s", *command]
    try:
        result = container.exec_run(
            exec_command,
            user="1000:1000",
            workdir="/workspace",
            environment={"HOME": "/workspace"},
            demux=True,
        )
    except DockerException as exc:
        raise HTTPException(status_code=503, detail="sandbox exec failed") from exc
    exit_code = result.exit_code
    output = result.output
    if isinstance(output, tuple):
        stdout_bytes, stderr_bytes = output
    else:
        stdout_bytes, stderr_bytes = output, b""
    stdout = (stdout_bytes or b"").decode("utf-8", errors="replace")[:65536]
    stderr = (stderr_bytes or b"").decode("utf-8", errors="replace")[:65536]
    return {
        "command": exec_command,
        "exit_code": exit_code,
        "timed_out": exit_code == 124,
        "stdout": stdout,
        "stderr": stderr,
    }


@app.get("/v1/sandboxes/{session_id}/files", dependencies=[Depends(require_token)])
def list_sandbox_files(session_id: str) -> dict:
    sid = validate_uuid(session_id, "session_id")
    container = get_sandbox_container(sid)
    if container is None:
        raise HTTPException(status_code=404, detail="sandbox not found")
    ws, _, qvid = workspace_for_container(container)
    manifest = load_question_manifest(qvid)
    mark_activity(sid)
    return {"root": "/workspace", "entries": build_workspace_tree(ws, manifest)}


@app.get("/v1/sandboxes/{session_id}/file", dependencies=[Depends(require_token)])
def read_sandbox_file(session_id: str, path: str) -> dict:
    sid = validate_uuid(session_id, "session_id")
    container = get_sandbox_container(sid)
    if container is None:
        raise HTTPException(status_code=404, detail="sandbox not found")
    ws, _, qvid = workspace_for_container(container)
    manifest = load_question_manifest(qvid)
    target, rel = workspace_target(ws, path)
    content = read_workspace_text(target)
    mark_activity(sid)
    return {
        "path": rel,
        "content": content,
        "readOnly": workspace_file_read_only(manifest, rel),
        "size": target.stat().st_size,
    }


@app.put("/v1/sandboxes/{session_id}/file", dependencies=[Depends(require_token)])
def write_sandbox_file(session_id: str, payload: WorkspaceFileWriteRequest) -> dict:
    sid = validate_uuid(session_id, "session_id")
    container = get_sandbox_container(sid)
    if container is None:
        raise HTTPException(status_code=404, detail="sandbox not found")
    ws, _, qvid = workspace_for_container(container)
    manifest = load_question_manifest(qvid)
    target, rel = workspace_target(ws, payload.path)
    size = write_workspace_text(target, manifest, rel, payload.content)
    mark_activity(sid)
    return {
        "ok": True,
        "path": rel,
        "readOnly": workspace_file_read_only(manifest, rel),
        "size": size,
    }


@app.post("/v1/sandboxes/{session_id}/run", dependencies=[Depends(require_token)])
def run_sandbox_preview(session_id: str, payload: SandboxRunRequest | None = None) -> dict:
    sid = validate_uuid(session_id, "session_id")
    container = get_sandbox_container(sid)
    if container is None:
        raise HTTPException(status_code=404, detail="sandbox not found")
    ws, _, qvid = workspace_for_container(container)
    manifest = load_question_manifest(qvid)
    return run_preview_command(container, ws, manifest, payload.sample_id if payload else None)


@app.post("/v1/sandboxes/{session_id}/reset", dependencies=[Depends(require_token)])
def reset_sandbox_workspace(session_id: str) -> dict:
    sid = validate_uuid(session_id, "session_id")
    container = get_sandbox_container(sid)
    if container is None:
        raise HTTPException(status_code=404, detail="sandbox not found")
    ws, _, qvid = workspace_for_container(container)
    reset_workspace_contents(ws, qvid)
    mark_activity(sid)
    return {"ok": True, "root": "/workspace"}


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
        # Freeze the only writer, flush dirty pages, then derive both the
        # manifest and the archive from that single paused window.  A previous
        # version hashed files before pausing, so the manifest could describe a
        # different state than the archive.  Snapshotting is serialized because
        # pause/unpause is container-global state.
        with SNAPSHOT_LOCK:
            manifest = capture_snapshot_window(container, ws, tmp_path)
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
    except InvalidSnapshotError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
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


@app.post("/v1/sandboxes/{session_id}/disconnect", dependencies=[Depends(require_token)])
async def disconnect_sandbox(session_id: str, payload: DisconnectRequest | None = None) -> dict:
    """Close active proxied WebSockets for a sandbox (optionally one AuthSession)."""
    sid = validate_uuid(session_id, "session_id")
    auth_jti = ((payload.auth_jti if payload is not None else None) or "").strip() or None
    closed = await WS_REGISTRY.disconnect(sid, auth_jti)
    return {"closed": closed}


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
        "x-auth-session-jti",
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


async def reject_unexpected_origin(websocket: WebSocket) -> bool:
    origin = (websocket.headers.get("origin") or "").strip().rstrip("/")
    if origin not in ALLOWED_ORIGINS:
        await websocket.close(code=1008)
        return True
    return False


@app.websocket("/terminal/{session_id}/ws")
async def terminal_ws(websocket: WebSocket, session_id: str):
    if await reject_unexpected_origin(websocket):
        return
    try:
        sid = validate_uuid(session_id, "session_id")
    except HTTPException:
        await websocket.close(code=1011)
        return
    auth_jti = (websocket.headers.get("x-auth-session-jti") or "").strip()
    if not auth_jti:
        await websocket.close(code=1008)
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
    WS_REGISTRY.register(sid, auth_jti, websocket)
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
    finally:
        WS_REGISTRY.unregister(sid, auth_jti, websocket)


def _run_grade_container(
    *,
    name: str,
    snapshot: Path,
    lab: Path,
    max_score: int,
    params_seed: str,
    image: str,
    expected_digest: str = "",
    extra_env: dict[str, str] | None = None,
    kind: str = "grade",
) -> dict:
    image_ref = safe_image_ref(image, TERMINAL_IMAGE, "toolchain image")
    expected_digest = normalize_image_digest(expected_digest.strip())
    if expected_digest and not IMAGE_DIGEST_RE.fullmatch(expected_digest):
        raise HTTPException(status_code=400, detail="invalid expected image digest")
    try:
        old = client.containers.get(name)
        old.remove(force=True)
    except NotFound:
        pass
    environment = {
        "SNAPSHOT_PATH": "/input/snapshot.tar.zst",
        "LAB_PATH": "/root/lab",
        "MAX_SCORE": str(max_score),
        "HOME": "/work",
        "PARAMS_SEED": params_seed or "",
        "GRADER_DROP_PRIVS": "1",
        "GRADER_STUDENT_UID": "1000",
        "GRADER_STUDENT_GID": "1000",
    }
    if extra_env:
        environment.update({str(key): str(value) for key, value in extra_env.items()})
    container = client.containers.create(
        image_ref,
        command=["python3", "/opt/ospilot/grade.py"],
        name=name,
        # The grader process itself needs to read the private question assets.
        # It drops privileges to the fixed student UID for every build/run
        # operation, so submitted code never executes with grader privileges.
        user="0:0",
        working_dir="/work",
        environment=environment,
        volumes={
            str(snapshot): {"bind": "/input/snapshot.tar.zst", "mode": "ro"},
            # /root is 0700 in the toolchain image and not writable by the
            # student UID. Mounting the whole package there keeps private/
            # unreadable to student processes while the root grader can read it.
            str(lab): {"bind": "/root/lab", "mode": "ro"},
        },
        tmpfs={"/tmp": "rw,noexec,nosuid,size=64m,mode=1777", "/work": "rw,exec,nosuid,size=512m,mode=1777"},
        network_mode="none",
        read_only=True,
        cap_drop=["ALL"],
        # Needed to switch the build/validation subprocesses to the
        # unprivileged student account and to hand the extraction directory to
        # that UID before tar runs.  The grader keeps no other capability.
        cap_add=["SETUID", "SETGID", "CHOWN"],
        security_opt=["no-new-privileges:true"],
        pids_limit=64,
        mem_limit=GRADER_MEMORY,
        memswap_limit=GRADER_MEMORY,
        ulimits=FSIZE_ULIMITS,
        nano_cpus=int(GRADER_CPUS * 1_000_000_000),
        labels={"ospilot.run_id": name, "ospilot.kind": kind},
    )
    image_digest = ""
    try:
        image_digest = normalize_image_digest(str(container.image.id or ""))
    except Exception:
        image_digest = ""
    # The grader itself lives inside the toolchain image, so a regrade after a
    # deliberate toolchain upgrade is expected to run a different image.  A
    # mismatch is therefore recorded as provenance instead of refusing to
    # grade, which would deadlock every pending regrade after one rebuild.
    digest_mismatch = bool(expected_digest) and image_digest != expected_digest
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
        if isinstance(parsed, dict):
            parsed["image_digest"] = image_digest
            if digest_mismatch:
                parsed["image_digest_mismatch"] = True
        return {
            "exit_code": exit_code,
            "timed_out": timed_out,
            "stdout": stdout,
            "stderr": stderr,
            "result": parsed,
            "image_digest": image_digest,
            "expected_image_digest": expected_digest,
            "image_digest_mismatch": digest_mismatch,
        }
    finally:
        try:
            container.remove(force=True)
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
    return _run_grade_container(
        name=f"ospilot-grade-{run_id}",
        snapshot=snapshot,
        lab=lab,
        max_score=payload.max_score,
        params_seed=payload.params_seed,
        image=payload.toolchain_image,
        expected_digest=payload.expected_image_digest,
        extra_env={
            "RUN_ID": run_id,
            "ASSIGNMENT_QUESTION_ID": payload.assignment_question_id,
            "ASSIGNMENT_QUESTION_VERSION_ID": payload.assignment_question_version_id,
            "QUESTION_VERSION_ID": payload.question_version_id,
            "RUBRIC_VERSION": payload.rubric_version,
        },
        kind="grade",
    )


def _safe_package_path(base: Path, relative: str) -> Path:
    if not relative or relative.startswith("/") or "\\" in relative or ".." in Path(relative).parts:
        raise HTTPException(status_code=400, detail="invalid golden reference path")
    root = base.resolve()
    path = (root / relative).resolve()
    try:
        path.relative_to(root)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="golden reference escapes package") from exc
    if not path.is_file():
        raise HTTPException(status_code=404, detail=f"golden reference file missing: {relative}")
    return path


def _cleanup_stale_golden_dirs() -> None:
    """Remove temporary golden workspaces left behind by a crashed process."""
    if not GOLDEN_TMP_ROOT.is_dir():
        return
    cutoff = time.time() - GOLDEN_TMP_TTL_SECONDS
    for path in GOLDEN_TMP_ROOT.glob("ospilot-golden-*"):
        try:
            if path.is_dir() and path.stat().st_mtime < cutoff:
                shutil.rmtree(path, ignore_errors=True)
        except OSError:
            pass


def _build_golden_snapshot(lab: Path) -> tuple[Path, Path]:
    manifest_path = lab / "question.yaml"
    if not manifest_path.is_file():
        raise HTTPException(status_code=404, detail="question package is missing")
    try:
        manifest = yaml.safe_load(manifest_path.read_text(encoding="utf-8"))
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"question.yaml is invalid: {exc}") from exc
    public = lab / "public"
    private = lab / "private"
    if not public.is_dir():
        raise HTTPException(status_code=400, detail="question public directory is missing")
    _cleanup_stale_golden_dirs()
    GOLDEN_TMP_ROOT.mkdir(parents=True, exist_ok=True, mode=0o700)
    os.chmod(GOLDEN_TMP_ROOT, 0o700)
    tmp = Path(tempfile.mkdtemp(prefix="ospilot-golden-", dir=str(GOLDEN_TMP_ROOT)))
    ws = tmp / "workspace"
    try:
        shutil.copytree(public, ws)
        reference = manifest.get("reference") if isinstance(manifest, dict) else None
        if reference is not None:
            entries = reference if isinstance(reference, list) else [reference]
            for entry in entries:
                if not isinstance(entry, dict) or not entry.get("source"):
                    raise HTTPException(status_code=400, detail="invalid golden reference")
                source = _safe_package_path(private, str(entry["source"]))
                target = str(entry.get("target", "main.c"))
                if target.startswith("/") or "\\" in target or ".." in Path(target).parts:
                    raise HTTPException(status_code=400, detail="invalid golden reference target")
                destination = ws / target
                destination.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(source, destination)
        else:
            ref_dir = private / "reference"
            if not ref_dir.is_dir():
                raise HTTPException(status_code=400, detail="golden reference solution is not configured")
            files = sorted(p for p in ref_dir.rglob("*") if p.is_file())
            if not files:
                raise HTTPException(status_code=400, detail="golden reference solution is missing")
            if any(p.name == "main.c" for p in files):
                for source in files:
                    destination = ws / source.relative_to(ref_dir)
                    destination.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(source, destination)
            elif len(files) == 1 and files[0].suffix in {".c", ".h"}:
                shutil.copy2(files[0], ws / "main.c")
            else:
                for source in files:
                    destination = ws / source.relative_to(ref_dir)
                    destination.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(source, destination)
        snapshot = tmp / "snapshot.tar.zst"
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
                str(snapshot),
                "-C",
                str(ws),
                ".",
            ],
            capture_output=True,
            timeout=120,
        )
        if result.returncode != 0:
            raise HTTPException(
                status_code=500,
                detail=f"golden snapshot failed: {result.stderr.decode(errors='replace')[:300]}",
            )
        return tmp, snapshot
    except Exception:
        shutil.rmtree(tmp, ignore_errors=True)
        raise


@app.post("/v1/golden-runs", dependencies=[Depends(require_token)])
def golden_run(payload: GoldenRequest) -> dict:
    qvid = validate_uuid(payload.question_version_id, "question_version_id")
    lab = LABS_ROOT / qvid
    if not lab.exists():
        raise HTTPException(status_code=404, detail="question package not found")
    manifest = yaml.safe_load((lab / "question.yaml").read_text(encoding="utf-8"))
    max_score = int(manifest.get("max_score", 0))
    if max_score <= 0:
        raise HTTPException(status_code=400, detail="invalid question max_score")
    tmp_dir, snapshot = _build_golden_snapshot(lab)
    golden_id = f"golden-{uuid.uuid4().hex}"
    try:
        return _run_grade_container(
            name=f"ospilot-golden-{uuid.uuid4().hex}",
            snapshot=snapshot,
            lab=lab,
            max_score=max_score,
            params_seed=payload.params_seed or "golden",
            image=payload.toolchain_image,
            extra_env={
                "RUN_ID": golden_id,
                "QUESTION_VERSION_ID": qvid,
                "RUBRIC_VERSION": str(manifest.get("rubric_version", "r1")),
                "ASSIGNMENT_QUESTION_ID": "",
                "ASSIGNMENT_QUESTION_VERSION_ID": "",
            },
            kind="golden",
        )
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)


@app.api_route("/ide/{session_id}/", methods=["GET", "HEAD", "POST", "PUT", "PATCH", "DELETE"])
@app.api_route("/ide/{session_id}/{path:path}", methods=["GET", "HEAD", "POST", "PUT", "PATCH", "DELETE"])
async def ide_http(session_id: str, request: Request, path: str = ""):
    sid = validate_uuid(session_id, "session_id")
    mark_activity(sid)
    container = get_sandbox_container(sid)
    if container is None:
        raise HTTPException(status_code=503, detail="IDE unavailable")
    host_ip, host_port = ide_bind(container)
    prefix = f"/ide/{sid}"
    raw_path = request.url.path
    upstream_path = raw_path[len(prefix):] if raw_path.startswith(prefix) else raw_path
    if not upstream_path:
        upstream_path = "/"
    target = f"http://{host_ip}:{host_port}{upstream_path}"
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
        "accept-encoding",
        # The IDE upstream runs with --auth none; forwarding the browser's
        # session cookie or bearer token would hand credentials to the
        # code-server process.  The terminal proxy strips them as well.
        "cookie",
        "authorization",
        "x-auth-session-jti",
    }
    for key, value in request.headers.items():
        if key.lower() not in skip:
            headers[key] = value
    headers["X-Forwarded-Prefix"] = prefix
    headers["X-Forwarded-Host"] = request.headers.get("host", "")
    headers["X-Forwarded-Proto"] = request.headers.get("x-forwarded-proto", "http")
    try:
        async with httpx.AsyncClient(timeout=30.0, follow_redirects=False) as client:
            resp = await client.request(
                request.method,
                target,
                headers=headers,
                content=await request.body(),
            )
    except httpx.HTTPError as exc:
        raise HTTPException(status_code=502, detail=f"IDE upstream error: {exc}") from exc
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
    }
    for key, value in resp.headers.items():
        if key.lower() not in response_skip:
            response_headers[key] = value
    location = resp.headers.get("location")
    if location and location.startswith("/") and not location.startswith(prefix):
        response_headers = {key: value for key, value in response_headers.items() if key.lower() != "location"}
        response_headers["location"] = prefix + location
    return Response(content=resp.content, status_code=resp.status_code, headers=response_headers)


@app.websocket("/ide/{session_id}/")
@app.websocket("/ide/{session_id}/{path:path}")
async def ide_ws(websocket: WebSocket, session_id: str, path: str = ""):
    if await reject_unexpected_origin(websocket):
        return
    try:
        sid = validate_uuid(session_id, "session_id")
    except HTTPException:
        await websocket.close(code=1011)
        return
    auth_jti = (websocket.headers.get("x-auth-session-jti") or "").strip()
    if not auth_jti:
        await websocket.close(code=1008)
        return
    mark_activity(sid)
    container = get_sandbox_container(sid)
    if container is None:
        await websocket.close(code=1011)
        return
    try:
        host_ip, host_port = ide_bind(container)
    except HTTPException:
        await websocket.close(code=1011)
        return
    prefix = f"/ide/{sid}"
    upstream_path = websocket.url.path
    if upstream_path.startswith(prefix):
        upstream_path = upstream_path[len(prefix):]
    if not upstream_path:
        upstream_path = "/"
    requested = [part.strip() for part in websocket.headers.get("sec-websocket-protocol", "").split(",") if part.strip()]
    target = f"ws://{host_ip}:{host_port}{upstream_path}"
    if websocket.url.query:
        target += "?" + websocket.url.query
    WS_REGISTRY.register(sid, auth_jti, websocket)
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
    finally:
        WS_REGISTRY.unregister(sid, auth_jti, websocket)
