import asyncio
import importlib.util
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def load_registry_module():
    spec = importlib.util.spec_from_file_location(
        "ospilot_ws_registry", ROOT / "services" / "agent" / "ws_registry.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class FakeWebSocket:
    def __init__(self, fail=False):
        self.fail = fail
        self.closed = []

    async def close(self, code=1000):
        self.closed.append(code)
        if self.fail:
            raise RuntimeError("already closed")


def test_registry_closes_only_the_revoked_session_connections():
    WebSocketRegistry = load_registry_module().WebSocketRegistry
    registry = WebSocketRegistry()
    a1, a2 = FakeWebSocket(), FakeWebSocket()
    b = FakeWebSocket()
    other = FakeWebSocket()
    registry.register("session-1", "jti-a", a1)
    registry.register("session-1", "jti-a", a2)
    registry.register("session-1", "jti-b", b)
    registry.register("session-2", "jti-a", other)

    closed = asyncio.run(registry.disconnect("session-1", "jti-a"))
    assert closed == 2
    assert a1.closed == [1008]
    assert a2.closed == [1008]
    assert b.closed == []
    assert other.closed == []
    assert registry.count() == 2

    closed_all = asyncio.run(registry.disconnect("session-1"))
    assert closed_all == 1
    assert b.closed == [1008]
    assert other.closed == []
    assert registry.count() == 1


def test_registry_removes_failed_close_and_unregisters_cleanly():
    WebSocketRegistry = load_registry_module().WebSocketRegistry
    registry = WebSocketRegistry()
    broken = FakeWebSocket(fail=True)
    registry.register("session-1", "jti-a", broken)
    assert asyncio.run(registry.disconnect("session-1", "jti-a")) == 0
    assert registry.count() == 0

    healthy = FakeWebSocket()
    registry.register("session-1", "jti-1", healthy)
    registry.unregister("session-1", "jti-1", healthy)
    assert registry.count() == 0
