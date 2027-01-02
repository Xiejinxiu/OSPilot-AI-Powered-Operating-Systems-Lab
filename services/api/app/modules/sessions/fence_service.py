"""Session termination command used by M12 node fencing."""

from __future__ import annotations

from datetime import datetime

from sqlalchemy.orm import Session

from ...infrastructure.agent_client import stop_sandbox
from ...models import LabSession, SandboxInstance
from .constants import ACTIVE_SESSION_STATES
from .rules import clear_terminal_ticket


def terminate_sessions_for_node_fence(
    db: Session, node_id: str, now: datetime
) -> tuple[int, int]:
    """Terminate sessions and stop sandbox records for a fenced node.

    Called by M12 while it holds the NodeFence lock and owns the transaction.
    Agent stops are best-effort and use the existing synchronous behavior:
    failures are swallowed so the session is still marked terminated. Nothing
    is committed here; this module intentionally does not import the session
    service or node scheduler.
    """

    sessions = (
        db.query(LabSession)
        .filter(LabSession.node_id == node_id, LabSession.status.in_(ACTIVE_SESSION_STATES))
        .all()
    )
    terminated = 0
    stopped = 0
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
        .filter(
            SandboxInstance.node_id == node_id,
            SandboxInstance.status.in_(("creating", "running", "stopped")),
        )
        .all()
    )
    for instance in instances:
        instance.status = "stopped"
        instance.updated_at = now
    return terminated, stopped
