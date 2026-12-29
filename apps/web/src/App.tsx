import { useEffect, useState } from "react";

import { API, AUTH_EXPIRED_EVENT, apiJson, authFetch, setToken } from "./api";
import { formatDateTime } from "./format";
import StudentExports from "./StudentExports";
import StudentGrades, { type GradeItem, type MyGrade } from "./StudentGrades";
import QuestionDetailDrawer from "./QuestionDetailDrawer";
import ConsoleApp from "./ConsoleApp";
import ExperimentWorkspace from "./ExperimentWorkspace";
import ChangePasswordDialog from "./ChangePasswordDialog";
import InviteJoinPage from "./InviteJoinPage";

type Role = "student" | "teacher" | "admin";

type User = {
  id: string;
  username: string;
  displayName: string;
  mustChangePassword: boolean;
  roles: Role[];
};

type Assignment = {
  id: string;
  courseId: string;
  title: string;
  status: string;
  opensAt: string | null;
  dueAt: string | null;
};

type Question = {
  assignmentQuestionId: string;
  ordinal: number;
  questionVersionId: string;
  assignmentQuestionVersionId: string;
  title: string;
  maxScore: number;
  gdbRequired: boolean;
  samples: unknown[];
};

type AssignmentDetail = Assignment & { questions: Question[] };

type StudentCourse = {
  id: string;
  code: string;
  title: string;
  term: string;
  status: string;
  role?: string;
};


function assignmentPhase(assignment: Assignment): { label: string; tone: "open" | "upcoming" | "closed" } {
  const now = Date.now();
  if (assignment.opensAt && new Date(assignment.opensAt).getTime() > now) {
    return { label: "未开始", tone: "upcoming" };
  }
  if (assignment.dueAt && new Date(assignment.dueAt).getTime() < now) {
    return { label: "已截止", tone: "closed" };
  }
  return { label: "进行中", tone: "open" };
}

function findGradeItem(grades: MyGrade[], assignmentQuestionId: string): GradeItem | undefined {
  for (const grade of grades) {
    const item = grade.student.items.find((row) => row.assignmentQuestionId === assignmentQuestionId);
    if (item) return item;
  }
  return undefined;
}

function questionStatus(
  item: GradeItem | undefined,
  phaseTone: "open" | "upcoming" | "closed",
): { label: string; tone: "scored" | "pending" | "failed" | "none" } {
  if (!item) {
    return { label: phaseTone === "closed" ? "已截止未提交" : "未提交", tone: "none" };
  }
  if (item.hasActiveRun) return { label: "评测中", tone: "pending" };
  if (item.bestScore !== null && item.bestScore !== undefined) {
    return { label: `已评分 · 最佳 ${item.bestScore}/${item.maxScore}`, tone: "scored" };
  }
  if (item.latestStatus === "error" || item.latestStatus === "timeout" || item.latestStatus === "cancelled") {
    return { label: "上次评测失败", tone: "failed" };
  }
  if (item.latestStatus === "done") return { label: "已完成未计入", tone: "none" };
  if (item.latestAttemptNo) return { label: "已提交待评分", tone: "pending" };
  return { label: phaseTone === "closed" ? "已截止未提交" : "未提交", tone: "none" };
}

function Login({ onLogin, notice }: { onLogin: (user: User) => void; notice?: string }) {
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  return (
    <div className="stu-login-page">
      <div className="stu-login-card">
        <section className="stu-login-brand">
          <div className="stu-kicker">OS LAB PLATFORM</div>
          <div className="stu-login-logo">OS</div>
          <h1>OSPilot</h1>
          <p className="stu-login-tagline">操作系统算法与系统编程实验平台</p>
          <ul className="stu-login-points">
            <li><span>01</span>浏览器终端与 IDE，进入实验即可编码、运行。</li>
            <li><span>02</span>自动判分、编译反馈与完整提交记录。</li>
            <li><span>03</span>课程成绩、申诉与数据导出集中管理。</li>
          </ul>
        </section>
        <section className="stu-login-form">
          <div className="stu-kicker">SIGN IN · 登录</div>
          <h2>进入实验工作台</h2>
          <p className="stu-login-hint">使用学号或账号登录平台。</p>
          {notice && <div className="stu-alert stu-alert-success">{notice}</div>}
          {error && <div className="stu-alert stu-alert-error">{error}</div>}
          <label className="stu-field">
            <span>学号 / 账号</span>
            <input placeholder="输入学号或账号" value={username} onChange={(e) => setUsername(e.target.value)} autoFocus />
          </label>
          <label className="stu-field">
            <span>密码</span>
            <input type="password" placeholder="输入密码" value={password} onChange={(e) => setPassword(e.target.value)} onKeyDown={(e) => { if (e.key === "Enter") (document.querySelector("button") as HTMLButtonElement | null)?.click(); }} />
          </label>
          <button
            className="stu-btn stu-btn-primary stu-btn-block"
            disabled={busy || !username || !password}
            onClick={async () => {
              setBusy(true);
              setError("");
              try {
                const response = await fetch(`${API}/auth/login`, {
                  method: "POST",
                  credentials: "include",
                  headers: { "Content-Type": "application/json" },
                  body: JSON.stringify({ username, password }),
                });
                const body = await response.json().catch(() => ({}));
                if (!response.ok) throw new Error(body.detail ?? "登录失败");
                setToken(body.accessToken);
                onLogin(body.user as User);
              } catch (e) {
                setError(e instanceof Error ? e.message : String(e));
              } finally {
                setBusy(false);
              }
            }}
          >
            登录
          </button>
          <p className="stu-login-foot">如尚无平台账号，请联系任课教师或管理员创建。</p>
        </section>
      </div>
    </div>
  );
}

function App() {
  const [user, setUser] = useState<User | null>(null);
  const [booting, setBooting] = useState(true);
  const [error, setError] = useState("");
  const [loginNotice, setLoginNotice] = useState("");
  const [passwordDialogOpen, setPasswordDialogOpen] = useState(false);
  const [assignments, setAssignments] = useState<AssignmentDetail[]>([]);
  const [grades, setGrades] = useState<MyGrade[]>([]);
  const [activeQuestion, setActiveQuestion] = useState<{ assignment: AssignmentDetail; question: Question } | null>(null);
  const [detailTarget, setDetailTarget] = useState<{ assignment: AssignmentDetail; question: Question } | null>(null);
  const [studentView, setStudentView] = useState<"experiments" | "grades">("experiments");
  const [loadingAll, setLoadingAll] = useState(false);

  const loadAll = async (currentUser: User) => {
    if (!currentUser.roles.includes("student")) {
      setAssignments([]);
      setGrades([]);
      setLoadingAll(false);
      return;
    }
    setLoadingAll(true);
    setError("");
    try {
      const list = await apiJson<Assignment[]>("/assignments");
      const details = await Promise.all(list.map((a) => apiJson<AssignmentDetail>(`/assignments/${a.id}`)));
      const courses = await apiJson<StudentCourse[]>("/courses");
      const gradeRows = await Promise.all(
        courses.map((course) => apiJson<MyGrade>(`/courses/${course.id}/my-grade`)),
      );
      setAssignments(details);
      setGrades(gradeRows);
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setLoadingAll(false);
    }
  };

  useEffect(() => {
    (async () => {
      try {
        // authFetch handles a missing/expired access token by refreshing once.
        const response = await authFetch("/me");
        if (response.ok) {
          const body = await response.json();
          const me = body.user as User;
          setUser(me);
          await loadAll(me);
        }
      } catch {
        // stay on login
      } finally {
        setBooting(false);
      }
    })();
  }, []);

  useEffect(() => {
    const handleExpired = () => {
      setToken(null);
      setUser(null);
      setAssignments([]);
      setGrades([]);
      setActiveQuestion(null);
      setDetailTarget(null);
      setError("登录已过期，请重新登录");
    };
    window.addEventListener(AUTH_EXPIRED_EVENT, handleExpired);
    return () => window.removeEventListener(AUTH_EXPIRED_EVENT, handleExpired);
  }, []);

  useEffect(() => {
    if (user) void loadAll(user);
  }, [user]);

  useEffect(() => {
    if (!user) return;
    if (window.location.pathname === "/join" || window.location.pathname === "/join/") return;
    const staff = user.roles.includes("teacher") || user.roles.includes("admin");
    const adminPath = window.location.pathname.startsWith("/admin");
    if (staff && !adminPath) window.history.replaceState({}, "", "/admin");
    if (!staff && adminPath) window.history.replaceState({}, "", "/");
  }, [user]);

  const resetAfterLogout = () => {
    setToken(null);
    setUser(null);
    setAssignments([]);
    setGrades([]);
    setActiveQuestion(null);
    setDetailTarget(null);
  };

  const logout = async () => {
    try {
      // Send the Bearer token as well as the refresh cookie so logout can
      // revoke the current session even when the cookie is missing or expired.
      await authFetch("/auth/logout", { method: "POST" });
    } catch {
      // Local state must still be cleared when the network is unavailable.
    }
    resetAfterLogout();
  };

  const logoutAll = async () => {
    try {
      await authFetch("/auth/logout-all", { method: "POST" });
    } catch {
      // Local state must still be cleared when the network is unavailable.
    }
    resetAfterLogout();
  };

  const handlePasswordChanged = () => {
    setPasswordDialogOpen(false);
    resetAfterLogout();
    setLoginNotice("密码已修改，请使用新密码重新登录");
  };

  if (booting) return <div className="page"><div className="card">正在加载…</div></div>;
  if (window.location.pathname === "/join" || window.location.pathname === "/join/") {
    return <InviteJoinPage user={user} onLoggedIn={setUser} />;
  }
  if (!user) {
    return (
      <Login
        notice={loginNotice}
        onLogin={(next) => {
          setLoginNotice("");
          setUser(next);
        }}
      />
    );
  }

  const isTeacher = user.roles.includes("teacher") || user.roles.includes("admin");
  const isStudent = user.roles.includes("student");

  if (isTeacher) {
    return (
      <ConsoleApp
        user={user}
        onLogout={logout}
        onLogoutAll={logoutAll}
        onPasswordChanged={handlePasswordChanged}
      />
    );
  }

  if (isStudent && activeQuestion) {
    return (
      <ExperimentWorkspace
        key={activeQuestion.question.assignmentQuestionId}
        user={{ displayName: user.displayName, username: user.username, roles: user.roles }}
        assignment={activeQuestion.assignment}
        question={activeQuestion.question}
        onExit={() => {
          setActiveQuestion(null);
          void loadAll(user);
        }}
        onLogout={logout}
      />
    );
  }

  const activeAssignments = assignments.filter((item) => assignmentPhase(item).tone === "open").length;
  const closedAssignments = assignments.filter((item) => assignmentPhase(item).tone === "closed").length;
  const upcomingAssignments = assignments.filter((item) => assignmentPhase(item).tone === "upcoming").length;
  const totalQuestions = assignments.reduce((sum, item) => sum + item.questions.length, 0);
  const gdbRequiredCount = assignments.reduce(
    (sum, item) => sum + item.questions.filter((question) => question.gdbRequired).length,
    0,
  );

  return (
    <div className="stu-shell">
      <header className="stu-topbar">
        <div className="stu-brand">
          <span className="stu-brand-mark">OS</span>
          <div>
            <div className="stu-brand-name">OSPilot</div>
            <div className="stu-brand-sub">STUDENT WORKSPACE</div>
          </div>
        </div>
        <nav className="stu-nav" aria-label="学生端导航">
          <button
            type="button"
            className={studentView === "experiments" ? "active" : ""}
            aria-current={studentView === "experiments" ? "page" : undefined}
            onClick={() => setStudentView("experiments")}
          >
            实验
          </button>
          <button
            type="button"
            className={studentView === "grades" ? "active" : ""}
            aria-current={studentView === "grades" ? "page" : undefined}
            onClick={() => setStudentView("grades")}
          >
            成绩
          </button>
        </nav>
        <div className="stu-user">
          <details className="stu-usermenu">
            <summary aria-label="账号菜单">
              <span className="stu-usermenu-avatar">{Array.from(user.displayName || user.username)[0]}</span>
              <span className="stu-user-meta">
                <strong>{user.displayName}</strong>
                <span>{user.username}</span>
              </span>
              <span className="stu-usermenu-caret" aria-hidden="true">▾</span>
            </summary>
            <div className="stu-usermenu-pop">
              <button
                type="button"
                className="stu-usermenu-item"
                onClick={(event) => {
                  event.currentTarget.closest("details")?.removeAttribute("open");
                  setPasswordDialogOpen(true);
                }}
              >
                修改密码
              </button>
              <button
                type="button"
                className="stu-usermenu-item"
                onClick={(event) => {
                  event.currentTarget.closest("details")?.removeAttribute("open");
                  void logout();
                }}
              >
                退出登录
              </button>
              <button
                type="button"
                className="stu-usermenu-item stu-usermenu-danger"
                title="退出所有已登录设备并停止实验容器"
                onClick={(event) => {
                  event.currentTarget.closest("details")?.removeAttribute("open");
                  if (window.confirm("将退出所有已登录设备并停止正在运行的实验容器，确定继续吗？")) {
                    void logoutAll();
                  }
                }}
              >
                退出所有设备
              </button>
            </div>
          </details>
        </div>
      </header>
      <ChangePasswordDialog
        open={passwordDialogOpen}
        onClose={() => setPasswordDialogOpen(false)}
        onChanged={handlePasswordChanged}
      />

      <main className="stu-main">
        <section className="stu-hero">
          <div>
            <div className="stu-kicker">OS 课程 · 学生工作台</div>
            <h1>{studentView === "grades" ? "我的成绩" : "我的实验"}</h1>
            <p>
              {studentView === "grades"
                ? "查看每道题的最佳成绩、最近一次提交状态和教师人工调整。"
                : "从实验清单进入工作台，完成编码、运行与提交；成绩与导出可在“成绩”页查看。"}
            </p>
          </div>
          <button
            type="button"
            className="stu-btn stu-btn-outline"
            disabled={loadingAll}
            onClick={() => void loadAll(user)}
          >
            {loadingAll ? "刷新中…" : "刷新"}
          </button>
        </section>

        {error && <div className="stu-alert stu-alert-error">{error}</div>}

        {studentView === "grades" ? (
          <StudentGrades grades={grades} loading={loadingAll} onRefresh={() => void loadAll(user)} />
        ) : (
        <>
        <section className="stu-ledger" aria-label="学习概览">
          <div className="stu-ledger-item">
            <span className="stu-ledger-label">实验总数</span>
            <div className="stu-ledger-figure"><strong>{assignments.length}</strong><span>当前已发布</span></div>
          </div>
          <div className="stu-ledger-item">
            <span className="stu-ledger-label">进行中</span>
            <div className="stu-ledger-figure"><strong>{activeAssignments}</strong><span>未开始 {upcomingAssignments} · 已截止 {closedAssignments}</span></div>
          </div>
          <div className="stu-ledger-item">
            <span className="stu-ledger-label">实验题目</span>
            <div className="stu-ledger-figure"><strong>{totalQuestions}</strong><span>需 gdb {gdbRequiredCount} 道</span></div>
          </div>
          <div className="stu-ledger-item">
            <span className="stu-ledger-label">我的课程</span>
            <div className="stu-ledger-figure">
              <strong>{grades.length}</strong>
              <span>门课程 · 成绩见“成绩”页</span>
            </div>
          </div>
        </section>

        <div className="stu-layout">
          <section className="stu-col-main" id="assignments">
            <div className="stu-section-head">
              <div>
                <span className="stu-kicker">EXPERIMENTS</span>
                <h2>实验清单</h2>
              </div>
              <span className="stu-count">共 {assignments.length} 个实验</span>
            </div>

            {assignments.length === 0 && (
              <div className="stu-empty">
                <strong>暂无已发布实验</strong>
                <span>教师发布实验后会显示在这里。</span>
              </div>
            )}

            {assignments.map((assignment, index) => {
              const phase = assignmentPhase(assignment);
              const grade = grades.find((item) => item.courseId === assignment.courseId);
              return (
                <article className="stu-assignment" key={assignment.id}>
                  <header className="stu-assignment-head">
                    <span className="stu-assignment-no">{String(index + 1).padStart(2, "0")}</span>
                    <div className="stu-assignment-title">
                      <div className="stu-assignment-meta">
                        <span className={`stu-phase stu-phase-${phase.tone}`}>
                          <i aria-hidden="true" />
                          {phase.label}
                        </span>
                        <span className="stu-meta-item">{grade ? `${grade.courseCode} · ${grade.courseTitle}` : "课程实验"}</span>
                        <span className="stu-meta-item">开放 {formatDateTime(assignment.opensAt, "未设置")}</span>
                        <span className="stu-meta-item">截止 {formatDateTime(assignment.dueAt, "未设置")}</span>
                      </div>
                      <h3>{assignment.title}</h3>
                    </div>
                    <div className="stu-assignment-count">
                      <strong>{assignment.questions.length}</strong>
                      <span>题目</span>
                    </div>
                  </header>

                  <div className="stu-question-list">
                    {assignment.questions.map((question, qIndex) => {
                      const gradeItem = findGradeItem(grades, question.assignmentQuestionId);
                      const status = questionStatus(gradeItem, phase.tone);
                      const hasHistory = Boolean(gradeItem?.attempts);
                      return (
                        <div className="stu-question" key={question.assignmentQuestionId}>
                          <div className="stu-question-main">
                            <span className="stu-question-index">{String(qIndex + 1).padStart(2, "0")}</span>
                            <div className="stu-question-copy">
                              <strong className="stu-question-title">{question.title}</strong>
                              <div className="stu-question-meta">
                                <span className={`stu-status-pill stu-status-${status.tone}`}>{status.label}</span>
                                <span>满分 {question.maxScore}</span>
                                <span>gdb {question.gdbRequired ? "必做" : "可选"}</span>
                                {question.samples.length > 0 && <span>公开样例 {question.samples.length} 组</span>}
                                {gradeItem?.attempts ? <span>已提交 {gradeItem.attempts} 次</span> : null}
                              </div>
                            </div>
                          </div>
                          {isStudent && (
                            <div className="stu-question-actions">
                              <button
                                type="button"
                                className="stu-btn stu-btn-primary stu-btn-small"
                                onClick={() => setActiveQuestion({ assignment, question })}
                              >
                                进入实验工作台
                              </button>
                              <button
                                type="button"
                                className="stu-btn stu-btn-text stu-btn-small"
                                onClick={() => setDetailTarget({ assignment, question })}
                              >
                                {hasHistory ? "提交记录 / 申诉" : "查看详情"}
                              </button>
                            </div>
                          )}
                        </div>
                      );
                    })}
                  </div>
                </article>
              );
            })}
          </section>

          <aside className="stu-col-side" id="grades">
            <section className="stu-side-card">
              <div className="stu-side-head">
                <div>
                  <span className="stu-kicker">GRADES · 成绩</span>
                  <h2>课程成绩</h2>
                </div>
                <button type="button" className="stu-btn stu-btn-outline stu-btn-small" onClick={() => setStudentView("grades")}>
                  查看明细
                </button>
              </div>
              {grades.length === 0 && (
                <div className="stu-side-empty">暂无成绩记录，提交并判分后会显示在这里。</div>
              )}
              {grades.map((grade) => (
                <div className="stu-grade" key={grade.courseId}>
                  <div className="stu-grade-course">
                    <span className="stu-mono">{grade.courseCode}</span>
                    <strong>{grade.courseTitle}</strong>
                  </div>
                  <div className="stu-grade-score">
                    <strong>{grade.student.finalTotal}</strong>
                    <span>/ {grade.courseMax}</span>
                  </div>
                  <div className="stu-grade-meta">
                    <span>自动总分 {grade.student.autoTotal}</span>
                    <span>人工调整 {grade.student.adjustmentTotal >= 0 ? `+${grade.student.adjustmentTotal}` : grade.student.adjustmentTotal}</span>
                    <span>尝试 {grade.student.attempts} 次</span>
                  </div>
                  <StudentExports courseId={grade.courseId} />
                </div>
              ))}
            </section>

            <section className="stu-side-card stu-guide">
              <span className="stu-kicker">WORKFLOW · 使用流程</span>
              <h2>从实验到成绩</h2>
              <ol>
                <li><span>01</span>选择实验题目，进入实验工作台</li>
                <li><span>02</span>在浏览器中编辑、编译并运行代码</li>
                <li><span>03</span>提交后等待自动判分并查看结果</li>
                <li><span>04</span>对判分有疑问时发起复核或重判申诉</li>
              </ol>
            </section>
          </aside>
        </div>
        </>
        )}
      </main>
      {detailTarget && (
        <QuestionDetailDrawer
          assignment={detailTarget.assignment}
          question={detailTarget.question}
          gradeItem={findGradeItem(grades, detailTarget.question.assignmentQuestionId)}
          onClose={() => setDetailTarget(null)}
          onEnterWorkspace={() => {
            const target = detailTarget;
            setDetailTarget(null);
            setActiveQuestion({ assignment: target.assignment, question: target.question });
          }}
        />
      )}
    </div>
  );
}

export default App;
