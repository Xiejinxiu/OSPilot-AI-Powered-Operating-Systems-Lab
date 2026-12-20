import importlib.util
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]


def load_capacity():
    spec = importlib.util.spec_from_file_location(
        "ospilot_capacity", ROOT / "services" / "agent" / "capacity.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_capacity_counts_active_and_ide_containers():
    capacity = load_capacity()
    containers = [
        SimpleNamespace(status="running", labels={"ospilot.mode": "terminal"}),
        SimpleNamespace(status="paused", labels={"ospilot.mode": "ide"}),
        SimpleNamespace(status="exited", labels={"ospilot.mode": "ide"}),
        SimpleNamespace(status="restarting", labels={"ospilot.mode": "ide"}),
    ]
    payload = capacity.build_capacity_payload(
        node_id="A",
        capacity=30,
        containers=containers,
        ide_quota=4,
        heartbeat=123,
    )
    assert payload == {
        "node": "A",
        "capacity": 30,
        "active": 3,
        "ideQuota": 4,
        "ideActive": 2,
        "heartbeat": 123,
    }
