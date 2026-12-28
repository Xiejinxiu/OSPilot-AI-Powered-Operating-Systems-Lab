# M02 Phase 1 测试结果

- 基线：`M2`（快进到 `main` / `dbf57d57463304f58811527b3b8591bd4383e00c`）
- 测试日期：2026-12-28
- 数据库：真实 PostgreSQL **16.2**（x86_64-pc-mingw64，pgserver 自带官方二进制），测试数据库 `ospilot_test`，编码 UTF8，端口 55432
- 未使用 SQLite 替代数据库结论；Agent/容器调用由现有 PostgreSQL fixture 替换为记录 stub

## 1. 修改前失败证据（业务代码未改时）

执行：

```powershell
$env:TEST_DATABASE_URL='postgresql+psycopg2://postgres@127.0.0.1:55432/ospilot_test'
$env:REQUIRE_POSTGRES_TESTS='1'
.\.venv\Scripts\python.exe -m pytest -q tests/postgres/test_m02_phase1_concurrency.py
```

结果：

```text
10 failed, 3 passed
```

| 测试 | 修改前结果 | 观察 |
|---|---|---|
| `test_two_admins_mutually_deactivating_keep_one_active` | FAIL | 第二个请求也 200，最终活跃 admin 数为 0 |
| `test_two_admins_mutually_demoting_keep_one_active` | FAIL | 第二个请求也 200，互相降级成功 |
| `test_creating_admin_serializes_with_last_admin_self_demotion` | FAIL | 新 admin 未提交时，最后 admin 自降级返回 400 |
| `test_granting_admin_role_serializes_with_last_admin_self_demotion` | FAIL | 授予 admin 角色未提交时，最后 admin 自降级返回 400 |
| `test_teacher_demotion_vs_assignment_never_leaves_invalid_teacher_enrollment[demote]` | FAIL | 分配请求最终 200，返回 `systemRoles=["student"]` 且课程 `courseRole="teacher"` |
| `test_teacher_demotion_vs_assignment_never_leaves_invalid_teacher_enrollment[assign]` | FAIL | 分配先提交后降级仍 200，留下 teacher Enrollment + student 系统角色 |
| `test_deactivation_first_rejects_concurrent_teacher_assignment` | FAIL | 停用先提交后分配仍 200，给停用账号增加 teacher Enrollment |
| `test_assignment_first_then_deactivation_retains_enrollment_history` | PASS（基线应保持） | 停用保留历史 Enrollment 的既有行为正确 |
| `test_two_admins_removing_two_teachers_keep_one_effective_teacher` | PASS（基线应保持） | 旧 Course 锁已保护移除/移除之间的最后教师确认 |
| `test_teacher_demotion_serializes_with_last_teacher_removal` | PASS（基线最终状态正确） | 旧代码顺序上也可得到一致最终状态，但不是共同锁保证 |
| `test_deactivated_teacher_retains_enrollment_but_loses_permissions` | FAIL | `can_manage_roster()` 对停用教师仍返回 True |
| `test_teacher_demotion_requires_removing_all_course_teacher_relations` | FAIL | 有课程教师 Enrollment 时降级仍返回 200 |
| `test_inactive_teacher_is_not_counted_for_last_teacher_guard` | FAIL | 启用教师+停用教师时移除启用教师直接 200、`lastTeacher=false` |

失败机制均为源码级竞态/一致性错误，不是测试基础设施失败。

## 2. 修改后结果

### 2.1 Phase 1 专用 PostgreSQL 测试

```text
.venv\Scripts\python.exe -m pytest -q tests/postgres/test_m02_phase1_concurrency.py
13 passed
```

覆盖并通过：

1. 两管理员并发互相停用：一请求 200、另一请求 400/409，最终 1 个活跃 admin。
2. 两管理员并发互相降级：最终 1 个活跃 admin。
3. 创建 admin（CommitGate 停在 commit 前）与最后 admin 自降级并发：两个请求均按串行结果成功，最终 1 个活跃 admin。
4. 授予 admin 角色与最后 admin 自降级并发：相同锁结果。
5. 教师降级与课程教师分配（先降级/先分配两种交错）：不会留下无效 teacher Enrollment。
6. 先停用教师再分配：分配返回 400，无 Enrollment。
7. 先分配再停用教师：分配 200，停用仍 200，历史 Enrollment 保留。
8. 两管理员并发移除两名课程教师：一个 200、另一个 409，至少保留一名有效教师。
9. 教师降级与最后教师移除并发：移除先提交后，降级看到无 Enrollment 并成功；最终无残留。
10. 停用教师：Enrollment 保留，旧 token 401，不能访问课程/名册/教师管理；`can_manage_roster()`/`is_course_teacher()` 为 false。
11. 重新启用教师：新登录后课程 `canImportRoster=true`，历史教师关系恢复。
12. 有课程教师关系时降级：409；移除两门课程全部教师关系后降级成功；历史 Assignment/Course 保留。
13. 启用教师+停用教师时移除启用教师：409；显式 confirm 后允许，停用教师 Enrollment 保留，有效教师数为 0。

### 2.2 全部 PostgreSQL 并发测试（含 M01）

```powershell
$env:TEST_DATABASE_URL='postgresql+psycopg2://postgres@127.0.0.1:55432/ospilot_test'
$env:REQUIRE_POSTGRES_TESTS='1'
.\.venv\Scripts\python.exe -m pytest -q -m postgres
```

```text
32 passed, 113 deselected
```

说明：M01 原有 19 个真实 PostgreSQL 认证并发用例全部通过，本 Phase 新增 13 个；未出现死锁、锁超时或回归。锁等待由 `CommitGate` 和 PostgreSQL 锁观察控制，测试未用 sleep 猜测竞态。

### 2.3 全量回归（真实 PostgreSQL 启用）

```powershell
$env:TEST_DATABASE_URL='postgresql+psycopg2://postgres@127.0.0.1:55432/ospilot_test'
$env:REQUIRE_POSTGRES_TESTS='1'
.\.venv\Scripts\python.exe -m pytest -q
```

```text
143 passed, 2 skipped, 1 warning
```

2 个跳过：

- `tests/test_bootstrap_credentials.py:37`：Windows 无 POSIX 文件模式；
- `tests/test_grader_isolation.py:58`：Windows symlink 权限。

全量中 PostgreSQL 用例未跳过（19 M01 + 13 M02 Phase 1 = 32），并覆盖原有 SQLite 顺序 M02 测试。

### 2.4 前端构建

```text
cd apps/web
npm run build
✓ built
```

Phase 1 未修改前端代码，构建仍通过。

## 3. Migration / 数据库约束验证

在同一个 PostgreSQL 16.2 实例创建全新数据库 `ospilot_test_migrations`，执行完整迁移：

```powershell
$env:DATABASE_URL='postgresql+psycopg2://postgres@127.0.0.1:55432/ospilot_test_migrations'
.\.venv\Scripts\python.exe -m alembic upgrade head
.\.venv\Scripts\python.exe -m alembic current
```

结果：

```text
Running upgrade  -> 4d03cdbc8955, init
...
Running upgrade a7b8c9d0e1f2 -> b2c3d4e5f6a7, refresh rotation successor and sensitive idempotency cleanup
alembic current: b2c3d4e5f6a7 (head)
```

约束查询：

```text
enrollments_course_id_fkey | FOREIGN KEY (course_id) REFERENCES courses(id) ON DELETE CASCADE
enrollments_pkey | PRIMARY KEY (id)
enrollments_user_id_fkey | FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
uq_enrollment_course_user | UNIQUE (course_id, user_id)
```

- 本轮无 Migration 文件变更（`git diff -- services/api/alembic` 为空）。
- 未新增表/字段/约束。
- 唯一约束在真实 PostgreSQL 迁移库中确认存在。
- 既有 role/status CHECK 缺口属于后续 P1-08，不在 Phase 1 范围内。

## 4. 测试覆盖边界

- Phase 1 专用测试验证了本轮四个 P0-A 子问题：管理员集合并发、教师角色/Enrollment 一致性、停用教师分配、统一锁与最后教师有效性。
- 未覆盖（不属于本 Phase）：
  - 课程归档与实验会话/提交/名册导入/教学内容写入竞态（P0-B/C/D）；
  - 题库发布级联 archived 课程（P1-01）；
  - 归档后重评/调分/申诉（P1-02）；
  - 容器停止外部副作用/Outbox（P1-06）；
  - DB CHECK 约束与 P1-08。
- 管理员“最后管理员停用”自停用规则保持禁止；并发新增管理员用例使用“最后管理员自降级”验证锁内重新计数，因为同一账号自我停用仍按既有规则直接 400（不依赖锁，属于保留行为）。
- 已归档课程只允许恢复后移除课程教师，Phase 1 不改变 archived 规则；因此“仅有 archived 课程教师关系”的用户降级会被 409 阻止，需 P0-B/后续决策处理。
