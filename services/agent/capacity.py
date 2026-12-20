"""Pure capacity payload construction for the sandbox agent."""
from __future__ import annotations

from typing import Any, Iterable

ACTIVE_CONTAINER_STATES = {"running", "paused", "restarting"}


def build_capacity_payload(
    *,
    node_id: str,
    capacity: int,
    containers: Iterable[Any],
    ide_quota: int,
    heartbeat: int,
) -> dict:
    active = 0
    ide_active = 0
    for container in containers:
        if getattr(container, "status", None) not in ACTIVE_CONTAINER_STATES:
            continue
        active += 1
        labels = getattr(container, "labels", None) or {}
        if labels.get("ospilot.mode") == "ide":
            ide_active += 1
    return {
        "node": node_id,
        "capacity": int(capacity),
        "active": active,
        "ideQuota": int(ide_quota),
        "ideActive": ide_active,
        "heartbeat": int(heartbeat),
    }
