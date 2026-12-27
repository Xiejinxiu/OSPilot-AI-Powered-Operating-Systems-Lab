"""Shared helpers for the M01 PostgreSQL concurrency tests."""
from __future__ import annotations

import os
import threading
import time
from typing import Callable

from sqlalchemy import text

GATE_HEADER = "X-PG-Test-Commit-Gate"
COMMIT_GATES: dict[str, "CommitGate"] = {}


class CommitGate:
    """Parks one request thread immediately before its real COMMIT."""

    def __init__(self, name: str):
        self.name = name
        self.reached = threading.Event()
        self.release = threading.Event()
        self._parked = False
        self._lock = threading.Lock()

    def park(self) -> None:
        with self._lock:
            if self._parked:
                return
            self._parked = True
        self.reached.set()
        if not self.release.wait(timeout=30):
            raise TimeoutError(f"test commit gate {self.name} was never released")

    def wait_reached(self, timeout: float = 15.0) -> None:
        if not self.reached.wait(timeout):
            raise AssertionError(f"test commit gate {self.name} was not reached")


class ThreadTracker:
    """Owns worker threads so teardown can always release and join them."""

    def __init__(self) -> None:
        self._threads: list[threading.Thread] = []

    def spawn(self, fn: Callable[[], object], name: str = "pg-worker") -> threading.Thread:
        holder: dict[str, object] = {}

        def runner() -> None:
            try:
                holder["result"] = fn()
            except BaseException as exc:  # re-raised by join_thread()
                holder["exc"] = exc

        thread = threading.Thread(target=runner, name=name, daemon=True)
        thread.holder = holder  # type: ignore[attr-defined]
        self._threads.append(thread)
        thread.start()
        return thread

    @property
    def threads(self) -> list[threading.Thread]:
        return list(self._threads)


def join_thread(thread: threading.Thread, timeout: float = 20.0):
    thread.join(timeout)
    if thread.is_alive():
        raise AssertionError(f"worker thread {thread.name} did not finish within {timeout}s")
    holder = thread.holder  # type: ignore[attr-defined]
    if "exc" in holder:
        exc = holder["exc"]
        if isinstance(exc, BaseException):
            raise exc
    return holder.get("result")


def wait_for_lock_wait(engine, timeout: float = 15.0):
    """Confirm at least one other session is waiting on a PostgreSQL lock.

    Uses both ``pg_stat_activity`` (which session is blocked) and ``pg_locks``
    (an ungranted lock exists).  Polling only observes the condition; it never
    decides ordering -- ordering is controlled by CommitGate/Barrier.
    """

    deadline = time.monotonic() + timeout
    last = None
    while time.monotonic() < deadline:
        with engine.connect() as conn:
            waiting = (
                conn.execute(
                    text(
                        "SELECT pid, state, wait_event_type, wait_event, query "
                        "FROM pg_stat_activity "
                        "WHERE datname = current_database() "
                        "AND pid <> pg_backend_pid() "
                        "AND wait_event_type = 'Lock'"
                    )
                )
                .mappings()
                .all()
            )
            ungranted = (
                conn.execute(
                    text(
                        "SELECT count(*) FROM pg_locks l "
                        "JOIN pg_stat_activity a ON a.pid = l.pid "
                        "WHERE NOT l.granted "
                        "AND a.datname = current_database() "
                        "AND l.pid <> pg_backend_pid()"
                    )
                ).scalar_one()
            )
        last = (waiting, ungranted)
        if waiting and ungranted:
            if os.environ.get("PG_TEST_DEBUG") == "1":
                print("PG lock wait:", [dict(row) for row in waiting], "ungranted:", ungranted)
            return waiting, ungranted
        time.sleep(0.02)
    raise AssertionError(
        f"no PostgreSQL lock wait observed within {timeout}s; last observation: {last!r}"
    )


def require_or_skip(reason: str, *, pytest_module) -> None:
    if os.environ.get("REQUIRE_POSTGRES_TESTS") == "1":
        pytest_module.fail(reason)
    pytest_module.skip(reason)
