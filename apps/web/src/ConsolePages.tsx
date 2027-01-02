import { useEffect, useMemo, useState, type ReactNode } from "react";

import { apiJson, authFetch } from "./api";
import {
  Alert,
  Dialog,
  Empty,
  Icon,
  Pagination,
  Panel,
  SearchInput,
  Switch,
  Tag,
  errorText,
  formatBytes,
  formatTime,
  usePaged,
} from "./ConsoleUI";
import { RosterAddStudentDialog, RosterImportDialog } from "./RosterImportDialog";
import { AppealsPanel, ExportsPanel, GradesPanel } from "./TeacherGovernance";
import {
  AssignmentCard,
  QuestionBankPanel,
  SubmissionsPanel,
  type BankQuestion,
  type QuestionCategory,
  type QuestionTag,
  type TeacherAssignment,
  type TeacherSubmission,
} from "./TeacherWorkspace";

type Navigate = (path: string, replace?: boolean) => void;

type ConsoleUser = {
  id: string;
  username: string;
  displayName: string;
  roles: string[];
};

type Course = {
  id: string;
  code: string;
  title: string;
  term?: string;
  status: string;
  role?: string | null;
  systemRoles?: string[];
  courseRole?: string | null;
  canImportRoster?: boolean;
};

type NodeInfo = {
  nodeId: string;
  healthy: boolean;
  fenced: boolean;
  fenceReason: string | null;
  sessions: number;
  ideSessions: number;
  capacity: {
    node: string;
    capacity: number;
    active: number;
    ideQuota: number;
    ideActive: number;
    heartbeat: number;
  } | null;
  error: string | null;
};

type Overview = {
  stats: {
    users: { total: number; active: number };
    courses: number;
    questions: { total: number; publishedVersions: number; draftVersions: number };
    experiments: { total: number; draft: number; published: number };
    submissions: { total: number; today: number };
    gradeRuns: Record<string, number>;
    sessions: { active: number; ideActive: number };
    storage: { snapshots: number; snapshotBytes: number };
  };
  recentExperiments: {
    id: string;
    title: string;
    courseCode: string;
    courseTitle: string;
    status: string;
    opensAt: string | null;
    dueAt: string | null;
    questions: number;
  }[];
  nodes: NodeInfo[];
};

function responseError(response: Response): Promise<string> {
  return response
    .json()
    .catch(() => ({}))
    .then((body: { detail?: unknown }) => String(body.detail ?? response.status));
}

function pad(value: number): string {
  return String(value).padStart(2, "0");
}

function fromLocalInput(value: string): string | null {
  if (!value) return null;
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return null;
  return date.toISOString();
}

function statusTone(status: string): "info" | "success" | "warning" | "danger" | "primary" {
  if (["published", "active", "done", "normal"].includes(status)) return "success";
  if (["draft", "queued", "preparing", "running", "pending"].includes(status)) return "warning";
  if (["error", "timeout", "cancelled", "failed"].includes(status)) return "danger";
  if (status === "archived") return "info";
  return "primary";
}

function statusText(status: string): string {
  const labels: Record<string, string> = {
    draft: "草稿",
    published: "已发布",
    archived: "已归档",
    active: "启用",
    inactive: "停用",
    queued: "排队中",
    preparing: "准备中",
    running: "运行中",
    done: "完成",
    error: "错误",
    timeout: "超时",
    cancelled: "已取消",
    failed: "失败",
    pending: "待处理",
  };
  return labels[status] ?? status;
}

/* ------------------------------------------------------------------ */
/* 仪表盘                                                              */
/* ------------------------------------------------------------------ */

export function DashboardPage({
  user,
  isAdmin,
  navigate,
}: {
  user: ConsoleUser;
  isAdmin: boolean;
  navigate: Navigate;
}) {
  const [overview, setOverview] = useState<Overview | null>(null);
  const [courses, setCourses] = useState<Course[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");

  const load = async () => {
    setError("");
    try {
      const [data, me] = await Promise.all([
        apiJson<Overview>("/admin/overview"),
        apiJson<{ courses: Course[] }>("/me"),
      ]);
      setOverview(data);
      setCourses(me.courses ?? []);
    } catch (e) {
      setError(errorText(e));
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    void load();
  }, []);

  const pageHead = (
    <header className="adm-page-head">
      <div>
        <div className="adm-kicker"><span>工作台</span><span>OVERVIEW</span></div>
        <h1 className="adm-page-title">运行概览</h1>
        <p className="adm-page-sub">
          欢迎回来，{user.displayName || user.username}。查看教学运行数据、判题节点状态与最近实验。
        </p>
      </div>
      <div className="adm-page-actions">
        <button type="button" className="secondary" onClick={() => void load()}>
          <Icon name="refresh" size={14} />
          刷新
        </button>
      </div>
    </header>
  );

  if (loading) {
    return (
      <div className="adm-overview-page">
        {pageHead}
        <div className="adm-empty">正在加载仪表盘…</div>
      </div>
    );
  }

  if (!overview) {
    return (
      <div className="adm-overview-page">
        {pageHead}
        <Alert>{error || "加载失败"}</Alert>
        <div>
          <button type="button" className="secondary" onClick={() => void load()}>
            重试
          </button>
        </div>
      </div>
    );
  }

  const stats = overview.stats;
  const gradePending = (stats.gradeRuns.queued ?? 0) + (stats.gradeRuns.preparing ?? 0) + (stats.gradeRuns.running ?? 0);
  const cards: { label: string; value: number; hint: string }[] = [
    {
      label: "用户总数",
      value: stats.users.total,
      hint: `启用 ${stats.users.active} 人`,
    },
    {
      label: "课程总数",
      value: stats.courses,
      hint: "当前平台课程",
    },
    {
      label: "题目总数",
      value: stats.questions.total,
      hint: `已发布版本 ${stats.questions.publishedVersions} · 草稿 ${stats.questions.draftVersions}`,
    },
    {
      label: "实验总数",
      value: stats.experiments.total,
      hint: `已发布 ${stats.experiments.published} · 草稿 ${stats.experiments.draft}`,
    },
    {
      label: "提交总数",
      value: stats.submissions.total,
      hint: `今日 ${stats.submissions.today} 次`,
    },
    {
      label: "当前会话",
      value: stats.sessions.active,
      hint: `其中 IDE ${stats.sessions.ideActive} 个`,
    },
    {
      label: "运行中判分",
      value: gradePending,
      hint: `已完成 ${stats.gradeRuns.done ?? 0} · 错误 ${stats.gradeRuns.error ?? 0}`,
    },
    {
      label: "快照存储",
      value: stats.storage.snapshots,
      hint: formatBytes(stats.storage.snapshotBytes),
    },
  ];
  const visibleCards = isAdmin
    ? cards
    : cards.filter((card) => card.label !== "用户总数" && card.label !== "快照存储");

  return (
    <div className="adm-overview-page">
      {pageHead}

      {error && <Alert>{error}</Alert>}

      <section className="adm-ledger" aria-label="运行统计">
        {visibleCards.map((card) => (
          <div className="adm-ledger-item" key={card.label}>
            <span className="adm-ledger-label">{card.label}</span>
            <div className="adm-ledger-figure">
              <strong>{card.value}</strong>
              <span className="adm-ledger-hint">{card.hint}</span>
            </div>
          </div>
        ))}
      </section>

      <div className="adm-overview-grid">
        <div className="adm-overview-main">
          <section className="adm-surface">
            <div className="adm-surface-head">
              <div>
                <h2>最近实验</h2>
                <span className="adm-surface-kicker">RECENT EXPERIMENTS</span>
              </div>
              <button type="button" className="secondary adm-btn-small" onClick={() => navigate("/admin/experiments")}>
                全部实验
              </button>
            </div>
            {overview.recentExperiments.length === 0 ? (
              <Empty text="暂无实验" />
            ) : (
              <table>
                <thead>
                  <tr>
                    <th>实验</th>
                    <th>课程</th>
                    <th>状态</th>
                    <th>开放时间</th>
                    <th>截止时间</th>
                    <th>题目数</th>
                    <th>操作</th>
                  </tr>
                </thead>
                <tbody>
                  {overview.recentExperiments.map((item) => (
                    <tr key={item.id}>
                      <td><strong className="adm-cell-title">{item.title}</strong></td>
                      <td>{item.courseCode} {item.courseTitle}</td>
                      <td><Tag tone={statusTone(item.status)}>{statusText(item.status)}</Tag></td>
                      <td>{formatTime(item.opensAt)}</td>
                      <td>{formatTime(item.dueAt)}</td>
                      <td>{item.questions}</td>
                      <td>
                        <button
                          type="button"
                          className="adm-btn-text"
                          onClick={() => navigate(`/admin/experiments/${item.id}/edit`)}
                        >
                          编辑
                        </button>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
          </section>

          {isAdmin && (
            <section className="adm-surface">
              <div className="adm-surface-head">
                <div>
                  <h2>判分队列</h2>
                  <span className="adm-surface-kicker">GRADING QUEUE</span>
                </div>
                <span className="adm-subtle">运行中 {stats.gradeRuns.running ?? 0} · 排队 {stats.gradeRuns.queued ?? 0}</span>
              </div>
              <div className="adm-kv-grid">
                {(
                  [
                    ["queued", "排队"],
                    ["preparing", "准备中"],
                    ["running", "运行中"],
                    ["done", "完成"],
                    ["error", "错误"],
                    ["timeout", "超时"],
                    ["cancelled", "已取消"],
                  ] as [string, string][]
                ).map(([key, label]) => (
                  <div className="adm-kv" key={key}>
                    <div className="adm-kv-label">{label}</div>
                    <div className={`adm-kv-value${(key === "error" || key === "timeout") && (stats.gradeRuns[key] ?? 0) > 0 ? " is-alert" : ""}`}>
                      {stats.gradeRuns[key] ?? 0}
                    </div>
                  </div>
                ))}
              </div>
            </section>
          )}

          {isAdmin && (
            <section className="adm-surface">
              <div className="adm-surface-head">
                <div>
                  <h2>系统状态</h2>
                  <span className="adm-surface-kicker">JUDGE NODES</span>
                </div>
                <span className="adm-subtle">{overview.nodes.length} 个节点</span>
              </div>
              {overview.nodes.length === 0 ? (
                <Empty text="未配置判题节点" />
              ) : (
                <table>
                  <thead>
                    <tr>
                      <th>节点</th>
                      <th>健康</th>
                      <th>禁用</th>
                      <th>会话</th>
                      <th>IDE</th>
                      <th>容器容量</th>
                      <th>心跳 / 错误</th>
                    </tr>
                  </thead>
                  <tbody>
                    {overview.nodes.map((node) => (
                      <tr key={node.nodeId}>
                        <td><strong className="adm-mono">{node.nodeId}</strong></td>
                        <td>
                          <Tag tone={node.healthy ? "success" : "danger"}>{node.healthy ? "正常" : "异常"}</Tag>
                        </td>
                        <td>
                          {node.fenced ? (
                            <Tag tone="warning">已禁用{node.fenceReason ? `：${node.fenceReason}` : ""}</Tag>
                          ) : (
                            <Tag tone="info">否</Tag>
                          )}
                        </td>
                        <td>{node.sessions}</td>
                        <td>{node.ideSessions} / {node.capacity?.ideQuota ?? "—"}</td>
                        <td>{node.capacity ? `${node.capacity.active} / ${node.capacity.capacity}` : "—"}</td>
                        <td className="adm-subtle">
                          {node.capacity
                            ? formatTime(new Date(node.capacity.heartbeat * 1000).toISOString())
                            : node.error ?? "—"}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              )}
            </section>
          )}
        </div>

        <aside className="adm-overview-side">
          <section className="adm-surface adm-account-card">
            <div className="adm-account-head">
              <div className="adm-avatar">{(user.displayName || user.username).slice(0, 1).toUpperCase()}</div>
              <div>
                <div className="adm-profile-name">{user.displayName || user.username}</div>
                <div className="adm-inline-tags">
                  {user.roles.map((role) => (
                    <Tag key={role} tone={role === "admin" ? "primary" : role === "teacher" ? "success" : "info"}>
                      {role === "admin" ? "管理员" : role === "teacher" ? "教师" : role === "student" ? "学生" : role}
                    </Tag>
                  ))}
                </div>
              </div>
            </div>
            <dl className="adm-info-list">
              <div>
                <dt>用户名</dt>
                <dd className="adm-mono">{user.username}</dd>
              </div>
              <div>
                <dt>显示名</dt>
                <dd>{user.displayName}</dd>
              </div>
              <div>
                <dt>管理范围</dt>
                <dd>{isAdmin ? "全部课程 + 系统配置" : "全部课程教学数据"}</dd>
              </div>
              <div>
                <dt>课程数</dt>
                <dd>{courses.length}</dd>
              </div>
              <div>
                <dt>平台版本</dt>
                <dd className="adm-mono">OSPilot 1.5.2</dd>
              </div>
            </dl>
          </section>
        </aside>
      </div>
    </div>
  );
}

/* ------------------------------------------------------------------ */
/* 用户管理                                                            */
/* ------------------------------------------------------------------ */

type AdminUser = {
  id: string;
  username: string;
  displayName: string;
  isActive: boolean;
  mustChangePassword: boolean;
  roles: string[];
  createdAt: string | null;
  updatedAt?: string | null;
};

type AdminRole = { id: string; code: string; name: string };

type UserDraft = {
  username: string;
  displayName: string;
  password: string;
  roles: string[];
  isActive: boolean;
};

function emptyUserDraft(): UserDraft {
  return { username: "", displayName: "", password: "", roles: ["teacher"], isActive: true };
}

export function UsersPage({ currentUserId }: { currentUserId: string }) {
  const [users, setUsers] = useState<AdminUser[]>([]);
  const [roles, setRoles] = useState<AdminRole[]>([]);
  const [courses, setCourses] = useState<Course[]>([]);
  const [importOpen, setImportOpen] = useState(false);
  const [importCourseId, setImportCourseId] = useState("");
  const [keyword, setKeyword] = useState("");
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [credential, setCredential] = useState<{ username: string; password: string; kind: "create" | "reset" } | null>(null);
  const [dialogOpen, setDialogOpen] = useState(false);
  const [editing, setEditing] = useState<AdminUser | null>(null);
  const [draft, setDraft] = useState<UserDraft>(emptyUserDraft());
  const [dialogError, setDialogError] = useState("");
  const [saving, setSaving] = useState(false);
  const [busyId, setBusyId] = useState("");

  const load = async () => {
    setError("");
    try {
      const [userRows, roleRows, courseRows] = await Promise.all([
        apiJson<AdminUser[]>("/admin/users"),
        apiJson<AdminRole[]>("/admin/roles"),
        apiJson<Course[]>("/courses"),
      ]);
      setUsers(userRows);
      setRoles(roleRows);
      setCourses(courseRows);
    } catch (e) {
      setError(errorText(e));
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    void load();
  }, []);

  const roleName = (code: string) => roles.find((role) => role.code === code)?.name ?? code;

  const filtered = useMemo(() => {
    const kw = keyword.trim().toLowerCase();
    const rows = kw
      ? users.filter((user) =>
          [user.username, user.displayName, ...user.roles, ...user.roles.map(roleName)]
            .join(" ")
            .toLowerCase()
            .includes(kw),
        )
      : users;
    return rows;
  }, [users, roles, keyword]);

  const paged = usePaged(filtered, 10);

  const openCreate = () => {
    setEditing(null);
    setDraft(emptyUserDraft());
    setDialogError("");
    setDialogOpen(true);
  };

  const openEdit = (user: AdminUser) => {
    setEditing(user);
    setDraft({
      username: user.username,
      displayName: user.displayName,
      password: "",
      roles: [...user.roles],
      isActive: user.isActive,
    });
    setDialogError("");
    setDialogOpen(true);
  };

  const toggleRole = (code: string) => {
    setDraft((previous) => ({
      ...previous,
      roles: previous.roles.includes(code)
        ? previous.roles.filter((item) => item !== code)
        : [...previous.roles, code],
    }));
  };

  const saveUser = async () => {
    if (!draft.username.trim() || !draft.displayName.trim()) {
      setDialogError("用户名和显示名必填");
      return;
    }
    if (draft.roles.length === 0) {
      setDialogError("至少选择一个角色");
      return;
    }
    setSaving(true);
    setDialogError("");
    setError("");
    setNotice("");
    try {
      if (editing) {
        const updated = await apiJson<AdminUser>(`/admin/users/${editing.id}`, {
          method: "PATCH",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            displayName: draft.displayName.trim(),
            isActive: draft.isActive,
            roles: draft.roles,
          }),
        });
        setUsers((rows) => rows.map((row) => (row.id === updated.id ? updated : row)));
        setNotice(`用户 ${updated.username} 已更新`);
      } else {
        const created = await apiJson<AdminUser & { temporaryPassword?: string }>("/admin/users", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            username: draft.username.trim(),
            displayName: draft.displayName.trim(),
            password: draft.password || undefined,
            roles: draft.roles,
          }),
        });
        setCredential(
          created.temporaryPassword
            ? { username: created.username, password: created.temporaryPassword, kind: "create" }
            : null,
        );
        setNotice(`用户 ${created.username} 已创建`);
        await load();
      }
      setDialogOpen(false);
      setEditing(null);
    } catch (e) {
      setDialogError(errorText(e));
    } finally {
      setSaving(false);
    }
  };

  const toggleActive = async (user: AdminUser, next: boolean) => {
    setBusyId(user.id);
    setError("");
    setNotice("");
    try {
      const updated = await apiJson<AdminUser>(`/admin/users/${user.id}`, {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          displayName: user.displayName,
          isActive: next,
          roles: user.roles,
        }),
      });
      setUsers((rows) => rows.map((row) => (row.id === updated.id ? updated : row)));
      setNotice(`用户 ${updated.username} 已${next ? "启用" : "停用"}`);
    } catch (e) {
      setError(errorText(e));
    } finally {
      setBusyId("");
    }
  };

  const resetPassword = async (user: AdminUser) => {
    if (!window.confirm(`重置 ${user.username} 的密码？该账号现有会话会被撤销。`)) return;
    setBusyId(user.id);
    setError("");
    setNotice("");
    try {
      const result = await apiJson<{ username: string; temporaryPassword: string }>(
        `/users/${user.id}/reset-password`,
        { method: "POST" },
      );
      setCredential({ username: result.username, password: result.temporaryPassword, kind: "reset" });
      setNotice(`用户 ${result.username} 密码已重置`);
    } catch (e) {
      setError(errorText(e));
    } finally {
      setBusyId("");
    }
  };

  const activeUsers = users.filter((user) => user.isActive).length;
  const inactiveUsers = users.length - activeUsers;

  return (
    <div className="adm-page">
      <header className="adm-page-head">
        <div>
          <div className="adm-kicker"><span>用户</span><span>USERS</span></div>
          <h1 className="adm-page-title">用户管理</h1>
          <p className="adm-page-sub">
            维护教师与学生账号、角色与启用状态；角色变更或停用会撤销该账号现有会话。
          </p>
        </div>
        <div className="adm-page-actions">
          <button type="button" className="secondary" onClick={() => void load()}>
            <Icon name="refresh" size={14} />
            刷新
          </button>
          <button
            type="button"
            className="secondary"
            onClick={() => {
              setImportCourseId("");
              setImportOpen(true);
            }}
          >
            <Icon name="upload" size={14} />
            批量导入学生
          </button>
          <button type="button" onClick={openCreate}>
            <Icon name="plus" size={14} />
            新建用户
          </button>
        </div>
      </header>

      <section className="adm-ledger" aria-label="用户概览">
        <div className="adm-ledger-item">
          <span className="adm-ledger-label">用户总数</span>
          <div className="adm-ledger-figure"><strong>{users.length}</strong><span>全部账号</span></div>
        </div>
        <div className="adm-ledger-item">
          <span className="adm-ledger-label">启用账号</span>
          <div className="adm-ledger-figure"><strong>{activeUsers}</strong><span>可正常登录</span></div>
        </div>
        <div className="adm-ledger-item">
          <span className="adm-ledger-label">停用账号</span>
          <div className="adm-ledger-figure"><strong>{inactiveUsers}</strong><span>禁止登录</span></div>
        </div>
      </section>

      {error && <Alert>{error}</Alert>}
      {notice && <Alert kind="success">{notice}</Alert>}
      {credential && (
        <Alert kind="success">
          <div>
            账号 <strong>{credential.username}</strong>{" "}
            {credential.kind === "create" ? "已创建" : "密码已重置"}，临时密码：
            <code>{credential.password}</code>
          </div>
          <div className="adm-subtle">此密码只显示一次，请安全转交用户。</div>
        </Alert>
      )}

      <section className="adm-surface">
        <div className="adm-surface-toolbar">
          <SearchInput
            value={keyword}
            onChange={(value) => {
              setKeyword(value);
              paged.setPage(1);
            }}
            placeholder="搜索用户名 / 显示名 / 角色"
          />
          <div className="adm-toolbar-meta">
            共 <strong>{filtered.length}</strong> 个用户
          </div>
        </div>
        {loading ? (
          <Empty text="正在加载用户…" />
        ) : paged.pageRows.length === 0 ? (
          <Empty text="没有符合条件的用户" />
        ) : (
          <table>
            <thead>
              <tr>
                <th>#</th>
                <th>账号</th>
                <th>姓名</th>
                <th>角色</th>
                <th>状态</th>
                <th>创建时间</th>
                <th>操作</th>
              </tr>
            </thead>
            <tbody>
              {paged.pageRows.map((user, index) => (
                <tr key={user.id} className={user.id === currentUserId ? "is-current" : ""}>
                  <td className="adm-row-no">{String((paged.page - 1) * 10 + index + 1).padStart(2, "0")}</td>
                  <td>
                    <strong className="adm-mono">{user.username}</strong>
                    {user.id === currentUserId && <span className="adm-current-badge">当前账号</span>}
                  </td>
                  <td>{user.displayName}</td>
                  <td>
                    <div className="adm-inline-tags">
                      {user.roles.map((role) => (
                        <Tag key={role} tone={role === "admin" ? "primary" : role === "teacher" ? "success" : "info"}>
                          {roleName(role)}
                        </Tag>
                      ))}
                    </div>
                  </td>
                  <td>
                    <div className="adm-status-switch">
                      <Switch
                        checked={user.isActive}
                        disabled={busyId === user.id}
                        label={user.isActive ? "启用" : "停用"}
                        onChange={(checked) => void toggleActive(user, checked)}
                      />
                      <span className={`adm-state-text adm-state-text-${user.isActive ? "success" : "info"}`}>
                        {user.isActive ? "启用" : "停用"}
                      </span>
                    </div>
                  </td>
                  <td>{formatTime(user.createdAt)}</td>
                  <td>
                    <div className="adm-row-actions">
                      <button type="button" className="adm-btn-text" onClick={() => openEdit(user)}>
                        编辑
                      </button>
                      <button
                        type="button"
                        className="adm-btn-text"
                        disabled={busyId === user.id}
                        onClick={() => void resetPassword(user)}
                      >
                        重置密码
                      </button>
                    </div>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
        <div className="adm-surface-foot">
          <Pagination page={paged.page} total={paged.total} pageSize={10} onChange={paged.setPage} />
        </div>
      </section>

      <Dialog
        open={dialogOpen}
        title={editing ? `编辑用户 · ${editing.username}` : "新建用户"}
        onClose={() => setDialogOpen(false)}
        footer={
          <>
            <button type="button" className="secondary" onClick={() => setDialogOpen(false)}>
              取消
            </button>
            <button type="button" disabled={saving} onClick={() => void saveUser()}>
              {saving ? "保存中…" : "保存"}
            </button>
          </>
        }
      >
        {dialogError && <Alert>{dialogError}</Alert>}
        <div className="adm-form-block">
          <label className="adm-field">
            <span className="adm-field-label">用户名</span>
            <input
              value={draft.username}
              disabled={Boolean(editing)}
              placeholder="学号或登录账号"
              onChange={(event) => setDraft({ ...draft, username: event.target.value })}
            />
          </label>
        </div>
        <div className="adm-form-block">
          <label className="adm-field">
            <span className="adm-field-label">显示名</span>
            <input
              value={draft.displayName}
              placeholder="真实姓名"
              onChange={(event) => setDraft({ ...draft, displayName: event.target.value })}
            />
          </label>
        </div>
        {!editing && (
          <div className="adm-form-block">
            <label className="adm-field">
              <span className="adm-field-label">初始密码</span>
              <input
                type="password"
                value={draft.password}
                placeholder="留空则自动生成临时密码"
                onChange={(event) => setDraft({ ...draft, password: event.target.value })}
              />
              <span className="adm-field-hint">留空时自动生成初始密码，请将密码安全转交用户。</span>
            </label>
          </div>
        )}
        <div className="adm-form-block">
          <div className="adm-field-label" style={{ marginBottom: 6 }}>角色</div>
          <div className="adm-checkbox-row">
            {roles.map((role) => (
              <label className="adm-checkbox" key={role.id}>
                <input
                  type="checkbox"
                  checked={draft.roles.includes(role.code)}
                  onChange={() => toggleRole(role.code)}
                />
                {role.name}（{role.code}）
              </label>
            ))}
          </div>
          <div className="adm-field-hint" style={{ marginTop: 6 }}>
            角色变更或停用会撤销该账号现有会话。
          </div>
        </div>
        {editing && (
          <div className="adm-form-block">
            <div className="adm-checkbox-row">
              <span>账号状态：</span>
              <Switch
                checked={draft.isActive}
                label="启用/停用"
                onChange={(checked) => setDraft({ ...draft, isActive: checked })}
              />
              <span className="adm-subtle">{draft.isActive ? "启用" : "停用"}</span>
            </div>
          </div>
        )}
      </Dialog>

      <RosterImportDialog
        open={importOpen}
        title="批量导入学生"
        importPath="/admin/users/import"
        templatePath="/admin/users/import/template"
        allowModeSelect
        courseSelector={{
          value: importCourseId,
          onChange: setImportCourseId,
          courses: courses.map((course) => ({
            id: course.id,
            code: course.code,
            title: course.title,
            status: course.status,
          })),
        }}
        onClose={() => setImportOpen(false)}
        onImported={(result) => {
          setNotice(
            `批量导入完成：新建 ${result.createdCount} 人，复用 ${result.existing} 人，跳过 ${result.skipped} 行`,
          );
          void load();
        }}
      />
    </div>
  );
}

/* ------------------------------------------------------------------ */
/* 课程管理                                                            */
/* ------------------------------------------------------------------ */

type RosterRow = {
  userId: string;
  username: string;
  displayName: string;
  role: string;
  mustChangePassword: boolean;
};

type CourseTeacher = {
  userId: string;
  username: string;
  displayName: string;
  courseRole: string;
  systemRoles: string[];
};

type CourseInvite = {
  id: string;
  courseId: string;
  createdByName: string | null;
  createdAt: string;
  expiresAt: string;
  maxUses: number;
  usedCount: number;
  lastUsedAt: string | null;
  revokedAt: string | null;
  status: "active" | "revoked" | "expired" | "exhausted";
  inviteUrl?: string;
};

function inviteStatusText(status: string): string {
  const labels: Record<string, string> = {
    active: "有效",
    revoked: "已撤销",
    expired: "已过期",
    exhausted: "已用完",
  };
  return labels[status] ?? status;
}

function inviteStatusTone(status: string): "info" | "success" | "warning" | "danger" | "primary" {
  if (status === "active") return "success";
  if (status === "expired" || status === "exhausted") return "warning";
  if (status === "revoked") return "danger";
  return "info";
}

async function copyText(value: string): Promise<boolean> {
  try {
    if (navigator.clipboard?.writeText) {
      await navigator.clipboard.writeText(value);
      return true;
    }
  } catch {
    // fall through to the legacy path
  }
  try {
    const area = document.createElement("textarea");
    area.value = value;
    area.style.position = "fixed";
    area.style.opacity = "0";
    document.body.appendChild(area);
    area.select();
    const ok = document.execCommand("copy");
    document.body.removeChild(area);
    return ok;
  } catch {
    return false;
  }
}

export function CoursesPage({ isAdmin }: { isAdmin: boolean }) {
  const [courses, setCourses] = useState<Course[]>([]);
  const [selectedId, setSelectedId] = useState("");
  const [roster, setRoster] = useState<RosterRow[]>([]);
  const [keyword, setKeyword] = useState("");
  const [loading, setLoading] = useState(true);
  const [rosterLoading, setRosterLoading] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [dialogOpen, setDialogOpen] = useState(false);
  const [courseCode, setCourseCode] = useState("");
  const [courseTitle, setCourseTitle] = useState("");
  const [courseTerm, setCourseTerm] = useState("2026-2027-1");
  const [dialogError, setDialogError] = useState("");
  const [saving, setSaving] = useState(false);
  const [importOpen, setImportOpen] = useState(false);
  const [addStudentOpen, setAddStudentOpen] = useState(false);
  const [rosterTab, setRosterTab] = useState<"student" | "teacher">("student");
  const [rosterKeyword, setRosterKeyword] = useState("");
  const [courseBusy, setCourseBusy] = useState(false);
  const [teachers, setTeachers] = useState<CourseTeacher[]>([]);
  const [teacherOptions, setTeacherOptions] = useState<AdminUser[]>([]);
  const [teacherUserId, setTeacherUserId] = useState("");
  const [invites, setInvites] = useState<CourseInvite[]>([]);
  const [inviteExpiresDays, setInviteExpiresDays] = useState(7);
  const [inviteMaxUses, setInviteMaxUses] = useState(100);
  const [inviteBusy, setInviteBusy] = useState(false);
  const [createdInviteUrl, setCreatedInviteUrl] = useState("");

  const loadCourses = async (selectId?: string) => {
    try {
      const rows = await apiJson<Course[]>("/courses");
      setCourses(rows);
      setSelectedId((current) => {
        const wanted = selectId ?? current;
        if (wanted && rows.some((row) => row.id === wanted)) return wanted;
        return rows[0]?.id ?? "";
      });
    } catch (e) {
      setError(errorText(e));
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    void loadCourses();
  }, []);

  const loadRoster = async (courseId: string) => {
    if (!courseId) {
      setRoster([]);
      return;
    }
    setRosterLoading(true);
    try {
      setRoster(await apiJson<RosterRow[]>(`/courses/${courseId}/roster`));
    } catch (e) {
      setError(errorText(e));
    } finally {
      setRosterLoading(false);
    }
  };

  useEffect(() => {
    void loadRoster(selectedId);
  }, [selectedId]);

  const filtered = useMemo(() => {
    const kw = keyword.trim().toLowerCase();
    return kw
      ? courses.filter((course) =>
          [course.code, course.title, course.term ?? ""].join(" ").toLowerCase().includes(kw),
        )
      : courses;
  }, [courses, keyword]);
  const paged = usePaged(filtered, 10);
  const selectedCourse = courses.find((course) => course.id === selectedId) ?? null;
  const canManageSelectedCourse = Boolean(selectedCourse?.canImportRoster);

  useEffect(() => {
    setCreatedInviteUrl("");
    if (!selectedId || !canManageSelectedCourse) {
      setInvites([]);
      return;
    }
    void loadInvites(selectedId);
  }, [selectedId, canManageSelectedCourse]);

  const createInvite = async () => {
    if (!selectedId) return;
    setInviteBusy(true);
    setError("");
    setNotice("");
    setCreatedInviteUrl("");
    try {
      const created = await apiJson<CourseInvite>(`/courses/${selectedId}/invites`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ expiresInDays: inviteExpiresDays, maxUses: inviteMaxUses }),
      });
      setCreatedInviteUrl(created.inviteUrl ?? "");
      setNotice(`已生成课程邀请链接，有效期 ${inviteExpiresDays} 天，最多 ${inviteMaxUses} 人加入`);
      await loadInvites(selectedId);
    } catch (e) {
      setError(errorText(e));
    } finally {
      setInviteBusy(false);
    }
  };

  const revokeInvite = async (invite: CourseInvite) => {
    if (!selectedId) return;
    if (!window.confirm("撤销后该链接将无法继续加入课程，确定撤销？")) return;
    setInviteBusy(true);
    setError("");
    setNotice("");
    try {
      await apiJson(`/courses/${selectedId}/invites/${invite.id}/revoke`, { method: "POST" });
      setNotice("邀请链接已撤销");
      await loadInvites(selectedId);
    } catch (e) {
      setError(errorText(e));
    } finally {
      setInviteBusy(false);
    }
  };

  const loadTeachers = async (courseId: string) => {
    if (!isAdmin || !courseId) {
      setTeachers([]);
      return;
    }
    try {
      const rows = await apiJson<CourseTeacher[]>(`/courses/${courseId}/teachers`);
      setTeachers(rows);
    } catch (e) {
      setError(errorText(e));
    }
  };

  const loadInvites = async (courseId: string) => {
    if (!courseId) {
      setInvites([]);
      return;
    }
    try {
      setInvites(await apiJson<CourseInvite[]>(`/courses/${courseId}/invites`));
    } catch (e) {
      setInvites([]);
      setError(errorText(e));
    }
  };

  useEffect(() => {
    setRosterTab("student");
    setRosterKeyword("");
    setImportOpen(false);
    setAddStudentOpen(false);
  }, [selectedId]);

  useEffect(() => {
    void loadTeachers(selectedId);
  }, [selectedId, isAdmin]);

  useEffect(() => {
    if (!isAdmin) {
      setTeacherOptions([]);
      return;
    }
    void apiJson<AdminUser[]>("/admin/users")
      .then((rows) => {
        const options = rows.filter((row) => row.isActive && row.roles.includes("teacher"));
        setTeacherOptions(options);
        setTeacherUserId((current) =>
          options.some((option) => option.id === current) ? current : options[0]?.id ?? "",
        );
      })
      .catch((e) => setError(errorText(e)));
  }, [isAdmin]);

  useEffect(() => {
    const available = teacherOptions.filter(
      (option) => !teachers.some((teacher) => teacher.userId === option.id),
    );
    if (!available.some((option) => option.id === teacherUserId)) {
      setTeacherUserId(available[0]?.id ?? "");
    }
  }, [teacherOptions, teachers, teacherUserId]);

  const transitionCourse = async (action: "activate" | "archive") => {
    if (!selectedId) return;
    setCourseBusy(true);
    setError("");
    setNotice("");
    try {
      const updated = await apiJson<Course>(`/courses/${selectedId}/${action}`, { method: "POST" });
      setNotice(
        action === "activate"
          ? `课程 ${updated.code} 已${updated.status === "active" ? "启用" : "更新"}`
          : `课程 ${updated.code} 已归档`,
      );
      await loadCourses(selectedId);
    } catch (e) {
      setError(errorText(e));
    } finally {
      setCourseBusy(false);
    }
  };

  const addCourseTeacher = async () => {
    if (!selectedId || !teacherUserId) return;
    setCourseBusy(true);
    setError("");
    setNotice("");
    try {
      const added = await apiJson<CourseTeacher>(`/courses/${selectedId}/teachers`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ userId: teacherUserId }),
      });
      setNotice(`已添加课程负责教师 ${added.displayName || added.username}`);
      await Promise.all([loadTeachers(selectedId), loadCourses(selectedId)]);
    } catch (e) {
      setError(errorText(e));
    } finally {
      setCourseBusy(false);
    }
  };

  const removeCourseTeacher = async (teacher: CourseTeacher) => {
    if (!selectedId) return;
    const last = teachers.length <= 1;
    if (!window.confirm(`移除 ${teacher.displayName || teacher.username} 的课程负责教师身份？`)) return;
    if (
      last &&
      !window.confirm("这是该课程最后一名负责教师。移除后课程将无人负责，确定继续？")
    ) {
      return;
    }
    setCourseBusy(true);
    setError("");
    setNotice("");
    try {
      await apiJson(
        `/courses/${selectedId}/teachers/${teacher.userId}${last ? "?confirmRemoveLast=true" : ""}`,
        { method: "DELETE" },
      );
      setNotice(`已移除课程负责教师 ${teacher.displayName || teacher.username}`);
      await Promise.all([loadTeachers(selectedId), loadCourses(selectedId)]);
    } catch (e) {
      setError(errorText(e));
    } finally {
      setCourseBusy(false);
    }
  };

  const createCourse = async () => {
    if (!courseCode.trim() || !courseTitle.trim()) {
      setDialogError("课程代码和名称必填");
      return;
    }
    setSaving(true);
    setDialogError("");
    setError("");
    setNotice("");
    try {
      const created = await apiJson<Course>("/courses", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ code: courseCode.trim(), title: courseTitle.trim(), term: courseTerm.trim() }),
      });
      setDialogOpen(false);
      setCourseCode("");
      setCourseTitle("");
      setNotice(`课程 ${created.code} 已创建为草稿，启用后学生才可访问`);
      await loadCourses(created.id);
    } catch (e) {
      setDialogError(errorText(e));
    } finally {
      setSaving(false);
    }
  };

  const studentRows = useMemo(() => roster.filter((row) => row.role === "student"), [roster]);
  const teacherRows = useMemo(() => roster.filter((row) => row.role === "teacher"), [roster]);
  const visibleRoster = useMemo(() => {
    const rows = rosterTab === "student" ? studentRows : teacherRows;
    const kw = rosterKeyword.trim().toLowerCase();
    return kw
      ? rows.filter((row) => [row.username, row.displayName].join(" ").toLowerCase().includes(kw))
      : rows;
  }, [rosterTab, studentRows, teacherRows, rosterKeyword]);

  const activeCourses = courses.filter((course) => course.status === "active").length;

  return (
    <div className="adm-page">
      <header className="adm-page-head">
        <div>
          <div className="adm-kicker"><span>课程</span><span>COURSES</span></div>
          <h1 className="adm-page-title">课程管理</h1>
          <p className="adm-page-sub">
            {isAdmin
              ? "新课程默认保存为草稿；管理员可分配负责教师、启用或归档课程，并管理学生名册。"
              : "查看课程与学生名册；仅本人负责的课程可以导入 CSV，归档课程只保留历史数据。"}
          </p>
        </div>
        <div className="adm-page-actions">
          <button
            type="button"
            className="secondary"
            onClick={() => {
              void loadCourses(selectedId);
              if (selectedId) void loadRoster(selectedId);
              if (selectedId && isAdmin) void loadTeachers(selectedId);
            }}
          >
            <Icon name="refresh" size={14} />
            刷新
          </button>
          {isAdmin && selectedCourse && (
            <button
              type="button"
              className="secondary"
              disabled={courseBusy}
              onClick={() =>
                void transitionCourse(selectedCourse.status === "active" ? "archive" : "activate")
              }
            >
              {courseBusy
                ? "处理中…"
                : selectedCourse.status === "active"
                  ? "归档课程"
                  : selectedCourse.status === "archived"
                    ? "恢复课程"
                    : "启用课程"}
            </button>
          )}
          {isAdmin && (
            <button type="button" onClick={() => setDialogOpen(true)}>
              <Icon name="plus" size={14} />
              新建课程
            </button>
          )}
        </div>
      </header>

      <section className="adm-ledger" aria-label="课程概览">
        <div className="adm-ledger-item">
          <span className="adm-ledger-label">课程总数</span>
          <div className="adm-ledger-figure"><strong>{courses.length}</strong><span>全部课程</span></div>
        </div>
        <div className="adm-ledger-item">
          <span className="adm-ledger-label">启用课程</span>
          <div className="adm-ledger-figure"><strong>{activeCourses}</strong><span>状态为 active</span></div>
        </div>
        <div className="adm-ledger-item">
          <span className="adm-ledger-label">当前课程</span>
          <div className="adm-ledger-figure"><strong className="is-text">{selectedCourse?.code ?? "—"}</strong><span>{selectedCourse?.title ?? "未选择"}</span></div>
        </div>
        <div className="adm-ledger-item">
          <span className="adm-ledger-label">名册人数</span>
          <div className="adm-ledger-figure"><strong>{selectedCourse ? studentRows.length : "—"}</strong><span>{selectedCourse ? "已选课学生" : "选择课程后显示"}</span></div>
        </div>
      </section>

      {error && <Alert>{error}</Alert>}
      {notice && <Alert kind="success">{notice}</Alert>}

      <div className="adm-courses-layout">
        <section className="adm-surface adm-course-list">
          <div className="adm-surface-head">
            <div>
              <h2>课程列表</h2>
              <span className="adm-surface-kicker">COURSES</span>
            </div>
          </div>
          <div className="adm-surface-toolbar">
            <SearchInput
              value={keyword}
              onChange={(value) => {
                setKeyword(value);
                paged.setPage(1);
              }}
              placeholder="搜索课程代码 / 名称"
            />
            <div className="adm-toolbar-meta">
              共 <strong>{filtered.length}</strong> 门课程
            </div>
          </div>
          {loading ? (
            <Empty text="正在加载课程…" />
          ) : paged.pageRows.length === 0 ? (
            <Empty text="暂无课程" />
          ) : (
            <div className="course-list">
              {paged.pageRows.map((course) => (
                <button
                  type="button"
                  key={course.id}
                  className={`course-row${course.id === selectedId ? " active" : ""}`}
                  onClick={() => setSelectedId(course.id)}
                >
                  <span className="course-row-main">
                    <span className="course-row-code adm-mono">{course.code}</span>
                    <strong className="course-row-title">{course.title}</strong>
                    <span className="course-row-meta">{course.term ?? "未设置学期"}</span>
                  </span>
                  <span className="course-row-side">
                    <span className={`adm-state-text adm-state-text-${course.status === "active" ? "success" : "info"}`}>
                      <i aria-hidden="true" />
                      {statusText(course.status)}
                    </span>
                    <span className="course-row-action">{course.id === selectedId ? "当前课程" : "查看名册"}</span>
                  </span>
                </button>
              ))}
            </div>
          )}
          <div className="adm-surface-foot">
            <Pagination page={paged.page} total={paged.total} pageSize={10} onChange={paged.setPage} />
          </div>
        </section>

        <section className="adm-surface adm-roster">
          <div className="adm-surface-head">
            <div>
              <h2>{selectedCourse ? `课程名册 · ${selectedCourse.code}` : "课程名册"}</h2>
              <span className="adm-surface-kicker">
                ROSTER{selectedCourse ? ` · ${selectedCourse.title}` : ""}
              </span>
            </div>
            {selectedCourse && selectedCourse.canImportRoster && (
              <div className="roster-head-actions">
                <button type="button" className="secondary" onClick={() => setAddStudentOpen(true)}>
                  <Icon name="plus" size={14} />
                  手动添加学生
                </button>
                <button type="button" onClick={() => setImportOpen(true)}>
                  <Icon name="upload" size={14} />
                  导入名册
                </button>
              </div>
            )}
            {selectedCourse && !selectedCourse.canImportRoster && (
              <span className="adm-subtle">
                {selectedCourse.status === "archived"
                  ? "归档课程不可新增名册"
                  : "仅管理员或本课程负责教师可导入名册"}
              </span>
            )}
          </div>
          {!selectedCourse ? (
            <div className="adm-empty">请选择一门课程查看名册</div>
          ) : (
            <>
              <div className="adm-surface-toolbar roster-toolbar">
                <div className="roster-tabs" role="tablist" aria-label="名册角色">
                  <button
                    type="button"
                    role="tab"
                    aria-selected={rosterTab === "student"}
                    className={`roster-tab${rosterTab === "student" ? " active" : ""}`}
                    onClick={() => setRosterTab("student")}
                  >
                    学生 <span>{studentRows.length}</span>
                  </button>
                  <button
                    type="button"
                    role="tab"
                    aria-selected={rosterTab === "teacher"}
                    className={`roster-tab${rosterTab === "teacher" ? " active" : ""}`}
                    onClick={() => setRosterTab("teacher")}
                  >
                    教师 <span>{teacherRows.length}</span>
                  </button>
                </div>
                <SearchInput
                  value={rosterKeyword}
                  onChange={setRosterKeyword}
                  placeholder="搜索学号 / 姓名"
                />
              </div>
              {rosterLoading ? (
                <div className="adm-empty">正在加载名册…</div>
              ) : visibleRoster.length === 0 ? (
                <div className="adm-empty">
                  {rosterKeyword.trim()
                    ? "没有匹配的成员"
                    : rosterTab === "student"
                      ? selectedCourse.canImportRoster
                        ? "该课程还没有学生，可导入 CSV 名册或手动添加学生"
                        : "该课程还没有学生"
                      : "该课程尚未分配负责教师"}
                </div>
              ) : rosterTab === "student" ? (
                <table>
                  <thead>
                    <tr>
                      <th>#</th>
                      <th>学号 / 用户名</th>
                      <th>姓名</th>
                      <th>账号状态</th>
                    </tr>
                  </thead>
                  <tbody>
                    {visibleRoster.map((row, index) => (
                      <tr key={row.userId}>
                        <td className="adm-row-no">{String(index + 1).padStart(2, "0")}</td>
                        <td className="adm-mono">{row.username}</td>
                        <td>{row.displayName}</td>
                        <td>
                          {row.mustChangePassword ? (
                            <Tag tone="warning">待改密</Tag>
                          ) : (
                            <Tag tone="success">正常</Tag>
                          )}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              ) : (
                <table>
                  <thead>
                    <tr>
                      <th>#</th>
                      <th>学号 / 用户名</th>
                      <th>姓名</th>
                      <th>课程角色</th>
                    </tr>
                  </thead>
                  <tbody>
                    {visibleRoster.map((row, index) => (
                      <tr key={row.userId}>
                        <td className="adm-row-no">{String(index + 1).padStart(2, "0")}</td>
                        <td className="adm-mono">{row.username}</td>
                        <td>{row.displayName}</td>
                        <td>
                          <Tag tone="primary">教师</Tag>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              )}
            </>
          )}
          <div className="course-roster-note">
            CSV 需包含 <code>student_no</code> 和 <code>name</code> 两列；导入会创建不存在的学生账号并生成一次性初始密码。
          </div>
        </section>
      </div>

      {selectedCourse && selectedCourse.canImportRoster && (
        <section className="adm-surface">
          <div className="adm-surface-head">
            <div>
              <h2>课程邀请 · {selectedCourse.code}</h2>
              <span className="adm-surface-kicker">INVITES · 仅已有平台账号的学生可加入</span>
            </div>
          </div>
          <div className="adm-surface-body">
            <div style={{ display: "flex", gap: 8, alignItems: "center", marginBottom: 12, flexWrap: "wrap" }}>
              <label style={{ display: "flex", gap: 6, alignItems: "center", fontSize: 12 }}>
                有效期
                <select
                  value={inviteExpiresDays}
                  disabled={inviteBusy}
                  onChange={(event) => setInviteExpiresDays(Number(event.target.value))}
                >
                  <option value={1}>1 天</option>
                  <option value={3}>3 天</option>
                  <option value={7}>7 天</option>
                  <option value={14}>14 天</option>
                  <option value={30}>30 天</option>
                </select>
              </label>
              <label style={{ display: "flex", gap: 6, alignItems: "center", fontSize: 12 }}>
                最多加入人数
                <input
                  type="number"
                  min={1}
                  max={1000}
                  value={inviteMaxUses}
                  disabled={inviteBusy}
                  style={{ width: 84 }}
                  onChange={(event) =>
                    setInviteMaxUses(Math.max(1, Math.min(1000, Number(event.target.value) || 1)))
                  }
                />
              </label>
              <button
                type="button"
                disabled={inviteBusy || selectedCourse.status !== "active"}
                onClick={() => void createInvite()}
              >
                {inviteBusy ? "处理中…" : "生成邀请链接"}
              </button>
              {selectedCourse.status !== "active" && (
                <span className="adm-subtle">课程启用后才能生成邀请链接</span>
              )}
            </div>
            <p className="adm-subtle" style={{ marginTop: 0 }}>
              学生打开链接后需要使用已有平台账号登录再加入课程；没有账号的学生会被拒绝，请先由管理员创建账号或通过名单导入。
            </p>
            {createdInviteUrl && (
              <div className="adm-alert adm-alert-success" style={{ marginBottom: 12 }}>
                <div style={{ marginBottom: 6 }}>
                  邀请链接仅展示一次，请立即复制。拿到链接的学生登录后即可加入本课程。
                </div>
                <div style={{ display: "flex", gap: 8, alignItems: "center", flexWrap: "wrap" }}>
                  <code style={{ wordBreak: "break-all" }}>{createdInviteUrl}</code>
                  <button
                    type="button"
                    onClick={async () => {
                      const ok = await copyText(createdInviteUrl);
                      if (ok) setNotice("邀请链接已复制");
                      else setError("复制失败，请手动选中链接复制");
                    }}
                  >
                    复制链接
                  </button>
                </div>
              </div>
            )}
            {invites.length === 0 ? (
              <div className="adm-empty">该课程还没有邀请链接</div>
            ) : (
              <table>
                <thead>
                  <tr>
                    <th>状态</th>
                    <th>使用人数</th>
                    <th>有效期至</th>
                    <th>创建人</th>
                    <th>创建时间</th>
                    <th>操作</th>
                  </tr>
                </thead>
                <tbody>
                  {invites.map((invite) => (
                    <tr key={invite.id}>
                      <td><Tag tone={inviteStatusTone(invite.status)}>{inviteStatusText(invite.status)}</Tag></td>
                      <td>{invite.usedCount} / {invite.maxUses}</td>
                      <td>{formatTime(invite.expiresAt)}</td>
                      <td>{invite.createdByName ?? "—"}</td>
                      <td>{formatTime(invite.createdAt)}</td>
                      <td>
                        {invite.status === "active" ? (
                          <button
                            type="button"
                            className="secondary"
                            disabled={inviteBusy}
                            onClick={() => void revokeInvite(invite)}
                          >
                            撤销
                          </button>
                        ) : (
                          <span className="adm-subtle">—</span>
                        )}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
          </div>
        </section>
      )}

      {isAdmin && selectedCourse && (
        <section className="adm-surface">
          <div className="adm-surface-head">
            <div>
              <h2>课程负责教师 · {selectedCourse.code}</h2>
              <span className="adm-surface-kicker">COURSE TEACHERS</span>
            </div>
          </div>
          <div className="adm-surface-body">
            {selectedCourse.status !== "archived" && (
              <div style={{ display: "flex", gap: 8, alignItems: "center", marginBottom: 12, flexWrap: "wrap" }}>
                <select
                  value={teacherUserId}
                  disabled={courseBusy}
                  onChange={(event) => setTeacherUserId(event.target.value)}
                >
                  {teacherOptions
                    .filter((option) => !teachers.some((teacher) => teacher.userId === option.id))
                    .map((option) => (
                      <option key={option.id} value={option.id}>
                        {option.displayName || option.username}（{option.username}）
                      </option>
                    ))}
                </select>
                <button
                  type="button"
                  disabled={courseBusy || !teacherUserId}
                  onClick={() => void addCourseTeacher()}
                >
                  添加负责教师
                </button>
              </div>
            )}
            {teachers.length === 0 ? (
              <div className="adm-empty">该课程尚未分配负责教师，当前只有管理员可以导入名册</div>
            ) : (
              <table>
                <thead>
                  <tr>
                    <th>用户名</th>
                    <th>姓名</th>
                    <th>课程角色</th>
                    <th>系统角色</th>
                    <th>操作</th>
                  </tr>
                </thead>
                <tbody>
                  {teachers.map((teacher) => (
                    <tr key={teacher.userId}>
                      <td className="adm-mono">{teacher.username}</td>
                      <td>{teacher.displayName}</td>
                      <td><Tag tone="success">课程教师</Tag></td>
                      <td>{teacher.systemRoles.join(" / ")}</td>
                      <td>
                        <button
                          type="button"
                          className="adm-btn-text"
                          disabled={courseBusy || selectedCourse.status === "archived"}
                          onClick={() => void removeCourseTeacher(teacher)}
                        >
                          移除
                        </button>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
            <p className="adm-subtle" style={{ marginBottom: 0 }}>
              只有系统教师可以分配为课程负责教师；移除课程教师不改变系统角色，也不删除历史教学数据。移除最后一名教师需要二次确认。
            </p>
          </div>
        </section>
      )}

      {selectedCourse && (
        <RosterImportDialog
          open={importOpen}
          title={`导入学生名册 · ${selectedCourse.code}`}
          importPath={`/courses/${selectedCourse.id}/roster/import`}
          templatePath={`/courses/${selectedCourse.id}/roster/template`}
          allowModeSelect={isAdmin}
          onClose={() => setImportOpen(false)}
          onImported={(result) => {
            setNotice(
              `名册导入完成：共 ${result.total} 行，处理 ${result.processed} 行，跳过 ${result.skipped} 行，新建 ${result.createdCount} 人，新选课 ${result.enrolled} 人`,
            );
            void loadRoster(selectedCourse.id);
          }}
        />
      )}

      {selectedCourse && (
        <RosterAddStudentDialog
          open={addStudentOpen}
          courseId={selectedCourse.id}
          courseCode={selectedCourse.code}
          onClose={() => setAddStudentOpen(false)}
          onAdded={(result) => {
            setNotice(
              result.created
                ? `已创建学生账号 ${result.username} 并加入课程`
                : result.alreadyEnrolled
                  ? `${result.username} 已在课程名册中`
                  : `已将 ${result.username} 加入课程`,
            );
            void loadRoster(selectedCourse.id);
          }}
        />
      )}

      <Dialog
        open={dialogOpen}
        title="新建课程"
        onClose={() => setDialogOpen(false)}
        footer={
          <>
            <button type="button" className="secondary" onClick={() => setDialogOpen(false)}>
              取消
            </button>
            <button type="button" disabled={saving} onClick={() => void createCourse()}>
              {saving ? "创建中…" : "创建"}
            </button>
          </>
        }
      >
        {dialogError && <Alert>{dialogError}</Alert>}
        <p className="adm-subtle" style={{ marginTop: 0 }}>
          新课程将保存为草稿，学生不可见；由管理员启用后才正式开放。
        </p>
        <div className="adm-form-block">
          <label className="adm-field">
            <span className="adm-field-label">课程代码</span>
            <input value={courseCode} placeholder="例如 OS101" onChange={(event) => setCourseCode(event.target.value)} />
          </label>
        </div>
        <div className="adm-form-block">
          <label className="adm-field">
            <span className="adm-field-label">课程名称</span>
            <input value={courseTitle} placeholder="例如 操作系统实验" onChange={(event) => setCourseTitle(event.target.value)} />
          </label>
        </div>
        <div className="adm-form-block">
          <label className="adm-field">
            <span className="adm-field-label">学期</span>
            <input value={courseTerm} onChange={(event) => setCourseTerm(event.target.value)} />
          </label>
        </div>
      </Dialog>
    </div>
  );
}

/* ------------------------------------------------------------------ */
/* 系统配置                                                            */
/* ------------------------------------------------------------------ */

export function ConfigPage() {
  const [settingsText, setSettingsText] = useState("{}");
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");

  const load = async () => {
    setError("");
    try {
      const data = await apiJson<{ settings: Record<string, unknown> }>("/admin/settings");
      setSettingsText(JSON.stringify(data.settings ?? {}, null, 2));
    } catch (e) {
      setError(errorText(e));
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    void load();
  }, []);

  const save = async () => {
    let parsed: Record<string, unknown>;
    try {
      parsed = JSON.parse(settingsText) as Record<string, unknown>;
      if (!parsed || Array.isArray(parsed) || typeof parsed !== "object") {
        throw new Error("设置必须是 JSON 对象");
      }
    } catch (e) {
      setError(errorText(e));
      return;
    }
    setBusy(true);
    setError("");
    setNotice("");
    try {
      const result = await apiJson<{ settings: Record<string, unknown> }>("/admin/settings", {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ settings: parsed }),
      });
      setSettingsText(JSON.stringify(result.settings ?? {}, null, 2));
      setNotice("平台设置已保存");
    } catch (e) {
      setError(errorText(e));
    } finally {
      setBusy(false);
    }
  };

  let parsedSettings: Record<string, unknown> | null = null;
  let jsonStatus = "";
  try {
    const parsed = JSON.parse(settingsText);
    if (parsed && typeof parsed === "object" && !Array.isArray(parsed)) {
      parsedSettings = parsed as Record<string, unknown>;
    } else {
      jsonStatus = "设置必须是 JSON 对象";
    }
  } catch (e) {
    jsonStatus = errorText(e);
  }
  const settingKeys = parsedSettings ? Object.keys(parsedSettings) : [];

  return (
    <div className="adm-page">
      <header className="adm-page-head">
        <div>
          <div className="adm-kicker"><span>系统</span><span>SETTINGS</span></div>
          <h1 className="adm-page-title">系统配置</h1>
          <p className="adm-page-sub">
            平台级配置以 JSON 对象保存；值为 null 时删除该键，配置修改会写入审计日志。
          </p>
        </div>
        <div className="adm-page-actions">
          <button type="button" className="secondary" onClick={() => void load()}>
            <Icon name="refresh" size={14} />
            刷新
          </button>
          <button type="button" disabled={busy || loading || Boolean(jsonStatus)} onClick={() => void save()}>
            {busy ? "保存中…" : "保存设置"}
          </button>
        </div>
      </header>

      <section className="adm-ledger" aria-label="配置概览">
        <div className="adm-ledger-item">
          <span className="adm-ledger-label">顶层配置键</span>
          <div className="adm-ledger-figure"><strong>{parsedSettings ? settingKeys.length : "—"}</strong><span>JSON 顶层字段</span></div>
        </div>
        <div className="adm-ledger-item">
          <span className="adm-ledger-label">JSON 状态</span>
          <div className="adm-ledger-figure">
            <strong className={`is-text ${jsonStatus ? "config-status-error" : "config-status-valid"}`}>{jsonStatus ? "格式错误" : "有效"}</strong>
            <span>{jsonStatus ? "请先修正语法或结构" : "可直接保存"}</span>
          </div>
        </div>
        <div className="adm-ledger-item">
          <span className="adm-ledger-label">字符数</span>
          <div className="adm-ledger-figure"><strong>{settingsText.length}</strong><span>当前编辑器内容</span></div>
        </div>
        <div className="adm-ledger-item">
          <span className="adm-ledger-label">写入范围</span>
          <div className="adm-ledger-figure"><strong className="is-text">全局</strong><span>平台级设置</span></div>
        </div>
      </section>

      {error && <Alert>{error}</Alert>}
      {notice && <Alert kind="success">{notice}</Alert>}

      <div className="config-layout">
        <section className="adm-surface">
          <div className="adm-surface-head">
            <div>
              <h2>平台配置 JSON</h2>
              <span className="adm-surface-kicker">SETTINGS.JSON</span>
            </div>
            <span className={`adm-tag adm-tag-${jsonStatus ? "danger" : "success"}`}>{jsonStatus ? "格式错误" : "有效"}</span>
          </div>
          <div className="config-editor-body">
            {loading ? (
              <div className="adm-empty">正在加载配置…</div>
            ) : (
              <>
                <textarea
                  rows={20}
                  className="config-editor"
                  value={settingsText}
                  spellCheck={false}
                  onChange={(event) => setSettingsText(event.target.value)}
                />
                {jsonStatus && <div className="config-json-error">{jsonStatus}</div>}
                <div className="config-editor-foot">
                  <span className="adm-subtle">值为 null 时删除该键；保存后会立即生效并记录审计日志。</span>
                  <button type="button" disabled={busy || Boolean(jsonStatus)} onClick={() => void save()}>
                    {busy ? "保存中…" : "保存设置"}
                  </button>
                </div>
              </>
            )}
          </div>
        </section>

        <aside className="config-side">
          <section className="adm-surface">
            <div className="adm-surface-head">
              <div>
                <h2>当前顶层键</h2>
                <span className="adm-surface-kicker">KEYS</span>
              </div>
            </div>
            <div className="adm-surface-body config-key-list">
              {settingKeys.length === 0 ? (
                <span className="adm-subtle">暂无顶层键。</span>
              ) : (
                settingKeys.map((key) => (
                  <code key={key} className="config-key">{key}</code>
                ))
              )}
            </div>
          </section>
          <section className="adm-surface">
            <div className="adm-surface-head">
              <div>
                <h2>编辑说明</h2>
                <span className="adm-surface-kicker">NOTES</span>
              </div>
            </div>
            <ul className="config-notes">
              <li>内容必须是 JSON 对象，不能是数组或单个值。</li>
              <li>将某个键的值设为 <code>null</code>，保存时会删除该键。</li>
              <li>保存前会在本地校验 JSON 语法与顶层结构。</li>
              <li>所有修改都会写入审计日志。</li>
            </ul>
          </section>
        </aside>
      </div>
    </div>
  );
}

/* ------------------------------------------------------------------ */
/* 环境档案                                                            */
/* ------------------------------------------------------------------ */

type EnvProfile = {
  id: string;
  code: string;
  version: number;
  name: string;
  description: string;
  terminalImage: string;
  ideImage: string;
  toolchainImage: string;
  status: string;
  createdAt: string | null;
};

export function ProfilesPage() {
  const [profiles, setProfiles] = useState<EnvProfile[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [dialogOpen, setDialogOpen] = useState(false);
  const [dialogError, setDialogError] = useState("");
  const [saving, setSaving] = useState(false);
  const [busy, setBusy] = useState(false);
  const [draft, setDraft] = useState({
    code: "",
    name: "",
    description: "",
    terminalImage: "ospilot-toolchain:dev",
    ideImage: "ospilot-ide:dev",
    toolchainImage: "ospilot-toolchain:dev",
  });

  const load = async () => {
    setError("");
    try {
      setProfiles(await apiJson<EnvProfile[]>("/admin/env-profiles"));
    } catch (e) {
      setError(errorText(e));
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    void load();
  }, []);

  const createProfile = async () => {
    if (!draft.code.trim() || !draft.name.trim()) {
      setDialogError("code 和名称必填");
      return;
    }
    setSaving(true);
    setDialogError("");
    setError("");
    setNotice("");
    try {
      const created = await apiJson<EnvProfile>("/admin/env-profiles", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          code: draft.code.trim(),
          name: draft.name.trim(),
          description: draft.description.trim(),
          terminalImage: draft.terminalImage.trim(),
          ideImage: draft.ideImage.trim(),
          toolchainImage: draft.toolchainImage.trim(),
        }),
      });
      setNotice(`已创建环境档案 ${created.code} v${created.version}；旧活动版本已归档`);
      setDialogOpen(false);
      setDraft({
        code: "",
        name: "",
        description: "",
        terminalImage: "ospilot-toolchain:dev",
        ideImage: "ospilot-ide:dev",
        toolchainImage: "ospilot-toolchain:dev",
      });
      await load();
    } catch (e) {
      setDialogError(errorText(e));
    } finally {
      setSaving(false);
    }
  };

  const archiveProfile = async (profile: EnvProfile) => {
    if (!window.confirm(`归档 ${profile.code} v${profile.version}？`)) return;
    setBusy(true);
    setError("");
    setNotice("");
    try {
      await apiJson(`/admin/env-profiles/${profile.id}/archive`, { method: "POST" });
      setNotice(`已归档 ${profile.code} v${profile.version}`);
      await load();
    } catch (e) {
      setError(errorText(e));
    } finally {
      setBusy(false);
    }
  };

  const activeProfiles = profiles.filter((profile) => profile.status === "active").length;
  const archivedProfiles = profiles.filter((profile) => profile.status === "archived").length;
  const codeCount = new Set(profiles.map((profile) => profile.code)).size;

  return (
    <div className="adm-page">
      <header className="adm-page-head">
        <div>
          <div className="adm-kicker"><span>系统</span><span>ENV PROFILES</span></div>
          <h1 className="adm-page-title">环境档案</h1>
          <p className="adm-page-sub">
            管理终端、IDE 与判分工具链镜像版本；同 code 新建版本会自动归档旧活动版本。
          </p>
        </div>
        <div className="adm-page-actions">
          <button type="button" className="secondary" onClick={() => void load()}>
            <Icon name="refresh" size={14} />
            刷新
          </button>
          <button type="button" onClick={() => setDialogOpen(true)}>
            <Icon name="plus" size={14} />
            新建环境档案版本
          </button>
        </div>
      </header>

      <section className="adm-ledger" aria-label="环境档案概览">
        <div className="adm-ledger-item">
          <span className="adm-ledger-label">档案版本总数</span>
          <div className="adm-ledger-figure"><strong>{profiles.length}</strong><span>全部版本</span></div>
        </div>
        <div className="adm-ledger-item">
          <span className="adm-ledger-label">活动版本</span>
          <div className="adm-ledger-figure"><strong>{activeProfiles}</strong><span>当前可用</span></div>
        </div>
        <div className="adm-ledger-item">
          <span className="adm-ledger-label">已归档</span>
          <div className="adm-ledger-figure"><strong>{archivedProfiles}</strong><span>历史版本</span></div>
        </div>
        <div className="adm-ledger-item">
          <span className="adm-ledger-label">Profile Code</span>
          <div className="adm-ledger-figure"><strong>{codeCount}</strong><span>个不同 code</span></div>
        </div>
      </section>

      {error && <Alert>{error}</Alert>}
      {notice && <Alert kind="success">{notice}</Alert>}

      <section className="adm-surface">
        <div className="adm-surface-head">
          <div>
            <h2>环境档案版本</h2>
            <span className="adm-surface-kicker">PROFILES</span>
          </div>
        </div>
        {loading ? (
          <div className="adm-empty">正在加载环境档案…</div>
        ) : profiles.length === 0 ? (
          <div className="adm-empty">暂未配置环境档案</div>
        ) : (
          <table className="profile-table">
            <thead>
              <tr>
                <th>#</th>
                <th>Code / 名称</th>
                <th>版本</th>
                <th>状态</th>
                <th>镜像配置</th>
                <th>操作</th>
              </tr>
            </thead>
            <tbody>
              {profiles.map((profile, index) => (
                <tr key={profile.id}>
                  <td className="adm-row-no">{String(index + 1).padStart(2, "0")}</td>
                  <td>
                    <div className="profile-name-block">
                      <span className="adm-mono profile-code">{profile.code}</span>
                      <strong className="adm-cell-title">{profile.name}</strong>
                      {profile.description && <span className="profile-desc">{profile.description}</span>}
                    </div>
                  </td>
                  <td className="adm-mono">v{profile.version}</td>
                  <td><Tag tone={profile.status === "active" ? "success" : "info"}>{statusText(profile.status)}</Tag></td>
                  <td>
                    <div className="profile-images">
                      <div><span>终端</span><code>{profile.terminalImage}</code></div>
                      <div><span>IDE</span><code>{profile.ideImage}</code></div>
                      <div><span>判分</span><code>{profile.toolchainImage}</code></div>
                    </div>
                  </td>
                  <td>
                    {profile.status === "active" ? (
                      <button
                        type="button"
                        className="adm-btn-danger-text"
                        disabled={busy}
                        onClick={() => void archiveProfile(profile)}
                      >
                        归档
                      </button>
                    ) : (
                      <span className="adm-subtle">—</span>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
        <div className="profile-note">
          同 code 新建版本会自动归档旧活动版本；已发布题目版本继续使用各自冻结的环境快照。
        </div>
      </section>

      <Dialog
        open={dialogOpen}
        title="新建环境档案版本"
        onClose={() => setDialogOpen(false)}
        width={720}
        footer={
          <>
            <button type="button" className="secondary" onClick={() => setDialogOpen(false)}>
              取消
            </button>
            <button type="button" disabled={saving} onClick={() => void createProfile()}>
              {saving ? "创建中…" : "创建新版本"}
            </button>
          </>
        }
      >
        {dialogError && <Alert>{dialogError}</Alert>}
        <div className="adm-form-grid">
          <label className="adm-field">
            <span className="adm-field-label">code</span>
            <input value={draft.code} placeholder="例如 cpp-toolchain" onChange={(event) => setDraft({ ...draft, code: event.target.value })} />
          </label>
          <label className="adm-field">
            <span className="adm-field-label">名称</span>
            <input value={draft.name} onChange={(event) => setDraft({ ...draft, name: event.target.value })} />
          </label>
        </div>
        <div className="adm-form-block" style={{ marginTop: 16 }}>
          <label className="adm-field">
            <span className="adm-field-label">说明</span>
            <input value={draft.description} onChange={(event) => setDraft({ ...draft, description: event.target.value })} />
          </label>
        </div>
        <div className="adm-form-grid" style={{ marginTop: 16 }}>
          <label className="adm-field">
            <span className="adm-field-label">终端镜像</span>
            <input className="adm-mono" value={draft.terminalImage} onChange={(event) => setDraft({ ...draft, terminalImage: event.target.value })} />
          </label>
          <label className="adm-field">
            <span className="adm-field-label">IDE 镜像</span>
            <input className="adm-mono" value={draft.ideImage} onChange={(event) => setDraft({ ...draft, ideImage: event.target.value })} />
          </label>
          <label className="adm-field">
            <span className="adm-field-label">判分工具链镜像</span>
            <input className="adm-mono" value={draft.toolchainImage} onChange={(event) => setDraft({ ...draft, toolchainImage: event.target.value })} />
          </label>
        </div>
      </Dialog>
    </div>
  );
}

/* ------------------------------------------------------------------ */
/* 判题服务器（节点）                                                  */
/* ------------------------------------------------------------------ */

export function NodesPage() {
  const [nodes, setNodes] = useState<NodeInfo[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [busyNode, setBusyNode] = useState("");
  const [notice, setNotice] = useState("");

  const load = async () => {
    try {
      const data = await apiJson<{ nodes: NodeInfo[] }>("/admin/nodes");
      setNodes(data.nodes ?? []);
      setError("");
    } catch (e) {
      setError(errorText(e));
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    void load();
    const timer = window.setInterval(() => void load(), 5000);
    return () => window.clearInterval(timer);
  }, []);

  const changeFence = async (node: NodeInfo, fenced: boolean) => {
    const label = fenced ? "禁用" : "恢复";
    const reason = window.prompt(`请输入${label}节点 ${node.nodeId} 的原因`, "");
    if (reason === null) return;
    if (fenced && !window.confirm(`禁用节点 ${node.nodeId} 会终止该节点上的会话，确认继续？`)) return;
    setBusyNode(node.nodeId);
    setError("");
    setNotice("");
    try {
      await apiJson(`/teacher/nodes/${node.nodeId}/${fenced ? "fence" : "unfence"}`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ reason: reason.slice(0, 512) }),
      });
      setNotice(`节点 ${node.nodeId} 已${label}`);
      await load();
    } catch (e) {
      setError(errorText(e));
    } finally {
      setBusyNode("");
    }
  };

  const healthyCount = nodes.filter((node) => node.healthy).length;
  const fencedCount = nodes.filter((node) => node.fenced).length;
  const sessionTotal = nodes.reduce((sum, node) => sum + node.sessions, 0);
  const ideTotal = nodes.reduce((sum, node) => sum + node.ideSessions, 0);

  return (
    <div className="adm-page">
      <header className="adm-page-head">
        <div>
          <div className="adm-kicker"><span>系统</span><span>JUDGE NODES</span></div>
          <h1 className="adm-page-title">判题服务器</h1>
          <p className="adm-page-sub">
            节点通过服务 token 与平台通信；展示健康、容量与 fence 状态，不显示密钥。
          </p>
        </div>
        <div className="adm-page-actions">
          <span className="adm-refresh-hint">每 5 秒自动刷新</span>
          <button type="button" className="secondary" onClick={() => void load()}>
            <Icon name="refresh" size={14} />
            刷新
          </button>
        </div>
      </header>

      <section className="adm-ledger" aria-label="节点概览">
        <div className="adm-ledger-item">
          <span className="adm-ledger-label">节点总数</span>
          <div className="adm-ledger-figure"><strong>{nodes.length}</strong><span>已配置节点</span></div>
        </div>
        <div className="adm-ledger-item">
          <span className="adm-ledger-label">健康节点</span>
          <div className="adm-ledger-figure"><strong>{healthyCount}</strong><span>心跳正常</span></div>
        </div>
        <div className="adm-ledger-item">
          <span className="adm-ledger-label">已禁用</span>
          <div className="adm-ledger-figure"><strong>{fencedCount}</strong><span>fenced 节点</span></div>
        </div>
        <div className="adm-ledger-item">
          <span className="adm-ledger-label">活跃会话</span>
          <div className="adm-ledger-figure"><strong>{sessionTotal}</strong><span>其中 IDE {ideTotal} 个</span></div>
        </div>
      </section>

      {error && <Alert>{error}</Alert>}
      {notice && <Alert kind="success">{notice}</Alert>}

      {loading ? (
        <div className="adm-empty">正在检查节点状态…</div>
      ) : nodes.length === 0 ? (
        <div className="adm-empty">未配置节点</div>
      ) : (
        <div className="node-grid">
          {nodes.map((node) => {
            const capacityPercent =
              node.capacity && node.capacity.capacity > 0
                ? Math.min(100, Math.round((node.capacity.active / node.capacity.capacity) * 100))
                : 0;
            return (
              <article
                className={`node-card${node.fenced ? " is-fenced" : ""}${!node.healthy ? " is-unhealthy" : ""}`}
                key={node.nodeId}
              >
                <header className="node-card-head">
                  <div className="node-title-block">
                    <span className="adm-mono node-id">{node.nodeId}</span>
                    <div className="node-tags">
                      <span className={`adm-tag adm-tag-${node.healthy ? "success" : "danger"}`}>
                        {node.healthy ? "健康" : "异常"}
                      </span>
                      {node.fenced && <span className="adm-tag adm-tag-warning">已禁用</span>}
                    </div>
                  </div>
                  <button
                    type="button"
                    className={node.fenced ? "adm-btn-text" : "adm-btn-danger-text"}
                    disabled={busyNode === node.nodeId}
                    onClick={() => void changeFence(node, !node.fenced)}
                  >
                    {busyNode === node.nodeId ? "处理中…" : node.fenced ? "解除禁用" : "禁用节点"}
                  </button>
                </header>

                <div className="node-metrics">
                  <div className="node-metric">
                    <span>会话</span>
                    <strong>{node.sessions}</strong>
                  </div>
                  <div className="node-metric">
                    <span>IDE 会话</span>
                    <strong>
                      {node.ideSessions}
                      <small> / {node.capacity?.ideQuota ?? "—"}</small>
                    </strong>
                  </div>
                  <div className="node-metric">
                    <span>容器容量</span>
                    <strong>
                      {node.capacity ? `${node.capacity.active} / ${node.capacity.capacity}` : "—"}
                    </strong>
                    {node.capacity && (
                      <div className="node-capacity-bar">
                        <span
                          className={capacityPercent >= 85 ? "high" : ""}
                          style={{ width: `${capacityPercent}%` }}
                        />
                      </div>
                    )}
                  </div>
                  <div className="node-metric">
                    <span>心跳时间</span>
                    <strong className="node-heartbeat">
                      {node.capacity
                        ? formatTime(new Date(node.capacity.heartbeat * 1000).toISOString())
                        : "—"}
                    </strong>
                  </div>
                </div>

                {node.fenced && (
                  <div className="node-fence-note">
                    <span className="adm-subtle">fence 原因：</span>
                    {node.fenceReason ?? "未填写"}
                  </div>
                )}
                {node.error && <div className="node-error-note">{node.error}</div>}

                <footer className="node-card-foot">
                  <span className="adm-subtle">
                    {node.capacity
                      ? `容器 ${node.capacity.active}/${node.capacity.capacity} · IDE ${node.ideSessions}/${node.capacity.ideQuota}`
                      : "尚未上报容量"}
                  </span>
                </footer>
              </article>
            );
          })}
        </div>
      )}

    </div>
  );
}

/* ------------------------------------------------------------------ */
/* 题库                                                                */
/* ------------------------------------------------------------------ */

export function QuestionListPage({ navigate }: { navigate: Navigate }) {
  const [questions, setQuestions] = useState<BankQuestion[]>([]);
  const [categories, setCategories] = useState<QuestionCategory[]>([]);
  const [tags, setTags] = useState<QuestionTag[]>([]);
  const [isAdmin, setIsAdmin] = useState(false);
  const [selectedCategory, setSelectedCategory] = useState("");
  const [selectedTag, setSelectedTag] = useState("");
  const [keyword, setKeyword] = useState("");
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [selectedIds, setSelectedIds] = useState<Set<string>>(new Set());
  const [bulkCategoryId, setBulkCategoryId] = useState("");
  const [bulkTagMode, setBulkTagMode] = useState<"add" | "remove" | "replace">("add");
  const [bulkTagCodes, setBulkTagCodes] = useState<string[]>([]);
  const [bulkBusy, setBulkBusy] = useState(false);
  const [bulkError, setBulkError] = useState("");
  const [bulkNotice, setBulkNotice] = useState("");

  const load = async () => {
    setError("");
    try {
      const [questionRows, categoryRows, tagRows] = await Promise.all([
        apiJson<BankQuestion[]>("/questions"),
        apiJson<QuestionCategory[]>("/question-categories"),
        apiJson<QuestionTag[]>("/question-tags"),
      ]);
      setQuestions(questionRows);
      setCategories(categoryRows);
      setTags(tagRows);
    } catch (e) {
      setError(errorText(e));
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    void load();
    void apiJson<{ user?: { roles?: string[] } }>("/me")
      .then((data) => setIsAdmin(Boolean(data.user?.roles?.includes("admin"))))
      .catch(() => undefined);
  }, []);

  const collectDescendants = useMemo(() => {
    const children = new Map<string | null, string[]>();
    for (const category of categories) {
      const key = category.parentId ?? null;
      children.set(key, [...(children.get(key) ?? []), category.id]);
    }
    return (rootId: string): Set<string> => {
      const result = new Set<string>();
      const stack = [rootId];
      while (stack.length) {
        const current = stack.pop() as string;
        if (result.has(current)) continue;
        result.add(current);
        stack.push(...(children.get(current) ?? []));
      }
      return result;
    };
  }, [categories]);

  const filtered = useMemo(() => {
    const kw = keyword.trim().toLowerCase();
    const categoryFilter = selectedCategory ? collectDescendants(selectedCategory) : null;
    return questions.filter((question) => {
      if (categoryFilter && !(question.category?.id && categoryFilter.has(question.category.id))) return false;
      if (selectedTag && !(question.tags ?? []).some((tag) => tag.code === selectedTag)) {
        return false;
      }
      if (!kw) return true;
      return [
        question.title,
        question.slug,
        question.category?.name ?? "",
        question.category?.code ?? "",
        question.status,
        ...(question.tags ?? []).map((tag) => `${tag.name} ${tag.code}`),
      ]
        .join(" ")
        .toLowerCase()
        .includes(kw);
    });
  }, [questions, keyword, selectedCategory, selectedTag, collectDescendants]);
  const paged = usePaged(filtered, 10);

  const categoryTree = useMemo(() => {
    const byParent = new Map<string | null, QuestionCategory[]>();
    for (const category of categories) {
      const key = category.parentId ?? null;
      byParent.set(key, [...(byParent.get(key) ?? []), category]);
    }
    for (const list of byParent.values()) {
      list.sort((a, b) => a.sortOrder - b.sortOrder || a.name.localeCompare(b.name));
    }
    const rows: { category: QuestionCategory; depth: number; mark: string }[] = [];
    let topIndex = 0;
    const walk = (parentId: string | null, depth: number) => {
      for (const category of byParent.get(parentId) ?? []) {
        const mark = depth === 0 ? String(++topIndex).padStart(2, "0") : "└";
        rows.push({ category, depth, mark });
        walk(category.id, depth + 1);
      }
    };
    walk(null, 0);
    return rows;
  }, [categories]);

  const stats = useMemo(() => {
    const totalVersions = questions.reduce((sum, item) => sum + item.versions.length, 0);
    const draftVersions = questions.reduce(
      (sum, item) => sum + item.versions.filter((version) => version.status === "draft").length,
      0,
    );
    const published = questions.filter((item) => item.status === "published").length;
    const latestGoldenPassed = questions.filter(
      (item) => item.versions[0]?.goldenStatus === "passed",
    ).length;
    return { totalQuestions: questions.length, published, totalVersions, draftVersions, latestGoldenPassed };
  }, [questions]);

  const hasFilter = Boolean(selectedCategory || selectedTag);
  const pageIds = paged.pageRows.map((question) => question.id);
  const pageAllSelected = pageIds.length > 0 && pageIds.every((id) => selectedIds.has(id));

  const toggleQuestionSelection = (questionId: string) => {
    setSelectedIds((previous) => {
      const next = new Set(previous);
      if (next.has(questionId)) next.delete(questionId);
      else next.add(questionId);
      return next;
    });
  };

  const togglePageSelection = () => {
    setSelectedIds((previous) => {
      const next = new Set(previous);
      if (pageAllSelected) pageIds.forEach((id) => next.delete(id));
      else pageIds.forEach((id) => next.add(id));
      return next;
    });
  };

  const selectAllFiltered = () => {
    setSelectedIds(new Set(filtered.map((question) => question.id)));
  };

  const clearSelection = () => setSelectedIds(new Set());

  const toggleBulkTag = (code: string) => {
    setBulkTagCodes((previous) =>
      previous.includes(code) ? previous.filter((item) => item !== code) : [...previous, code],
    );
  };

  const applyBulkMetadata = async () => {
    if (selectedIds.size === 0) return;
    if (!bulkCategoryId && bulkTagCodes.length === 0) {
      setBulkError("请选择要修改的目录或标签");
      return;
    }
    setBulkBusy(true);
    setBulkError("");
    setBulkNotice("");
    setError("");
    try {
      const result = await apiJson<{ updated: number }>("/teacher/questions/bulk-metadata", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          questionIds: Array.from(selectedIds),
          categoryId: bulkCategoryId || undefined,
          tags: bulkTagCodes.length > 0 ? bulkTagCodes : undefined,
          tagMode: bulkTagMode,
        }),
      });
      clearSelection();
      setBulkCategoryId("");
      setBulkTagCodes([]);
      setBulkTagMode("add");
      setBulkNotice(`已批量更新 ${result.updated} 道题目的目录/标签`);
      await load();
    } catch (e) {
      setBulkError(errorText(e));
    } finally {
      setBulkBusy(false);
    }
  };

  return (
    <div className="adm-bank-page">
      <header className="adm-bank-masthead">
        <div className="adm-bank-masthead-copy">
          <div className="adm-bank-kicker">
            <span>OS 课程 · 共享题库</span>
            <span className="adm-bank-kicker-en">QUESTION BANK</span>
          </div>
          <h1 className="adm-bank-title">题库</h1>
          <p className="adm-bank-subtitle">
            统一管理课程题目、版本与发布状态；按教学单元目录归类，配合知识点标签快速筛选。
          </p>
        </div>
        <div className="adm-bank-masthead-actions">
          <button type="button" className="secondary" onClick={() => void load()} disabled={loading}>
            <Icon name="refresh" size={14} />
            刷新
          </button>
          <button type="button" className="secondary" onClick={() => navigate("/admin/questions/batch")}>
            <Icon name="upload" size={14} />
            导入 / 导出
          </button>
          <button type="button" className="adm-bank-primary-btn" onClick={() => navigate("/admin/questions/new")}>
            <Icon name="plus" size={15} />
            新增题目
          </button>
        </div>
      </header>

      <section className="adm-bank-ledger" aria-label="题库概览">
        <div className="adm-bank-ledger-item">
          <span className="adm-bank-ledger-label">题目总数</span>
          <div className="adm-bank-ledger-figure">
            <strong>{stats.totalQuestions}</strong>
            <span className="adm-bank-ledger-hint">{categories.length} 个目录</span>
          </div>
        </div>
        <div className="adm-bank-ledger-item">
          <span className="adm-bank-ledger-label">已发布题目</span>
          <div className="adm-bank-ledger-figure">
            <strong>{stats.published}</strong>
            <span className="adm-bank-ledger-hint">可被实验选用</span>
          </div>
        </div>
        <div className="adm-bank-ledger-item">
          <span className="adm-bank-ledger-label">题目版本</span>
          <div className="adm-bank-ledger-figure">
            <strong>{stats.totalVersions}</strong>
            <span className="adm-bank-ledger-hint">{stats.draftVersions} 个草稿版本</span>
          </div>
        </div>
        <div className="adm-bank-ledger-item">
          <span className="adm-bank-ledger-label">最新版本 Golden 通过</span>
          <div className="adm-bank-ledger-figure">
            <strong>{stats.latestGoldenPassed}</strong>
            <span className="adm-bank-ledger-hint">参考解满分验证</span>
          </div>
        </div>
      </section>

      {error && <Alert>{error}</Alert>}

      <div className="adm-bank-layout">
        <aside className="adm-bank-sidebar">
          <div>
            <div className="adm-bank-index-title">
              <span className="adm-bank-index-no">01</span>
              <span>课程目录</span>
            </div>
            <div className="adm-bank-catlist">
              <button
                type="button"
                className={`adm-bank-cat-item${selectedCategory === "" ? " active" : ""}`}
                onClick={() => {
                  setSelectedCategory("");
                  paged.setPage(1);
                }}
              >
                <span className="adm-bank-cat-mark">※</span>
                <span className="adm-bank-cat-label">全部题目</span>
                <span className="adm-bank-cat-count">{questions.length}</span>
              </button>
              {categoryTree.map(({ category, depth, mark }) => (
                <button
                  type="button"
                  key={category.id}
                  className={`adm-bank-cat-item${selectedCategory === category.id ? " active" : ""}`}
                  style={{ paddingLeft: 9 + depth * 14 }}
                  onClick={() => {
                    setSelectedCategory(category.id);
                    paged.setPage(1);
                  }}
                  title={category.code}
                >
                  <span className="adm-bank-cat-mark">{mark}</span>
                  <span className="adm-bank-cat-label">{category.name}</span>
                  <span className="adm-bank-cat-count">{category.questionCount ?? 0}</span>
                </button>
              ))}
            </div>
          </div>
          <div>
            <div className="adm-bank-index-title">
              <span className="adm-bank-index-no">02</span>
              <span>知识点标签</span>
            </div>
            <div className="adm-bank-tagcloud">
              <button
                type="button"
                className={`adm-bank-tagchip${selectedTag === "" ? " active" : ""}`}
                onClick={() => {
                  setSelectedTag("");
                  paged.setPage(1);
                }}
              >
                全部
              </button>
              {tags.map((tag) => (
                <button
                  type="button"
                  key={tag.id}
                  className={`adm-bank-tagchip${selectedTag === tag.code ? " active" : ""}`}
                  onClick={() => {
                    setSelectedTag(selectedTag === tag.code ? "" : tag.code);
                    paged.setPage(1);
                  }}
                >
                  #{tag.name}
                  {tag.questionCount ? <span className="adm-bank-tagcount">{tag.questionCount}</span> : null}
                </button>
              ))}
              {tags.length === 0 && <span className="adm-bank-index-empty">暂无标签，管理员可在下方创建</span>}
            </div>
          </div>
        </aside>

        <main className="adm-bank-main">
          <div className="adm-bank-toolbar">
            <SearchInput
              value={keyword}
              onChange={(value) => {
                setKeyword(value);
                paged.setPage(1);
              }}
              placeholder="搜索题目标题、slug、目录或标签…"
            />
            <div className="adm-bank-toolbar-meta">
              {hasFilter && (
                <button
                  type="button"
                  className="adm-bank-clear"
                  onClick={() => {
                    setSelectedCategory("");
                    setSelectedTag("");
                    paged.setPage(1);
                  }}
                >
                  清除筛选
                </button>
              )}
              <span className="adm-subtle">
                共 <strong>{filtered.length}</strong> 道题目
              </span>
            </div>
          </div>

          {bulkNotice && <Alert kind="success">{bulkNotice}</Alert>}
          {selectedIds.size > 0 && (
            <section className="adm-bank-bulkbar" aria-label="批量设置">
              <div className="adm-bank-bulkhead">
                <strong>已选 {selectedIds.size} 道题目</strong>
                {filtered.length > selectedIds.size && (
                  <button type="button" className="adm-bank-clear" onClick={selectAllFiltered}>
                    全选当前筛选结果（{filtered.length}）
                  </button>
                )}
                <button type="button" className="adm-bank-clear" onClick={clearSelection}>
                  取消选择
                </button>
              </div>
              <div className="adm-bank-bulkcontrols">
                <label>
                  <span>修改目录</span>
                  <select value={bulkCategoryId} onChange={(event) => setBulkCategoryId(event.target.value)}>
                    <option value="">不修改目录</option>
                    {categoryTree.map(({ category, depth }) => (
                      <option key={category.id} value={category.id}>
                        {"　".repeat(depth)}
                        {category.name}
                      </option>
                    ))}
                  </select>
                </label>
                <label>
                  <span>标签操作</span>
                  <select
                    value={bulkTagMode}
                    onChange={(event) => setBulkTagMode(event.target.value as "add" | "remove" | "replace")}
                  >
                    <option value="add">追加标签</option>
                    <option value="remove">移除标签</option>
                    <option value="replace">替换为所选标签</option>
                  </select>
                </label>
                <div className="adm-bank-bulktags">
                  <span>选择标签</span>
                  <div className="adm-bank-bulktaglist">
                    {tags.length === 0 && <span className="adm-subtle">暂无标签</span>}
                    {tags.map((tag) => (
                      <button
                        type="button"
                        key={tag.id}
                        className={`adm-bank-tagchip${bulkTagCodes.includes(tag.code) ? " active" : ""}`}
                        onClick={() => toggleBulkTag(tag.code)}
                      >
                        #{tag.name}
                      </button>
                    ))}
                  </div>
                </div>
                <button
                  type="button"
                  className="adm-bank-primary-btn"
                  disabled={bulkBusy || (!bulkCategoryId && bulkTagCodes.length === 0)}
                  onClick={() => void applyBulkMetadata()}
                >
                  {bulkBusy ? "应用中…" : "应用到所选题目"}
                </button>
              </div>
              {bulkError && <div className="error">{bulkError}</div>}
            </section>
          )}

          {loading ? (
            <div className="adm-bank-state">
              <Empty text="正在加载题库…" />
            </div>
          ) : paged.pageRows.length === 0 ? (
            <div className="adm-bank-state">
              <Empty text={hasFilter || keyword ? "没有匹配筛选条件的题目" : "题库为空，请先导入题目包"} />
            </div>
          ) : (
            <div className="adm-bank-table">
              <div className="adm-bank-thead" aria-hidden="true">
                <span className="adm-bank-check">
                  <input
                    type="checkbox"
                    checked={pageAllSelected}
                    onChange={togglePageSelection}
                    aria-label="全选当前页"
                  />
                </span>
                <span>#</span>
                <span>题目 / 标识</span>
                <span>版本</span>
                <span>满分</span>
                <span>Golden</span>
                <span>状态</span>
                <span>操作</span>
              </div>
              {paged.pageRows.map((question, index) => {
                const latest = question.versions[0];
                const goldenTone =
                  latest?.goldenStatus === "passed"
                    ? "success"
                    : latest?.goldenStatus === "failed"
                      ? "danger"
                      : "info";
                const goldenText =
                  latest?.goldenStatus === "passed" ? "通过" : latest?.goldenStatus === "failed" ? "失败" : "未运行";
                const goldenMark = latest?.goldenStatus === "passed" ? "✓" : latest?.goldenStatus === "failed" ? "×" : "–";
                return (
                  <article
                    key={question.id}
                    className={`adm-bank-row${selectedIds.has(question.id) ? " selected" : ""}`}
                  >
                    <div className="adm-bank-check">
                      <input
                        type="checkbox"
                        checked={selectedIds.has(question.id)}
                        onChange={() => toggleQuestionSelection(question.id)}
                        aria-label={`选择题目 ${question.title}`}
                      />
                    </div>
                    <div className="adm-bank-ordinal">{String((paged.page - 1) * 10 + index + 1).padStart(2, "0")}</div>
                    <div className="adm-bank-row-main">
                      <button
                        type="button"
                        className="adm-bank-row-title"
                        onClick={() => navigate(`/admin/questions/${question.id}/edit`)}
                      >
                        {question.title}
                      </button>
                      <div className="adm-bank-row-meta">
                        <span className="adm-bank-slug">{question.slug}</span>
                        <span className="adm-bank-meta-item">
                          <Icon name="folder" size={11} />
                          {question.category?.name ?? "未分类"}
                        </span>
                        {(question.tags ?? []).map((tag) => (
                          <span key={tag.id} className="adm-bank-minitag">
                            #{tag.name}
                          </span>
                        ))}
                      </div>
                    </div>
                    <div className="adm-bank-row-version">
                      <strong>{latest ? `v${latest.version}` : "—"}</strong>
                      <span>共 {question.versions.length} 版</span>
                    </div>
                    <div className="adm-bank-row-score">{latest?.maxScore ?? "—"}</div>
                    <span className={`adm-bank-status adm-bank-golden adm-bank-tone-${goldenTone}`}>
                      <span className="adm-bank-mark" aria-hidden="true">{goldenMark}</span>
                      {goldenText}
                    </span>
                    <span className={`adm-bank-status adm-bank-state-marker adm-bank-tone-${statusTone(question.status)}`}>
                      <i className="adm-bank-sq" aria-hidden="true" />
                      {statusText(question.status)}
                    </span>
                    <div className="adm-bank-row-action">
                      <button
                        type="button"
                        className="adm-bank-edit-btn"
                        onClick={() => navigate(`/admin/questions/${question.id}/edit`)}
                      >
                        <Icon name="edit" size={12} />
                        编辑
                      </button>
                    </div>
                  </article>
                );
              })}
            </div>
          )}

          <div className="adm-bank-footer">
            <Pagination page={paged.page} total={paged.total} pageSize={10} onChange={paged.setPage} />
          </div>
        </main>
      </div>

      {isAdmin && (
        <TaxonomyManager categories={categories} tags={tags} onRefresh={load} />
      )}
    </div>
  );
}

function TaxonomyManager({
  categories,
  tags,
  onRefresh,
}: {
  categories: QuestionCategory[];
  tags: QuestionTag[];
  onRefresh: () => Promise<void>;
}) {
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [busy, setBusy] = useState(false);
  const [newCategoryName, setNewCategoryName] = useState("");
  const [newCategoryCode, setNewCategoryCode] = useState("");
  const [newCategoryParent, setNewCategoryParent] = useState("");
  const [newCategoryOrder, setNewCategoryOrder] = useState("0");
  const [newTagName, setNewTagName] = useState("");
  const [newTagCode, setNewTagCode] = useState("");
  const [editingCategory, setEditingCategory] = useState<string | null>(null);
  const [categoryDraft, setCategoryDraft] = useState({ name: "", parentId: "", sortOrder: "0" });
  const [editingTag, setEditingTag] = useState<string | null>(null);
  const [tagDraft, setTagDraft] = useState("");

  const run = async (task: () => Promise<string>) => {
    setBusy(true);
    setError("");
    setNotice("");
    try {
      const message = await task();
      await onRefresh();
      if (message) setNotice(message);
    } catch (e) {
      setError(errorText(e));
    } finally {
      setBusy(false);
    }
  };

  const createCategory = () =>
    run(async () => {
      if (!newCategoryName.trim()) throw new Error("请输入目录名称");
      await apiJson("/admin/question-categories", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          name: newCategoryName.trim(),
          code: newCategoryCode.trim() || undefined,
          parentId: newCategoryParent || null,
          sortOrder: Number(newCategoryOrder) || 0,
        }),
      });
      setNewCategoryName("");
      setNewCategoryCode("");
      setNewCategoryOrder("0");
      return "目录已创建";
    });

  const startEditCategory = (category: QuestionCategory) => {
    setEditingCategory(category.id);
    setCategoryDraft({
      name: category.name,
      parentId: category.parentId ?? "",
      sortOrder: String(category.sortOrder),
    });
  };

  const saveCategory = (category: QuestionCategory) =>
    run(async () => {
      const name = categoryDraft.name.trim();
      if (!name) throw new Error("请输入目录名称");
      await apiJson(`/admin/question-categories/${category.id}`, {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          name,
          parentId: categoryDraft.parentId || null,
          sortOrder: Number(categoryDraft.sortOrder) || 0,
        }),
      });
      setEditingCategory(null);
      return "目录已更新";
    });

  const deleteCategory = (category: QuestionCategory) =>
    run(async () => {
      if (!window.confirm(`确认删除目录「${category.name}」？`)) return "";
      await apiJson(`/admin/question-categories/${category.id}`, { method: "DELETE" });
      return "目录已删除";
    });

  const createTag = () =>
    run(async () => {
      if (!newTagName.trim()) throw new Error("请输入标签名称");
      await apiJson("/admin/question-tags", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ name: newTagName.trim(), code: newTagCode.trim() || undefined }),
      });
      setNewTagName("");
      setNewTagCode("");
      return "标签已创建";
    });

  const saveTag = (tag: QuestionTag) =>
    run(async () => {
      const name = tagDraft.trim();
      if (!name) throw new Error("请输入标签名称");
      await apiJson(`/admin/question-tags/${tag.id}`, {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ name }),
      });
      setEditingTag(null);
      return "标签已更新";
    });

  const deleteTag = (tag: QuestionTag) =>
    run(async () => {
      const questionCount = tag.questionCount ?? 0;
      const message =
        questionCount > 0
          ? `标签「${tag.name}」当前关联 ${questionCount} 道题。删除后将解除这些题目的该标签关联，确认删除？`
          : `确认删除标签「${tag.name}」？`;
      if (!window.confirm(message)) return "";
      await apiJson(`/admin/question-tags/${tag.id}`, { method: "DELETE" });
      return "标签已删除";
    });

  const childrenByParent = (parentId: string | null) =>
    categories
      .filter((item) => (item.parentId ?? null) === parentId)
      .sort((a, b) => a.sortOrder - b.sortOrder || a.name.localeCompare(b.name));

  const blockedParentIds = useMemo(() => {
    const result = new Set<string>();
    if (!editingCategory) return result;
    const children = new Map<string, string[]>();
    for (const item of categories) {
      if (!item.parentId) continue;
      children.set(item.parentId, [...(children.get(item.parentId) ?? []), item.id]);
    }
    const stack = [editingCategory];
    while (stack.length) {
      const current = stack.pop() as string;
      if (result.has(current)) continue;
      result.add(current);
      stack.push(...(children.get(current) ?? []));
    }
    return result;
  }, [categories, editingCategory]);

  const renderCategoryRows = (parentId: string | null, depth: number): ReactNode =>
    childrenByParent(parentId).map((category) => (
      <div key={category.id}>
        <div className="adm-tax-row" style={{ paddingLeft: 12 + depth * 20 }}>
          {editingCategory === category.id ? (
            <div className="adm-tax-edit">
              <input
                value={categoryDraft.name}
                onChange={(event) => setCategoryDraft((prev) => ({ ...prev, name: event.target.value }))}
                placeholder="目录名称"
              />
              <select
                value={categoryDraft.parentId}
                onChange={(event) => setCategoryDraft((prev) => ({ ...prev, parentId: event.target.value }))}
              >
                <option value="">顶级目录</option>
                {categories
                  .filter((item) => !blockedParentIds.has(item.id))
                  .map((item) => (
                    <option key={item.id} value={item.id}>{item.name}</option>
                  ))}
              </select>
              <input
                type="number"
                style={{ width: 80 }}
                value={categoryDraft.sortOrder}
                onChange={(event) => setCategoryDraft((prev) => ({ ...prev, sortOrder: event.target.value }))}
                aria-label="排序"
              />
              <button className="adm-btn-small" disabled={busy} onClick={() => void saveCategory(category)}>保存</button>
              <button className="secondary adm-btn-small" disabled={busy} onClick={() => setEditingCategory(null)}>取消</button>
            </div>
          ) : (
            <>
              <div className="adm-tax-row-main">
                <div className="adm-tax-name">
                  {depth > 0 && <span className="adm-tax-branch">└</span>}
                  {category.name}
                  <span className="adm-mono adm-tax-code">{category.code}</span>
                </div>
                <div className="adm-subtle">
                  {category.parentId
                    ? `父目录：${categories.find((item) => item.id === category.parentId)?.name ?? "顶级"} · `
                    : ""}
                  排序 {category.sortOrder} · {category.questionCount ?? 0} 道题
                </div>
              </div>
              <div className="adm-tax-actions">
                <button className="secondary adm-btn-small" disabled={busy} onClick={() => startEditCategory(category)}>编辑</button>
                <button className="danger adm-btn-small" disabled={busy} onClick={() => void deleteCategory(category)}>删除</button>
              </div>
            </>
          )}
        </div>
        {renderCategoryRows(category.id, depth + 1)}
      </div>
    ));

  return (
    <section className="adm-bank-manage">
      <div className="adm-bank-manage-head">
        <div>
          <span className="adm-bank-appendix-mark">附录 · APPENDIX</span>
          <h2>目录与标签管理</h2>
          <p>管理员可维护课程目录树和知识点标签；目录用于单元/模块归类，题目可同时拥有多个标签。</p>
        </div>
      </div>
      {error && <Alert>{error}</Alert>}
      {notice && <Alert kind="success">{notice}</Alert>}
      <div className="adm-bank-manage-grid">
        <div className="adm-bank-manage-card">
          <div className="adm-bank-manage-card-head">
            <div className="adm-bank-sidehead">
              <Icon name="folder" size={15} />
              <span>课程目录</span>
            </div>
            <span className="adm-subtle">{categories.length} 个目录</span>
          </div>
          <div className="adm-tax-tree">
            {categories.length === 0 ? (
              <Empty text="暂无目录" />
            ) : (
              renderCategoryRows(null, 0)
            )}
          </div>
          <div className="adm-tax-add">
            <div className="adm-tax-add-title">新增目录</div>
            <div className="adm-tax-add-grid">
              <input placeholder="目录名称" value={newCategoryName} onChange={(event) => setNewCategoryName(event.target.value)} />
              <input placeholder="Code（可选）" value={newCategoryCode} onChange={(event) => setNewCategoryCode(event.target.value)} />
              <select value={newCategoryParent} onChange={(event) => setNewCategoryParent(event.target.value)}>
                <option value="">顶级目录</option>
                {categories.map((category) => (
                  <option key={category.id} value={category.id}>{category.name}</option>
                ))}
              </select>
              <input
                type="number"
                value={newCategoryOrder}
                onChange={(event) => setNewCategoryOrder(event.target.value)}
                aria-label="排序"
                placeholder="排序"
              />
              <button disabled={busy} onClick={() => void createCategory()}>
                <Icon name="plus" size={13} />
                添加
              </button>
            </div>
          </div>
        </div>

        <div className="adm-bank-manage-card">
          <div className="adm-bank-manage-card-head">
            <div className="adm-bank-sidehead">
              <Icon name="package" size={15} />
              <span>知识点标签</span>
            </div>
            <span className="adm-subtle">{tags.length} 个标签</span>
          </div>
          <div className="adm-tax-tags">
            {tags.length === 0 ? (
              <Empty text="暂无标签" />
            ) : (
              tags.map((tag) => (
                <div key={tag.id} className="adm-tax-tagrow">
                  {editingTag === tag.id ? (
                    <div className="adm-tax-edit">
                      <input value={tagDraft} onChange={(event) => setTagDraft(event.target.value)} placeholder="标签名称" />
                      <button className="adm-btn-small" disabled={busy} onClick={() => void saveTag(tag)}>保存</button>
                      <button className="secondary adm-btn-small" disabled={busy} onClick={() => setEditingTag(null)}>取消</button>
                    </div>
                  ) : (
                    <>
                      <div className="adm-tax-tagmain">
                        <span className="adm-bank-minitag">#{tag.name}</span>
                        <span className="adm-mono adm-tax-code">{tag.code}</span>
                        <span className="adm-subtle">{tag.questionCount ?? 0} 道题</span>
                      </div>
                      <div className="adm-tax-actions">
                        <button
                          className="secondary adm-btn-small"
                          disabled={busy}
                          onClick={() => {
                            setEditingTag(tag.id);
                            setTagDraft(tag.name);
                          }}
                        >
                          重命名
                        </button>
                        <button className="danger adm-btn-small" disabled={busy} onClick={() => void deleteTag(tag)}>删除</button>
                      </div>
                    </>
                  )}
                </div>
              ))
            )}
          </div>
          <div className="adm-tax-add">
            <div className="adm-tax-add-title">新增标签</div>
            <div className="adm-tax-add-grid adm-tax-add-grid-tag">
              <input placeholder="标签名称" value={newTagName} onChange={(event) => setNewTagName(event.target.value)} />
              <input placeholder="Code（可选）" value={newTagCode} onChange={(event) => setNewTagCode(event.target.value)} />
              <button disabled={busy} onClick={() => void createTag()}>
                <Icon name="plus" size={13} />
                添加
              </button>
            </div>
          </div>
        </div>
      </div>
    </section>
  );
}

export function QuestionEditPage({ id, navigate }: { id: string; navigate: Navigate }) {
  const [questions, setQuestions] = useState<BankQuestion[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");

  const load = async () => {
    setError("");
    try {
      setQuestions(await apiJson<BankQuestion[]>("/questions"));
    } catch (e) {
      setError(errorText(e));
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    void load();
  }, [id]);

  const selected = questions.find((question) => question.id === id) ?? null;

  return (
    <div className="adm-editor-page">
      {error && <Alert>{error}</Alert>}
      {loading ? (
        <Panel title="题目详情">
          <Empty text="正在加载题目…" />
        </Panel>
      ) : !selected ? (
        <Panel title="题目详情">
          <Empty text="题目不存在或已被删除" />
        </Panel>
      ) : (
        <>
          <header className="adm-editor-head">
            <div>
              <div className="adm-kicker"><span>题目编辑</span><span>QUESTION EDITOR</span></div>
              <h1 className="adm-editor-title">{selected.title}</h1>
              <p className="adm-editor-sub">
                <span className="adm-mono">{selected.slug}</span>
                <span>{selected.category?.name ?? "未分类"}</span>
                <span className={`adm-tag adm-tag-${statusTone(selected.status)}`}>{statusText(selected.status)}</span>
                {(selected.tags ?? []).map((tag) => (
                  <span key={tag.id} className="qedit-minitag">#{tag.name}</span>
                ))}
              </p>
            </div>
            <div className="adm-editor-actions">
              <button type="button" className="secondary" onClick={() => navigate("/admin/questions")}>
                <Icon name="back" size={14} />
                返回题目列表
              </button>
            </div>
          </header>
          <QuestionBankPanel
            key={selected.id}
            questions={[selected]}
            onRefresh={load}
            hideImport
            hideHeader
          />
        </>
      )}
    </div>
  );
}

export function QuestionNewPage({ navigate }: { navigate: Navigate }) {
  const [questions, setQuestions] = useState<BankQuestion[]>([]);
  const [selectedId, setSelectedId] = useState("");
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  const load = async () => {
    setError("");
    try {
      const rows = await apiJson<BankQuestion[]>("/questions");
      setQuestions(rows);
      setSelectedId((current) => (current || rows[0]?.id || ""));
    } catch (e) {
      setError(errorText(e));
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    void load();
  }, []);

  const createVersion = async () => {
    if (!selectedId) {
      setError("请选择题目");
      return;
    }
    setBusy(true);
    setError("");
    try {
      await apiJson(`/teacher/questions/${selectedId}/versions`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: "{}",
      });
      navigate(`/admin/questions/${selectedId}/edit`);
    } catch (e) {
      setError(errorText(e));
    } finally {
      setBusy(false);
    }
  };

  const selectedQuestion = questions.find((question) => question.id === selectedId) ?? null;
  const publishedCount = questions.filter((question) => question.status === "published").length;
  const versionTotal = questions.reduce((sum, question) => sum + question.versions.length, 0);
  const draftVersionCount = questions.reduce(
    (sum, question) => sum + question.versions.filter((version) => version.status === "draft").length,
    0,
  );

  return (
    <div className="adm-page">
      <header className="adm-page-head">
        <div>
          <div className="adm-kicker"><span>题库</span><span>NEW QUESTION</span></div>
          <h1 className="adm-page-title">增加题目</h1>
          <p className="adm-page-sub">
            新题目通过 zip 题目包导入；也可为已有题目创建新的草稿版本。草稿必须通过校验并完成 golden-run 才能发布。
          </p>
        </div>
        <div className="adm-page-actions">
          <button type="button" className="secondary" onClick={() => navigate("/admin/questions")}>
            <Icon name="back" size={14} />
            返回题目列表
          </button>
        </div>
      </header>

      <section className="adm-ledger" aria-label="题库概览">
        <div className="adm-ledger-item">
          <span className="adm-ledger-label">题目总数</span>
          <div className="adm-ledger-figure"><strong>{questions.length}</strong><span>共享题库</span></div>
        </div>
        <div className="adm-ledger-item">
          <span className="adm-ledger-label">已发布题目</span>
          <div className="adm-ledger-figure"><strong>{publishedCount}</strong><span>可被实验选用</span></div>
        </div>
        <div className="adm-ledger-item">
          <span className="adm-ledger-label">草稿版本</span>
          <div className="adm-ledger-figure"><strong>{draftVersionCount}</strong><span>待校验 / 发布</span></div>
        </div>
        <div className="adm-ledger-item">
          <span className="adm-ledger-label">版本总数</span>
          <div className="adm-ledger-figure"><strong>{versionTotal}</strong><span>全部题目版本</span></div>
        </div>
      </section>

      {error && <Alert>{error}</Alert>}

      <div className="qnew-layout">
        <section className="adm-surface">
          <div className="adm-surface-head">
            <div>
              <h2>新建草稿版本</h2>
              <span className="adm-surface-kicker">NEW DRAFT VERSION</span>
            </div>
            <span className="adm-subtle">基于已有题目创建草稿</span>
          </div>
          <div className="adm-surface-body qnew-form">
            {loading ? (
              <div className="adm-empty">正在加载题库…</div>
            ) : questions.length === 0 ? (
              <div className="adm-empty">题库为空，请通过右侧题目包导入新题。</div>
            ) : (
              <>
                <label className="exp-field">
                  <span>选择已有题目</span>
                  <select value={selectedId} onChange={(event) => setSelectedId(event.target.value)}>
                    {questions.map((question) => (
                      <option key={question.id} value={question.id}>
                        {question.title} — {question.slug}（已有 {question.versions.length} 个版本）
                      </option>
                    ))}
                  </select>
                </label>
                {selectedQuestion && (
                  <div className="qnew-preview">
                    <div>
                      <span className="qnew-preview-label">题目</span>
                      <strong>{selectedQuestion.title}</strong>
                    </div>
                    <div>
                      <span className="qnew-preview-label">Slug</span>
                      <span className="adm-mono">{selectedQuestion.slug}</span>
                    </div>
                    <div>
                      <span className="qnew-preview-label">目录</span>
                      <span>{selectedQuestion.category?.name ?? "未分类"}</span>
                    </div>
                    <div>
                      <span className="qnew-preview-label">版本</span>
                      <span>{selectedQuestion.versions.length} 个版本</span>
                    </div>
                  </div>
                )}
                <div className="qnew-actions">
                  <button type="button" disabled={busy || !selectedId} onClick={() => void createVersion()}>
                    {busy ? "创建中…" : "创建草稿版本"}
                  </button>
                  <span className="adm-subtle">创建后进入题目编辑页，可修改题目、用例与 rubric，再执行校验和 golden-run。</span>
                </div>
              </>
            )}
          </div>
        </section>

        <aside className="qnew-side">
          <section className="adm-surface">
            <div className="adm-surface-head">
              <div>
                <h2>导入题目包</h2>
                <span className="adm-surface-kicker">IMPORT</span>
              </div>
            </div>
            <div className="adm-surface-body qnew-import-card">
              <p className="adm-subtle">
                新题目通过 zip 题目包上传导入；导入只创建草稿，仍需逐题执行校验与 golden-run 后再发布。
              </p>
              <button type="button" className="secondary" onClick={() => navigate("/admin/questions/batch")}>
                <Icon name="upload" size={14} />
                前往导入题目包
              </button>
            </div>
          </section>
          <section className="adm-surface">
            <div className="adm-surface-head">
              <div>
                <h2>发布流程</h2>
                <span className="adm-surface-kicker">WORKFLOW</span>
              </div>
            </div>
            <ol className="qnew-steps">
              <li><span>01</span>导入新题包，或基于已有题目创建草稿版本</li>
              <li><span>02</span>修改题面、用例与 rubric</li>
              <li><span>03</span>执行校验并运行 golden-run 取得满分</li>
              <li><span>04</span>发布版本；已发布实验引用该题时自动重判</li>
            </ol>
          </section>
        </aside>
      </div>
    </div>
  );
}

export function QuestionBatchPage({ navigate }: { navigate: Navigate }) {
  const [questions, setQuestions] = useState<BankQuestion[]>([]);
  const [keyword, setKeyword] = useState("");
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [exporting, setExporting] = useState("");

  const load = async () => {
    setError("");
    try {
      setQuestions(await apiJson<BankQuestion[]>("/questions"));
    } catch (e) {
      setError(errorText(e));
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    void load();
  }, []);

  const versions = useMemo(
    () => questions.flatMap((question) => question.versions.map((version) => ({ question, version }))),
    [questions],
  );
  const filtered = useMemo(() => {
    const kw = keyword.trim().toLowerCase();
    return kw
      ? versions.filter(({ question, version }) =>
          [question.title, question.slug, `v${version.version}`, version.status]
            .join(" ")
            .toLowerCase()
            .includes(kw),
        )
      : versions;
  }, [versions, keyword]);
  const paged = usePaged(filtered, 10);

  const exportVersion = async (question: BankQuestion, version: BankQuestion["versions"][number]) => {
    const key = `${question.id}:${version.version}`;
    setExporting(key);
    setError("");
    setNotice("");
    try {
      const response = await authFetch(`/teacher/questions/${question.id}/versions/${version.version}/export`);
      if (!response.ok) throw new Error(await responseError(response));
      const blob = await response.blob();
      const url = URL.createObjectURL(blob);
      const link = document.createElement("a");
      link.href = url;
      link.download = `${question.slug}-v${version.version}.zip`;
      document.body.appendChild(link);
      link.click();
      link.remove();
      URL.revokeObjectURL(url);
      setNotice(`已导出 ${question.slug} v${version.version}`);
    } catch (e) {
      setError(errorText(e));
    } finally {
      setExporting("");
    }
  };

  const publishedVersions = versions.filter(({ version }) => version.status === "published").length;
  const draftVersions = versions.filter(({ version }) => version.status === "draft").length;

  return (
    <div className="adm-page">
      <header className="adm-page-head">
        <div>
          <div className="adm-kicker"><span>题库</span><span>IMPORT &amp; EXPORT</span></div>
          <h1 className="adm-page-title">导入与导出</h1>
          <p className="adm-page-sub">
            通过 zip 题目包导入新题或覆盖草稿；导出题目版本用于备份与迁移。
          </p>
        </div>
        <div className="adm-page-actions">
          <button type="button" className="secondary" onClick={() => navigate("/admin/questions")}>
            <Icon name="back" size={14} />
            返回题目列表
          </button>
          <button type="button" onClick={() => navigate("/admin/questions/new")}>
            <Icon name="plus" size={14} />
            新建草稿版本
          </button>
        </div>
      </header>

      <section className="adm-ledger" aria-label="题库版本概览">
        <div className="adm-ledger-item">
          <span className="adm-ledger-label">题目总数</span>
          <div className="adm-ledger-figure"><strong>{questions.length}</strong><span>共享题库</span></div>
        </div>
        <div className="adm-ledger-item">
          <span className="adm-ledger-label">版本总数</span>
          <div className="adm-ledger-figure"><strong>{versions.length}</strong><span>含历史版本</span></div>
        </div>
        <div className="adm-ledger-item">
          <span className="adm-ledger-label">已发布版本</span>
          <div className="adm-ledger-figure"><strong>{publishedVersions}</strong><span>可被实验引用</span></div>
        </div>
        <div className="adm-ledger-item">
          <span className="adm-ledger-label">草稿版本</span>
          <div className="adm-ledger-figure"><strong>{draftVersions}</strong><span>待校验 / golden-run</span></div>
        </div>
      </section>

      {error && <Alert>{error}</Alert>}
      {notice && <Alert kind="success">{notice}</Alert>}

      <QuestionBankPanel questions={questions} onRefresh={load} importOnly />

      <section className="adm-surface">
        <div className="adm-surface-head">
          <div>
            <h2>导出题目包</h2>
            <span className="adm-surface-kicker">EXPORT VERSIONS</span>
          </div>
          <span className="adm-subtle">导出的 zip 包含该版本的 public/ 与 private/ 资产，操作写入审计日志</span>
        </div>
        <div className="adm-surface-toolbar">
          <SearchInput
            value={keyword}
            onChange={(value) => {
              setKeyword(value);
              paged.setPage(1);
            }}
            placeholder="搜索题目 / 版本"
          />
          <div className="adm-toolbar-meta">
            共 <strong>{filtered.length}</strong> 个版本
          </div>
        </div>
        {loading ? (
          <div className="adm-empty">正在加载题目版本…</div>
        ) : paged.pageRows.length === 0 ? (
          <div className="adm-empty">暂无可导出的题目版本</div>
        ) : (
          <table>
            <thead>
              <tr>
                <th>#</th>
                <th>题目</th>
                <th>版本</th>
                <th>状态</th>
                <th>满分</th>
                <th>Golden</th>
                <th>操作</th>
              </tr>
            </thead>
            <tbody>
              {paged.pageRows.map(({ question, version }, index) => {
                const key = `${question.id}:${version.version}`;
                const goldenLabel =
                  version.goldenStatus === "passed"
                    ? "✓ 通过"
                    : version.goldenStatus === "failed"
                      ? "× 失败"
                      : "– 未运行";
                const goldenTone =
                  version.goldenStatus === "passed"
                    ? "success"
                    : version.goldenStatus === "failed"
                      ? "danger"
                      : "info";
                return (
                  <tr key={key}>
                    <td className="adm-row-no">{String((paged.page - 1) * 10 + index + 1).padStart(2, "0")}</td>
                    <td>
                      <strong className="adm-cell-title">{question.title}</strong>
                      <span className="adm-mono qbatch-slug">{question.slug}</span>
                    </td>
                    <td><strong className="adm-mono">v{version.version}</strong></td>
                    <td><Tag tone={statusTone(version.status)}>{statusText(version.status)}</Tag></td>
                    <td className="adm-mono">{version.maxScore}</td>
                    <td><span className={`qedit-golden qedit-golden-${goldenTone}`}>{goldenLabel}</span></td>
                    <td>
                      <button
                        type="button"
                        className="adm-btn-text"
                        disabled={exporting === key}
                        onClick={() => void exportVersion(question, version)}
                      >
                        <Icon name="download" size={14} />
                        {exporting === key ? "导出中…" : "导出 zip"}
                      </button>
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        )}
        <div className="adm-surface-foot">
          <Pagination page={paged.page} total={paged.total} pageSize={10} onChange={paged.setPage} />
        </div>
      </section>
    </div>
  );
}

/* ------------------------------------------------------------------ */
/* 实验（对应参考站的比赛）                                            */
/* ------------------------------------------------------------------ */

export function ExperimentListPage({ navigate }: { navigate: Navigate }) {
  const [assignments, setAssignments] = useState<TeacherAssignment[]>([]);
  const [courses, setCourses] = useState<Course[]>([]);
  const [keyword, setKeyword] = useState("");
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [copyingId, setCopyingId] = useState("");

  const load = async () => {
    setError("");
    try {
      const [list, courseRows] = await Promise.all([
        apiJson<Omit<TeacherAssignment, "questions">[]>("/teacher/assignments"),
        apiJson<Course[]>("/courses"),
      ]);
      const details = await Promise.all(
        list.map((item) => apiJson<TeacherAssignment>(`/teacher/assignments/${item.id}`)),
      );
      setAssignments(details);
      setCourses(courseRows);
    } catch (e) {
      setError(errorText(e));
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    void load();
  }, []);

  const copyAssignment = async (assignment: TeacherAssignment) => {
    setCopyingId(assignment.id);
    setError("");
    setNotice("");
    try {
      const created = await apiJson<{ id: string; title: string }>(
        `/teacher/assignments/${assignment.id}/copy`,
        {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({}),
        },
      );
      setNotice(`已复制为草稿「${created.title}」`);
      await load();
    } catch (e) {
      setError(errorText(e));
    } finally {
      setCopyingId("");
    }
  };

  const courseText = (courseId: string) => {
    const course = courses.find((item) => item.id === courseId);
    return course ? `${course.code} ${course.title}` : courseId.slice(0, 8);
  };

  const filtered = useMemo(() => {
    const kw = keyword.trim().toLowerCase();
    return kw
      ? assignments.filter((item) =>
          [item.title, courseText(item.courseId), item.status].join(" ").toLowerCase().includes(kw),
        )
      : assignments;
  }, [assignments, courses, keyword]);
  const paged = usePaged(filtered, 10);

  const publishedCount = assignments.filter((item) => item.status === "published").length;
  const draftCount = assignments.filter((item) => item.status === "draft").length;
  const questionTotal = assignments.reduce((sum, item) => sum + item.questions.length, 0);

  return (
    <div className="adm-page">
      <header className="adm-page-head">
        <div>
          <div className="adm-kicker"><span>实验</span><span>EXPERIMENTS</span></div>
          <h1 className="adm-page-title">实验列表</h1>
          <p className="adm-page-sub">管理课程实验的日程、题目组成与发布状态；进入编辑页可调整题目版本与自动重判。</p>
        </div>
        <div className="adm-page-actions">
          <button type="button" className="secondary" onClick={() => void load()}>
            <Icon name="refresh" size={14} />
            刷新
          </button>
          <button type="button" onClick={() => navigate("/admin/experiments/new")}>
            <Icon name="plus" size={14} />
            创建实验
          </button>
        </div>
      </header>

      <section className="adm-ledger" aria-label="实验概览">
        <div className="adm-ledger-item">
          <span className="adm-ledger-label">实验总数</span>
          <div className="adm-ledger-figure"><strong>{assignments.length}</strong><span>全部实验</span></div>
        </div>
        <div className="adm-ledger-item">
          <span className="adm-ledger-label">已发布</span>
          <div className="adm-ledger-figure"><strong>{publishedCount}</strong><span>学生可见</span></div>
        </div>
        <div className="adm-ledger-item">
          <span className="adm-ledger-label">草稿</span>
          <div className="adm-ledger-figure"><strong>{draftCount}</strong><span>尚未发布</span></div>
        </div>
        <div className="adm-ledger-item">
          <span className="adm-ledger-label">题目总数</span>
          <div className="adm-ledger-figure"><strong>{questionTotal}</strong><span>跨全部实验</span></div>
        </div>
      </section>

      {notice && <Alert kind="success">{notice}</Alert>}
      {error && <Alert>{error}</Alert>}

      <section className="adm-surface">
        <div className="adm-surface-toolbar">
          <SearchInput
            value={keyword}
            onChange={(value) => {
              setKeyword(value);
              paged.setPage(1);
            }}
            placeholder="搜索实验 / 课程"
          />
          <div className="adm-toolbar-meta">
            共 <strong>{filtered.length}</strong> 个实验
          </div>
        </div>
        {loading ? (
          <Empty text="正在加载实验…" />
        ) : paged.pageRows.length === 0 ? (
          <Empty text="暂无实验" />
        ) : (
          <table>
            <thead>
              <tr>
                <th>#</th>
                <th>实验名称</th>
                <th>课程</th>
                <th>状态</th>
                <th>开放时间</th>
                <th>截止时间</th>
                <th>题目数</th>
                <th>操作</th>
              </tr>
            </thead>
            <tbody>
              {paged.pageRows.map((assignment, index) => (
                <tr key={assignment.id}>
                  <td className="adm-row-no">{String((paged.page - 1) * 10 + index + 1).padStart(2, "0")}</td>
                  <td><strong className="adm-cell-title">{assignment.title}</strong></td>
                  <td>{courseText(assignment.courseId)}</td>
                  <td><Tag tone={statusTone(assignment.status)}>{statusText(assignment.status)}</Tag></td>
                  <td>{formatTime(assignment.opensAt, "未设置")}</td>
                  <td>{formatTime(assignment.dueAt, "未设置")}</td>
                  <td>{assignment.questions.length}</td>
                  <td>
                    <button
                      type="button"
                      className="adm-btn-text"
                      onClick={() => navigate(`/admin/experiments/${assignment.id}/edit`)}
                    >
                      <Icon name="edit" size={14} />
                      编辑
                    </button>
                    <button
                      type="button"
                      className="adm-btn-text"
                      disabled={copyingId === assignment.id}
                      title="复制题目、满分和日程为新的草稿实验"
                      onClick={() => void copyAssignment(assignment)}
                    >
                      <Icon name="file" size={14} />
                      {copyingId === assignment.id ? "复制中…" : "复制"}
                    </button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
        <div className="adm-surface-foot">
          <Pagination page={paged.page} total={paged.total} pageSize={10} onChange={paged.setPage} />
        </div>
      </section>
    </div>
  );
}

export function ExperimentNewPage({ navigate }: { navigate: Navigate }) {
  const [courses, setCourses] = useState<Course[]>([]);
  const [courseId, setCourseId] = useState("");
  const [title, setTitle] = useState("");
  const [opens, setOpens] = useState("");
  const [due, setDue] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  useEffect(() => {
    void (async () => {
      try {
        const rows = await apiJson<Course[]>("/courses");
        setCourses(rows);
        setCourseId((current) => current || rows[0]?.id || "");
      } catch (e) {
        setError(errorText(e));
      }
    })();
  }, []);

  const createExperiment = async () => {
    if (!courseId || !title.trim()) {
      setError("请选择课程并填写实验标题");
      return;
    }
    if (opens && due && new Date(due) <= new Date(opens)) {
      setError("截止时间必须晚于开放时间");
      return;
    }
    setBusy(true);
    setError("");
    try {
      const created = await apiJson<{ id: string }>("/teacher/assignments", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          courseId,
          title: title.trim(),
          opensAt: fromLocalInput(opens),
          dueAt: fromLocalInput(due),
        }),
      });
      navigate(`/admin/experiments/${created.id}/edit`);
    } catch (e) {
      setError(errorText(e));
    } finally {
      setBusy(false);
    }
  };

  const selectedCourse = courses.find((course) => course.id === courseId) ?? null;

  return (
    <div className="adm-page">
      <header className="adm-page-head">
        <div>
          <div className="adm-kicker"><span>实验</span><span>NEW EXPERIMENT</span></div>
          <h1 className="adm-page-title">创建实验</h1>
          <p className="adm-page-sub">
            创建草稿实验并设置课程与日程；创建后进入编排页添加题目并发布。
          </p>
        </div>
        <div className="adm-page-actions">
          <button type="button" className="secondary" onClick={() => navigate("/admin/experiments")}>
            <Icon name="back" size={14} />
            返回实验列表
          </button>
        </div>
      </header>

      {error && <Alert>{error}</Alert>}

      <div className="exp-new-layout">
        <section className="adm-surface">
          <div className="adm-surface-head">
            <div>
              <h2>实验信息</h2>
              <span className="adm-surface-kicker">BASIC INFO</span>
            </div>
            <span className="adm-subtle">初始状态为草稿</span>
          </div>
          <div className="adm-surface-body exp-new-form">
            <label className="exp-field">
              <span>课程</span>
              <select value={courseId} onChange={(event) => setCourseId(event.target.value)}>
                {courses.map((course) => (
                  <option key={course.id} value={course.id}>
                    {course.code} {course.title}
                  </option>
                ))}
              </select>
            </label>
            <label className="exp-field">
              <span>实验标题</span>
              <input
                value={title}
                placeholder="例如：实验2：内存与并发"
                onChange={(event) => setTitle(event.target.value)}
              />
            </label>
            <div className="exp-new-row">
              <label className="exp-field">
                <span>开放时间（可选）</span>
                <input type="datetime-local" value={opens} onChange={(event) => setOpens(event.target.value)} />
              </label>
              <label className="exp-field">
                <span>截止时间（可选）</span>
                <input type="datetime-local" value={due} onChange={(event) => setDue(event.target.value)} />
              </label>
            </div>
            {selectedCourse && (
              <div className="exp-new-preview">
                <div>
                  <span className="qnew-preview-label">课程</span>
                  <strong>{selectedCourse.title}</strong>
                </div>
                <div>
                  <span className="qnew-preview-label">代码</span>
                  <span className="adm-mono">{selectedCourse.code}</span>
                </div>
                <div>
                  <span className="qnew-preview-label">日程</span>
                  <span>{opens || due ? "已填写日程" : "稍后在编排页设置"}</span>
                </div>
              </div>
            )}
            <div className="exp-new-actions">
              <button type="button" disabled={busy || !courses.length} onClick={() => void createExperiment()}>
                {busy ? "创建中…" : "创建实验"}
              </button>
              <button type="button" className="secondary" onClick={() => navigate("/admin/experiments")}>
                取消
              </button>
            </div>
          </div>
        </section>

        <aside className="exp-new-side">
          <section className="adm-surface">
            <div className="adm-surface-head">
              <div>
                <h2>创建流程</h2>
                <span className="adm-surface-kicker">WORKFLOW</span>
              </div>
            </div>
            <ol className="exp-new-steps">
              <li><span>01</span>填写课程、实验标题与开放 / 截止时间</li>
              <li><span>02</span>进入编排页，从题库添加题目并设置版本与满分</li>
              <li><span>03</span>确认日程与题目后发布实验，学生端可见</li>
            </ol>
          </section>
          <section className="adm-surface">
            <div className="adm-surface-head">
              <div>
                <h2>规则说明</h2>
                <span className="adm-surface-kicker">RULES</span>
              </div>
            </div>
            <ul className="exp-new-rules">
              <li>创建后是草稿状态，不会出现在学生端。</li>
              <li>开放前学生列表不可见；截止后不接受新会话和新提交。</li>
              <li>若同时填写开放与截止时间，截止时间必须晚于开放时间。</li>
              <li>创建成功后自动跳转到实验编排页。</li>
            </ul>
          </section>
        </aside>
      </div>
    </div>
  );
}

export function ExperimentEditPage({ id, navigate }: { id: string; navigate: Navigate }) {
  const [assignment, setAssignment] = useState<TeacherAssignment | null>(null);
  const [questionBank, setQuestionBank] = useState<BankQuestion[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");

  const load = async () => {
    setError("");
    try {
      const [detail, bank] = await Promise.all([
        apiJson<TeacherAssignment>(`/teacher/assignments/${id}`),
        apiJson<BankQuestion[]>("/questions"),
      ]);
      setAssignment(detail);
      setQuestionBank(bank);
    } catch (e) {
      setError(errorText(e));
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    void load();
  }, [id]);

  return (
    <>
      <div className="adm-pagebar">
        <button type="button" className="secondary" onClick={() => navigate("/admin/experiments")}>
          <Icon name="back" size={14} />
          返回实验列表
        </button>
        <span className="adm-subtle">编辑实验：日程、题目、满分、版本与自动重判</span>
      </div>
      {error && <Alert>{error}</Alert>}
      {loading ? (
        <Panel title="编辑实验">
          <Empty text="正在加载实验…" />
        </Panel>
      ) : assignment ? (
        <AssignmentCard
          key={assignment.id}
          assignment={assignment}
          questionBank={questionBank}
          onRefresh={load}
        />
      ) : (
        <Panel title="编辑实验">
          <Empty text="实验不存在" />
        </Panel>
      )}
    </>
  );
}

/* ------------------------------------------------------------------ */
/* 教学：提交 / 申诉 / 成绩 / 导出                                     */
/* ------------------------------------------------------------------ */

export function SubmissionsPage() {
  const [submissions, setSubmissions] = useState<TeacherSubmission[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");

  const load = async () => {
    setError("");
    try {
      setSubmissions(await apiJson<TeacherSubmission[]>("/teacher/submissions"));
    } catch (e) {
      setError(errorText(e));
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    void load();
  }, []);

  return (
    <>
      {error && <Alert>{error}</Alert>}
      <SubmissionsPanel submissions={submissions} loading={loading} onRefresh={load} />
    </>
  );
}

function useCourses() {
  const [courses, setCourses] = useState<Course[]>([]);
  const [error, setError] = useState("");
  useEffect(() => {
    void apiJson<Course[]>("/courses")
      .then(setCourses)
      .catch((e) => setError(errorText(e)));
  }, []);
  return { courses, error };
}

export function AppealsPage() {
  const { courses, error } = useCourses();
  return (
    <>
      {error && <Alert>{error}</Alert>}
      <AppealsPanel courses={courses} />
    </>
  );
}

export function GradesPage() {
  const { courses, error } = useCourses();
  return (
    <>
      {error && <Alert>{error}</Alert>}
      <GradesPanel courses={courses} />
    </>
  );
}

export function ExportsPage() {
  const { courses, error } = useCourses();
  return (
    <>
      {error && <Alert>{error}</Alert>}
      <ExportsPanel courses={courses} />
    </>
  );
}
