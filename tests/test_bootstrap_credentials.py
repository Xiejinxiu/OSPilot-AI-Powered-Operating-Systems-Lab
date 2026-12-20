import json
import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "services" / "api"))

from app.bootstrap_credentials import write_initial_credentials  # noqa: E402


def test_initial_credentials_are_written_to_json_file(tmp_path):
    target = tmp_path / "secret" / "credentials.json"
    credentials = [{"username": "teacher", "password": "temporary-password", "role": "teacher"}]
    write_initial_credentials(target, credentials)
    assert json.loads(target.read_text(encoding="utf-8")) == {"credentials": credentials}


@pytest.mark.skipif(os.name == "nt", reason="POSIX file modes are not meaningful on Windows")
def test_initial_credentials_file_is_root_only(tmp_path):
    target = tmp_path / "credentials.json"
    write_initial_credentials(target, [{"username": "admin", "password": "x", "role": "admin"}])
    assert (target.stat().st_mode & 0o777) == 0o600
