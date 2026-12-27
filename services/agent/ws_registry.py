"""Registry of active proxied terminal/IDE WebSockets.

The control plane revokes an AuthSession by ``jti``.  Nginx only runs
``auth_request`` for new HTTP/WebSocket handshakes, so an already upgraded
socket must be closed explicitly.  Connections are registered under
``(sandbox_session_id, auth_session_jti)`` and the control plane calls the
agent's disconnect endpoint with the revoked jti.
"""
from __future__ import annotations

from typing import Any


class WebSocketRegistry:
    def __init__(self) -> None:
        self._connections: dict[tuple[str, str], set[Any]] = {}

    def register(self, session_id: str, auth_jti: str, websocket: Any) -> None:
        self._connections.setdefault((session_id, auth_jti), set()).add(websocket)

    def unregister(self, session_id: str, auth_jti: str, websocket: Any) -> None:
        key = (session_id, auth_jti)
        connections = self._connections.get(key)
        if not connections:
            return
        connections.discard(websocket)
        if not connections:
            self._connections.pop(key, None)

    async def disconnect(self, session_id: str, auth_jti: str | None = None) -> int:
        keys = [
            key
            for key in self._connections
            if key[0] == session_id and (auth_jti is None or key[1] == auth_jti)
        ]
        targets: list[Any] = []
        for key in keys:
            targets.extend(self._connections.pop(key, set()))
        closed = 0
        for websocket in targets:
            try:
                await websocket.close(code=1008)
                closed += 1
            except Exception:
                # The socket may already be closed or mid-disconnect.
                pass
        return closed

    def count(self) -> int:
        return sum(len(connections) for connections in self._connections.values())
