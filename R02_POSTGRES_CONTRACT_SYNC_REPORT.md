# R-02 PostgreSQL 测试契约同步报告

- 日期：2027-01-02
- 分支：`integrate/m2-origin-main-20270102`
- 方案：A，保留远程提交并发限流规则，将旧 R-02 测试同步为当前生产契约
- 结论：**PASS**

## 1. 原测试失败原因

修复前，在真实 PostgreSQL 16.16 上运行完整 PostgreSQL 套件的结果为：

```text
71 passed, 1 failed
```

唯一失败为：

```text
tests/postgres/test_r02_submission_workspace_usage_postgres.py:342
test_concurrent_submissions_same_workspace_keep_max_usage_and_attempts_real_postgres
```

该旧测试同时启动两个同学生、同作业题的提交请求，并断言两者都返回 `202 queued`。合并远程代码后，提交接口会在创建提交前检查同一学生同一题是否已有 `queued/preparing/running` 状态的判分运行。第一次提交提交事务后，该运行处于 `queued`，第二个并发请求获得 workspace 行锁后返回：

```json
{
  "status": 409,
  "detail": "GRADE_IN_FLIGHT"
}
```

这是远程新增服务端限流规则生效的结果，不是锁、事务或数据库持久化故障。原测试期望的第二个 `202 queued` 与当前生产契约互斥。

## 2. 新旧业务契约差异

| 场景 | 旧 R-02 契约 | 当前生产契约 |
|---|---|---|
| 同一学生同一题空闲时的首次提交 | `202 queued` | `202 queued` |
| 已有 `queued/preparing/running` 判分时的另一提交 | 期望 `202 queued` 并再创建一次提交 | 返回 `409`，`detail = GRADE_IN_FLIGHT`，响应头包含已有运行 ID |
| 被限流请求的快照 | 捕获并创建快照 | 在 `capture_snapshot` 前被拒绝，不创建快照、提交或判分 |
| 幂等重放同一 idempotency key | `202 duplicate` | 保持 `202 duplicate`，不受本次调整影响 |
| 两次成功提交的工作区用量 | 取快照大小的最大值 | `used_bytes` 仍按高水位最大值持久化 |
| 第二次成功提交的前置条件 | 旧测试假定并发即可成功 | 前一次判分已结束，且上次提交已越过提交冷却时间 |

本次没有修改限制条件：`student_submit_max_in_flight = 1`，`queued/preparing/running` 状态拒绝重复提交的规则保持不变。

## 3. 修改文件及具体修改内容

本次任务只修改了以下测试文件：

### `tests/postgres/test_r02_submission_workspace_usage_postgres.py`

1. 增加 `datetime.timedelta` 与 `app.shared.time.now_utc` 导入，用于在真实 PostgreSQL 中构造符合限流契约的后续成功提交。
2. 将原并发测试重命名并更新为：
   `test_concurrent_submissions_same_workspace_reject_second_in_flight_real_postgres`
   - 第一次提交断言 `202 queued`；
   - 第二次提交断言 `409`；
   - 断言响应体 `detail == "GRADE_IN_FLIGHT"`；
   - 断言 `X-Active-Run-Id` 等于第一次提交的 `gradeRunId`；
   - 断言被拒请求只触发一次 `capture_snapshot`，第二次未捕获快照；
   - 断言工作区 `used_bytes == 200`；
   - 断言数据库只有 1 次提交、尝试号 `[1]`、1 个快照、1 个判分运行、1 个 `SnapshotBlob` 且大小为 `200`；
   - 保留快照归属字段和 generation 校验。
3. 新增独立高水位测试：
   `test_allowed_submissions_same_workspace_keep_max_usage_and_attempts_real_postgres`
   - 第一次提交断言 `202 queued`；
   - 在真实 PostgreSQL 会话中完成第一个 `GradeRun`，并将其 `Submission.created_at` 调整到冷却期之前；
   - 在此前提下第二次提交也断言 `202 queued`；
   - 两次快照大小依次为 `200`、`100`，验证第二次较小快照不会覆盖高水位；
   - 断言 `used_bytes == 200`；
   - 断言两次提交的尝试号为 `[1, 2]`，提交 ID 不同；
   - 断言两个快照均属于正确 workspace、student、assignment question，generation 为 `1`；
   - 断言 2 个快照、2 个判分运行、`SnapshotBlob` 大小为 `[100, 200]`。

高水位测试通过真实 PostgreSQL 会话修改前一次运行的终态和提交时间来满足当前冷却契约；没有 mock 数据库行为，没有修改生产限流规则，也没有跳过测试。

## 4. 是否修改生产代码

**否。**

- 未修改 Action Throttle 实现；
- 未修改 `student_submit_max_in_flight = 1`；
- 未修改 `queued/preparing/running` 状态的拒绝规则；
- 未修改提交接口、锁顺序、M06 用量命令或其他生产代码；
- 未修改其他测试文件。

## 5. 高水位逻辑是否完整保留

**是。**

旧测试承担的两类职责已拆分为两个独立测试：

1. 并发在途提交拒绝：验证 `202` → `409 GRADE_IN_FLIGHT`，并确认被拒请求没有写入额外快照、提交或判分。
2. 合规的连续提交高水位：验证两次都成功时，仍按真实 PostgreSQL 持久化结果保留最大 `used_bytes=200`，并保留两次提交、两次快照和两次判分的数据库一致性校验。

原有的高水位数值断言和数据库记录一致性验证均未删除。

## 6. PostgreSQL 全量测试结果

环境：

- WSL Ubuntu 24.04.5 LTS
- PostgreSQL 16.16
- 独立临时测试数据库 `ospilot_test`
- `REQUIRE_POSTGRES_TESTS=1`
- 测试库默认时区为 UTC

单独运行修改后的 R-02 测试：

```text
8 passed
```

完整 PostgreSQL 测试：

```text
pytest -q -m postgres
73 passed, 170 deselected
```

结果：**73 passed，0 failed，0 skipped**。

测试数量由 72 变为 73，因为原并发测试拆分为“并发拒绝”和“合规操作高水位”两个测试。

## 7. 非 PostgreSQL 全量测试结果

先单独运行：

```text
pytest -q tests/test_action_throttle.py
4 passed
```

再运行全部非 PostgreSQL 测试：

```text
pytest -q -m "not postgres"
168 passed, 2 skipped, 73 deselected
```

结果：**168 passed，2 skipped，0 failed**。2 个跳过为既有平台相关跳过，不属于本次修改的测试。

## 8. 剩余问题

- 无失败的 PostgreSQL 测试；
- 无新增跳过测试；
- 无生产代码修改；
- 存在 1 条既有的 Starlette/httpx 弃用警告：`StarletteDeprecationWarning: Using httpx with starlette.testclient is deprecated`，不影响测试结果；
- 未创建 Git merge commit，未 push；
- WSL 临时 PostgreSQL 实例在测试完成后停止，不涉及生产数据库。

## Git 交付状态

- 修改的 R-02 PostgreSQL 测试和本报告已暂存；
- 未创建 merge commit；
- 未 push；
- 未 reset 或清空暂存区；
- 等待下一步授权。
