"""Workspace snapshot capture for submissions.

The agent freezes the workspace (pause, sync, manifest, normalised archive) and
returns the content-addressed archive metadata.  The API stores one blob row per
distinct sha256 so identical workspaces share storage.
"""
from fastapi import HTTPException
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from ..infrastructure.agent_client import snapshot_sandbox
from ..models import LabSession, SnapshotBlob


def capture_snapshot(session: LabSession) -> dict:
    """Ask the session's node agent for a consistent snapshot of the workspace."""
    snapshot_payload = snapshot_sandbox(str(session.id), {}, node_id=session.node_id or "A")
    if not snapshot_payload.get("sha256"):
        raise HTTPException(status_code=503, detail="snapshot failed")
    return snapshot_payload


def store_snapshot_blob(db: Session, snapshot_payload: dict) -> SnapshotBlob:
    """Return the blob row for a snapshot, inserting it in the caller's transaction.

    Nothing is committed here: the submission and its grade run are written in
    the same transaction as the blob.
    """
    sha = snapshot_payload["sha256"]
    blob = db.query(SnapshotBlob).filter(SnapshotBlob.sha256 == sha).first()
    if blob is None:
        # Multiple students can submit byte-identical workspaces at the same
        # moment. Content-addressed blobs are shared, so insert idempotently
        # instead of letting a sha256 unique collision abort the submission.
        db.execute(
            pg_insert(SnapshotBlob)
            .values(
                sha256=sha,
                storage_key=snapshot_payload.get("storage_key", ""),
                reliable_key=snapshot_payload.get("reliable_key"),
                size=int(snapshot_payload.get("size", 0)),
                manifest=snapshot_payload.get("manifest", {}),
                reliable_status=snapshot_payload.get("reliable_status", "ok"),
            )
            .on_conflict_do_nothing(index_elements=["sha256"])
        )
        blob = db.query(SnapshotBlob).filter(SnapshotBlob.sha256 == sha).one()
    return blob
