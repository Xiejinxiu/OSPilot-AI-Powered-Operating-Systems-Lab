"""Read models and helpers for platform administration."""

from typing import Any

from fastapi import HTTPException
from sqlalchemy import func
from sqlalchemy.orm import Session

from ...config import get_settings
from ...infrastructure.agent_client import agent_health, node_capacity
from ...models import (
    EnvironmentProfile,
    LabSession,
    NodeFence,
    PlatformSetting,
    Role,
    User,
    UserRole,
)
from ...security import user_roles
from ...shared.time import iso
from ..sessions.constants import LIVE_SESSION_STATES

settings = get_settings()


def _role_codes(db: Session) -> set[str]:
    return {row[0] for row in db.query(Role.code).all()}


def lock_admin_role(db: Session) -> Role | None:
    """Serialize every transaction that can change the active-admin set."""
    return db.query(Role).filter(Role.code == "admin").with_for_update().first()


def _admin_user_view(db: Session, user: User) -> dict:
    return {
        "id": str(user.id),
        "username": user.username,
        "displayName": user.display_name,
        "isActive": user.is_active,
        "mustChangePassword": user.must_change_password,
        "roles": sorted(user_roles(db, user.id)),
        "createdAt": iso(user.created_at),
        "updatedAt": iso(user.updated_at),
    }


def _active_admin_count(db: Session) -> int:
    admin_role = db.query(Role).filter(Role.code == "admin").first()
    if admin_role is None:
        return 0
    return int(
        db.query(func.count(User.id))
        .join(UserRole, UserRole.user_id == User.id)
        .filter(UserRole.role_id == admin_role.id, User.is_active.is_(True))
        .scalar()
        or 0
    )


def _replace_user_roles(db: Session, user: User, codes: set[str]) -> None:
    roles = db.query(Role).filter(Role.code.in_(codes)).all()
    role_ids = {role.id for role in roles}
    if len(role_ids) != len(codes):
        raise HTTPException(status_code=400, detail="unknown role")
    existing = db.query(UserRole).filter(UserRole.user_id == user.id).all()
    existing_ids = {row.role_id for row in existing}
    for row in existing:
        if row.role_id not in role_ids:
            db.delete(row)
    for role_id in role_ids - existing_ids:
        db.add(UserRole(user_id=user.id, role_id=role_id))
    # Sessions run with autoflush disabled.  Flush here so callers that build
    # the response or audit diff immediately after a role update see the new
    # relation instead of the pre-update snapshot.
    db.flush()


def _env_profile_view(profile: EnvironmentProfile) -> dict:
    return {
        "id": str(profile.id),
        "code": profile.code,
        "version": profile.version,
        "name": profile.name,
        "description": profile.description or "",
        "terminalImage": profile.terminal_image,
        "ideImage": profile.ide_image,
        "toolchainImage": profile.toolchain_image,
        "status": profile.status,
        "createdAt": iso(profile.created_at),
        "updatedAt": iso(profile.updated_at),
    }


def _platform_settings_view(db: Session) -> dict[str, Any]:
    return {
        row.key: row.value
        for row in db.query(PlatformSetting).order_by(PlatformSetting.key.asc()).all()
    }


def _configured_node_ids() -> list[str]:
    return ["A", "B"] if settings.agent_url_b else ["A"]


def _node_health_view(db: Session, node_id: str) -> dict:
    fence = db.get(NodeFence, node_id)
    healthy = agent_health(node_id)
    capacity: dict | None = None
    error: str | None = None
    if healthy:
        try:
            capacity = node_capacity(node_id)
        except HTTPException as exc:
            error = str(exc.detail)
        except Exception as exc:  # a single unhealthy node must not break the console
            error = str(exc)[:300]
    else:
        error = "agent unavailable"
    sessions = int(
        db.query(func.count(LabSession.id))
        .filter(
            LabSession.node_id == node_id,
            LabSession.status.in_(LIVE_SESSION_STATES),
        )
        .scalar()
        or 0
    )
    ide_sessions = int(
        db.query(func.count(LabSession.id))
        .filter(
            LabSession.node_id == node_id,
            LabSession.status.in_(LIVE_SESSION_STATES),
            LabSession.mode == "ide",
        )
        .scalar()
        or 0
    )
    return {
        "nodeId": node_id,
        "healthy": bool(healthy),
        "fenced": bool(fence and fence.fenced),
        "fenceReason": fence.reason if fence else None,
        "sessions": sessions,
        "ideSessions": ide_sessions,
        "capacity": capacity,
        "error": error,
    }
