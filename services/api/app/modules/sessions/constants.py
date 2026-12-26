"""Lab-session lifecycle states."""


TERMINAL_READY_STATES = {"ready", "idle"}


ACTIVE_SESSION_STATES = ("creating", "ready", "idle", "stopped")


LIVE_SESSION_STATES = ("creating", "ready", "idle")


TERMINAL_EVENT_TYPES = {"done", "error"}
