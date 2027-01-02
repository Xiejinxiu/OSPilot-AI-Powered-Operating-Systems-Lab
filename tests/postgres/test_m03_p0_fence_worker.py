"""M03 Phase 2B-1: Fence/Worker generation and final-commit safety tests.

Real PostgreSQL 16 + real Worker claim/process/fence code.  Only Agent HTTP
(worker.grade_run, fence_service.stop_sandbox) is stubbed.  Ordering is
controlled by threading Events, CommitGate and PostgreSQL row locks - never
by sleeping to guess a race.
"""
from __future__ import annotations

import sys
import threading
from datetime import timedelta
from pathlib import Path

import pytest
from sqlalchemy import text

ROOT = Path(__file__).resolve().parents[2]
API_DIR = ROOT / "services" / "api"
PG_DIR = Path(__file__).resolve().parent
for _path in (API_DIR, PG_DIR):
    if str(_path) not in sys.path:
        sys.path.insert(0, str(_path))

import app.models as models  # noqa: E402
import app.modules.sessions.fence_service as fence_service  # noqa: E402
import app.services.node_scheduler as node_scheduler  # noqa: E402
import app.worker as worker  # noqa: E402
from m03_support import (  # noqa: E402
    create_learning_base,
    seed_grade_run,
    utcnow,
    worker_result,
)
from pg_support import join_thread, wait_for_lock_wait  # noqa: E402

pytestmark = pytest.mark.postgres


@pytest.fixture
def env(pg_env):
    """Alias the shared real-PostgreSQL fixture for compact M03 test code."""
    return pg_env


def _patch_worker(monkeypatch, env):
    """Route real Worker sessions to the test PostgreSQL and collect handles."""
    sessions = []

    def factory():
        db = env.Session()
        sessions.append(db)
        return db

    monkeypatch.setattr(worker, "SessionLocal", factory)
    monkeypatch.setattr(worker, "WORKER_NODE", "A")
    monkeypatch.setattr(
        fence_service,
        "stop_sandbox",
        lambda *args, **kwargs: {"status": "stopped"},
    )
    return sessions


def _fence(env, base, fenced: bool, reason: str):
    with env.Session() as db:
        admin = db.get(models.User, base.admin_id)
        return node_scheduler.set_node_fence(db, "A", fenced, reason, admin)


def _results(env, run_id):
    with env.Session() as db:
        return (
            db.query(models.TestResult)
            .filter(models.TestResult.grade_run_id == run_id)
            .all()
        )


def _claim_and_run_blocked(env, monkeypatch, base, *, username: str):
    """Claim a seeded run and start process_run paused inside fake grading."""
    entered = threading.Event()
    release = threading.Event()

    def fake_grade_run(payload, node_id="A"):
        entered.set()
        if not release.wait(timeout=20):
            raise AssertionError("test never released simulated grading")
        return worker_result()

    monkeypatch.setattr(worker, "grade_run", fake_grade_run)
    claimed = worker.claim_run()
    assert claimed is not None
    run_id, token = claimed
    thread = env.spawn(
        lambda: worker.process_run(run_id, token), name="m03-" + username
    )
    assert entered.wait(timeout=15), "worker did not reach simulated grading"
    return run_id, token, thread, release


def test_t01_fence_then_unfence_does_not_revive_old_worker(env, monkeypatch):
    """T-01 fixed expectation: Fence -> Unfence cannot revive pre-fence work."""
    base = create_learning_base(env, username="t01", create_workspace=True)
    seeded = seed_grade_run(env, base)
    _patch_worker(monkeypatch, env)
    run_id, token, thread, release = _claim_and_run_blocked(
        env, monkeypatch, base, username="t01"
    )
    try:
        with env.Session() as db:
            running = db.get(models.GradeRun, seeded.run_id)
            assert running.status == "running"
            assert running.lease_token == token
            assert running.node_generation == 0
            assert db.get(models.NodeFence, "A").generation == 0

        fence_result = _fence(env, base, True, "T-01 fence")
        assert fence_result["fenced"] is True
        assert fence_result["generation"] == 1
        assert fence_result["cancelledRuns"] == 1
        with env.Session() as db:
            after_fence = db.get(models.GradeRun, seeded.run_id)
            assert after_fence.status == "cancelled"
            assert after_fence.error_code == "node_fenced"
            assert after_fence.lease_token is None
            assert after_fence.lease_expires_at is None

        unfence_result = _fence(env, base, False, "T-01 unfence")
        assert unfence_result["fenced"] is False
        assert unfence_result["generation"] == 1, "unfence must not reset generation"
    finally:
        release.set()
        join_thread(thread, timeout=20)

    with env.Session() as db:
        run = db.get(models.GradeRun, seeded.run_id)
        submission = db.get(models.Submission, seeded.submission_id)
        fence = db.get(models.NodeFence, "A")
        assert fence.fenced is False
        assert fence.generation == 1
        assert run.status == "cancelled"
        assert run.error_code == "node_fenced"
        assert run.score is None
        assert run.lease_token is None
        assert submission.current_grade_run_id is None
    assert _results(env, seeded.run_id) == []


def test_t02_fence_before_final_check_cancels_without_results(env, monkeypatch):
    """T-02A fixed expectation: cancelled run has no TestResult/score/current."""
    base = create_learning_base(env, username="t02a", create_workspace=True)
    seeded = seed_grade_run(env, base)
    _patch_worker(monkeypatch, env)
    run_id, token, thread, release = _claim_and_run_blocked(
        env, monkeypatch, base, username="t02a"
    )
    try:
        result = _fence(env, base, True, "T-02A fence-before-final-check")
        assert result["fenced"] is True
        assert result["generation"] == 1
        assert result["cancelledRuns"] == 1
    finally:
        release.set()
        join_thread(thread, timeout=20)

    with env.Session() as db:
        run = db.get(models.GradeRun, seeded.run_id)
        submission = db.get(models.Submission, seeded.submission_id)
        assert run.status == "cancelled"
        assert run.error_code == "node_fenced"
        assert run.score is None
        assert run.by_layer is None
        assert run.finished_at is not None
        assert run.lease_token is None
        assert submission.current_grade_run_id is None
    assert _results(env, seeded.run_id) == []


def test_t02_fence_completes_first_then_worker_cannot_commit(env, monkeypatch):
    """T-02B fixed expectation: Fence finishes first -> Worker cannot submit."""
    base = create_learning_base(env, username="t02b", create_workspace=True)
    seeded = seed_grade_run(env, base)
    _patch_worker(monkeypatch, env)
    run_id, token, thread, release = _claim_and_run_blocked(
        env, monkeypatch, base, username="t02b"
    )
    try:
        # Run Fence concurrently in its own thread/connection while the Worker
        # is paused after claiming and before final validation; wait for Fence
        # to finish before releasing the Worker.
        fence_thread = env.spawn(
            lambda: _fence(env, base, True, "T-02B fence-before-final-validation"),
            name="m03-t02b-fence",
        )
        fence_result = join_thread(fence_thread, timeout=20)
        assert fence_result["fenced"] is True
        assert fence_result["generation"] == 1
        assert fence_result["cancelledRuns"] == 1
    finally:
        release.set()
        join_thread(thread, timeout=20)

    with env.Session() as db:
        run = db.get(models.GradeRun, seeded.run_id)
        submission = db.get(models.Submission, seeded.submission_id)
        assert run.status == "cancelled"
        assert run.error_code == "node_fenced"
        assert run.score is None
        assert run.lease_token is None
        assert submission.current_grade_run_id is None
    assert _results(env, seeded.run_id) == []


def test_t02_worker_holds_locks_fence_waits_then_worker_commits_first(env, monkeypatch):
    """T-02 lock-order: Worker holds NodeFence+GradeRun at final COMMIT; Fence
    must wait rather than deadlock; after Worker commits, Fence keeps done."""
    base = create_learning_base(env, username="t02lock", create_workspace=True)
    seeded = seed_grade_run(env, base)
    sessions = _patch_worker(monkeypatch, env)
    gate = env.new_gate()

    def fake_grade_run(payload, node_id="A"):
        # process_run already committed `running`; arm the gate only for the
        # final transaction, which is parked immediately before COMMIT while
        # holding NodeFence/GradeRun locks.
        sessions[-1].info["_pg_test_commit_gate"] = gate.name
        return worker_result()

    monkeypatch.setattr(worker, "grade_run", fake_grade_run)
    claimed = worker.claim_run()
    assert claimed is not None
    run_id, token = claimed
    worker_thread = env.spawn(
        lambda: worker.process_run(run_id, token), name="m03-t02lock-worker"
    )
    fence_thread = None
    try:
        gate.wait_reached(timeout=15)
        with env.Session() as db:
            before = db.get(models.GradeRun, seeded.run_id)
            assert before.status == "running", "worker final changes not yet committed"
            assert before.score is None
            assert db.get(models.NodeFence, "A").generation == 0
        fence_thread = env.spawn(
            lambda: _fence(env, base, True, "T-02 fence while worker holds final locks"),
            name="m03-t02lock-fence",
        )
        # Verify Fence is blocked on the NodeFence row held by the Worker.
        wait_for_lock_wait(env.engine, timeout=15)
        assert fence_thread.is_alive()
    finally:
        gate.release.set()
        join_thread(worker_thread, timeout=20)
        if fence_thread is not None:
            fence_result = join_thread(fence_thread, timeout=20)
        else:
            fence_result = None

    assert fence_result is not None and fence_result["fenced"] is True
    with env.Session() as db:
        run = db.get(models.GradeRun, seeded.run_id)
        submission = db.get(models.Submission, seeded.submission_id)
        fence = db.get(models.NodeFence, "A")
        assert fence.fenced is True
        assert fence.generation == 1
        assert run.status == "done"
        assert run.score == 10
        assert run.node_generation == 0, "worker committed under the pre-fence generation"
        assert submission.current_grade_run_id == seeded.run_id
    assert len(_results(env, seeded.run_id)) == 1


def test_t02_worker_commit_before_fence_is_allowed_linearization(env, monkeypatch):
    """T-02C: result fully committed before Fence remains valid."""
    base = create_learning_base(env, username="t02c", create_workspace=True)
    seeded = seed_grade_run(env, base)
    _patch_worker(monkeypatch, env)
    monkeypatch.setattr(worker, "grade_run", lambda payload, node_id="A": worker_result())
    claimed = worker.claim_run()
    assert claimed is not None
    run_id, token = claimed
    worker.process_run(run_id, token)
    with env.Session() as db:
        before = db.get(models.GradeRun, seeded.run_id)
        assert before.status == "done"
        assert before.score == 10
    result = _fence(env, base, True, "T-02C fence-after-worker-commit")
    assert result["fenced"] is True
    assert result["generation"] == 1
    with env.Session() as db:
        after = db.get(models.GradeRun, seeded.run_id)
        submission = db.get(models.Submission, seeded.submission_id)
        assert after.status == "done"
        assert after.score == 10
        assert after.error_code is None
        assert submission.current_grade_run_id == seeded.run_id
    assert len(_results(env, seeded.run_id)) == 1


def test_t03_identity_map_stale_get_vs_fresh_sql_under_real_postgres(env):
    """T-03a retained: expire_on_commit=False keeps identity-mapped GradeRun stale."""
    base = create_learning_base(env, username="t03a", create_workspace=True)
    seeded = seed_grade_run(
        env,
        base,
        status="running",
        lease_token="token-old",
    )
    s1 = env.Session()
    try:
        obj = s1.get(models.GradeRun, seeded.run_id)
        assert obj is not None
        s1.commit()
        assert s1.get(models.GradeRun, seeded.run_id) is obj

        with env.Session() as s2:
            other = s2.get(models.GradeRun, seeded.run_id)
            other.status = "cancelled"
            other.lease_token = "token-new"
            s2.commit()

        stale = s1.get(models.GradeRun, seeded.run_id)
        assert stale is obj, "db.get returned the identity-mapped object"
        assert stale.status == "running"
        assert stale.lease_token == "token-old"

        row = s1.execute(
            text("SELECT status, lease_token FROM grade_runs WHERE id = :id"),
            {"id": seeded.run_id},
        ).one()
        assert row.status == "cancelled", "a raw SELECT sees the committed fresh state"
        assert row.lease_token == "token-new"

        refreshed = s1.get(models.GradeRun, seeded.run_id, populate_existing=True)
        assert refreshed is obj
        assert refreshed.status == "cancelled"
        assert refreshed.lease_token == "token-new"
    finally:
        s1.close()


def test_t03_stale_worker_cannot_overwrite_reclaimed_run(env, monkeypatch):
    """T-03b fixed expectation: old Worker cannot overwrite new Worker's claim."""
    base = create_learning_base(env, username="t03b", create_workspace=True)
    seeded = seed_grade_run(env, base)
    _patch_worker(monkeypatch, env)
    entered = threading.Event()
    release = threading.Event()

    def fake_grade_run(payload, node_id="A"):
        entered.set()
        if not release.wait(timeout=20):
            raise AssertionError("test never released simulated grading")
        return worker_result()

    monkeypatch.setattr(worker, "grade_run", fake_grade_run)
    claimed1 = worker.claim_run()
    assert claimed1 is not None
    run_id, token1 = claimed1
    thread = env.spawn(lambda: worker.process_run(run_id, token1), name="m03-t03-worker1")
    try:
        assert entered.wait(timeout=15)
        with env.Session() as db:
            run = db.get(models.GradeRun, seeded.run_id)
            assert run.status == "running"
            run.lease_expires_at = utcnow() - timedelta(seconds=5)
            db.commit()
        claimed2 = worker.claim_run()
        assert claimed2 is not None, "expired running lease was not reclaimable"
        assert str(claimed2[0]) == str(seeded.run_id)
        token2 = claimed2[1]
        assert token2 != token1
        with env.Session() as db:
            claimed_row = db.get(models.GradeRun, seeded.run_id)
            assert claimed_row.status == "preparing"
            assert claimed_row.lease_token == token2
            assert claimed_row.attempts == 2
            assert claimed_row.node_generation == 0
    finally:
        release.set()
        join_thread(thread, timeout=20)

    with env.Session() as db:
        run = db.get(models.GradeRun, seeded.run_id)
        submission = db.get(models.Submission, seeded.submission_id)
        assert run.status == "preparing", "old Worker must not overwrite new Worker state"
        assert run.score is None
        assert run.lease_token == token2
        assert run.attempts == 2
        assert run.node_generation == 0
        assert submission.current_grade_run_id is None
    assert _results(env, seeded.run_id) == []


def test_fence_then_claim_cannot_take_cancelled_run(env, monkeypatch):
    """Fence first: queued/nonterminal run is cancelled and cannot be claimed."""
    base = create_learning_base(env, username="t03claim1", create_workspace=True)
    seeded = seed_grade_run(env, base)
    _patch_worker(monkeypatch, env)
    fence_result = _fence(env, base, True, "T-claim fence first")
    assert fence_result["fenced"] is True
    assert fence_result["generation"] == 1
    assert fence_result["cancelledRuns"] == 1
    assert worker.claim_run() is None
    with env.Session() as db:
        run = db.get(models.GradeRun, seeded.run_id)
        assert run.status == "cancelled"
        assert run.error_code == "node_fenced"
        assert run.lease_token is None
        assert run.lease_expires_at is None


def test_claim_locks_node_fence_and_fence_serializes_after_claim(env, monkeypatch):
    """Fence/claim concurrency: claim commits first -> Fence then invalidates
    preparing run; a later process_run with the old token cannot run/commit."""
    base = create_learning_base(env, username="t03claim2", create_workspace=True)
    seeded = seed_grade_run(env, base)
    sessions = _patch_worker(monkeypatch, env)
    gate = env.new_gate()

    def claim_factory():
        db = env.Session()
        sessions.append(db)
        db.info["_pg_test_commit_gate"] = gate.name
        return db

    monkeypatch.setattr(worker, "SessionLocal", claim_factory)
    claim_thread = env.spawn(lambda: worker.claim_run(), name="m03-claim")
    fence_thread = None
    claimed = None
    try:
        gate.wait_reached(timeout=15)
        with env.Session() as db:
            # Claim's row updates are not committed yet; it holds the NodeFence
            # row lock at its preparing-commit boundary.
            pending = db.get(models.GradeRun, seeded.run_id)
            assert pending.status == "queued"
        fence_thread = env.spawn(
            lambda: _fence(env, base, True, "T-claim fence waits for claim"),
            name="m03-claim-fence",
        )
        wait_for_lock_wait(env.engine, timeout=15)
        assert fence_thread.is_alive()
    finally:
        gate.release.set()
        claimed = join_thread(claim_thread, timeout=20)
        if fence_thread is not None:
            fence_result = join_thread(fence_thread, timeout=20)
        else:
            fence_result = None

    assert claimed is not None, "claim must finish after release"
    run_id, token1 = claimed
    assert str(run_id) == str(seeded.run_id)
    assert fence_result is not None and fence_result["fenced"] is True
    assert fence_result["generation"] == 1
    assert fence_result["cancelledRuns"] == 1
    with env.Session() as db:
        run = db.get(models.GradeRun, seeded.run_id)
        assert run.status == "cancelled"
        assert run.error_code == "node_fenced"
        assert run.lease_token is None
        assert run.node_generation == 0
        assert db.get(models.NodeFence, "A").generation == 1

    # The old token must not resurrect or grade the already-cancelled run.
    monkeypatch.setattr(worker, "SessionLocal", env.Session)
    calls = []
    monkeypatch.setattr(
        worker,
        "grade_run",
        lambda payload, node_id="A": calls.append((payload, node_id)) or worker_result(),
    )
    worker.process_run(run_id, token1)
    assert calls == []
    with env.Session() as db:
        run = db.get(models.GradeRun, seeded.run_id)
        assert run.status == "cancelled"
        assert run.score is None
    assert _results(env, seeded.run_id) == []


def test_two_workers_claiming_same_run_only_one_wins(env, monkeypatch):
    """Multi-Worker claim: NodeFence row lock + SKIP LOCKED yields one owner."""
    base = create_learning_base(env, username="t03claim3", create_workspace=True)
    seeded = seed_grade_run(env, base)
    _patch_worker(monkeypatch, env)
    barrier = threading.Barrier(2)

    def claim_once():
        barrier.wait(timeout=10)
        return worker.claim_run()

    first = env.spawn(claim_once, name="m03-claim-a")
    second = env.spawn(claim_once, name="m03-claim-b")
    first_result = join_thread(first, timeout=20)
    second_result = join_thread(second, timeout=20)
    claimed = [item for item in (first_result, second_result) if item is not None]
    assert len(claimed) == 1, f"expected exactly one claim winner, got {claimed!r}"
    run_id, token = claimed[0]
    assert str(run_id) == str(seeded.run_id)
    with env.Session() as db:
        run = db.get(models.GradeRun, seeded.run_id)
        assert run.status == "preparing"
        assert run.lease_token == token
        assert run.attempts == 1
        assert run.node_generation == 0
