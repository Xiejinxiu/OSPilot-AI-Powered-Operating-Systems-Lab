# M02 Phase 1 最终状态

- 日期：2026-12-28
- 分支：`M2`（已快进到 `main` / `dbf57d57463304f58811527b3b8591bd4383e00c`）
- 状态：**Phase 1（身份、系统角色与课程教师关系一致性）实现与验证完成，等待确认后进入下一阶段。**
- M02 整体仍**不能冻结**：本轮只关闭审计 P0-A 子集，P0-B/C/D 与多项 P1 未处理。

## 1. 本轮已完成

### A. 最后活跃管理员保护

- 所有能改变活跃 admin 集合的请求路径使用同一 `admin` Role 行锁：
  - 创建管理员（含 admin 角色）；
  - 增加/移除 admin 角色；
  - 停用/启用 admin；
  - admin 角色降级。
- 锁内重新查询活跃管理员数；保留自停用禁止规则。
- 并发互停、互降级、创建 admin vs 最后 admin 自降级、授予 admin 角色 vs 最后 admin 自降级测试通过。

### B. 教师系统角色与课程教师 Enrollment

- 停用教师保留 Enrollment 和历史教学数据，但立即失去课程教师权限（入口 + helper 双层有效判断）。
- 降级教师前检查该用户全部 `teacher` Enrollment；存在则 409，不修改系统角色。
- 移除所有课程教师关系后降级成功。
- 重新启用且系统 teacher 角色保留时，历史课程教师关系恢复并重新有效。
- 有效教师 = User 存在 + 启用 + 系统 teacher + 课程 teacher Enrollment。

### C. 课程教师分配接口

- 锁内校验目标存在、启用、系统 teacher、课程未归档、student Enrollment 冲突、teacher Enrollment 幂等。
- 停用目标直接 400，不再仅依靠前端过滤。

### D. 统一锁

- 课程教师分配/移除：目标 User → Course → Enrollment。
- 管理员角色/启停：目标 User → admin Role（创建管理员：admin Role → 新 User 插入）。
- 多课程未来需按 course_id 排序；本轮单课程入口遵守 User→Course，无反向锁。
- 全部 M01/M02 PostgreSQL 并发测试通过，无死锁；M01 锁协议未破坏。

## 2. 修改文件与验证结果

修改业务代码文件（4 个）：

- `services/api/app/modules/administration/service.py`
- `services/api/app/modules/administration/router.py`
- `services/api/app/modules/courses/service.py`
- `services/api/app/modules/courses/router.py`

新增测试：

- `tests/postgres/test_m02_phase1_concurrency.py`（13 个真实 PostgreSQL 并发/顺序测试）

新增报告：

- `M02_PHASE1_DESIGN.md`
- `M02_PHASE1_FIXES.md`
- `M02_PHASE1_TEST_RESULTS.md`
- `M02_PHASE1_FINAL_STATUS.md`

验证：

```text
pytest -q tests/postgres/test_m02_phase1_concurrency.py
13 passed

pytest -q -m postgres
32 passed, 113 deselected

pytest -q  （启用真实 PostgreSQL）
143 passed, 2 skipped

cd apps/web && npm run build
✓ built

alembic upgrade head（全新 ospilot_test_migrations）
b2c3d4e5f6a7 (head)
```

数据库约束核对：`enrollments` 存在真实 PostgreSQL `uq_enrollment_course_user UNIQUE (course_id, user_id)`；本轮无 Migration 变更。

## 3. API / 数据兼容性

- 无表结构、字段、Migration、前端代码变更。
- 响应字段不变。
- 行为变更（按要求）：
  - 移除有课程教师 Enrollment 的用户的系统 teacher 角色：由旧代码允许改为 409；
  - 分配停用账号为课程教师：由旧代码允许改为 400；
  - `lastTeacher` 判定改为按“其他有效教师”而非全部 Enrollment 记录。
- 历史课程/作业/提交/成绩/审计不因停用/降级/移除课程教师被删除。

## 4. 尚未解决 / 明确边界

### 不属于本轮，未修改

- P0-B：归档与 session create/resume、submission、roster import、教学内容写入竞态。
- P0-C/P0-D 及其他审计问题：题库发布级联归档课程、归档后重评/申诉/调分、Outbox/外部容器一致性、DB CHECK、名册 CSV 边界、前端异步竞态等。
- `bootstrap` 初始化写入路径未纳入请求期行锁协议（原审计 P1-07）；其并发行为不在本轮 API Phase 1 内。
- 已归档课程的唯一课程教师无法通过当前接口移除（archived 禁止课程教师移除），而本轮要求降级前移除全部 teacher Enrollment；因此此类用户降级会被 409 阻止，仍需在 P0-B/产品决策中处理“恢复课程后移除/历史归档例外”。这不是隐藏放行，而是明确拒绝。
- 前端课程页的“最后教师”二次确认仍按教师列表长度估算；如果课程存在已停用/历史上的无效教师，移除最后一个有效教师时后端会按新口径返回 409（需带 `confirmRemoveLast=true`），前端当前可能只显示错误而不自动二次确认。这是后续前端适配项，不是后端权限绕过；API 调用仍可通过显式确认完成。

### 待后续确认的产品/运行事项

- 是否保留“停用/重新启用后课程教师关系恢复”的现有政策已按本轮规则实现并测试。
- 生产部署仍建议在真实 CI PostgreSQL 16 上运行 `pytest -q -m postgres`；本地测试使用 PostgreSQL 16.2 官方 pgserver 二进制。
- 本轮测试实例为临时本地 PostgreSQL，测试结束后关闭；无业务服务启动/修改。

## 5. 工作区说明

当前工作区：

- 4 个业务文件已修改；
- 新增 Phase 1 测试文件与 4 份 Phase 1 报告；
- 之前审计生成的 5 份 `M02_*.md` 审计报告仍在工作区（未跟踪）；
- 另有并行产生的 `M03_*.md`、`M04_FIX_PLAN.md`、`docs/implementation/M01认证并发Phase3实施设计-20261228.md` 等未跟踪文件，不属于本轮修改，未触碰；
- 本轮未创建 Git commit、未推送、未创建 PR。

Phase 1 到此停止，等待下一阶段确认。
