from __future__ import annotations

import json
import os
from pathlib import Path


def write_initial_credentials(path: Path, credentials: list[dict]) -> Path:
    """Write generated bootstrap credentials to a root-only file.

    The caller must not print the credentials themselves. On POSIX the file is
    created (or truncated) with mode 0600; O_NOFOLLOW prevents replacing a
    pre-existing symlink with credential contents.
    """
    if not path.parent.exists():
        path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    flags = os.O_WRONLY | os.O_CREAT | os.O_TRUNC
    if hasattr(os, "O_NOFOLLOW"):
        flags |= os.O_NOFOLLOW
    fd = os.open(str(path), flags, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        json.dump({"credentials": credentials}, handle, ensure_ascii=False, indent=2)
        handle.flush()
        os.fsync(handle.fileno())
    os.chmod(path, 0o600)
    return path
