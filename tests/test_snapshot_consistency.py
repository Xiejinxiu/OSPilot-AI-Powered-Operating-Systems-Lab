import importlib.util
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[1]


def load_snapshot():
    spec = importlib.util.spec_from_file_location("ospilot_snapshot", ROOT / "services" / "agent" / "snapshot.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class FakeContainer:
    def __init__(self):
        self.paused = False
        self.events = []

    def pause(self):
        self.paused = True
        self.events.append("pause")

    def unpause(self):
        self.paused = False
        self.events.append("unpause")


def test_manifest_and_archive_are_derived_while_paused(tmp_path, monkeypatch):
    snapshot = load_snapshot()
    ws = tmp_path / "ws"
    ws.mkdir()
    (ws / "a.txt").write_text("hello", encoding="utf-8")
    container = FakeContainer()
    events = []

    def fake_sync():
        events.append(("sync", container.paused))

    original_manifest = snapshot.workspace_manifest

    def recording_manifest(path):
        events.append(("manifest", container.paused))
        return original_manifest(path)

    def fake_tar(*args, **kwargs):
        events.append(("tar", container.paused))
        return SimpleNamespace(returncode=0, stderr=b"")

    monkeypatch.setattr(snapshot.os, "sync", fake_sync, raising=False)
    monkeypatch.setattr(snapshot, "workspace_manifest", recording_manifest)
    monkeypatch.setattr(snapshot.subprocess, "run", fake_tar)

    manifest = snapshot.capture_snapshot_window(container, ws, tmp_path / "snapshot.tar.zst")

    assert events == [("sync", True), ("manifest", True), ("tar", True)]
    assert container.paused is False
    assert [item["path"] for item in manifest] == ["a.txt"]


def test_tar_failure_still_unpauses(tmp_path, monkeypatch):
    snapshot = load_snapshot()
    ws = tmp_path / "ws"
    ws.mkdir()
    container = FakeContainer()
    monkeypatch.setattr(snapshot.os, "sync", lambda: None, raising=False)
    monkeypatch.setattr(
        snapshot.subprocess,
        "run",
        lambda *args, **kwargs: SimpleNamespace(returncode=1, stderr=b"boom"),
    )
    with pytest.raises(snapshot.SnapshotArchiveError, match="boom"):
        snapshot.capture_snapshot_window(container, ws, tmp_path / "snapshot.tar.zst")
    assert container.paused is False
