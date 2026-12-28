# M03 Phase 2B-1：Fence / Worker 原子性整改报告

- 日期：2026-12-28
- 基线：分支 `M2`，HEAD `dbf57d57463304f58811527b3b8591bd4383e00c`（与 `main` / `origin/main` 一致）
- 范围：NodeFence generation、GradeRun claim 绑定 generation、Worker 最终提交原子校验、Fence 取消全部非终态 GradeRun、TestResult 残留修复、对应模型/Alembic 迁移/真实 PostgreSQL 回归测试。
- 明确未处理：Session 创建/恢复 TOCTOU、Outbox 消费者、Agent 清理闭环、容量调度、环境档案、Platform Settings、Agent API、Redis/MQ。
- 结论：本阶段目标已实现；真实 PostgreSQL 16.2 下 M03 全部用例连续 3 轮通过（18 passed × 3），全量测试通过（179 passed, 2 skipped）；正式 Alembic `upgrade head` / `downgrade b2c3d4e5f6a7` / 再 upgrade 均通过，保留存量数据。

## 1. 修改前后的数据流

### 1.1 修改前

```text
Fence（set_node_fence）
  db.get(NodeFence)                         # 无强制行锁/无 generation
  fenced = true
  只查询/取消 GradeRun.status == "queued"   # preparing/running 保留旧 lease
  Agent stop 在 DB 事务内同步调用（失败被吞）
  commit

Claim（claim_run）
  db.get(NodeFence) 只检查 fenced 布尔值
  SELECT GradeRun ... FOR UPDATE SKIP LOCKED（queued 或过期 preparing/running）
  写 lease_token / lease_expires_at，状态置 preparing，commit
  # 不记录节点代次

Worker（process_run）
  新 Session db.get(GradeRun)（第一次读取）
  置 running、延长 lease、commit
  同步调用 Agent（事务外）
  Agent 返回后 db.get(GradeRun)          # 可能命中 identity map 旧对象
  只比较 lease_token/非终态
  先构造/写入 TestResult（在最终 Fence 验证之前）
  db.get(NodeFence) 只查 fenced 布尔值
  写 done/score/current 指针 → commit
```

实际问题（由 Phase 2A 复现）：Fence→Unfence 后旧 Worker 仍可提交；Fence 先提交而 Worker 已停在 COMMIT 前仍可提交；旧 Worker 可覆盖新 Worker 重领后的 preparing；Fence 取消/取消分支可能残留 TestResult。

### 1.2 修改后

```text
Fence（set_node_fence）
  lock_node_fence(db, node_id)
    INSERT INTO node_fences(node_id,fenced,generation) VALUES(node,false,0)
      ON CONFLICT (node_id) DO NOTHING
    SELECT * FROM node_fences WHERE node_id=:node FOR UPDATE  # 节点行锁，事务内保持
  if fenced:
    generation = generation + 1            # 每次成功 Fence 都递增，同一事务
    清理 sessions / SandboxInstance（原有逻辑；Agent 清理仍在后续阶段处理）
    SELECT GradeRun WHERE node_id=:node AND status IN (queued, preparing, running)
      ORDER BY id FOR UPDATE              # 锁顺序 NodeFence -> GradeRun
    全部置 cancelled, error_code=node_fenced, finished_at=now,
      lease_token=NULL, lease_expires_at=NULL
  audit(node.fence/node.unfence, after includes generation)
  commit                                   # NodeFence + Run 失效 + 审计原子提交

Unfence
  只置 fenced=false / reason / updated_by / updated_at / audit
  generation 不重置、不递减

Claim（claim_run，单事务）
  fence = lock_node_fence(db, WORKER_NODE)  # 同一把节点行锁；确保行存在
  if fence.fenced: rollback; return None
  node_generation = fence.generation
  SELECT GradeRun ... FOR UPDATE SKIP LOCKED（queued 或租约已过期的 preparing/running）
  if none: rollback; return None
  写 status=preparing, worker_id, node_id, lease_token, lease_expires_at,
     node_generation=node_generation, attempts+1
  写 stage 事件，commit
  # 与 Fence 串行化；已被取消的 run 不在候选状态内

Worker（process_run）
  开始事务（Agent 调用前）
    _lock_claimed_run:
      lock_node_fence -> SELECT GradeRun FOR UPDATE populate_existing
      校验 lease_token、status∈(preparing,running)、node_id、
           fenced=false、node_generation 非 NULL 且 == fence.generation、
           lease 未过期
      失去所有权 => rollback，无写入
      所有权仍在但被 Fence/代次/租约失效 => 记录安全终态，无成绩/无结果，commit
    校验 submission/snapshot；写 running、延长 lease、事件，commit
      （释放 NodeFence/GradeRun 行锁，然后调用 Agent）
  Agent 调用（事务外）
  Agent 返回后：所有分支均进入同一种“新鲜锁定 + 校验”事务
    _lock_valid_running_run:
      lock_node_fence -> SELECT GradeRun FOR UPDATE populate_existing
      校验 status=="running"、lease_token==当前 Worker、node_id、
           fenced==false、node_generation 非 NULL 且 == fence.generation、
           lease_expires_at 未过期
      - 失去所有权（token/终态/不存在）：rollback，无写入、不覆盖新 Worker
      - 仍有所有权但失效：只写安全终态（cancelled/node_fenced、
        cancelled/node_generation_missing、error/lease_expired 等），清 lease，
        写 error 事件并 commit；绝不写 score/TestResult/current
      - 全部通过：才进入最终写入（同一事务、锁保持到 commit）
          score 上限校验（基于新鲜 max_score）
          image_digest / 删除旧 TestResult / 新增 TestResult
          progress/test/done 事件
          status=done, score, by_layer, finished_at, lease_token=NULL, lease_expires_at=NULL
          锁 AssignmentQuestion 校验当前版本，更新 Submission.current_grade_run_id
          原子 commit
  timeout / 非 done / Agent 异常 / package-sync 重试 / 外层异常：
    全部先走 _lock_valid_running_run，再改状态；不再使用旧 ORM 缓存做归属判断
```

## 2. Generation 状态转换规则

| 对象/事件 | 规则 | 代码位置 |
|---|---|---|
| `NodeFence.generation` 初值 | `BIGINT NOT NULL DEFAULT 0`；NodeFence 行通过 `lock_node_fence` 幂等创建（行不存在则 INSERT ON CONFLICT，再 SELECT FOR UPDATE） | `models.py:113-125`；`node_scheduler.py:49-68`；迁移 `c4f5a6b7d8e9_...py` |
| Fence 成功执行 | 每次 `set_node_fence(..., fenced=True)` 在**同一事务**持有 NodeFence 行锁后 `generation = generation + 1`；重复 Fence 继续递增 | `node_scheduler.py:143-156` |
| Unfence | 只将 `fenced=false`，`generation` 不变、不递减；审计记录相同 generation | `node_scheduler.py:143-225` |
| Claim | 在同一事务锁 NodeFence 并读取当前 `generation`，写入 `GradeRun.node_generation`；状态 queued→preparing | `worker.py:357-404`（`run.node_generation = node_generation` 行 394） |
| 重新领取过期任务 | 只对租约过期的 preparing/running（或 queued）重新 claim 时重新绑定**当前** generation 和新 lease_token；旧 token 立即失效 | `worker.py:357-404` |
| Fence 取消 | 对该节点所有 queued/preparing/running：`status=cancelled`、`error_code=node_fenced`、`finished_at=now`、`lease_token=NULL`、`lease_expires_at=NULL`；`node_generation` 保留旧值用于审计/比对 | `node_scheduler.py:186-208` |
| 最终提交校验 | 要求 `run.node_generation == fence.generation` 且 `fence.fenced == false`（同时要求 status=running、lease_token 匹配、lease 未过期）。NULL 永远不等于当前 generation，不视为当前 | `worker.py:301-352`、`594-638` |
| 历史 GradeRun 兼容 | 迁移后历史行 `node_generation IS NULL`；终态历史行不再处理；queued 在被新 claim 时写入当前 generation；preparing/running 且 lease 已过期可由新 Worker 重领并写入当前 generation；任何 NULL 的旧任务不能走新最终提交（安全拒绝）。旧 Worker 不检查 generation/lease 新鲜度，**滚动混跑不安全：部署前应停止所有旧 Worker/旧 Fence API 实例** | 迁移 docstring；`worker.py:254-352`；本报告 §7 |

不变量：任何在 generation N 被领取的任务，在 Fence 成功（generation→N+1）后都不可能通过最终校验；Unfence 不会把 generation 降回 N，所以旧任务即使重新恢复 schedule 也不会重新有效。新 claim 只能拿到当前 generation。Fence 与 claim 都先锁 NodeFence 行，二者串行。

## 3. Fence 与 Worker 的锁顺序

统一顺序（所有相关事务）：

```text
NodeFence 行锁（FOR UPDATE，lock_node_fence）
        ↓
GradeRun 行锁（Fence：按 id ASC 锁所有非终态；Worker：单行 FOR UPDATE）
        ↓
后续其它锁（Worker 原有 AssignmentQuestion FOR SHARE/READ 等；Fence 原有 sessions/instances 更新）
        ↓
commit / rollback
```

- `lock_node_fence`：`node_scheduler.py:49-68`，PostgreSQL `INSERT ... ON CONFLICT DO NOTHING` + `SELECT ... FOR UPDATE`；NodeFence 行锁是 Fence 与 claim/final commit 的共同序列化点。
- `set_node_fence`：`node_scheduler.py:143-225`，先锁 NodeFence，生成新 generation，再锁并取消 GradeRun（`order_by(GradeRun.id.asc()).with_for_update().populate_existing()`）。
- `claim_run`：`worker.py:357-404`，先 `lock_node_fence`，再 `SELECT ... FOR UPDATE SKIP LOCKED` 锁 GradeRun；持有 NodeFence 行锁直到 preparing commit。
- `_lock_claimed_run` / `_lock_valid_running_run`：`worker.py:254-352`，先 `lock_node_fence`，再 `_lock_run_fresh`（`populate_existing().with_for_update()`，`worker.py:215-224`）。
- 最终提交路径在持有 NodeFence + GradeRun 锁的事务中完成结果写入和 commit；Fence 若先持锁则 Worker 等待并最终看到 cancelled/new generation；Worker 若先持锁并在 Fence 前完成提交，Fence 等待 Worker 释放后执行，结果作为 Fence 前线性化结果保留（已由 T-02 lock-order 用例验证无死锁）。
- Fence 不再只取消 queued；所有 queued/preparing/running 都被 cancel；因此排队任务不会被重新 claim（status 不在 claim 候选），运行中/准备中的 Worker 即使 Agent 返回也无法通过最终状态/租金/代次校验。
- 结果写入前不持有/不检查 Agent HTTP：Agent 调用在事务外（`worker.py:485-500` 区域），避免将远程超时纳入数据库锁窗口；最终锁定/校验/写入为短事务。

## 4. Claim 与最终提交的事务边界

### Claim 事务（`claim_run`，`worker.py:357-409`）

1. 打开 Session → 开始事务。
2. `lock_node_fence`：确保行存在并 `FOR UPDATE`（若行不存在，INSERT 也在本事务内；未领取到任何任务时 rollback 会回滚该行插入，下次重新创建）。
3. 若 fenced：rollback，返回 None。
4. 查询同节点 queued 或 lease 已过期 preparing/running，`ORDER BY queued_at`、`FOR UPDATE SKIP LOCKED`；不存在则 rollback，返回 None。
5. 原子写 `status='preparing'`、`worker_id`、`lease_token`（随机）、`lease_expires_at=now+LEASE_SECONDS`、`node_generation=fence.generation`、`attempts+1`、`started_at`、stage 事件。
6. commit（释放 NodeFence/GradeRun 锁）→ 返回 `(run_id, token)`；任何异常 rollback + 关闭。

### process_run 开始事务（`worker.py:425-476`）

- 通过 `_lock_claimed_run` 锁定 NodeFence→GradeRun 并校验归属、代次、fence、lease。
- 读取 submission/snapshot；缺失时置 error（清 lease）并 commit。
- 置 `status='running'`、延长 lease、写 running/progress 事件，**commit 后释放锁**；此后才调用 Agent（长时间调用不占数据库锁）。[已证实]

### Agent 返回后的各事务边界（`worker.py:493-712`）

所有分支都在进入状态修改前调用 `_lock_valid_running_run`：

- **失去所有权**（run 不存在、lease_token 不匹配、status 非 running）：`db.rollback()`，无任何写入（包括不会提交先前未提交的 digest 事件）。
- **仍有所有权但 Fence/generation/lease 失效**：只写安全终态并 commit（无 score/TestResult/current）：
  - Fence 或 generation 不一致 → `status='cancelled', error_code='node_fenced'`；
  - `node_generation IS NULL`（legacy）→ `status='cancelled', error_code='node_generation_missing'`；
  - lease 过期 → `status='error', error_code='lease_expired'`；
  - node_id 不匹配 → `status='error', error_code='worker_node_mismatch'`。
- **有效**：同一事务继续写最终结果，提交前不再释放锁：
  - score 上限基于锁定的新鲜 `run.max_score` 校验（`worker.py:599-600`）；
  - 先完成全部校验，之后才 `db.query(TestResult).delete()` / `db.add(TestResult(...))`（`worker.py:594-639` 区域）——**不存在取消任务写 TestResult 的路径**；
  - 写 done/score/by_layer/finished_at、清 lease token/expiry；更新 Submission.current_grade_run_id（同一事务）；
  - `db.commit()` 原子提交。
- **Agent exception / timed_out / 非 done**：同一 `_lock_valid_running_run`；仅所有权仍有效且未失效时才改 error/timeout/queued-retry；stale Worker 不能覆盖新 Worker 状态。
- **外层异常**：先 rollback，再用 `_lock_valid_running_run` 重新锁定校验后写 `worker_error`；不会借用旧 identity-map 对象。

> 仍兼容旧测试的说明：`node_is_fenced` 旧 helper 保留在 `worker.py`（当前流程不再使用它作为最终正确性依据），实际判断使用锁定的 NodeFence 行。

## 5. 各修复对应源码位置

| 修复点 | 源码位置 | 说明 |
|---|---|---|
| NodeFence.generation | `services/api/app/models.py:113-125` | BigInteger, default/server_default 0 |
| GradeRun.node_generation | `services/api/app/models.py:415-427` | nullable BigInteger；历史 NULL 表示未知/legacy |
| GradeRun 节点状态索引 | `services/api/app/models.py:416`；迁移 `ix_grade_runs_node_status` | 支撑 Fence 扫描/claim |
| NodeFence 行确保 + 行锁 | `services/api/app/services/node_scheduler.py:49-68`（`lock_node_fence`） | INSERT ON CONFLICT + SELECT FOR UPDATE；供 Fence/Worker 共用 |
| Fence generation 递增/Unfence 不变 | `node_scheduler.py:143-156, 216-229` | 每次 fenced=true 事务内 `+1`；返回/审计包含 generation |
| Fence 取消全部非终态 run + 清 lease | `node_scheduler.py:186-208` | 状态 queued/preparing/running，按 id 顺序 FOR UPDATE；取消清 token/expiry |
| Claim 绑定 generation / 锁顺序 | `worker.py:357-404` | `lock_node_fence` 后 `SKIP LOCKED` 选 run；写 node_generation/lease |
| 新鲜锁读取 helper | `worker.py:215-224`（`_lock_run_fresh`）、`299-352`（`_lock_valid_running_run`）、`254-298`（`_lock_claimed_run`） | `populate_existing + with_for_update`；不依赖 identity map |
| 安全终态（无成绩/结果） | `worker.py:230-252`（`_finish_run_without_result`） | 仅写状态/错误/事件，清 lease，绝不写 TestResult/score/current |
| 最终提交前置校验/TestResult 顺序 | `worker.py:594-639` | 先锁 NodeFence+GradeRun 校验，后写 TestResult/score/done；移除旧的后置 fence 判断 |
| timeout/错误/重试路径新鲜校验 | `worker.py:493-580, 697-712` | 所有 Agent 返回后状态迁移使用 `_lock_valid_running_run` |
| 迁移 | `services/api/alembic/versions/c4f5a6b7d8e9_m03_fence_generation.py` | 加列+索引，可逆 |
| 回归测试 | `tests/postgres/test_m03_p0_fence_worker.py`；`tests/postgres/test_m03_p0_fence_session.py`；`tests/postgres/test_m03_p0_fence_cleanup.py`；`tests/postgres/m03_support.py` | 见 §7/§8 |
| 非 PG Worker 测试 fake 适配 | `tests/test_worker_current_guard.py` | FakeDB 支持 NodeFence 行、GradeRun 查询、populate_existing/execute 及新必填字段；原有当前版本守卫断言不变 |

## 6. 各 T 编号修复前后行为变化

| 测试 | 修复前（Phase 2A 复现） | 修复后（Phase 2B-1 断言） |
|---|---|---|
| T-01 Fence→Unfence→旧 Worker | run `done`、score=10、TestResult 1 条、Submission.current 指向 run；lease token 未失效 | Fence 后 run 立即 `cancelled/node_fenced`，lease_token/expires 清空，score=None，TestResult 0，Submission.current=None；Unfence 后 generation 保持 1、旧 run 仍 cancelled；旧 Worker 最终无任何写入 |
| T-02A Fence 在最终检查前生效 | run cancelled 但 **TestResult 仍 1 条**（取消前已构造）；无 score/current | run cancelled/node_fenced、score/None、by_layer=None、finished_at 设置、lease_token=None、TestResult 0、Submission.current=None |
| T-02B Fence 先完成（并发线程；Worker 仍在判题阶段/未进入最终校验） | Fence 提交后旧 Worker 仍可写 done/score/TestResult/current | Fence 线程完成后 Worker 被唤醒；`_lock_valid_running_run` 看到 run cancelled/token 失效；无成绩、无 TestResult、无 current |
| T-02 lock-order（新增） | 旧实现 Fence 可在 Worker 未提交时提交，随后 Worker 仍写 done | Worker 最终事务持有 NodeFence+GradeRun 锁并停在 COMMIT 前；Fence 线程在 NodeFence 行锁上等待（`wait_for_lock_wait` 验证），无死锁；释放后 Worker 先提交 done，Fence 后提交并保留 done（合法线性化，run.node_generation=旧代次，但 Fence 后不再改终态） |
| T-02C Worker 先完成、Fence 后执行 | run done 保留 | 保持：run done、score=10、TestResult 1、current 指向 run；Fence 只递增 generation，不改终态结果 |
| T-03a identity map 机制 | `db.get` 返回旧对象、原生 SELECT 见新值、populate_existing 刷新 | 保留该机制测试（ORM 行为不变；Worker 现通过 FOR UPDATE + populate_existing 避免直接使用旧对象） |
| T-03b 旧 Worker 覆盖新 Worker 重领 | 旧 Worker 写 done/score/TestResult/current，覆盖 Worker2 preparing；lease_token 仍 token2 | 旧 Worker 最终锁定校验发现 token 不匹配/status=preparing，rollback 无写入；run 保持 `preparing`、token2、attempts=2、score=None、TestResult 0、current=None |
| 新 claim 并发 1（Fence first → claim） | claim 会重新拿到？旧 Fence 只取消 queued 且无代次，行为不安全 | Fence 先提交（gen=1、run cancelled）；`claim_run()` 返回 None；run 保持 cancelled/node_fenced，lease_token=None |
| 新 claim 并发 2（claim 先持 NodeFence 锁、Fence 等待） | 无 generation；Fence/claim 可交错，claim 的 run 可继续 | claim 事务在 NodeFence 行锁内停驻 COMMIT 前，Fence 线程等待并被 `wait_for_lock_wait` 观测；释放后 claim 先提交 preparing（gen=0），Fence 随后 gen=1 并将 preparing→cancelled/node_fenced、清 token；旧 token 调 `process_run` 不调用 Agent、无结果 |
| 新 claim 并发 3（两个 Worker 同抢一个 run） | 未测/仅依赖 SKIP LOCKED | NodeFence 行锁 + FOR UPDATE SKIP LOCKED 下恰好一个 Worker 获得 claim；run preparing、token 唯一、attempts=1、node_generation=0 |
| T-04 Session 创建 TOCTOU | Phase 2A 复现成功（Fence 后新会话 ready） | **本阶段未修改**；`test_m03_p0_fence_session.py` 仍作为复现测试通过（按阶段边界保留，Phase 2B-2 处理） |
| T-05 stopped 恢复/Fence 并发、容量健康绕过 | Phase 2A 复现成功 | **本阶段未修改**；Session 恢复逻辑未变，测试仍复现；Phase 2B-2 处理 |
| T-06 Agent stop 失败 | DB terminated/stopped、容器运行、无清理任务 | **本阶段未修改**；Outbox/Agent 清理属后续阶段，测试仍复现 |
| T-07 Fence 后 API 退出无恢复 | 无 Outbox/重启后 reaper 不处理 | **本阶段未修改**；Outbox 后续阶段，测试仍复现 |

## 7. Alembic migration 内容与兼容策略

新增迁移文件：`services/api/alembic/versions/c4f5a6b7d8e9_m03_fence_generation.py`

- `revision = c4f5a6b7d8e9`
- `down_revision = b2c3d4e5f6a7`
- `upgrade()`：
  1. `node_fences.generation BIGINT NOT NULL DEFAULT 0`
  2. `grade_runs.node_generation BIGINT NULL`
  3. 索引 `ix_grade_runs_node_status (node_id, status)`
- `downgrade()`：
  1. drop index `ix_grade_runs_node_status`
  2. drop `grade_runs.node_generation`
  3. drop `node_fences.generation`
- 加法迁移，不删除现有字段/数据；不在迁移中强行回填 grade_runs，也不 seed 节点行（应用 `lock_node_fence` 幂等创建，避免触碰未知存量行）。
- **回填规则**：存量 NodeFence 行的 `generation` 由列默认得到 0；存量 GradeRun 的 `node_generation` 保持 NULL，表示未知/legacy，绝不作为当前 generation。历史终态不再 claim；queued 下次由新 Worker claim 时绑定当前 generation；preparing/running 若租约过期可由新 Worker 重新 claim 并绑定当前 generation；NULL 旧任务在最终校验时被安全拒绝（`node_generation_missing`/非 running 等），不写成绩。
- **滚动部署兼容**：旧 Worker（不检查 lease 新鲜度/generation）与旧 Fence API（不递增 generation/不取消 preparing、running）与新逻辑混跑不安全。部署本阶段代码前必须停止所有旧 Worker（以及会写 Fence/claim 的旧 API 实例），确认无旧进程后再启用新 Fence 语义；本阶段不宣称支持无停机混跑。建议迁移先执行（增列向后兼容），然后在维护窗口切换并重启新代码；降级同样需先停止新 Worker 再回退 schema。
- **实际迁移验证（独立库 `ospilot_test_m03_mig`，PostgreSQL 16.2）**：
  1. 在旧 head `b2c3d4e5f6a7` 创建 schema；
  2. 插入存量数据：`node_fences(A, fenced=true, reason='preexisting legacy fence')`；一条 `grade_runs(status=running, node_id=A, lease_token=legacy-token, node_generation 尚未存在)`；
  3. `alembic upgrade head` → current `c4f5a6b7d8e9 (head)`；校验列类型/默认：`node_fences.generation bigint NOT NULL default '0'`，`grade_runs.node_generation bigint NULL`，索引 `ix_grade_runs_node_status` 存在；存量 A 行 `fenced=t, generation=0`；存量 grade_runs `node_generation IS NULL`；
  4. `alembic downgrade b2c3d4e5f6a7` → 两列与索引计数为 0；存量 `node_fences` 1 行、`grade_runs` 1 行仍存在（数据保留）；
  5. 再次 `alembic upgrade head` → 列/索引恢复，存量行 `generation=0`、`node_generation IS NULL`。
- 没有使用 `Base.metadata.create_all()` 代替正式迁移测试；上述步骤实际执行 Alembic 链。

## 8. 真实 PostgreSQL 测试结果

- 本地隔离 PostgreSQL 16.2（`D:\m03_pg16_bin` 官方 pgserver 二进制），端口 55433，数据库 `ospilot_test_m03`，UTF8；Python 3.12.14 / SQLAlchemy 2.0.36 / pytest 9.2.0；仅 stub Agent HTTP（`worker.grade_run`、`node_scheduler.stop_sandbox`、session 测试的 create/delete），Worker claim/process、Fence、ORM、PostgreSQL 行锁/事务/唯一约束均真实执行。
- 命令：

```powershell
$env:TEST_DATABASE_URL='postgresql+psycopg2://postgres@127.0.0.1:55433/ospilot_test_m03'
$env:REQUIRE_POSTGRES_TESTS='1'
.\.venv\Scripts\python.exe -m pytest -q -m postgres `
  tests/postgres/test_m03_p0_fence_worker.py `
  tests/postgres/test_m03_p0_fence_session.py `
  tests/postgres/test_m03_p0_fence_cleanup.py
```

- 结果（连续 3 轮）：

```text
18 passed in 11.99s
18 passed in 12.24s
18 passed in 11.74s
```

- 全量回归（PostgreSQL 启用）：

```text
179 passed, 2 skipped, 1 warning in 50.80s
```

（2 skipped 为既有 Windows 平台限制项：bootstrap 文件模式、grader symlink 权限，与本阶段无关。）
- 本轮测试执行后已验证迁移 upgrade/downgrade；本地 55433 测试 PostgreSQL 实例可在验证结束后停止。

## 9. 未解决问题与所属后续阶段

1. **Session 创建/恢复与 Fence 的 TOCTOU**：`services/api/app/modules/sessions/service.py` 未改；新会话/恢复可在 Fence 提交后继续写 ready/重建容器（Phase 2A T-04/T-05 复现测试仍通过）。归属 **Phase 2B-2（Session/容量一致性）**，不得误认为本阶段已修复。
2. **Outbox/Agent 清理闭环**：Fence 仍在事务内同步调用 Agent stop、失败被吞、无持久化清理任务/重试；T-06/T-07 复现测试仍通过；`M03_05` 中“无 outbox/cleanup 表”的断言仍成立。归属 **Phase 2B-2/后续 Outbox 阶段**。
3. **容量调度/恢复准入**：已有 session/workspace 恢复绕过容量/健康（T-05b 仍复现）；Agent 总容量硬限制/单节点 IDE 预检未改。归属 **P1 阶段**。
4. **环境档案与平台配置**：版本并发、digest 锁定、最后 active、配置 Schema/运行时加载均未动。归属 **P2/P3 阶段**。
5. **旧版本滚动兼容**：本阶段要求停止旧 Worker/旧 Fence API 后再部署；如需零停机混跑，需要额外兼容层/双写协议，未在本阶段实现。
6. **其余未测边界**：真实 Agent HTTP/Docker/WebSocket 清理、Worker 心跳续租（当前 lease 在 claim/running 时设置，无周期续租；本阶段未改 lease 时长策略）、真实 OS 强杀任意指令点等；归属后续集成/运维验证。
7. **`node_is_fenced` 旧 helper**：保留但不再作为最终安全依据；真正安全校验使用 `lock_node_fence` + generation + lease/status。后续如清理无用 helper 可在独立重构中处理，避免顺手删除。
8. **Fence 中 Agent stop 仍在数据库事务内**：未在本阶段重构（遵守禁止项），可能保留锁等待时间较长；后续 Outbox 阶段迁移为事务后异步清理。

## 10. 修改文件清单与 Git diff 摘要

### 本阶段修改（业务/模型/迁移/测试/报告）

- 修改 `services/api/app/models.py`：新增 `BigInteger` 导入、`NodeFence.generation`、`GradeRun.node_generation`、`ix_grade_runs_node_status` 索引。
- 修改 `services/api/app/services/node_scheduler.py`：`lock_node_fence`、Fence generation 递增/审计/返回、全部非终态 GradeRun 取消并清 lease。
- 修改 `services/api/app/worker.py`：claim 锁 NodeFence/绑定 generation；fresh FOR UPDATE helpers；开始/最终/错误/超时路径锁定校验；安全终态；TestResult 仅在最终校验后写入；`node_generation`/lease 清理。
- 新增 `services/api/alembic/versions/c4f5a6b7d8e9_m03_fence_generation.py`。
- 重写 `tests/postgres/test_m03_p0_fence_worker.py` 为安全断言（9+1 个 worker/fence 用例，含 T-01/T-02A/T-02B/T-02C/T-02lock/T-03a/T-03b/3 个 claim 并发用例）；`tests/test_worker_current_guard.py` 适配 FakeDB（NodeFence 行、GradeRun query、populate_existing/execute、新必填字段）。
- 新增本报告 `M03_06_Phase2B1_Fence_Worker整改报告.md`。
- `tests/postgres/test_m03_p0_fence_session.py`、`tests/postgres/test_m03_p0_fence_cleanup.py`、`tests/postgres/m03_support.py` 未修改（仍用于未解决的后续阶段复现）。
- Phase 2A 已有报告/测试文件保留；未修改 M02/M04 文件、Session service、Agent API、环境档案/PlatformSettings、容量调度。

`git diff --stat`（仅本阶段已跟踪业务/测试文件；行数来自本轮最终状态）：

```text
 services/api/app/models.py                  |  14 +-
 services/api/app/services/node_scheduler.py |  56 +++++-
 services/api/app/worker.py                  | 280 ++++++++++++++++++++++------
 tests/test_worker_current_guard.py          |  27 ++-
 4 files changed, 302 insertions(+), 75 deletions(-)
```

未跟踪新增（本阶段）：

```text
 services/api/alembic/versions/c4f5a6b7d8e9_m03_fence_generation.py
 tests/postgres/test_m03_p0_fence_worker.py（重写内容，原为 Phase 2A 未跟踪文件）
 M03_06_Phase2B1_Fence_Worker整改报告.md
```

工作区并行状态：仍存在 M02/M04 并行改动（如 `services/api/app/modules/administration/router.py`、`administration/service.py`、`modules/courses/*`、`modules/questions/*`、`question_import.py`、`apps/web/src/ConsolePages.tsx`、`TeacherWorkspace.tsx`、`M02_*`、`M04_*`、`tests/postgres/test_m02_*`、`test_m04_*` 等）；均未被本阶段修改、覆盖或回滚。本阶段仅对上述列出的 M03 文件、新迁移、M03 测试与报告做了写入。
