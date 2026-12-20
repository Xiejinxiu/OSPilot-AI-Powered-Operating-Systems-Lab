"""Environment-profile helpers shared by the API, importer and worker."""
from __future__ import annotations

import re
from typing import Any, Optional

from sqlalchemy.orm import Session

from .models import EnvironmentProfile

IMAGE_REF_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/:@-]{0,511}$")


def validate_image_ref(value: str, label: str = "image") -> str:
    if not isinstance(value, str) or not IMAGE_REF_RE.fullmatch(value.strip()):
        raise ValueError(f"{label} is not a valid container image reference")
    return value.strip()


def profile_snapshot(profile: EnvironmentProfile) -> dict[str, Any]:
    return {
        "id": str(profile.id),
        "code": profile.code,
        "version": profile.version,
        "name": profile.name,
        "description": profile.description or "",
        "terminalImage": profile.terminal_image,
        "ideImage": profile.ide_image,
        "toolchainImage": profile.toolchain_image,
    }


def active_profile_map(db: Session) -> dict[str, EnvironmentProfile]:
    """Return the highest active version of each environment profile code."""
    rows = (
        db.query(EnvironmentProfile)
        .filter(EnvironmentProfile.status == "active")
        .order_by(EnvironmentProfile.code.asc(), EnvironmentProfile.version.asc())
        .all()
    )
    return {row.code: row for row in rows}


def latest_active_profile(db: Session, code: str) -> Optional[EnvironmentProfile]:
    return (
        db.query(EnvironmentProfile)
        .filter(
            EnvironmentProfile.code == code,
            EnvironmentProfile.status == "active",
        )
        .order_by(EnvironmentProfile.version.desc())
        .first()
    )


def resolve_profile_snapshot(db: Session, code: str, snapshot: Any = None) -> Optional[dict[str, Any]]:
    """Return a frozen snapshot when available, else the current active profile."""
    if isinstance(snapshot, dict) and snapshot.get("toolchainImage") and snapshot.get("terminalImage"):
        return snapshot
    profile = latest_active_profile(db, code)
    return profile_snapshot(profile) if profile is not None else None


def selected_image(snapshot: Optional[dict], key: str, fallback: str) -> str:
    if isinstance(snapshot, dict) and isinstance(snapshot.get(key), str) and snapshot[key]:
        return str(snapshot[key])
    return fallback
