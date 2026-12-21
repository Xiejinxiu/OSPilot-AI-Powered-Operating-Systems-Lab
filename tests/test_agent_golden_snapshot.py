import importlib.util
import os
import shutil
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import docker
import pytest

ROOT = Path(__file__).resolve().parents[1]
AGENT_DIR = ROOT / "services" / "agent"

MANIFEST = """\
schema_version: "1.0"
id: golden-path-test
version: 1
title: Golden path test
family: os-algo
category: cpu_scheduling
env_profile: cpp-toolchain
build:
  cmd: ["make"]
  binary: demo
  timeout_s: 30
  student_may_change_makefile: false
artifact:
  include: ["*.c", "*.h"]
  max_mb: 1
max_score: 100
partial_credit: true
gdb_required: false
validations: []
"""


def _load_agent(monkeypatch, tmp_path):
    monkeypatch.setenv("AGENT_TOKEN", "x" * 40)
    monkeypatch.setenv("DATA_ROOT", str(tmp_path / "data"))
    monkeypatch.delenv("GOLDEN_TMP_ROOT", raising=False)
    # The agent creates this client at import time; no daemon is needed for
    # exercising the pure snapshot builder below.
    monkeypatch.setattr(docker, "from_env", lambda: object())

    added = False
    if str(AGENT_DIR) not in sys.path:
        sys.path.append(str(AGENT_DIR))
        added = True
    try:
        spec = importlib.util.spec_from_file_location("ospilot_agent_golden_test", AGENT_DIR / "app.py")
        module = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = module
        spec.loader.exec_module(module)
        return module
    finally:
        if added:
            sys.path.remove(str(AGENT_DIR))


@pytest.fixture
def agent(monkeypatch, tmp_path):
    return _load_agent(monkeypatch, tmp_path)


def _make_lab(root: Path) -> Path:
    lab = root / "lab"
    (lab / "public").mkdir(parents=True)
    (lab / "private" / "reference").mkdir(parents=True)
    (lab / "public" / "main.c").write_text("int main(void) { return 0; }\n", encoding="utf-8")
    (lab / "public" / "Makefile").write_text("all:\n\tgcc -o demo main.c\n", encoding="utf-8")
    (lab / "private" / "reference" / "main.c").write_text("int main(void) { return 0; }\n", encoding="utf-8")
    (lab / "question.yaml").write_text(MANIFEST, encoding="utf-8")
    return lab


def test_golden_snapshot_uses_shared_data_root(agent, monkeypatch, tmp_path):
    data_root = Path(os.environ["DATA_ROOT"]).resolve()
    golden_root = (data_root / "tmp" / "golden").resolve()
    assert agent.GOLDEN_TMP_ROOT.resolve() == golden_root

    # The tar invocation itself is covered by the container E2E; this test is
    # about the bind-visible location of the temporary workspace/archive.
    def fake_tar(cmd, **kwargs):
        output = Path(cmd[cmd.index("-cf") + 1])
        output.write_bytes(b"test-snapshot")
        return SimpleNamespace(returncode=0, stderr=b"")

    monkeypatch.setattr(agent.subprocess, "run", fake_tar)

    lab = _make_lab(data_root / "labs")
    tmp_dir, snapshot = agent._build_golden_snapshot(lab)
    try:
        assert snapshot.is_file()
        assert snapshot.name == "snapshot.tar.zst"
        assert snapshot.parent.name.startswith("ospilot-golden-")
        assert snapshot.resolve().is_relative_to(golden_root)
        assert snapshot.stat().st_size > 0
        # The returned workspace must be on the bind-mounted data root, never
        # in the agent container's private /tmp.
        assert tmp_dir.resolve().is_relative_to(golden_root)
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)


def test_cleanup_stale_golden_dirs_removes_only_expired_workspaces(agent):
    root = agent.GOLDEN_TMP_ROOT
    root.mkdir(parents=True, exist_ok=True)
    stale = root / "ospilot-golden-stale"
    fresh = root / "ospilot-golden-fresh"
    stale.mkdir()
    fresh.mkdir()
    old = time.time() - 7200 - 60
    os.utime(stale, (old, old))
    agent.GOLDEN_TMP_TTL_SECONDS = 7200

    agent._cleanup_stale_golden_dirs()

    assert not stale.exists()
    assert fresh.exists()
