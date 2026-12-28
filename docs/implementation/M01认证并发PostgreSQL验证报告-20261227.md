# M01 Phase 1：PostgreSQL 并发验证与竞态复现报告

- **Phase 2 更新（2026-12-27）**：本报告记录的是 Phase 1 时基线代码的失败结果（5 failed / 14 passed）。Phase 2 修复后同一套 19 个 PostgreSQL 并发用例现全部通过，详见 `docs/implementation/M01认证并发Phase2修复记录-20261227.md`。下文保留原始复现记录作为问题证据。
- 日期：2026-12-27
- 阶段：M01 Phase 1（只建立测试底座、编写/运行并发测试、输出报告）
- 范围：login、refresh、logout、logout-all、change-password、reset-password、管理员停用/角色调整、terminal launch
- 约束遵守：**未修改任何认证业务逻辑，未改变 API 协议，未引入 Outbox，未降低已有安全校验**
- 测试结果：**19 个并发用例，14 passed，5 failed**（5 个失败均为参数化后的失败交错；对应 4 组场景）

## 1. 结论摘要

在真实 PostgreSQL 16 上已确认以下 P0 竞态，不再是静态推测：

1. **refresh 先提交、当前会话 logout 后执行**：logout 只吊销已被轮换的 R1 及其 S1；refresh 新建的后继 R2 和 AuthSession S2 仍然有效。logout 返回 200，但 A2 仍能访问 `/api/v1/me`，S2 仍能通过 `terminal-auth`，且 R2 还能继续 refresh 生成新会话。
2. **refresh 先提交、logout-all 后执行**：logout-all 把刚被轮换的旧 R1/S1 判为无效凭据，`cookie_user_id`/`bearer_session` 都为空，直接返回 `{"ok": true}`，**不撤销任何东西**；R2、S2 仍有效，`session_epoch` 仍为 0，容器也不会停止。
3. **refresh 先提交、change-password 后执行**：change-password 的 `UPDATE refresh_tokens ... WHERE revoked_at IS NULL` 在等锁前已开始，看不到并发事务随后提交的 R2；R2 保持未吊销，之后用 R2 refresh 成功拿到新 access token/AuthSession，绕过了“改密后全部 refresh 失效”的保证。
4. **terminal launch 与 logout-all 两种交错都失败**：两种顺序下两者都返回 200，R1/S1 撤销、`session_epoch` 递增、旧 terminal cookie/ticket 被拒（401）都正常；但 launch 提交出的 `LabSession(status=ready)` 留在数据库里，且模拟 Agent 的 `stop_sandbox` 从未被调用，形成无有效认证却仍存活的实验资源。

当前实现里不是所有“refresh 先提交”的交错都会失败：

- `refresh vs reset-password`、`refresh vs 用户停用`、`refresh vs 管理员角色调整`（两种顺序）当前通过。原因是：refresh 插入 `refresh_tokens`/`auth_sessions` 时，外键约束会在 `users` 行上取得 `FOR KEY SHARE` 锁；这些管理员接口第一步是 `SELECT ... FROM users ... FOR UPDATE`，与 `FOR KEY SHARE` 冲突，所以整个管理员事务被推迟到 refresh 提交之后，后续全量撤销就能看到 R2。实测等待语句为 `SELECT users... FOR UPDATE`。
- 这属于**依赖外键隐式行锁的串行化**，不是显式设计保证；Phase 2 仍应改为显式的用户级锁并保持这些用例通过。

## 2. 测试环境与底座

### 2.1 环境

- 本地运行：PostgreSQL **16.2**（x86_64-windows，pgserver 携带的官方二进制），测试库 `ospilot_test`，UTF8 编码，真实行锁/事务/MVCC。
- 本地未使用 / 未模拟 SQLite；所有并发用例都通过 `TEST_DATABASE_URL` 连接真实 PostgreSQL。
- GitHub Actions：新增独立 job，使用 `postgres:16-alpine` service 容器（与 `ops/docker-compose.yml` 相同的镜像 digest）。
- 普通 API 与 terminal-auth 通过真实 FastAPI 路由 + `TestClient` 发起；Agent/Docker 调用被测试 stub 替换并记录调用，不访问真实 Docker。

### 2.2 新增/修改的文件

| 文件 | 用途 |
|---|---|
| `pytest.ini` | 注册 `postgres` marker |
| `tests/postgres/conftest.py` | PG 连接与跳过逻辑、建表/逐用例 TRUNCATE、`get_db` override、Agent stub、commit gate、线程清理 |
| `tests/postgres/pg_support.py` | `CommitGate`、线程跟踪与 join、`pg_stat_activity`/`pg_locks` 锁等待确认 |
| `tests/postgres/test_m01_auth_concurrency.py` | 11 组场景、19 个参数化并发用例 |
| `.github/workflows/ci.yml` | 新增 `postgres-concurrency` job，PR/push 均运行 `pytest -q -m postgres` |
| 本报告 | 失败用例、锁关系图、问题位置、Phase 2 建议 |

### 2.3 运行方式

```bash
# 本地：未设置 TEST_DATABASE_URL 时 19 个用例全部跳过并打印明确原因
pytest -q -m postgres

# 有真实 PostgreSQL 16 时
export TEST_DATABASE_URL="postgresql+psycopg2://ospilot:ospilot@127.0.0.1:5432/ospilot_test"
pytest -q -m postgres

# CI 强制模式：连接缺失/不可达时直接失败，不允许静默跳过
REQUIRE_POSTGRES_TESTS=1 pytest -q -m postgres
```

安全保护：`TEST_DATABASE_URL` 的库名必须包含 `test`（否则拒绝 drop/truncate），除非显式设置 `PG_TEST_ALLOW_NON_TEST_DB=1`；driver 必须是 `postgresql*`；服务端版本必须 ≥ 16。

本地跳过行为已实测：`19 skipped`，原因文本为
`TEST_DATABASE_URL is not set; M01 PostgreSQL concurrency tests need a real PostgreSQL 16 server and never fall back to SQLite`。
`REQUIRE_POSTGRES_TESTS=1` 但无 URL 时，pytest fixture 直接报错（19 errors），不会变成绿灯。

### 2.4 确定性并发控制

- 每个并发请求使用**独立的 SQLAlchemy Session**（`get_db` override 每次请求新建 `TestSession`），并在线程中执行。
- `X-PG-Test-Commit-Gate` 测试头由 `get_db` override 读取，把 gate 名称记入该请求 Session 的 `info`；打过 monkeypatch 的 `Session.commit` 在真正 COMMIT 前停住该线程，此时事务、行锁、未提交写入都保持原样。应用代码忽略该头，没有业务逻辑改动。
- 竞争请求不使用 gate，由 PostgreSQL 行锁自然阻塞；测试轮询 `pg_stat_activity`（`wait_event_type='Lock'`）并同时确认 `pg_locks` 存在 `NOT granted` 的记录后，才释放第一个请求的 COMMIT。
- 没有使用 `sleep` 猜测执行顺序；等待锁状态用带超时的确定性轮询。
- `ThreadTracker` + fixture teardown 在每条用例结束（包括断言失败）时释放所有 gate、join 所有线程、清理 `app.dependency_overrides`；若线程仍存活则测试失败，防止进程挂起。

## 3. 覆盖矩阵与当前结果

共 11 个场景，其中 8 个场景参数化两种交错顺序，合计 19 个用例。

| # | 场景 | 交错顺序 | 结果 | 关键观察 |
|---|---|---|---|---|
| 1 | 两个 refresh 同时使用 R1 | T1 先持锁暂停，T2 等待后进入宽限 | PASS | 只生成一个后继 R2；两响应同一 R2、同一 jti；只新增一条 AuthSession；R1→R2 链正确；`/me`、terminal-auth、宽限复用正常 |
| 2 | 两个失败登录同时发生 | T1 暂停，T2 等 User 行锁 | PASS | `failed_login_count` 精确为 2；未提前锁定；2 条 `auth.login_failed`；已有会话/终端不受影响 |
| 3 | login vs reset-password | 先 login / 先 reset | 均 PASS | 先 login：login 成功但随后被 reset 全部撤销；先 reset：旧密码登录 401；临时密码可登录且要求改密 |
| 4 | 两个 logout-all 并发 | T1 暂停，T2 等 RefreshToken 行锁 | PASS | 两边 200；`session_epoch` 恰好 +1；仅 1 条 `auth.logout_all` 审计；全部撤销；容器只停止一次 |
| 5 | refresh vs logout（当前会话） | **先 refresh** | **FAIL（复现）** | R2、S2 仍有效；注销后 A2 仍能访问 `/me`；S2 仍能 terminal-auth；R2 仍能 refresh；epoch 仍为 0 |
| 5b | refresh vs logout（当前会话） | 先 logout | PASS | logout 先提交；refresh 进入严格重放，401 `refresh token reused`；全部撤销；epoch 递增 |
| 6 | refresh vs logout-all | **先 refresh** | **FAIL（复现）** | logout-all 返回 200 但 R2/S2 仍有效，active 计数 1/1，epoch=0，`/me`、terminal-auth、R2 refresh 全部成功，容器未停止 |
| 6b | refresh vs logout-all | 先 logout-all | PASS | logout-all 提交；refresh 严格重放 401；全部撤销；epoch 递增 |
| 7 | refresh vs change-password | **先 refresh** | **FAIL（复现）** | S2 被撤销、epoch 递增、旧密码失效、新密码可登录；但 R2 仍未吊销，R2 仍能 refresh 200 |
| 7b | refresh vs change-password | 先 change-password | PASS | refresh 严格重放 401；R1 撤销；全部失效；旧密码 401、新密码 200 |
| 8 | refresh vs reset-password | 先 refresh / 先 reset | 均 PASS | 先 refresh 时 reset 被阻塞在 `SELECT users ... FOR UPDATE`（FK KEY SHARE），提交后看到并撤销 R2 |
| 9 | refresh vs 用户停用 | 先 refresh / 先停用 | 均 PASS | 先 refresh 时 admin PATCH 同样阻塞在 `SELECT users ... FOR UPDATE`；先停用时 refresh 401；重新启用后旧 R2 也不能复活 |
| 10 | refresh vs 管理员角色调整 | 先 refresh / 先改角色 | 均 PASS | 同 #9 的用户行锁隐式串行化；改角色后旧会话失效，重新启用/恢复角色不复活旧凭据 |
| 11 | terminal launch vs logout-all | 先 launch | **FAIL（复现）** | 两者 200；认证/终端 cookie/ticket 全部正确拒绝；但 `LabSession(status=ready)` 留下，`stop_sandbox` 未被调用 |
| 11b | terminal launch vs logout-all | 先 logout-all | **FAIL（复现）** | 同 #11：logout-all 在 launch 提交前已执行完终止查询，launch 提交后留下 ready 会话与未停止容器 |

说明：`PASS` 表示当前代码满足测试断言的安全/一致性不变量；`FAIL` 表示测试按预期复现了缺陷，**不是测试基础设施故障**。Phase 1 禁止修业务逻辑，所以这 5 个失败将保留，直到 Phase 2 修复。

## 4. 失败用例详情

### 4.1 M01-P1-01：refresh 先提交时，当前会话 logout 漏掉后继会话

对应测试：`test_refresh_vs_current_session_logout[refresh]`

复现步骤：

1. 用户登录得到 A1/R1/S1（jti1，epoch 0）。
2. T1 refresh(R1)，锁住 R1 行，完成 R1→R2、创建 S2，**在 COMMIT 前暂停**。
3. T2 携带旧 R1 Cookie + 旧 A1 Bearer 调用 `/api/v1/auth/logout`。T2 的
   `SELECT refresh_tokens ... FOR UPDATE` 被阻塞在 T1 的 R1 行锁上（已用 pg_stat_activity + pg_locks 确认）。
4. T1 COMMIT 后 T2 继续：R1 已是 `revoked_at != NULL` 且 `replaced_by_id=R2.id`；logout 只按传入的 token id 吊销其直接关联的 AuthSession（S1 已被轮换撤销），不跟随 `replaced_by_id` 到 R2/S2。T2 返回 200。

实测最终状态：

- HTTP：refresh=200、logout=200
- `RefreshToken`：R1 已撤销，`replaced_by_id=R2`；**R2 仍 `revoked_at IS NULL`**
- `AuthSession`：S1 已撤销；**S2 仍有效**
- active 计数：refresh=1，AuthSession=1
- `session_epoch`：0（当前会话登出本来就不应递增，测试期望 0，符合）
- `GET /api/v1/me`（Bearer A2）：**200**
- `/api/v1/internal/terminal-auth`（terminal cookie 绑定 jti2，epoch 0）：**204**
- `POST /api/v1/auth/refresh`（Cookie R2）：**200**（可继续生成新会话）

影响：用户以为已退出当前浏览器会话，但该次并发 refresh 产生的后继 refresh/access/终端授权全部存活；重新加载页面可能自动恢复登录态。

代码位置：

- `services/api/app/modules/auth/router.py:118-200`（refresh 轮换与提交）
- `services/api/app/modules/auth/router.py:273-351`（logout 只吊销传入 token 的直接关联会话，未沿 `replaced_by_id` 追踪；`revoke_auth_sessions_for_refresh` 调用在 297-303）
- `services/api/app/modules/auth/service.py:133-150`（`rotate_refresh_token` 创建后继并记录 `replaced_by_id`）
- `services/api/app/modules/auth/service.py:239-243`（`revoke_auth_sessions_for_refresh` 只匹配一个 `refresh_token_id`）

### 4.2 M01-P1-02：refresh 先提交时，logout-all 返回成功但完全没有撤销

对应测试：`test_refresh_vs_logout_all[refresh]`

复现步骤与 4.1 相同，T2 改为 `/api/v1/auth/logout-all`：

1. T2 先锁 R1 行（等待 T1 的 R1 行锁）。
2. T1 COMMIT 后，T2 读到 R1 已撤销；cookie 有效性判断 `cookie_token.revoked_at is None` 为假，`cookie_user_id` 保持 `None`；随后 Bearer 查询用旧 S1，S1 已被轮换撤销，`bearer_session` 为 `None`。
3. `user_id` 为 `None`，`if user_id is not None` 整块不执行；最后 `db.commit()` 并返回 `{"ok": true}`。

实测最终状态：

- HTTP：refresh=200、logout-all=200
- R1 撤销、R2 **仍未撤销**；S1 撤销、**S2 仍有效**
- active 计数：refresh=1，AuthSession=1
- `session_epoch`：**0**（期望 ≥1）
- `GET /me`（A2）：**200**
- terminal-auth（jti2，epoch 0）：**204**
- refresh(R2)：**200**
- 预置 LabSession 仍为 `ready`，`stop_sandbox` 未被调用（期望 `terminated` 且停止）

影响：“退出所有设备”在竞态下完全失效；用户/管理员收到成功响应但账号会话没有被全部撤销。

代码位置：

- `services/api/app/modules/auth/router.py:354-399`
  - 361-367：用 `hash_token(raw)` 行锁查找 R1
  - 368-376：只有 `revoked_at IS NULL`、未过期、owner active 才设置 `cookie_user_id`
  - 377-381：Bearer 必须是当前有效 AuthSession
  - 382-397：`user_id is None` 时无撤销无 bump
- 对照 `services/api/app/modules/auth/router.py:126-131`（refresh 行锁）与 `services/api/app/modules/auth/service.py:133-150`（轮换后 R1 立即 revoked）

### 4.3 M01-P1-03：refresh 先提交时，change-password 漏掉并发插入的 R2

对应测试：`test_refresh_vs_change_password[refresh]`

复现步骤：

1. T1 refresh(R1) 在 COMMIT 前暂停，已 flush R2 插入与 R1 更新。
2. T2 `POST /api/v1/auth/change-password`（Bearer A1，旧密码→新密码）：
   - `get_current_user` 仍读到有效 S1（T1 未提交）；
   - 旧密码校验通过，修改 password_hash；
   - `revoke_all_refresh_tokens` 发出 `UPDATE refresh_tokens SET revoked_at=... WHERE user_id=... AND revoked_at IS NULL`，被 R1 行锁阻塞（实测等待语句为该 UPDATE）；
3. T1 COMMIT：R2 插入提交。
4. T2 的 UPDATE 在 READ COMMITTED 下继续：对 R1 重新检查 WHERE → 已被 T1 更新为 revoked，跳过；**R2 是在该语句快照开始之后插入的，不被此 UPDATE 看到**。
5. T2 后续的 `revoke_all_auth_sessions` 是新语句，能看到并撤销 S2；接着 `terminate_user_sessions`、`bump_session_epoch`、审计、提交。

实测最终状态：

- HTTP：refresh=200、change-password=200（`reloginRequired=true`）
- `session_epoch` 已递增，旧密码登录 401，新密码登录 200
- S2 已撤销：`/me`（A2）=401、terminal-auth（jti2，最终 epoch）=401 —— 这部分断言通过
- **R2 仍未撤销**；active refresh 计数=1
- 用 R2 调 `/api/v1/auth/refresh`：**200**，可创建新的 AuthSession/access token

影响：改密本应使所有 refresh token 失效；竞态留下的 R2 可在改密后恢复访问。测试中的“旧密码 401、新密码 200”仍成立，因此问题只在并发窗口下出现，普通功能测试无法发现。

代码位置：

- `services/api/app/modules/auth/router.py:410-427`（change_password：校验旧密码→改密→421-422 全量撤销→423 terminate→424 bump→426 commit）
- `services/api/app/modules/auth/service.py:245-248`（`revoke_all_refresh_tokens` 的集合式 UPDATE）
- `services/api/app/modules/auth/router.py:118-200`（refresh 未显式锁 users 行，且只锁 R1）

注意：`refresh vs reset-password`、`refresh vs 用户停用`、`refresh vs 角色调整` 的 refresh-first 交错当前通过，是因为 reset/admin 更新的第一步是 `SELECT users FOR UPDATE`，被 refresh 插入时产生的 users 行 `FOR KEY SHARE` 锁阻塞。实测等待语句为 `SELECT users... FOR UPDATE`，直到 refresh 提交后才继续，因此其全量撤销语句能看到 R2。这一保护不适用于 change-password，因为 change-password 只在末尾 flush 对 users 的普通更新（FOR NO KEY UPDATE），与 `FOR KEY SHARE` 兼容，不构成串行化点。

### 4.4 M01-P1-04：terminal launch 与 logout-all 竞态留下活跃容器/LabSession

对应测试：`test_terminal_launch_vs_logout_all[launch]` 与 `[logout-all]`

两种交错均复现：

**先 launch：**

1. T1 `POST /api/v1/assignment-questions/{aq_id}/sessions`（Bearer A1）在事务中执行：
   - `launch_or_resume_session` 先 `SELECT users ... FOR UPDATE`（`sessions/service.py:184`）；
   - 创建 Workspace、`LabSession(status=creating)`（flush）、调用 `create_sandbox` stub、写 `SandboxInstance`、置 `LabSession.status=ready`、签发 ticket、写审计，在最终 `db.commit()` 前被 gate 暂停（`sessions/service.py:291-296`）。
2. T2 `POST /api/v1/auth/logout-all`（R1 Cookie + A1 Bearer）：
   - 锁 R1、撤销 R1/S1；
   - `terminate_user_sessions` 查询活跃 LabSession 时，T1 的未提交行不可见，返回 0（`sessions/service.py:76-119`）；
   - `bump_session_epoch` 的 `UPDATE users SET session_epoch=1` 在提交 flush 时阻塞在 T1 的 users 行 `FOR UPDATE` 锁上（实测等待语句）。
3. 释放 gate：T1 先 COMMIT（`LabSession ready` 落库）；T2 的 UPDATE 随后继续并 COMMIT。

**先 logout-all：**

1. T1 logout-all 在 COMMIT 前暂停；它已经执行过 `terminate_user_sessions`（当时没有 LabSession），对 users 的 epoch 更新尚未 flush/提交。
2. T2 launch 的 `get_current_user`/AuthSession 查询是普通 SELECT，仍看到未撤销已提交版本的 S1；它拿到 users `FOR UPDATE` 锁，创建并 COMMIT `LabSession ready`（T1 尚未提交，不阻塞 T2 的插入）。
3. T1 COMMIT：撤销/epoch 更新落库；但它不会再次执行终止查询。

实测两种顺序最终状态一致：

- HTTP：launch=200（返回 `terminalUrl`），logout-all=200
- R1 已撤销；R2 不存在；active refresh=0，active AuthSession=0；`session_epoch`≥1
- `GET /me`（A1）=401；refresh(R1)=401
- terminal-auth（jti1，epoch 0）=401；用 launch 返回的 ticket 进入 `/api/v1/terminal/enter` =401
- **但 `LabSession.status=ready` 仍存在；`env.calls["stop"]` 中没有该 session id**
- 即：终端授权已正确失效，但容器/实验会话资源没有被回收

影响：认证状态已经撤销，数据库却留下可运行的 ready 实验会话，Docker 容器（真实环境）可能继续占用资源；后续 reaper 只按空闲超时回收，存在窗口期和资源泄漏。

测试口径说明：两种交错当前实测都是 launch=200。为兼容 Phase 2 的不同修复策略，测试在 `logout-all` 先执行时允许竞态中的 launch 返回 401/403/409（直接拒绝）而不是必须返回 200；若 launch 返回 200，则必须同时满足 ticket/terminal-auth 失效、无 active LabSession、已请求停止容器；若 launch 被拒绝，则必须无 active LabSession。当前代码走 200 分支并复现资源残留。

代码位置：

- `services/api/app/modules/sessions/service.py:159-300`（`launch_or_resume_session`）
  - 184：显式 users 行锁只覆盖到 commit
  - 242-258：创建/插入 LabSession；260 调 `create_sandbox`；291-296：置 ready、ticket、commit
- `services/api/app/modules/sessions/service.py:76-119`（`terminate_user_sessions` 只查询当前可见的 active LabSession）
- `services/api/app/modules/auth/router.py:382-397`（logout-all 在自身事务内先 terminate 再 commit，无 Repo 级 Outbox；这里不涉及 Phase 3 实现，仅说明现有窗口）
- `services/api/app/security.py:157-200`（`get_current_user` 普通 SELECT；撤销事务提交前的并发请求可继续）

注意：该发现不是 Phase 3 Outbox 问题；它首先是 Phase 2 的锁/事务可见性问题。Outbox 可以兜底资源回收，但不能让“已提交撤销后仍残留旧 token/会话”消失。

## 5. M01 认证事务与锁关系图

### 5.1 主要失败路径：refresh 与吊销操作交错

```mermaid
sequenceDiagram
    autonumber
    participant R as T1: refresh(R1)
    participant DB as PostgreSQL 16
    participant L as T2: logout / logout-all / change-password

    R->>DB: BEGIN (implicit)
    R->>DB: SELECT refresh_tokens WHERE hash=R1 FOR UPDATE
    Note over R,DB: 持有 R1 行 X 锁；插入 R2、S2 时 FK 在 users 上取 FOR KEY SHARE（未提交）
    R->>DB: UPDATE R1 SET revoked_at, replaced_by_id=R2; INSERT R2; UPDATE/INSERT AuthSession
    R->>R: [test gate] 暂停在 COMMIT 前
    L->>DB: BEGIN
    L->>DB: SELECT refresh_tokens ... FOR UPDATE<br/>(logout/logout-all) 或 UPDATE refresh_tokens ... WHERE revoked_at IS NULL (change-password)
    Note over L,DB: wait_event_type=Lock, wait_event=transactionid<br/>（pg_stat_activity + pg_locks 确认）
    R->>DB: COMMIT
    L->>DB: 等锁结束，READ COMMITTED 重新检查 R1<br/>跳过已 revoked 的 R1；UPDATE 快照看不到刚提交的 R2
    L->>DB: COMMIT（logout/logout-all/change-password 返回 200）
    Note over DB: R2、S2 仍有效（当前代码缺陷）
```

### 5.2 次要失败路径：terminal launch 与 logout-all

```mermaid
sequenceDiagram
    autonumber
    participant A as T1: terminal launch
    participant DB as PostgreSQL 16
    participant B as T2: logout-all

    A->>DB: BEGIN; SELECT users ... FOR UPDATE
    A->>DB: INSERT workspace/lab_session(creating); flush; agent create_sandbox(stub); UPDATE lab_session ready
    A->>A: [test gate] 暂停在 COMMIT 前
    B->>DB: BEGIN; lock R1; revoke R1/S1
    B->>DB: SELECT active LabSession (T1 行未提交，不可见) → 0
    B->>DB: UPDATE users SET session_epoch=1 (flush at commit)
    Note over B,DB: 阻塞在 T1 的 users 行锁（wait_event=Lock）
    A->>DB: COMMIT（LabSession ready 落库）
    B->>DB: UPDATE users 继续; COMMIT; terminate 查询不会再执行
    Note over DB: 认证撤销正确，但 ready LabSession 残留、容器未被停止
```

### 5.3 当前代码的锁获取顺序（关键路径）

| 操作 | 代码位置 | 取得的主要锁/事务边界 | 未做/隐式点 |
|---|---|---|---|
| login | `auth/router.py:56-115` | `SELECT users ... FOR UPDATE`（61），随后插入 refresh/auth 行，109 commit | 显式锁 users，是串行化点；dummy Argon2 在锁内 |
| refresh 正常轮换 | `auth/router.py:118-200` | `SELECT refresh_tokens ... FOR UPDATE`（126-131）；更新 R1、插入 R2、插入 AuthSession；194 commit | **无显式 users 锁**；插入 R2/S2 间接取得 users 的 FK `FOR KEY SHARE` |
| refresh 重放 | `auth/router.py:169-183` | 持有 R1 行锁；全量 UPDATE refresh/auth；外部 terminate；bump user；182 commit | 同步调用 Docker/Agent 在事务内（Phase 3 议题） |
| logout | `auth/router.py:273-351` | 锁 R1（283-289）；更新 R1/S1；commit（344-345）；commit 后再 disconnect WebSocket | **无显式 users 锁**；不跟随 `replaced_by_id`；Bearer 查询为普通 SELECT（`_active_bearer_identity` 224-247） |
| logout-all | `auth/router.py:354-399` | 锁 R1（361-367）；全量撤销；terminate；bump；commit | 旧 R1/S1 被认定为无效凭据 → 322-333 跳过；**无显式 users 锁** |
| change-password | `auth/router.py:410-427` | 依赖 `get_current_user` 普通读；UPDATE users；UPDATE refresh/auth；terminate；bump；commit | **无显式 users/refresh 行锁**；对 refresh 的集合 UPDATE 受 READ COMMITTED 快照限制 |
| reset-password | `auth/router.py:430-492` | `SELECT users target FOR UPDATE`（436）；改密；全量撤销；terminate；bump；commit | 显式锁 users；与 refresh 的 FK KEY SHARE 冲突形成隐式串行化 |
| admin 停用/改角色 | `administration/router.py:122-172` | `SELECT users target FOR UPDATE`（129）；更新字段/角色；156-160 全量撤销/terminate/bump；171 commit | 显式锁 users |
| terminal launch | `sessions/service.py:159-300` | `SELECT users FOR UPDATE`（184）；插入 Workspace/LabSession；外部 create_sandbox；置 ready；296 commit | 锁在 commit 时释放；logout-all 的 terminate 看不到未提交/提交较晚的会话 |
| terminal-auth | `sessions/router.py:396-467`、`security.py:157-200` | 普通 SELECT AuthSession/LabSession/User；必要时更新 LabSession.updated_at 并 commit | 无 FOR UPDATE；鉴权在读取时刻成立 |

PostgreSQL 锁语义要点（本轮实测相关）：

- READ COMMITTED 下，`UPDATE ... WHERE` 等锁结束后会对被并发修改的行重新检查 WHERE；但**新插入的行若不在该语句快照中则不会被此语句看到**，所以 refresh 插入 R2 与 change-password 的集合 UPDATE 交错会漏掉 R2。
- 插入带外键的子行（`refresh_tokens.user_id`、`auth_sessions.user_id`）会在父行 `users` 上取得 `FOR KEY SHARE`；该锁与 `SELECT ... FOR UPDATE` 冲突（因此 reset/admin 路径被隐式串行化），但与不修改 key 列的普通 UPDATE（`FOR NO KEY UPDATE`，例如 change-password 写 password_hash/session_epoch）不冲突。
- 因此“有没有显式锁 users”决定了当前行为：reset/deactivate/role-change 被隐式保护，logout/logout-all/change-password 没有。

## 6. 问题清单（按优先级）

| 编号 | 级别 | 现象 | 触发条件 | 位置 |
|---|---|---|---|---|
| M01-P1-01 | P0 | logout 后 R2/S2/A2/terminal 授权仍有效 | refresh 先提交，logout 携旧 R1 并发 | `auth/router.py:118-200, 273-351`；`auth/service.py:133-150, 239-243` |
| M01-P1-02 | P0 | logout-all 返回 ok 但零撤销、epoch 不递增、容器不停 | refresh 先提交，logout-all 携旧 R1/S1 并发 | `auth/router.py:354-399`（尤其 361-381, 382-397） |
| M01-P1-03 | P0 | change-password 后 R2 仍可 refresh 恢复新会话 | refresh 先提交，change-password 并发 | `auth/router.py:410-427`；`auth/service.py:245-248` |
| M01-P1-04 | P0/P1 | logout-all 与 launch 竞态留下 ready LabSession、容器未停止 | 两种交错均可 | `sessions/service.py:76-119, 159-300`；`auth/router.py:382-397` |
| M01-P1-OBS | 观察项 | reset/停用/改角色当前因隐式 FK KEY SHARE 串行化而通过，非显式保证 | refresh 先提交且 admin/reset 先执行 `SELECT users FOR UPDATE` | `auth/service.py:98-110`（`issue_refresh_token`）、`auth/service.py:189-201`（`issue_access_session`）插入子行；`auth/router.py:436`、`administration/router.py:129` |

已知环境限制：

- Agent/Docker 为测试 stub，本轮只验证数据库事务/锁与 API 语义；真实容器停止耗时与 WebSocket 行为不在本轮范围。
- 本地通过 pgserver 的 PostgreSQL 16.2 执行（测试库 UTF8）；CI 使用 `postgres:16-alpine` 官方镜像，需在 GitHub Actions 上跑一次确认。
- `pg_stat_activity`/`pg_locks` 只用于确认等待状态；测试排序由 CommitGate/事件控制，无 sleep 猜序。

## 7. Phase 2 修复建议

按风险与依赖关系排序：

1. **统一用户级串行化锁（首要）**
   - 所有会改变用户认证状态的操作，在事务最开始获取同一用户的互斥锁：`SELECT users ... FOR UPDATE`（或按 user_id 的 `pg_advisory_xact_lock`），固定顺序 `User → RefreshToken → AuthSession → LabSession`。
   - 覆盖：`refresh`、`logout`、`logout-all`、`change-password`，并保持 `login`/`reset-password`/`admin_update_user`/`launch_or_resume_session` 现有顺序与该顺序一致。
   - `refresh` 若先按 token hash 读 refresh 行确定 user_id（不加锁），必须在锁 users 之后重新以 `FOR UPDATE` 读取/校验该行，不能使用加锁前读到的状态；锁内重新确认 user active、token 未撤销/未过期。
   - 删除对“FK KEY SHARE + SELECT FOR UPDATE”隐式串行化的依赖；加锁应显式且可文档化。
2. **登出语义改为链感知，并在锁内执行**
   - `logout`：在 user 锁内沿 `replaced_by_id` 找到该 refresh 链的当前后继（对 Cookie 与 Bearer 所属 `refresh_token_id` 都适用），一并吊销链上后继及其全部 AuthSession，并收集所有相关 jti 供 WebSocket 断开；仍保持“当前会话登出不影响其他设备、不停止共享容器”。
   - `logout-all`：在 user 锁内识别被并发轮换的 Cookie/Bearer 并映射到当前有效后继后执行全量撤销；对随机/过期/非轮换吊销的无效凭据仍不产生撤销副作用（防止误触发）。返回 ok 时必须保证所有该用户 refresh/AuthSession 已撤销、epoch 已递增、终止流程已被安排。
   - 所有撤销/改密事务内不要依赖 Phase 3 的 Outbox；Phase 2 先保证数据库状态正确。
3. **change-password/reset/admin 在统一锁内复核触发凭据并全量撤销**
   - `change-password` 取得 user 锁后复核当前 AuthSession jti 仍有效，再执行撤销与提交；避免并发请求在撤销前通过 `get_current_user` 后“带旧凭据完成操作”。
   - `reset-password`、`admin_update_user` 已有 `SELECT users FOR UPDATE`，保持。
4. **launch_or_resume_session 在 user 锁内复核认证仍有效**
   - 现有 `get_current_user` 在进入 service 前完成；拿到 user 锁后需重新检查本次请求的 AuthSession jti / `session_epoch` 是否仍有效（例如把 auth_jti 传入 service 或由调用方在锁内校验）；若 logout-all 已先提交，应直接 401/中止且不创建容器。
   - logout-all 在 user 锁内执行 terminate，确保先 launch 的交错下能看到已提交的 LabSession 并将其停止；或通过后续持久化清理弥补（但最终状态必须满足测试）。
5. **把本套 19 个 PostgreSQL 用例作为 Phase 2 验收门禁**
   - 目标：`REQUIRE_POSTGRES_TESTS=1 TEST_DATABASE_URL=... pytest -q -m postgres` → **19 passed**。
   - 在 GitHub 仓库设置中把 `postgres-concurrency` job 设为 PR 必需检查（branch protection / ruleset）；本轮已添加 PR 触发的 job 与 `REQUIRE_POSTGRES_TESTS=1`，缺失/不可达 PG 会失败而不是跳过。
   - 注意：在 Phase 2 修复合入前，这个 job 在当前代码基线上会**红**（5 failed），这正是“先证明问题”的预期状态。
6. **后续（Phase 3）**
   - 本报告的 4 组问题都先用 Phase 2 的锁/事务语义修复；之后再按既定计划引入 Outbox + Worker 移出事务内 Docker/Agent 调用（对应先前 M01 审计的 AUD-08/AUD-09 残留）。本轮未引入 Outbox。

## 8. 非目标与未验证项

- 未修改认证业务逻辑、API 协议、安全校验。
- 未引入 Outbox / Worker 改造。
- 未用 SQLite 结果替代任何 PostgreSQL 并发结论。
- 未在真实 Docker/Agent/Nginx/浏览器环境执行；容器停止和 WebSocket 仅用 stub 验证调用意图。
- 本地 GitHub Actions 未执行（环境无 Docker）；CI job 需在 push/PR 时由 GitHub 运行确认。

## 9. 本地验证记录（2026-12-27）

```text
PostgreSQL: 16.2 (pgserver bundled), database ospilot_test ENCODING=UTF8

# 带真实 PostgreSQL 连续运行两次，失败用例完全一致
TEST_DATABASE_URL=postgresql+psycopg2://postgres@127.0.0.1:4848/ospilot_test \
REQUIRE_POSTGRES_TESTS=1 pytest -q -m postgres
第 1 次：5 failed, 14 passed, 1 warning in 16.82s
第 2 次：5 failed, 14 passed, 1 warning in 17.62s

失败的 5 个用例：
- test_refresh_vs_current_session_logout[refresh]
- test_refresh_vs_logout_all[refresh]
- test_refresh_vs_change_password[refresh]
- test_terminal_launch_vs_logout_all[launch]
- test_terminal_launch_vs_logout_all[logout-all]

# 无 TEST_DATABASE_URL：postgres 用例全部跳过（19 skipped），不静默用 SQLite 代替
pytest -q
110 passed, 21 skipped, 1 warning in 9.22s
  （21 skipped = 19 个 postgres 用例 + 2 个既有跳过）

# REQUIRE_POSTGRES_TESTS=1 但未提供 URL
19 errors（fixture 直接失败，不会伪装成通过）
```
