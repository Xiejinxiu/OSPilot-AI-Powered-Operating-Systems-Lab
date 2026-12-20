"""Consistent workspace snapshot capture for the sandbox agent."""
from __future__ import annotations

import hashlib
import os
import subprocess
from pathlib import Path
from typing import Any


class SnapshotError(RuntimeError):
    pass


class InvalidSnapshotError(SnapshotError):
    pass


class SnapshotArchiveError(SnapshotError):
    pass


def workspace_manifest(ws: Path) -> list[dict]:
    """Describe the workspace files that will be included in the archive."""
    manifest: list[dict] = []
    for dirpath, dirnames, filenames in os.walk(ws):
        dirnames.sort()
        for filename in sorted(filenames):
            full = Path(dirpath) / filename
            rel = full.relative_to(ws).as_posix()
            if full.is_symlink():
                target = os.readlink(full)
                if os.path.isabs(target) or ".." in Path(target).parts:
                    raise InvalidSnapshotError("invalid symlink in workspace")
            size = full.stat().st_size
            digest = hashlib.sha256()
            with full.open("rb") as handle:
                for chunk in iter(lambda: handle.read(1024 * 1024), b""):
                    digest.update(chunk)
            manifest.append({"path": rel, "size": size, "sha256": digest.hexdigest()})
    return manifest


def capture_snapshot_window(container: Any, ws: Path, tmp_path: Path) -> list[dict]:
    """Freeze the writer, flush, and produce both manifest and archive from it.

    The manifest is deliberately computed after ``pause()`` and ``sync()`` so
    it cannot describe a newer state than the archive.  The caller must
    serialize pause/unpause operations because container pause is global state.
    """
    container.pause()
    try:
        # Pause freezes user-space writers; sync drains dirty page-cache state
        # before hashing/tarring the workspace.
        os.sync()
        manifest = workspace_manifest(ws)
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
            raise SnapshotArchiveError(
                f"tar failed: {result.stderr.decode(errors='replace')[:300]}"
            )
        return manifest
    finally:
        container.unpause()
