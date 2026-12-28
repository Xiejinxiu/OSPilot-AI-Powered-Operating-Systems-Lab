import { useEffect, useRef, useState } from "react";

import { API, AUTH_EXPIRED_EVENT, apiJson, authFetch, newIdempotencyKey, setToken } from "./api";
import StudentAppealPanel from "./StudentAppeals";
import StudentExports from "./StudentExports";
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

type Session = {
  id: string;
  assignmentQuestionId: string;
  generation: number;
  mode: string;
  gdbEnabled: boolean;
  status: string;
  terminalUrl?: string;
};

type TestResult = {
  testId: string;
  status: string;
  points: number;
  maxPoints: number;
  message: string | null;
};

type Run = {
  runId: string;
  status: string;
  score: number | null;
  maxScore: number;
  validationsPassed: number;
  validationsTotal: number;
  compileError: string;
  errorKind: string | null;
  tests?: TestResult[];
};

type CompileResult = {
  id: string;
  exitCode: number | null;
  timedOut: boolean;
  stdout: string;
  stderr: string;
  command: string[];
  truncated: boolean;
};

type Submission = {
  id: string;
  assignmentQuestionId: string;
  attemptNo: number;
  createdAt?: string;
  run: Run | null;
};

type StudentCourse = {
  id: string;
  code: string;
  title: string;
  term: string;
  status: string;
  role?: string;
};

type GradeAdjustment = {
  id: string;
  delta: number;
  autoTotal: number;
  adjustmentTotal: number;
  courseMax: number;
  finalTotal: number;
  reason: string;
  createdAt: string;
};

type MyGrade = {
  courseId: string;
  courseCode: string;
  courseTitle: string;
  courseMax: number;
  questions: unknown[];
  student: {
    studentId: string;
    username: string;
    displayName: string;
    autoTotal: number;
    adjustmentTotal: number;
    courseMax: number;
    finalTotal: number;
    attempts: number;
    items: unknown[];
    adjustments: GradeAdjustment[];
  };
};


function formatShortTime(value: string | null): string {
  if (!value) return "未设置";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return value;
  return date.toLocaleString("zh-CN", {
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
    hour12: false,
  });
}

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

async function streamSubmissionEvents(
  submissionId: string,
  onEvent: (type: string, payload: Record<string, unknown>, lastId: string) => void,
  signal: AbortSignal,
) {
  let lastId = "";
  const decoder = new TextDecoder();
  while (!signal.aborted) {
    const headers: Record<string, string> = { Accept: "text/event-stream" };
    if (lastId) headers["Last-Event-ID"] = lastId;
    let response: Response;
    try {
      response = await authFetch(`/submissions/${submissionId}/events`, { headers, signal });
    } catch {
      if (signal.aborted) return;
      await new Promise((resolve) => setTimeout(resolve, 1500));
      continue;
    }
    if (!response.ok || !response.body) return;
    const reader = response.body.getReader();
    let buffer = "";
    let terminal = false;
    try {
      while (!signal.aborted) {
        const { value, done } = await reader.read();
        if (done) break;
        buffer += decoder.decode(value, { stream: true });
        let boundary = buffer.indexOf("\n\n");
        while (boundary >= 0) {
          const block = buffer.slice(0, boundary);
          buffer = buffer.slice(boundary + 2);
          const lines = block.split(/\r?\n/);
          let eventType = "message";
          let eventId = "";
          const dataLines: string[] = [];
          for (const line of lines) {
            if (line.startsWith("event:")) eventType = line.slice(6).trim();
            else if (line.startsWith("id:")) eventId = line.slice(3).trim();
            else if (line.startsWith("data:")) dataLines.push(line.slice(5).trim());
          }
          if (eventId) lastId = eventId;
          if (dataLines.length) {
            try {
              onEvent(eventType, JSON.parse(dataLines.join("\n")), eventId);
            } catch {
              // ignore malformed event
            }
            if (eventType === "done" || eventType === "error") terminal = true;
          }
          boundary = buffer.indexOf("\n\n");
        }
      }
    } finally {
      reader.releaseLock();
    }
    if (terminal) return;
    await new Promise((resolve) => setTimeout(resolve, 1500));
  }
}

function App() {
  const [user, setUser] = useState<User | null>(null);
  const [booting, setBooting] = useState(true);
  const [error, setError] = useState("");
  const [loginNotice, setLoginNotice] = useState("");
  const [passwordDialogOpen, setPasswordDialogOpen] = useState(false);
  const [assignments, setAssignments] = useState<AssignmentDetail[]>([]);
  const [sessions, setSessions] = useState<Record<string, Session>>({});
  const [gdbFlags, setGdbFlags] = useState<Record<string, boolean>>({});
  const [sessionModes, setSessionModes] = useState<Record<string, string>>({});
  const [submission, setSubmission] = useState<Submission | null>(null);
  const [submissionHistories, setSubmissionHistories] = useState<Record<string, Submission[]>>({});
  const [historyLoadingId, setHistoryLoadingId] = useState("");
  const [grades, setGrades] = useState<MyGrade[]>([]);
  const [eventStatus, setEventStatus] = useState("");
  const [activeQuestion, setActiveQuestion] = useState<{ assignment: AssignmentDetail; question: Question } | null>(null);
  const [compileResults, setCompileResults] = useState<Record<string, CompileResult>>({});
  const [compiling, setCompiling] = useState<Record<string, boolean>>({});
  const streamRef = useRef<AbortController | null>(null);
  const idemRef = useRef<Record<string, string>>({});

  const loadAll = async (currentUser: User) => {
    if (!currentUser.roles.includes("student")) {
      setAssignments([]);
      setGrades([]);
      return;
    }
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
    return () => streamRef.current?.abort();
  }, []);

  useEffect(() => {
    const handleExpired = () => {
      setToken(null);
      streamRef.current?.abort();
      setUser(null);
      setAssignments([]);
      setGrades([]);
      setSessions({});
      setSessionModes({});
      setSubmission(null);
      setActiveQuestion(null);
      setCompileResults({});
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

  const fetchSubmission = async (id: string) => {
    try {
      const data = await apiJson<Submission>(`/submissions/${id}`);
      setSubmission(data);
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    }
  };

  const startSession = async (aqid: string, gdb: boolean, mode: string) => {
    setError("");
    try {
      const data = await apiJson<Session>(`/assignment-questions/${aqid}/sessions`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ mode, gdb }),
      });
      setSessions((prev) => ({ ...prev, [aqid]: data }));
      setGdbFlags((prev) => ({ ...prev, [aqid]: data.gdbEnabled }));
      setSessionModes((prev) => ({ ...prev, [aqid]: data.mode }));
      setCompileResults((prev) => {
        const next = { ...prev };
        delete next[aqid];
        return next;
      });
    } catch (e) {
      const message = e instanceof Error ? e.message : String(e);
      if (message.includes("IDE_QUOTA_EXHAUSTED")) {
        setError("IDE 名额已满，请改用终端模式");
        setSessionModes((prev) => ({ ...prev, [aqid]: "terminal" }));
      } else {
        setError(message);
      }
    }
  };

  const compile = async (aqid: string) => {
    const session = sessions[aqid];
    if (!session) {
      setError("请先启动实验会话");
      return;
    }
    setCompiling((previous) => ({ ...previous, [aqid]: true }));
    setError("");
    try {
      const result = await apiJson<CompileResult>(`/sessions/${session.id}/compile`, { method: "POST" });
      setCompileResults((previous) => ({ ...previous, [aqid]: result }));
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setCompiling((previous) => ({ ...previous, [aqid]: false }));
    }
  };

  const submit = async (aqid: string) => {
    const session = sessions[aqid];
    if (!session) {
      setError("请先启动实验会话");
      return;
    }
    setError("");
    streamRef.current?.abort();
    const key = idemRef.current[aqid] ?? newIdempotencyKey();
    idemRef.current[aqid] = key;
    try {
      const data = await apiJson<{ submissionId: string; gradeRunId: string | null; status: string }>("/submissions", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          assignmentQuestionId: aqid,
          labSessionId: session.id,
          idempotencyKey: key,
        }),
      });
      delete idemRef.current[aqid];
      setEventStatus("queued");
      await fetchSubmission(data.submissionId);
      const controller = new AbortController();
      streamRef.current = controller;
      void streamSubmissionEvents(
        data.submissionId,
        (type) => {
          setEventStatus(type);
          if (type === "done" || type === "error" || type === "reset") void fetchSubmission(data.submissionId);
        },
        controller.signal,
      );
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    }
  };

  const openLatestSubmission = async (_assignmentId: string, aqid: string) => {
    setError("");
    setHistoryLoadingId(aqid);
    try {
      const items = await apiJson<Submission[]>(`/assignment-questions/${aqid}/submissions`);
      setSubmissionHistories((previous) => ({ ...previous, [aqid]: items }));
      if (items.length === 0) {
        setSubmission((previous) => (previous?.assignmentQuestionId === aqid ? null : previous));
        setError("暂无提交记录");
      } else {
        setSubmission(items[0]);
      }
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setHistoryLoadingId("");
    }
  };

  const resetAfterLogout = () => {
    setToken(null);
    streamRef.current?.abort();
    setUser(null);
    setAssignments([]);
    setGrades([]);
    setSessions({});
    setSessionModes({});
    setSubmission(null);
    setSubmissionHistories({});
    setHistoryLoadingId("");
    setActiveQuestion(null);
    setCompileResults({});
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
  const totalFinal = grades.reduce((sum, grade) => sum + grade.student.finalTotal, 0);
  const totalMax = grades.reduce((sum, grade) => sum + grade.courseMax, 0);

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
          <a href="#assignments" className="active">实验</a>
          <a href="#grades">成绩</a>
        </nav>
        <div className="stu-user">
          <div className="stu-user-meta">
            <strong>{user.displayName}</strong>
            <span>{user.username}</span>
          </div>
          <button
            type="button"
            className="stu-btn stu-btn-outline stu-btn-small"
            onClick={() => setPasswordDialogOpen(true)}
          >
            修改密码
          </button>
          <button type="button" className="stu-btn stu-btn-outline stu-btn-small" onClick={logout}>退出登录</button>
          <button
            type="button"
            className="stu-btn stu-btn-outline stu-btn-small"
            onClick={logoutAll}
            title="退出所有已登录设备并停止实验容器"
          >
            退出所有设备
          </button>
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
            <h1>我的实验</h1>
            <p>从实验清单进入工作台，完成编码、运行与提交；成绩与导出在右侧随时可查。</p>
          </div>
          <button type="button" className="stu-btn stu-btn-outline" onClick={() => void loadAll(user)}>刷新</button>
        </section>

        {error && <div className="stu-alert stu-alert-error">{error}</div>}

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
            <span className="stu-ledger-label">课程成绩</span>
            <div className="stu-ledger-figure">
              <strong>{grades.length > 0 ? `${totalFinal}/${totalMax}` : "—"}</strong>
              <span>{grades.length} 门课程</span>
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
                        <span className="stu-meta-item">开放 {formatShortTime(assignment.opensAt)}</span>
                        <span className="stu-meta-item">截止 {formatShortTime(assignment.dueAt)}</span>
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
                      const activeSubmission =
                        submission && submission.assignmentQuestionId === question.assignmentQuestionId ? submission : null;
                      const history = submissionHistories[question.assignmentQuestionId] ?? [];
                      return (
                        <div className="stu-question" key={question.assignmentQuestionId}>
                          <div className="stu-question-main">
                            <span className="stu-question-index">{String(qIndex + 1).padStart(2, "0")}</span>
                            <div className="stu-question-copy">
                              <strong className="stu-question-title">{question.title}</strong>
                              <div className="stu-question-meta">
                                <span>满分 {question.maxScore}</span>
                                <span>gdb {question.gdbRequired ? "必做" : "可选"}</span>
                                {question.samples.length > 0 && <span>公开样例 {question.samples.length} 组</span>}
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
                                disabled={historyLoadingId === question.assignmentQuestionId}
                                onClick={() => void openLatestSubmission(assignment.id, question.assignmentQuestionId)}
                              >
                                {historyLoadingId === question.assignmentQuestionId ? "加载中…" : "提交记录 / 申诉"}
                              </button>
                            </div>
                          )}

                          {activeSubmission && activeSubmission.run && (
                            <div className="stu-result">
                              <div className="stu-result-head">
                                <div className="stu-result-tags">
                                  <span className="stu-pill">提交 #{activeSubmission.attemptNo}</span>
                                  <span className="stu-pill">{activeSubmission.run.status}</span>
                                </div>
                                <div className="stu-result-score">
                                  <strong>{activeSubmission.run.score ?? "—"}</strong>
                                  <span>/ {activeSubmission.run.maxScore}</span>
                                </div>
                              </div>
                              <div className="stu-result-meta">
                                通过 {activeSubmission.run.validationsPassed}/{activeSubmission.run.validationsTotal} 项 validation
                                {activeSubmission.run.errorKind ? ` · 错误类型 ${activeSubmission.run.errorKind}` : ""}
                              </div>
                              {activeSubmission.run.compileError && (
                                <>
                                  <div className="stu-result-label">编译错误</div>
                                  <pre className="stu-code-block">{activeSubmission.run.compileError}</pre>
                                </>
                              )}
                            </div>
                          )}
                          {activeSubmission && <StudentAppealPanel submissionId={activeSubmission.id} />}
                          {history.length > 0 && (
                            <div className="stu-history">
                              <div className="stu-history-head">
                                <strong>提交历史</strong>
                                <span>共 {history.length} 次尝试</span>
                              </div>
                              <div className="stu-history-list">
                                {history.map((item) => {
                                  const run = item.run;
                                  const selected = activeSubmission?.id === item.id;
                                  return (
                                    <button
                                      type="button"
                                      key={item.id}
                                      className={`stu-history-item${selected ? " selected" : ""}`}
                                      onClick={() => setSubmission(item)}
                                    >
                                      <span className="stu-history-attempt">#{item.attemptNo}</span>
                                      <span className={`stu-history-status stu-history-status-${run?.status ?? "none"}`}>
                                        {run?.status ?? "无判分"}
                                      </span>
                                      <span className="stu-history-score">
                                        {run && run.score !== null && run.score !== undefined
                                          ? `${run.score} / ${run.maxScore}`
                                          : "—"}
                                      </span>
                                      <span className="stu-history-time">{formatShortTime(item.createdAt ?? null)}</span>
                                    </button>
                                  );
                                })}
                              </div>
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
      </main>
    </div>
  );
}

export default App;
