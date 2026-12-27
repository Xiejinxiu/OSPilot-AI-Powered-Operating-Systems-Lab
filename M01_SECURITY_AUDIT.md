# M01 认证与账号安全专项审计报告

- 日期：2026-12-27
- 审计基线：`feat/m01-auth-fixes @ 53b906b`（`origin/main` 基线 `e8c7f7b`）
- 范围：登录、JWT/Refresh、AuthSession、登出、密码重置、Cookie/Origin、终端与容器生命周期
- 方法：逐函数代码审阅 + 现有 pytest + 本轮新增的 API 集成测试
- 环境限制：本机没有可用的 PostgreSQL 和 Docker；SQLite 内存库可以验证 API/事务/路由流程，但不能验证 PostgreSQL 行锁并发、Docker 停止失败或真实 WebSocket 断连。

## 1. 当前真实认证架构

- Access Token：HS256 JWT，默认 60 分钟，浏览器存 `sessionStorage`。
- Refresh Token：默认 7 天，仅通过 HttpOnly Cookie 传输，数据库只保存 SHA-256 哈希。
- AuthSession：每个 Access Token 的 `jti` 对应一条服务端记录；`get_current_user` 每次请求校验用户启用、AuthSession 未吊销且未过期。
- 角色不信任 JWT 中的 `roles`，权限判断每次查询数据库。
- 登出有两种语义：
  - `/api/v1/auth/logout`：退出当前浏览器会话；
  - `/api/v1/auth/logout-all`：退出所有设备、撤销全部会话、停止容器并递增 `session_epoch`。
- 终端 Cookie（`oslab_terminal`）独立于 AuthSession，当前绑定 user、session、generation、epoch，不绑定 AuthSession 的 `jti`。
- 认证逻辑主要位于 `services/api/app/modules/auth/`、`services/api/app/security.py`、`services/api/app/modules/sessions/service.py` 和 `services/api/app/modules/sessions/router.py`。

## 2. 登录与令牌生命周期

1. `/auth/login` 校验可信 Origin，按用户名取用户行并加锁。
2. 检查锁定状态；密码使用 Argon2id 校验；未知用户名也执行一次 dummy Argon2id 校验。
3. 成功签发随机 Refresh Token、Access JWT、AuthSession，并写 `auth.login` 审计。
4. `/auth/refresh` 行锁当前 Refresh Token，正常轮换时生成直接后继并吊销旧 refresh 关联的 access 会话。
5. 15 秒宽限内，旧 token 只有在后继仍是当前未吊销 token 时才被幂等解析；宽限请求复用后继已有的 access 会话，不新增 AuthSession。
6. 超出宽限、后继已再次轮换或非轮换原因吊销的重复使用进入严格重放：撤销全部 refresh/access 会话、停止容器、递增 epoch，并写 `auth.refresh_reused` 审计。

## 3. 登出与多设备

- 当前会话登出：有 refresh Cookie 时吊销该 refresh 及其关联 access 会话；只有 Bearer 时吊销该 Bearer 所属 refresh 链（本轮新增）。
- 退出所有设备：有效 Cookie 或有效 Bearer 均可；不接受失效凭据触发全账号撤销。
- Cookie 和 Bearer 同时存在但属于不同用户时，两个登出接口都返回 401 `credential mismatch`，不执行跨用户撤销（本轮新增）。
- 审计事件已补充：`auth.login`、`auth.logout`、`auth.logout_all`、`user.password_changed`、`auth.refresh_concurrent`、`auth.refresh_reused`。
- 仍未解决：当前会话登出与终端/容器之间的绑定关系，见 AUD-07、AUD-08。

## 4. Terminal Session 与 Docker 生命周期

- Terminal Cookie 在 `/terminal/enter` 设置，包含 user、session、generation、epoch 和过期时间，不含 AuthSession `jti`。
- `/internal/terminal-auth` 校验 Cookie、会话归属、mode、generation、epoch；不查询 AuthSession。
- WebSocket 只在握手时经过 Nginx `auth_request`；已建立的连接不会周期性重新鉴权。
- `terminate_user_sessions` 在认证撤销事务提交前调用 agent 停止容器；停止失败的异常被捕获后继续执行，容器与会话状态可能不一致，且没有持久化重试。
- 详细问题见 AUD-07、AUD-08、AUD-09。

## 5. 问题清单与处置

### 5.1 本轮已修复

| 编号 | 级别 | 确认状态 | 位置 | 问题 | 处置 |
|---|---|---|---|---|---|
| AUD-01 | P1（设计取舍） | 已确认 | `auth/service.py::resolve_grace_rotation` | 宽限解析沿轮换链跨代查找，R0 在后继已轮换后仍可能拿到更新 token | 已收紧为只允许直接后继；后继已再次轮换按重放处理；新增 API 测试 |
| AUD-02 | P2 | 已确认 | `auth/router.py::refresh` | 宽限重放每次新建 AuthSession，可造成会话记录膨胀 | 已改用 `reissue_access_for_active_session` 复用已有 access 会话；新增 jti 一致与行数断言 |
| AUD-03 | P1 | 已确认 | `auth/router.py::logout` | Bearer-only 登出只吊销 jti，refresh token 仍可用 | 已按 AuthSession 的 `refresh_token_id` 吊销所属 refresh 链 |
| AUD-04 | P1 | 已确认 | `auth/router.py::logout/logout_all` | 同时带 Cookie 与 Bearer 时未校验归属，可能跨用户撤销 | 已比较双方用户，不一致返回 401 `credential mismatch` |
| AUD-05 | P1 | 已确认 | `auth/router.py::login`、`security.py` | 登录失败计数无行锁；未知用户名跳过 Argon2id，存在时序差异 | 用户查询加 `with_for_update`；未知用户名校验 dummy Argon2id 哈希；PostgreSQL 并发仍需实机验证 |
| AUD-06 | P2 | 已确认 | `auth/router.py` | 缺少登录成功、登出、重放、改密等审计 | 已补充 `auth.login`、`auth.logout`、`auth.logout_all`、`user.password_changed`、`auth.refresh_concurrent`、`auth.refresh_reused` |

### 5.2 未修复的高优先级问题

#### AUD-07 当前会话登出后，终端授权和容器仍然存活

- 级别：P1（产品安全语义）
- 确认状态：已确认
- 代码位置：`auth/router.py::logout`、`security.py::create_terminal_cookie`、`sessions/router.py::terminal_auth`
- 触发场景：用户登录并启动终端，点击“退出登录”；当前 refresh/access 会话被撤销，但 Terminal Cookie 没有绑定 AuthSession，`session_epoch` 不变，容器未停止。
- 实际影响：当前浏览器仍可能访问原先的终端；如果要求“退出登录即结束当前设备终端”，当前行为不满足。
- 修复建议：先明确“当前设备登出是否必须结束当前设备终端”的产品语义；若需要，应把 Terminal Cookie/ticket 关联到创建它的 AuthSession，并在终端鉴权时检查该 AuthSession 仍有效；同时保留“退出所有设备”停止共享容器的语义。不能用全用户 `session_epoch + 1` 简单实现当前设备登出，否则会影响其他设备。
- 回归测试要求：当前会话登出后本设备终端 401、其他设备终端仍可用；logout-all 后所有设备终端失效。

#### AUD-08 已建立的 WebSocket 不会因会话撤销主动断开

- 级别：P1
- 确认状态：已确认（停止容器成功时的连接中断行为仍受 Docker/Agent 影响）
- 代码位置：`ops/nginx/conf.d/default.conf` 的 `auth_request`；`services/agent/app.py::terminal_ws`；`sessions/service.py::terminate_user_sessions`
- 触发场景：WebSocket 已完成握手后，管理员执行 logout-all 或当前会话被撤销；Nginx 不会对已升级的连接重新做 `auth_request`。如果容器的 `stop_sandbox` 失败或尚未完成，连接可继续存在。
- 实际影响：认证已撤销但终端资源仍可被使用；`stop_sandbox` 的失败被吞掉，无法保证最终关闭。
- 修复建议：增加独立的终端撤销事件/主动关闭能力；Agent 或代理层定期检查会话状态；停止容器失败必须重试并记录；logout-all 的成功响应不应假定所有容器已经停止。
- 回归测试要求：建立真实 WebSocket 后执行 logout-all，连接必须在确定时间内关闭；注入 Docker 失败时仍能重试或至少留下可观测任务。

#### AUD-09 认证撤销与容器停止的事务一致性

- 级别：P1/P2（架构可靠性）
- 确认状态：已确认
- 代码位置：`services/api/app/modules/sessions/service.py::terminate_user_sessions`，以及调用它的 `auth/router.py`、`administration/router.py` 等
- 触发场景：
  1. 数据库事务撤销了全部 token，提交前调用 Docker `stop_sandbox`；如果提交失败，Docker 已停机但数据库仍有效；
  2. `stop_sandbox` 抛异常被 `except Exception: pass` 吞掉，数据库仍提交成功并标记 terminated。
- 实际影响：认证状态与容器状态可能不一致；停止失败没有重试，可能留下孤立容器/终端。
- 修复建议：不要在认证事务中把 Docker 成功当作前提；把“待停止会话”作为持久化任务（Outbox 小表或现有任务表）+ 幂等 Worker 重试；失败写审计/告警；认证撤销与容器终止分离。
- 回归测试要求：正确模拟 Docker 抛错、数据库提交失败，断言各自的最终状态与重试行为。

#### AUD-10 缺少 IP/全局登录限流，账号锁定可被滥用

- 级别：P1/P2
- 确认状态：已确认
- 代码位置：`auth/router.py::login`
- 触发场景：攻击者用错误密码对已知用户名反复尝试，可触发账号锁定；不存在用户名没有失败记录/锁定；没有按 IP 或全局限流。
- 实际影响：账号爆破仍可分布式进行；合法用户可能被恶意锁定。未知用户时序差异已用 dummy Argon2id 降低，但不等于限流。
- 修复建议：在 Nginx/网关或应用层增加按 IP、用户名、全局三维度的滑动窗口/令牌桶；教室 NAT 下 IP 限额需要足够宽松或按用户名优先；不要无限延长账号锁定。项目当前没有 Redis，先评估 Nginx `limit_req` 或 PostgreSQL 限流。
- 回归测试要求：并发错误登录、锁定触发、不同 IP 行为、NAT 场景下合法批量登录不误伤。

### 5.3 中低优先级与待验证事项

| 编号 | 级别 | 确认状态 | 事项 | 建议 |
|---|---|---|---|---|
| AUD-11 | P2 | 已确认 | JWT 未设置/校验 issuer、audience；只有算法配置约束；没有密钥轮换方案 | 增加 `iss`/`aud` 校验（注意旧 token 过渡）；评估 JWT_SECRET 轮换与双密钥验证 |
| AUD-12 | P2 | 已确认 | `auth_sessions`/`refresh_tokens` 没有过期/历史数据清理 | Worker 增加过期行清理，保留重放检测所需的最小窗口；核对 `user_id`、`expires_at`、`parent_id`/`replaced_by_id` 索引 |
| AUD-13 | P1（部署门禁） | 已确认 | `COOKIE_SECURE` 只在 `PUBLIC_ORIGIN` 为 https 时强制校验；没有明确的生产环境标识，Secure Cookie/HTTPS 仍依赖配置 | 增加 production 模式启动门禁；HTTPS/Secure Cookie 上线前复核 |
| AUD-14 | P2 | 已确认 | 新密码只校验长度 ≥8，未禁止等于旧密码/常见弱密码；临时密码没有明确有效期 | 根据学校账号流程决定；至少禁止旧密码重复、增加弱口令检查、定义临时密码有效期 |
| AUD-15 | P2 | 待实机验证 | Origin/Referer、Host、代理转发头、CORS 与 `PUBLIC_ORIGIN` 的信任边界 | 在真实 Nginx/TLS/域名环境做 Host/Origin 绕过测试；不要仅凭静态代码判定安全 |
| AUD-16 | P3 | 已确认 | 每次 API 请求多次查询 DB（用户、AuthSession、角色） | 60 人规模先测量；不要直接上无失效策略的缓存，避免已撤销会话继续访问 |
| AUD-17 | P2 | 部分缓解 | 宽限重放不再新增 AuthSession，但没有单独的宽限请求配额/告警阈值 | 依赖后续 IP/用户名限流 + 审计告警；观察 `auth.refresh_concurrent` 频率 |

## 6. 测试覆盖情况

当前本地结果：

```text
M01 定向测试：42 passed
当前工作区全量 pytest：102 passed, 2 skipped
```

全量结果包含同一工作区中并行的 M02 未提交改动；M01 定向测试仅运行认证/幂等相关文件。

已有相关覆盖：

- `tests/test_auth_flows.py`
  - 登录、强制改密、修改密码、重新登录；
  - Refresh 正常轮换、宽限内幂等、不新增 AuthSession、后继再次轮换按重放；
  - 会话级登出与 `/auth/logout-all` 全账号撤销、停止容器、epoch；
  - Bearer-only 登出吊销 refresh 链；
  - Cookie/Bearer 跨用户不匹配被拒绝；
  - 审计事件存在性。
- `tests/test_auth_origin.py`：登录/登出 Origin、终端 epoch、会话级登出与 logout-all 单元测试。
- `tests/test_refresh_lock.py`：Refresh 重放分支行锁与终止调用。
- `tests/test_http_idempotency.py`：敏感接口与口令字段不进入通用幂等缓存。
- `tests/test_problem_json.py`：登录错误响应与 429 处理。

未覆盖/需在真实环境补测：

- PostgreSQL 下 10/50 个并发请求刷新同一个 Token（SQLite 不能验证行锁）；
- Refresh 与 Logout、重置密码、停用账号的并发竞态；
- Docker 停止失败、数据库提交失败的状态矩阵；
- 真实 WebSocket 在 logout-all 后是否及时断开；
- 浏览器双标签页、Web Locks/BroadcastChannel 实际行为；
- Nginx 代理环境下的 Origin/Host/Cookie/HTTPS 配置。

## 7. 优先级排序

1. **AUD-07 / AUD-08 / AUD-09**：终端撤销、WebSocket 主动断开、认证与容器一致性；
2. **AUD-10**：登录 IP/全局限流与并发失败计数（真实 PostgreSQL 验证）；
3. **AUD-11 / AUD-13**：JWT claims/密钥策略、生产 HTTPS 与 Secure Cookie 门禁；
4. **AUD-12 / AUD-14**：认证数据清理、密码策略；
5. **AUD-15 / AUD-16 / AUD-17**：代理边界、性能与配额。

## 8. 推荐的最小改造计划

### 第一批（已在本轮完成）

- 收紧 Refresh 宽限到直接后继；
- 复用已有 access 会话，禁止宽限重放增长 AuthSession；
- Bearer-only 登出吊销 refresh 链；
- Cookie/Bearer 用户一致性校验；
- 登录失败计数行锁 + dummy Argon2；
- 补认证审计事件；
- 增加回归测试。

### 第二批（下一步建议）

1. 明确并实现 AuthSession ↔ Terminal Session 的绑定模型；
2. logout-all 主动关闭已建立 WebSocket；
3. 设计并实现容器终止的持久化任务/重试（是否完整 Outbox 由本轮审计结果决定）；
4. 补 PostgreSQL 并发测试与 Docker/DB 失败注入测试。

### 第三批

- IP/全局限流；
- JWT issuer/audience 与密钥轮换方案；
- 认证数据清理与索引优化；
- 生产环境安全门禁、密码策略和审计告警完善。

本报告基于代码审阅和本地测试，不将未经 PostgreSQL/Docker/真实浏览器验证的项目声明为已通过实机验证。
