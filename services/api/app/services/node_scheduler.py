"""Workspace node selection, capacity reservations and node fencing."""

import threading
import time

from fastapi import HTTPException
from sqlalchemy import func, text
from sqlalchemy.orm import Session

from ..config import get_settings
from ..infrastructure.agent_client import agent_health, stop_sandbox
from ..models import (
    GradeRun,
    LabSession,
    NodeFence,
    SandboxInstance,
    User,
)
from ..modules.sessions.constants import ACTIVE_SESSION_STATES, LIVE_SESSION_STATES
from ..modules.sessions.rules import clear_terminal_ticket
from ..shared.audit import audit
from ..shared.time import now_utc

settings = get_settings()


_NODE_HEALTH_CACHE: dict[str, tuple[float, bool]] = {}


_NODE_RESERVATION_LOCK = threading.Lock()


_NODE_RESERVATIONS = {"A": 0, "B": 0}


_NODE_IDE_RESERVATIONS = {"A": 0, "B": 0}


def node_healthy(node_id: str) -> bool:
    now = time.monotonic()
    cached = _NODE_HEALTH_CACHE.get(node_id)
    if cached and now - cached[0] < settings.node_health_ttl_seconds:
        return cached[1]
    ok = agent_health(node_id)
    _NODE_HEALTH_CACHE[node_id] = (now, ok)
    return ok


def lock_node_fence(db: Session, node_id: str) -> NodeFence:
    """Ensure a node fence row exists and lock it for this transaction.

    The INSERT ... ON CONFLICT makes first use race-free; the following
    SELECT ... FOR UPDATE is the single serialization point shared by fence,
    claim and Worker final-commit transactions.  Callers must keep the
    surrounding transaction open until their state change commits.
    """
    db.execute(
        text(
            "INSERT INTO node_fences (node_id, fenced, generation) "
            "VALUES (:node_id, false, 0) ON CONFLICT (node_id) DO NOTHING"
        ),
        {"node_id": node_id},
    )
    return (
        db.query(NodeFence)
        .filter(NodeFence.node_id == node_id)
        .populate_existing()
        .with_for_update()
        .one()
    )


def choose_workspace_node(db: Session, mode: str) -> str:
    nodes = ["A"]
    if settings.agent_url_b:
        nodes.append("B")
    fenced = {
        row[0]
        for row in db.query(NodeFence.node_id).filter(NodeFence.fenced.is_(True)).all()
    }
    nodes = [node for node in nodes if node not in fenced]
    active = {
        node: int(
            db.query(func.count(LabSession.id))
            .filter(LabSession.node_id == node, LabSession.status.in_(LIVE_SESSION_STATES))
            .scalar()
            or 0
        )
        + int(_NODE_RESERVATIONS.get(node, 0))
        for node in nodes
    }
    capacity = max(1, settings.node_session_capacity)
    if len(nodes) == 1:
        if not node_healthy("A"):
            raise HTTPException(status_code=503, detail="agent unavailable")
        if active["A"] >= capacity:
            raise HTTPException(status_code=409, detail="node capacity full")
        return "A"
    healthy = [node for node in nodes if node_healthy(node)]
    if not healthy:
        raise HTTPException(status_code=503, detail="no agent available")
    available = [node for node in healthy if active[node] < capacity]
    if not available:
        raise HTTPException(status_code=409, detail="node capacity full")
    if mode == "ide":
        ide_active = {
            node: int(
                db.query(func.count(LabSession.id))
                .filter(
                    LabSession.node_id == node,
                    LabSession.status.in_(LIVE_SESSION_STATES),
                    LabSession.mode == "ide",
                )
                .scalar()
                or 0
            )
            + int(_NODE_IDE_RESERVATIONS.get(node, 0))
            for node in nodes
        }
        available = [node for node in available if ide_active[node] < max(1, settings.ide_quota)]
        if not available:
            raise HTTPException(status_code=409, detail="IDE_QUOTA_EXHAUSTED")
        return sorted(available, key=lambda node: (ide_active[node], active[node], 0 if node == "B" else 1))[0]
    return sorted(available, key=lambda node: (active[node], 0 if node == "B" else 1))[0]


def reserve_workspace_node(db: Session, mode: str) -> str:
    with _NODE_RESERVATION_LOCK:
        node_id = choose_workspace_node(db, mode)
        _NODE_RESERVATIONS[node_id] = int(_NODE_RESERVATIONS.get(node_id, 0)) + 1
        if mode == "ide":
            _NODE_IDE_RESERVATIONS[node_id] = int(_NODE_IDE_RESERVATIONS.get(node_id, 0)) + 1
        return node_id


def release_workspace_node(node_id: str, mode: str) -> None:
    with _NODE_RESERVATION_LOCK:
        _NODE_RESERVATIONS[node_id] = max(0, int(_NODE_RESERVATIONS.get(node_id, 0)) - 1)
        if mode == "ide":
            _NODE_IDE_RESERVATIONS[node_id] = max(0, int(_NODE_IDE_RESERVATIONS.get(node_id, 0)) - 1)


def set_node_fence(db: Session, node_id: str, fenced: bool, reason: str, user: User) -> dict:
    if node_id not in {"A", "B"}:
        raise HTTPException(status_code=400, detail="invalid node id")
    row = lock_node_fence(db, node_id)
    if fenced:
        # Every successful fence starts a new isolation epoch.  Unfence never
        # resets or decrements it, so pre-fence work can never become valid
        # again after a later unfence.
        row.generation = int(row.generation or 0) + 1
    row.fenced = fenced
    row.reason = reason.strip()[:512]
    row.updated_by = user.id
    row.updated_at = now_utc()
    terminated = 0
    stopped = 0
    cancelled = 0
    if fenced:
        now = now_utc()
        sessions = (
            db.query(LabSession)
            .filter(LabSession.node_id == node_id, LabSession.status.in_(ACTIVE_SESSION_STATES))
            .all()
        )
        for session in sessions:
            try:
                stop_sandbox(str(session.id), node_id=node_id)
                stopped += 1
            except Exception:
                # The node may already be unreachable; the fence state still
                # prevents new work and the session is marked terminated.
                pass
            session.status = "terminated"
            session.updated_at = now
            clear_terminal_ticket(session)
            terminated += 1
        instances = (
            db.query(SandboxInstance)
            .filter(SandboxInstance.node_id == node_id, SandboxInstance.status.in_(("creating", "running", "stopped")))
            .all()
        )
        for instance in instances:
            instance.status = "stopped"
            instance.updated_at = now
        # Every non-terminal run on this node loses its node generation when
        # the fence commits.  Lock rows in a stable order and clear the old
        # lease so queued, preparing and running work are all invalidated, not
        # only queued work.  GradeRun is always locked after NodeFence, the
        # same order used by Worker claim/final commit.
        orphaned = (
            db.query(GradeRun)
            .filter(
                GradeRun.node_id == node_id,
                GradeRun.status.in_(("queued", "preparing", "running")),
            )
            .order_by(GradeRun.id.asc())
            .with_for_update()
            .populate_existing()
            .all()
        )
        for run in orphaned:
            run.status = "cancelled"
            run.error_code = "node_fenced"
            run.finished_at = now
            run.lease_token = None
            run.lease_expires_at = None
            cancelled += 1
    audit(
        db,
        user.id,
        "node.fence" if fenced else "node.unfence",
        "node",
        node_id,
        after={
            "fenced": fenced,
            "generation": int(row.generation or 0),
            "reason": row.reason,
            "terminatedSessions": terminated,
            "stoppedContainers": stopped,
            "cancelledRuns": cancelled,
        },
    )
    db.commit()
    return {
        "nodeId": node_id,
        "fenced": fenced,
        "generation": int(row.generation or 0),
        "terminatedSessions": terminated,
        "cancelledRuns": cancelled,
    }
