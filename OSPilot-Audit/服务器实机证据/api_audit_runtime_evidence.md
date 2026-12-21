# API 接口核对运行时证据（2026-12-20）

> 本文件保留接口核对过程中的关键运行时证据；不含口令、token 或生产库敏感数据。  
> 核对在 A 机（81.70.224.98）上的隔离测试栈执行：独立测试数据库 `ospilot_audit_e2e`，API/Worker 使用与生产一致的 `ospilot-api:dev` 镜像，连接生产 A 的 `ospilot-agent:dev`；测试期间禁用 B 节点（`AGENT_URL_B=""`）。

## 1. 覆盖与统计

- 外部 OpenAPI：79 条路径、100 个操作。
- 测试 harness 实际调用了 100/100 个操作；不存在 `missingOperations`。
- HTTP 状态层：所有调用的状态码均符合预期；`failedCalls=[]`。
- 逻辑检查：`logicalFailures` 共 3 条，分别为两条 golden-run 的 `goldenPassed=false` 和一条 internal terminal-auth 的 204 后连接重置。
- 接口结论分布（见 `api_result_table.md`）：
  - 通过：82
  - 通过*（接口成功，但关联判分/重判 run 为 worker_error）：13
  - 功能失败（golden-run）：2
  - 正常流程阻塞（题目发布）：2
  - 异常（internal terminal-auth）：1

## 2. Worker 判分失败证据

隔离测试库在本次核对中产生了 5 个新的 `grade_runs`：

```text
run_status       error_code           count
error            audit_forced_failure 1
error            worker_error         4
```

- 4 个非人为强制的 run 均为 `worker_error`，包括：
  - 初次提交判分；
  - 自动重判；
  - 自动重判批次重试；
  - 手动重判 / 申诉重判。
- 自动重判批次最终状态为 `failed`。
- 每个失败 run 的 `grade_events` 中均出现类似错误：

```text
(psycopg2.errors.UniqueViolation) duplicate key value violates unique constraint "uq_grade_event"
DETAIL:  Key (grade_run_id, seq)=(<run-id>, 2/3) already exists.
```

根因对应代码：

- `services/api/app/db.py`：`SessionLocal = sessionmaker(..., autoflush=False, ...)`。
- `services/api/app/worker.py:178-194`：`add_event()` 通过 `max(GradeEvent.seq)+1` 计算序号并 `db.add()`，但两个事件间没有 flush。
- `services/api/app/worker.py:288-306`：`process_run()` 连续调用 `add_event(stage running)` 和 `add_event(progress)`，随后才 `db.commit()`。由于 `autoflush=False`，第二次查询看不到第一条待插入事件，两个事件得到同一个 `seq`，提交时唯一约束冲突。
- 异常路径再次插入 error 事件，最终 run 落到 `worker_error`。

生产库的 21 个已 `done` 的历史 run 全部发生在 2026-12-14 至 2026-12-15；2026-12-20 部署之后没有新的已成功 run。生产与测试容器中 `worker.py`、`main.py`、`db.py` 的 SHA-256 完全一致。

## 3. Golden-run 失败证据

隔离测试库中对新导入题目的草稿版本执行两次 golden-run，HTTP 状态均为 200，但结果均为：

```json
{
  "goldenPassed": false,
  "result": {
    "status": "error",
    "errorKind": "snapshot_extract_failed",
    "score": null,
    "maxScore": 100
  }
}
```

根因证据：

- 生产 agent 以容器方式运行，只能看到挂载的 `/data/oslab` 等路径；`_build_golden_snapshot()` 把黄金快照创建在 agent 容器的 `/tmp/ospilot-golden-*/snapshot.tar.zst`。
- `_run_grade_container()` 将该路径直接作为 Docker bind source 传给 Docker daemon。daemon 在宿主机上解析该路径，宿主机没有此文件，于是自动创建了同名目录。
- 现场核验：
  - 宿主机 `/tmp/ospilot-golden-*` 下出现的是目录 `snapshot.tar.zst/`；
  - agent 容器内的同一路径下才是 `snapshot.tar.zst` 文件；
  - 用 agent 实际生成的快照文件和同一 `ospilot-toolchain:dev` 镜像，把快照放到宿主机可见路径后手动运行 grader，结果为 `status=done, score=100`。因此不是题包、参考解或 grader 镜像问题，而是快照路径对 Docker daemon 不可见。
- 对照代码：`services/agent/app.py:886-961`（构建快照）和 `services/agent/app.py:726-791`（把快照作为 bind source 创建 grader 容器）。

## 4. Internal terminal-auth 响应异常证据

测试 API 容器日志中出现：

```text
unhandled API exception path=/api/v1/internal/terminal-auth
...
RuntimeError: Response content longer than Content-Length
```

- 客户端收到 204 状态后，同一连接上的下一次请求被重置（`ReadError: [Errno 104] Connection reset by peer`）。
- 代码位置：`services/api/app/main.py:3078-3080`，该路由对 204 使用 `JSONResponse(status_code=204, content=None)` 并附加 `X-Agent-Upstream`。
- 生产与测试的 `main.py` 哈希一致；该问题为当前版本响应构造缺陷，不是测试请求特例。

## 5. 其他结果

- 2 个导出任务状态均为 `done`（含一个经测试库强制失败后重试成功的任务）。
- 测试期间所有新建/重试判分均为 error；因此导出、成绩册、SSE 等接口虽然能够正常返回，但成绩数据受 worker 缺陷影响。
- 隔离测试结束后已删除测试容器、测试数据库和 A/B 上的测试 labs/workspaces/snapshots/exports；生产库仍为 7 用户、21 个历史 grade run、5 题、8 个题目版本，生产 API `/api/v1/healthz` 返回 200。
