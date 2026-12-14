-- =============================================================================
-- OS 实验教学平台 — PostgreSQL 16 核心 Schema（v1）
-- =============================================================================
-- 设计原则
--   1. "不可变优先"：lab_versions / workspace_snapshots / submissions / grade_runs
--      一旦生成不再修改；更正用新记录，避免历史被篡改。
--   2. 差异极大的配置用 JSONB（rubric / qemu_profile / detail），
--      但所有需要索引/统计/外键的字段必须抽成列。
--   3. 结果是"分层 + 逐用例"的树，AI 解释与教师分析都依赖它，不能只存总分。
--   4. 审计表 append-only（应用层禁止 UPDATE/DELETE）。
--
-- 用法
--   psql -U oslab -d oslab -f schema.sql
--
-- 注意
--   - 生产环境请按月对 agent_events / tool_invocations / audit_logs 做分区
--     （见文件末尾注释），这里保持单表以便本地开发。
--   - 所有时间戳用 timestamptz，应用层统一 UTC 存储、Asia/Shanghai 展示。
-- =============================================================================

BEGIN;

-- -----------------------------------------------------------------------------
-- 0. 通用函数
-- -----------------------------------------------------------------------------

CREATE OR REPLACE FUNCTION set_updated_at() RETURNS trigger AS $$
BEGIN
    NEW.updated_at = now();
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

-- -----------------------------------------------------------------------------
-- 1. 身份与权限
-- -----------------------------------------------------------------------------

CREATE TABLE users (
    id              uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    external_id     text UNIQUE,                     -- SSO 侧 id（CAS/OAuth subject）
    username        text NOT NULL UNIQUE,
    email           text UNIQUE,
    display_name    text NOT NULL,
    password_hash   text,                            -- 本地账号才有；SSO 账号为 NULL
    status          text NOT NULL DEFAULT 'active'
                    CHECK (status IN ('active', 'suspended', 'deleted')),
    last_login_at   timestamptz,
    created_at      timestamptz NOT NULL DEFAULT now(),
    updated_at      timestamptz NOT NULL DEFAULT now()
);
CREATE TRIGGER trg_users_updated BEFORE UPDATE ON users
    FOR EACH ROW EXECUTE FUNCTION set_updated_at();

CREATE TABLE roles (
    id          smallserial PRIMARY KEY,
    code        text NOT NULL UNIQUE
                CHECK (code IN ('student', 'teacher', 'ta', 'admin', 'auditor')),
    name        text NOT NULL,
    description text
);

CREATE TABLE user_roles (
    user_id     uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    role_id     smallint NOT NULL REFERENCES roles(id) ON DELETE CASCADE,
    course_id   uuid,                                -- NULL = 全局角色（如 admin）
    granted_by  uuid REFERENCES users(id),
    granted_at  timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (user_id, role_id, course_id)
);

INSERT INTO roles (code, name, description) VALUES
    ('student', '学生', '只能访问自己选课的实验'),
    ('teacher', '教师', '管理自己课程的内容、评测与学情'),
    ('ta',      '助教', '查看学情、回复答疑，不可改评分规则'),
    ('admin',   '管理员', '平台配置与运维，不可查看学生代码正文'),
    ('auditor', '审计员', '只读访问审计日志')
ON CONFLICT (code) DO NOTHING;

-- -----------------------------------------------------------------------------
-- 2. 课程与选课
-- -----------------------------------------------------------------------------

CREATE TABLE courses (
    id              uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    code            text NOT NULL UNIQUE,             -- 如 "OS-2026-FALL"
    title           text NOT NULL,
    term            text NOT NULL,                    -- 如 "2026-2027-1"
    school          text,
    description_md  text,
    owner_id        uuid NOT NULL REFERENCES users(id),
    status          text NOT NULL DEFAULT 'draft'
                    CHECK (status IN ('draft', 'active', 'archived')),
    created_at      timestamptz NOT NULL DEFAULT now(),
    updated_at      timestamptz NOT NULL DEFAULT now()
);
CREATE TRIGGER trg_courses_updated BEFORE UPDATE ON courses
    FOR EACH ROW EXECUTE FUNCTION set_updated_at();

CREATE TABLE enrollments (
    id          bigserial PRIMARY KEY,
    course_id   uuid NOT NULL REFERENCES courses(id) ON DELETE CASCADE,
    user_id     uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    role        text NOT NULL DEFAULT 'student'
                CHECK (role IN ('student', 'ta', 'teacher')),
    class_name  text,                                 -- 行政班/教学班
    enrolled_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (course_id, user_id)
);
CREATE INDEX idx_enrollments_user ON enrollments (user_id);

-- -----------------------------------------------------------------------------
-- 3. grader 包（先于 lab_versions，因为后者要引用）
-- -----------------------------------------------------------------------------

CREATE TABLE grader_packages (
    id              uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    name            text NOT NULL,
    version         text NOT NULL,
    kind            text NOT NULL
                    CHECK (kind IN ('linux_sysprog', 'kernel_xv6', 'kernel_ucore',
                                    'kernel_linux', 'driver')),
    s3_key          text NOT NULL,                    -- tar.zst 在 MinIO 的位置
    sha256          text NOT NULL,
    signature       text,                             -- 教师签名（可选）
    manifest        jsonb NOT NULL,                   -- manifest.yaml 的解析结果
    image_digest    text NOT NULL,                    -- 评测镜像（不可变）
    golden_run_id   uuid,                             -- 参考实现跑通的记录
    status          text NOT NULL DEFAULT 'draft'
                    CHECK (status IN ('draft', 'golden_pending', 'verified', 'revoked')),
    created_by      uuid NOT NULL REFERENCES users(id),
    created_at      timestamptz NOT NULL DEFAULT now(),
    UNIQUE (name, version)
);

-- -----------------------------------------------------------------------------
-- 4. 实验与版本
-- -----------------------------------------------------------------------------

CREATE TABLE labs (
    id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    course_id   uuid NOT NULL REFERENCES courses(id) ON DELETE CASCADE,
    slug        text NOT NULL,
    title       text NOT NULL,
    kind        text NOT NULL
                CHECK (kind IN ('linux_sysprog', 'kernel_xv6', 'kernel_ucore',
                                'kernel_linux', 'driver')),
    env_profile text NOT NULL,                        -- 'linux-c' / 'xv6-riscv-2024' / ...
    ordinal     int NOT NULL DEFAULT 0,
    created_by  uuid NOT NULL REFERENCES users(id),
    created_at  timestamptz NOT NULL DEFAULT now(),
    updated_at  timestamptz NOT NULL DEFAULT now(),
    UNIQUE (course_id, slug)
);
CREATE TRIGGER trg_labs_updated BEFORE UPDATE ON labs
    FOR EACH ROW EXECUTE FUNCTION set_updated_at();

CREATE TABLE lab_versions (
    id                  uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    lab_id              uuid NOT NULL REFERENCES labs(id) ON DELETE CASCADE,
    version             int NOT NULL,
    status              text NOT NULL DEFAULT 'draft'
                        CHECK (status IN ('draft', 'golden_pending', 'published', 'archived')),
    content_md          text NOT NULL,                -- 任务书（富文本，前端需 sanitize）
    repo_url            text,                         -- 初始仓库
    repo_ref            text,                         -- 分支/tag/commit
    repo_archive_key    text,                         -- 或直接用归档（更可控）
    env_image_digest    text NOT NULL,                -- 固定镜像 digest（可复现的前提）
    grader_package_id   uuid REFERENCES grader_packages(id),
    rubric              jsonb NOT NULL DEFAULT '{}'::jsonb,
    tool_policy         jsonb NOT NULL DEFAULT '{}'::jsonb,
    hint_policy         jsonb NOT NULL DEFAULT '{}'::jsonb,
    qemu_profile        jsonb,                        -- 仅内核实验
    resource_limits     jsonb NOT NULL DEFAULT '{}'::jsonb,
    published_at        timestamptz,
    created_at          timestamptz NOT NULL DEFAULT now(),
    UNIQUE (lab_id, version)
);
CREATE INDEX idx_lab_versions_lab ON lab_versions (lab_id, version DESC);

CREATE TABLE lab_steps (
    id              uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    lab_version_id  uuid NOT NULL REFERENCES lab_versions(id) ON DELETE CASCADE,
    ordinal         int NOT NULL,
    title           text NOT NULL,
    content_md      text,
    checkpoints     jsonb NOT NULL DEFAULT '[]'::jsonb,  -- 可选的自检点
    UNIQUE (lab_version_id, ordinal)
);

-- -----------------------------------------------------------------------------
-- 5. 工作区与快照
-- -----------------------------------------------------------------------------

CREATE TABLE workspaces (
    id              uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id         uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    lab_version_id  uuid NOT NULL REFERENCES lab_versions(id),
    volume_name     text NOT NULL UNIQUE,             -- docker volume / PV 名
    size_bytes      bigint NOT NULL DEFAULT 0,
    last_snapshot_id uuid,                            -- 软引用（避免循环外键）
    created_at      timestamptz NOT NULL DEFAULT now(),
    updated_at      timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX idx_workspaces_user_lab ON workspaces (user_id, lab_version_id);

CREATE TABLE workspace_snapshots (
    id              uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    workspace_id    uuid NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
    reason          text NOT NULL
                    CHECK (reason IN ('submission', 'reset', 'manual', 'session_end', 'archive')),
    s3_key          text NOT NULL,
    sha256          text NOT NULL,
    size_bytes      bigint NOT NULL,
    git_head        text,
    git_branch      text,
    git_dirty_files jsonb NOT NULL DEFAULT '[]'::jsonb,
    created_at      timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX idx_snapshots_ws ON workspace_snapshots (workspace_id, created_at DESC);

-- -----------------------------------------------------------------------------
-- 6. 会话与沙箱
-- -----------------------------------------------------------------------------

CREATE TABLE lab_sessions (
    id              uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id         uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    lab_version_id  uuid NOT NULL REFERENCES lab_versions(id),
    workspace_id    uuid REFERENCES workspaces(id),
    status          text NOT NULL DEFAULT 'creating'
                    CHECK (status IN ('creating', 'starting', 'ready', 'idle',
                                      'suspended', 'terminated', 'failed')),
    sandbox_id      text,
    node_id         text,
    ide_url         text,
    started_at      timestamptz,
    last_active_at  timestamptz,
    idle_since      timestamptz,
    expires_at      timestamptz,
    failure_reason  text,
    created_at      timestamptz NOT NULL DEFAULT now(),
    updated_at      timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX idx_sessions_user_status ON lab_sessions (user_id, status);
CREATE INDEX idx_sessions_node ON lab_sessions (node_id);
CREATE INDEX idx_sessions_expiry ON lab_sessions (expires_at) WHERE status IN ('ready', 'idle');
CREATE TRIGGER trg_sessions_updated BEFORE UPDATE ON lab_sessions
    FOR EACH ROW EXECUTE FUNCTION set_updated_at();

-- 每个学生每个实验最多一个活跃会话（partial unique index）
CREATE UNIQUE INDEX uq_active_session_per_lab
    ON lab_sessions (user_id, lab_version_id)
    WHERE status IN ('creating', 'starting', 'ready', 'idle');

CREATE TABLE node_registry (
    id                  text PRIMARY KEY,             -- 节点 id（hostname 或 uuid）
    hostname            text NOT NULL,
    address             text NOT NULL,
    total_cpu_millis    int NOT NULL,
    total_mem_mb        int NOT NULL,
    total_disk_gb       int NOT NULL,
    reserved_cpu_millis int NOT NULL DEFAULT 0,
    reserved_mem_mb     int NOT NULL DEFAULT 0,
    labels              jsonb NOT NULL DEFAULT '{}'::jsonb,  -- {"kvm":true,"arch":"x86_64"}
    status              text NOT NULL DEFAULT 'ready'
                        CHECK (status IN ('ready', 'draining', 'offline')),
    last_heartbeat_at   timestamptz,
    created_at          timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE sandbox_instances (
    id              text PRIMARY KEY,                 -- sandbox-agent 侧 id
    session_id      uuid REFERENCES lab_sessions(id) ON DELETE SET NULL,
    node_id         text REFERENCES node_registry(id),
    kind            text NOT NULL CHECK (kind IN ('container', 'vm', 'microvm')),
    env_profile     text NOT NULL,
    container_id    text,
    qemu_pid        int,
    gdb_port        int,
    cpu_millis      int,
    mem_mb          int,
    pids_limit      int,
    disk_mb         int,
    status          text NOT NULL DEFAULT 'creating'
                    CHECK (status IN ('creating', 'running', 'paused', 'stopped', 'error')),
    metrics         jsonb NOT NULL DEFAULT '{}'::jsonb,
    started_at      timestamptz,
    stopped_at      timestamptz,
    last_seen_at    timestamptz
);
CREATE INDEX idx_sandbox_session ON sandbox_instances (session_id);
CREATE INDEX idx_sandbox_node_status ON sandbox_instances (node_id, status);

-- -----------------------------------------------------------------------------
-- 7. 构建、提交、评测
-- -----------------------------------------------------------------------------

CREATE TABLE build_runs (
    id              uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    session_id      uuid NOT NULL REFERENCES lab_sessions(id) ON DELETE CASCADE,
    command         text NOT NULL,
    exit_code       int,
    status          text NOT NULL DEFAULT 'running'
                    CHECK (status IN ('running', 'ok', 'failed', 'timeout', 'cancelled')),
    duration_ms     int,
    errors          jsonb NOT NULL DEFAULT '[]'::jsonb,   -- 结构化编译错误
    log_tail        text,
    started_at      timestamptz NOT NULL DEFAULT now(),
    finished_at     timestamptz
);
CREATE INDEX idx_build_session ON build_runs (session_id, started_at DESC);

CREATE TABLE submissions (
    id              uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id         uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    lab_version_id  uuid NOT NULL REFERENCES lab_versions(id),
    lab_session_id  uuid REFERENCES lab_sessions(id) ON DELETE SET NULL,
    snapshot_id     uuid NOT NULL REFERENCES workspace_snapshots(id),
    snapshot_sha256 text NOT NULL,
    status          text NOT NULL DEFAULT 'queued'
                    CHECK (status IN ('queued', 'grading', 'done', 'failed', 'cancelled')),
    idempotency_key text UNIQUE,
    created_at      timestamptz NOT NULL DEFAULT now(),
    finished_at     timestamptz
);
CREATE INDEX idx_submissions_user ON submissions (user_id, created_at DESC);
CREATE INDEX idx_submissions_status ON submissions (status, created_at);

CREATE TABLE grade_runs (
    id                  uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    submission_id       uuid NOT NULL REFERENCES submissions(id) ON DELETE CASCADE,
    grader_package_id   uuid REFERENCES grader_packages(id),
    grader_version      text,
    image_digest        text NOT NULL,
    qemu_profile        jsonb,
    rubric_snapshot     jsonb NOT NULL,               -- 冻结评分规则，防教师改动影响历史
    status              text NOT NULL DEFAULT 'queued'
                        CHECK (status IN ('queued', 'preparing', 'running', 'done',
                                          'timeout', 'error', 'cancelled')),
    score               numeric(5, 2),
    max_score           numeric(5, 2) DEFAULT 100,
    by_layer            jsonb NOT NULL DEFAULT '{}'::jsonb,
    gate_failed         boolean NOT NULL DEFAULT false,
    duration_ms         int,
    node_id             text,
    sandbox_id          text,
    error_message       text,
    created_at          timestamptz NOT NULL DEFAULT now(),
    started_at          timestamptz,
    finished_at         timestamptz
);
CREATE INDEX idx_grade_runs_submission ON grade_runs (submission_id);
CREATE INDEX idx_grade_runs_status ON grade_runs (status, created_at);

CREATE TABLE test_results (
    id              bigserial PRIMARY KEY,
    grade_run_id    uuid NOT NULL REFERENCES grade_runs(id) ON DELETE CASCADE,
    test_id         text NOT NULL,
    layer           text NOT NULL CHECK (layer IN ('L0', 'L1', 'L2', 'L3', 'L4')),
    status          text NOT NULL
                    CHECK (status IN ('pass', 'fail', 'skip', 'blocked', 'flaky')),
    points          numeric(6, 2) NOT NULL DEFAULT 0,
    max_points      numeric(6, 2) NOT NULL DEFAULT 0,
    message         text,                              -- 学生可读的一句话
    detail          jsonb NOT NULL DEFAULT '{}'::jsonb, -- 期望/实际/日志/断点信息
    duration_ms     int,
    ordinal         int
);
CREATE INDEX idx_test_results_run ON test_results (grade_run_id, ordinal);

-- -----------------------------------------------------------------------------
-- 8. AI Agent
-- -----------------------------------------------------------------------------

CREATE TABLE agent_conversations (
    id              uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id         uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    lab_session_id  uuid REFERENCES lab_sessions(id) ON DELETE SET NULL,
    lab_version_id  uuid REFERENCES lab_versions(id),
    mode            text NOT NULL DEFAULT 'diagnose'
                    CHECK (mode IN ('explain', 'diagnose', 'debug', 'review', 'pair')),
    status          text NOT NULL DEFAULT 'active'
                    CHECK (status IN ('active', 'resolved', 'escalated', 'closed')),
    total_tokens_in  int NOT NULL DEFAULT 0,
    total_tokens_out int NOT NULL DEFAULT 0,
    total_cost_cny  numeric(10, 4) NOT NULL DEFAULT 0,
    created_at      timestamptz NOT NULL DEFAULT now(),
    updated_at      timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX idx_conv_user ON agent_conversations (user_id, created_at DESC);
CREATE TRIGGER trg_conv_updated BEFORE UPDATE ON agent_conversations
    FOR EACH ROW EXECUTE FUNCTION set_updated_at();

CREATE TABLE agent_messages (
    id              uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    conversation_id uuid NOT NULL REFERENCES agent_conversations(id) ON DELETE CASCADE,
    role            text NOT NULL CHECK (role IN ('system', 'user', 'assistant', 'tool')),
    agent_name      text,                              -- orchestrator / compile / runtime / ...
    content         text,
    content_blocks  jsonb NOT NULL DEFAULT '[]'::jsonb, -- 引用、代码块、工具结果摘要
    citations       jsonb NOT NULL DEFAULT '[]'::jsonb,
    tokens_in       int,
    tokens_out      int,
    cost_cny        numeric(10, 4),
    latency_ms      int,
    created_at      timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX idx_messages_conv ON agent_messages (conversation_id, created_at);

CREATE TABLE agent_summaries (
    id              uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    conversation_id uuid NOT NULL REFERENCES agent_conversations(id) ON DELETE CASCADE,
    upto_message_id uuid,
    turns           int NOT NULL,
    summary         jsonb NOT NULL,                    -- 结构化：confirmed/attempted/hypothesis
    created_at      timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX idx_summaries_conv ON agent_summaries (conversation_id, created_at DESC);

CREATE TABLE tool_invocations (
    id              bigserial PRIMARY KEY,
    conversation_id uuid NOT NULL REFERENCES agent_conversations(id) ON DELETE CASCADE,
    message_id      uuid REFERENCES agent_messages(id) ON DELETE SET NULL,
    tool_name       text NOT NULL,
    args_hash       text NOT NULL,                     -- sha256(规范化参数)
    args_redacted   jsonb NOT NULL DEFAULT '{}'::jsonb,
    status          text NOT NULL CHECK (status IN ('ok', 'error', 'denied', 'timeout')),
    error_code      text,
    result_digest   text,
    result_summary  jsonb NOT NULL DEFAULT '{}'::jsonb,
    duration_ms     int,
    policy_decision jsonb NOT NULL DEFAULT '{}'::jsonb,
    created_at      timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX idx_tool_conv ON tool_invocations (conversation_id, created_at);
CREATE INDEX idx_tool_name_status ON tool_invocations (tool_name, status, created_at DESC);

CREATE TABLE agent_events (
    id              bigserial PRIMARY KEY,
    conversation_id uuid NOT NULL REFERENCES agent_conversations(id) ON DELETE CASCADE,
    event_type      text NOT NULL,                     -- state / tool / token / hint / guard
    payload         jsonb NOT NULL DEFAULT '{}'::jsonb,
    created_at      timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX idx_events_conv ON agent_events (conversation_id, id);

CREATE TABLE hint_events (
    id              bigserial PRIMARY KEY,
    conversation_id uuid REFERENCES agent_conversations(id) ON DELETE SET NULL,
    user_id         uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    lab_version_id  uuid NOT NULL REFERENCES lab_versions(id),
    message_id      uuid REFERENCES agent_messages(id) ON DELETE SET NULL,
    level           smallint NOT NULL CHECK (level BETWEEN 1 AND 5),
    content         text NOT NULL,
    accepted        boolean,                           -- 学生点"有用"
    created_at      timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX idx_hints_lab ON hint_events (lab_version_id, created_at DESC);
CREATE INDEX idx_hints_user ON hint_events (user_id, created_at DESC);

-- -----------------------------------------------------------------------------
-- 9. 知识库
-- -----------------------------------------------------------------------------

CREATE TABLE kb_documents (
    id              uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    collection      text NOT NULL
                    CHECK (collection IN ('lab_guide', 'textbook', 'kernel_code',
                                          'error_cases', 'rubric', 'faq')),
    lab_scope       text[] NOT NULL DEFAULT '{}',      -- 强制过滤用（防跨实验泄题）
    title           text NOT NULL,
    source_uri      text,
    license_note    text,                              -- 版权说明（教材必备）
    s3_key          text,
    checksum        text,
    chunk_count     int NOT NULL DEFAULT 0,
    status          text NOT NULL DEFAULT 'indexing'
                    CHECK (status IN ('indexing', 'ready', 'failed', 'stale')),
    created_by      uuid REFERENCES users(id),
    created_at      timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX idx_kb_docs_collection ON kb_documents (collection, status);
CREATE INDEX idx_kb_docs_scope ON kb_documents USING gin (lab_scope);

CREATE TABLE kb_chunks (
    id              uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    document_id     uuid NOT NULL REFERENCES kb_documents(id) ON DELETE CASCADE,
    ordinal         int NOT NULL,
    anchor          text,                              -- 如 "ch3#syscall-entry"
    content         text NOT NULL,
    token_count     int,
    tsv             tsvector GENERATED ALWAYS AS (to_tsvector('simple', content)) STORED,
    qdrant_point_id text,                              -- 向量库侧 id
    UNIQUE (document_id, ordinal)
);
CREATE INDEX idx_kb_chunks_tsv ON kb_chunks USING gin (tsv);
CREATE INDEX idx_kb_chunks_doc ON kb_chunks (document_id);

-- -----------------------------------------------------------------------------
-- 10. 错误案例库（平台核心知识资产）
-- -----------------------------------------------------------------------------

CREATE TABLE error_cases (
    id              uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    case_key        text NOT NULL UNIQUE,              -- 'xv6-undefined-sys-symbol'
    lab_scope       text[] NOT NULL DEFAULT '{}',
    layer           text NOT NULL CHECK (layer IN ('L0', 'L1', 'L2', 'L3', 'L4')),
    signature       jsonb NOT NULL,                    -- {tool, error_code, symbol_pattern, regex}
    root_cause      text NOT NULL,
    hint_ladder     jsonb NOT NULL DEFAULT '{}'::jsonb, -- {"L2": "...", "L3": "..."}
    evidence_fields text[] NOT NULL DEFAULT '{}',
    verified_fix_ref text,                             -- 内部链接（学生不可见）
    success_count   int NOT NULL DEFAULT 0,
    fail_count      int NOT NULL DEFAULT 0,
    last_verified_at timestamptz,
    created_by      uuid REFERENCES users(id),
    created_at      timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX idx_error_cases_layer ON error_cases (layer);
CREATE INDEX idx_error_cases_sig ON error_cases USING gin (signature);
CREATE INDEX idx_error_cases_scope ON error_cases USING gin (lab_scope);

-- -----------------------------------------------------------------------------
-- 11. 审计与诚信
-- -----------------------------------------------------------------------------

CREATE TABLE audit_logs (
    id              bigserial PRIMARY KEY,
    actor_id        uuid REFERENCES users(id),
    actor_role      text,
    action          text NOT NULL,                     -- 'lab_session.create' 等
    resource_type   text,
    resource_id     text,
    ip              inet,
    user_agent      text,
    detail          jsonb NOT NULL DEFAULT '{}'::jsonb,
    created_at      timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX idx_audit_actor ON audit_logs (actor_id, created_at DESC);
CREATE INDEX idx_audit_action ON audit_logs (action, created_at DESC);
CREATE INDEX idx_audit_created_brin ON audit_logs USING brin (created_at);

CREATE TABLE integrity_events (
    id              bigserial PRIMARY KEY,
    user_id         uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    lab_version_id  uuid REFERENCES lab_versions(id),
    submission_id   uuid REFERENCES submissions(id) ON DELETE SET NULL,
    kind            text NOT NULL
                    CHECK (kind IN ('test_tamper', 'hidden_case_access', 'binary_artifact',
                                    'answer_copy', 'policy_denied', 'escape_attempt')),
    severity        text NOT NULL DEFAULT 'info'
                    CHECK (severity IN ('info', 'warn', 'high', 'critical')),
    evidence        jsonb NOT NULL DEFAULT '{}'::jsonb,
    handled_by      uuid REFERENCES users(id),
    handled_note    text,
    created_at      timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX idx_integrity_user ON integrity_events (user_id, created_at DESC);
CREATE INDEX idx_integrity_severity ON integrity_events (severity, created_at DESC);

-- -----------------------------------------------------------------------------
-- 12. 常用视图（教师学情 / 失败聚类）
-- -----------------------------------------------------------------------------

CREATE VIEW v_lab_failure_clusters AS
SELECT
    lv.lab_id,
    tr.layer,
    tr.test_id,
    tr.status,
    count(DISTINCT gr.submission_id) AS n_submissions,
    count(*)                         AS n_occurrences
FROM test_results tr
JOIN grade_runs gr   ON gr.id = tr.grade_run_id
JOIN submissions s   ON s.id = gr.submission_id
JOIN lab_versions lv ON lv.id = s.lab_version_id
WHERE tr.status IN ('fail', 'blocked')
GROUP BY lv.lab_id, tr.layer, tr.test_id, tr.status;

CREATE VIEW v_student_progress AS
SELECT
    s.user_id,
    s.lab_version_id,
    count(*) FILTER (WHERE s.status = 'done')            AS attempts_done,
    max(gr.score)                                        AS best_score,
    avg(gr.score)                                        AS avg_score,
    max(s.created_at)                                    AS last_submit_at
FROM submissions s
LEFT JOIN grade_runs gr ON gr.submission_id = s.id AND gr.status = 'done'
GROUP BY s.user_id, s.lab_version_id;

COMMIT;

-- =============================================================================
-- 附：生产环境的分区建议（本地开发不启用）
-- =============================================================================
-- CREATE TABLE agent_events_p PARTITION BY RANGE (created_at);
-- CREATE TABLE agent_events_2026_12 PARTITION OF agent_events_p
--     FOR VALUES FROM ('2026-12-01') TO ('2027-01-01');
-- 同理：tool_invocations、audit_logs、test_results（按 grade_run 时间）。
-- 注意：分区表的 PRIMARY KEY 必须包含分区键。
-- =============================================================================
