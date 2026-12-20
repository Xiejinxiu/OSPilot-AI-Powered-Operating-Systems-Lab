-- Run after creating role ospilot_worker_b and setting its password.
-- The role can claim only its node's grade runs and write only grading results.
GRANT CONNECT ON DATABASE ospilot TO ospilot_worker_b;
GRANT USAGE ON SCHEMA public TO ospilot_worker_b;

GRANT SELECT ON grade_runs, grade_events, test_results, submissions, workspace_snapshots, snapshot_blobs, node_fences TO ospilot_worker_b;
GRANT SELECT ON assignment_questions, question_cases TO ospilot_worker_b;
-- The worker resolves the question version's frozen environment profile to
-- choose the grading toolchain image; both tables are read-only for this role.
GRANT SELECT ON question_versions, environment_profiles TO ospilot_worker_b;
-- SELECT ... FOR SHARE requires UPDATE on at least one column; the worker only
-- uses this column to lock the current-version decision, not to change it.
GRANT UPDATE (current_version_id) ON assignment_questions TO ospilot_worker_b;
GRANT INSERT ON grade_events, test_results TO ospilot_worker_b;
GRANT DELETE ON test_results TO ospilot_worker_b;

GRANT UPDATE (
  status, worker_id, node_id, lease_token, lease_expires_at, attempts,
  started_at, finished_at, score, by_layer, error_code, superseded_by, image_digest
) ON grade_runs TO ospilot_worker_b;

GRANT UPDATE (current_grade_run_id) ON submissions TO ospilot_worker_b;
