import { useEffect, useRef, useState } from "react";

import { API, apiJson, authFetch, newIdempotencyKey, refreshAccessToken, setToken } from "./api";
import StudentAppealPanel from "./StudentAppeals";
import StudentExports from "./StudentExports";
import AdminWorkspace from "./AdminWorkspace";
import TeacherWorkspace from "./TeacherWorkspace";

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


function ChangePassword({ user, onChanged }: { user: User; onChanged: () => void }) {
  const [oldPassword, setOldPassword] = useState("");
  const [newPassword, setNewPassword] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  return (
    <div className="page">
      <div className="card login">
        <h2>首次登录 · 修改密码</h2>
        <p className="muted">账号 {user.username} 需要先设置新密码才能继续使用平台。</p>
        {error && <div className="error">{error}</div>}
        <div className="stack" style={{ marginTop: 12 }}>
          <input type="password" placeholder="当前临时密码" value={oldPassword} onChange={(e) => setOldPassword(e.target.value)} />
          <input type="password" placeholder="新密码（至少 8 位）" value={newPassword} onChange={(e) => setNewPassword(e.target.value)} />
          <button
            disabled={busy || !oldPassword || newPassword.length < 8}
            onClick={async () => {
              setBusy(true);
              setError("");
              try {
                const response = await authFetch("/auth/change-password", {
                  method: "POST",
                  headers: { "Content-Type": "application/json" },
                  body: JSON.stringify({ oldPassword, newPassword }),
                });
                if (!response.ok) {
                  const body = await response.json().catch(() => ({}));
                  throw new Error(body.detail ?? "修改失败");
                }
                setToken(null);
                onChanged();
              } catch (e) {
                setError(e instanceof Error ? e.message : String(e));
              } finally {
                setBusy(false);
              }
            }}
          >
            修改并重新登录
          </button>
        </div>
      </div>
    </div>
  );
}

function Login({ onLogin }: { onLogin: (user: User) => void }) {
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  return (
    <div className="page">
      <div className="card login">
        <div className="brand" style={{ marginBottom: 6 }}>OSPilot</div>
        <p className="muted">OS 算法与系统编程实验平台</p>
        {error && <div className="error" style={{ marginTop: 12 }}>{error}</div>}
        <div className="stack" style={{ marginTop: 16 }}>
          <input placeholder="学号 / 账号" value={username} onChange={(e) => setUsername(e.target.value)} autoFocus />
          <input type="password" placeholder="密码" value={password} onChange={(e) => setPassword(e.target.value)} onKeyDown={(e) => { if (e.key === "Enter") (document.querySelector("button") as HTMLButtonElement | null)?.click(); }} />
          <button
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
        </div>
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
  const [assignments, setAssignments] = useState<AssignmentDetail[]>([]);
  const [sessions, setSessions] = useState<Record<string, Session>>({});
  const [gdbFlags, setGdbFlags] = useState<Record<string, boolean>>({});
  const [sessionModes, setSessionModes] = useState<Record<string, string>>({});
  const [submission, setSubmission] = useState<Submission | null>(null);
  const [grades, setGrades] = useState<MyGrade[]>([]);
  const [eventStatus, setEventStatus] = useState("");
  const [adminView, setAdminView] = useState(false);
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
        let response = await authFetch("/me");
        if (response.status === 401) {
          const refreshed = await refreshAccessToken();
          if (refreshed) response = await authFetch("/me");
        }
        if (response.ok) {
          const body = await response.json();
          const me = body.user as User;
          setUser(me);
          if (!me.mustChangePassword) await loadAll(me);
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
    if (user && !user.mustChangePassword) void loadAll(user);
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

  const openLatestSubmission = async (assignmentId: string, aqid: string) => {
    setError("");
    try {
      const progress = await apiJson<{ questions: { assignmentQuestionId: string; latestSubmissionId: string | null }[] }>(
        `/assignments/${assignmentId}/progress`,
      );
      const item = progress.questions.find((row) => row.assignmentQuestionId === aqid);
      if (!item?.latestSubmissionId) {
        setError("暂无提交");
        return;
      }
      await fetchSubmission(item.latestSubmissionId);
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    }
  };

  const logout = async () => {
    await fetch(`${API}/auth/logout`, { method: "POST", credentials: "include" });
    setToken(null);
    streamRef.current?.abort();
    setUser(null);
    setAssignments([]);
    setGrades([]);
    setSessions({});
    setSessionModes({});
    setSubmission(null);
    setAdminView(false);
    setCompileResults({});
  };

  if (booting) return <div className="page"><div className="card">正在加载…</div></div>;
  if (!user) return <Login onLogin={setUser} />;
  if (user.mustChangePassword) return <ChangePassword user={user} onChanged={() => setUser(null)} />;

  const isTeacher = user.roles.includes("teacher") || user.roles.includes("admin");
  const isStudent = user.roles.includes("student");

  return (
    <div className="page">
      <div className="topbar">
        <div>
          <div className="brand">OSPilot</div>
          <div className="muted">OS 算法与系统编程实验平台</div>
        </div>
        <div className="row">
          <span>{user.displayName}（{user.username}）</span>
          <span className="chip">{user.roles.join(" / ")}</span>
          {user.roles.includes("admin") && (
            <button className="secondary" onClick={() => setAdminView((previous) => !previous)}>
              {adminView ? "返回教学工作台" : "系统管理"}
            </button>
          )}
          <button className="secondary" onClick={logout}>退出</button>
        </div>
      </div>

      {error && <div className="error" style={{ marginBottom: 16 }}>{error}</div>}

      {isTeacher ? (
        adminView && user.roles.includes("admin") ? <AdminWorkspace /> : <TeacherWorkspace />
      ) : (
        <>
          <div className="card">
            <div className="row space">
              <div>
                <h2 style={{ margin: 0 }}>作业</h2>
            <div className="muted">开始终端 → 在容器内编辑/编译 → 提交并等待判分</div>
          </div>
          <button className="secondary" onClick={() => loadAll(user)}>刷新</button>
        </div>
      </div>

      {grades.length > 0 && (
        <div className="card">
          <h2 style={{ marginTop: 0 }}>课程成绩</h2>
          {grades.map((grade) => (
            <div key={grade.courseId} style={{ borderTop: "1px solid #e2e8f0", paddingTop: 10, marginTop: 10 }}>
              <div className="row space">
                <strong>{grade.courseCode} · {grade.courseTitle}</strong>
                <span className="score" style={{ fontSize: 22 }}>
                  {grade.student.finalTotal}<span style={{ fontSize: 14 }}> / {grade.courseMax}</span>
                </span>
              </div>
              <div className="muted">
                自动总分 {grade.student.autoTotal} · 人工调整 {grade.student.adjustmentTotal >= 0 ? `+${grade.student.adjustmentTotal}` : grade.student.adjustmentTotal}
              </div>
              <StudentExports courseId={grade.courseId} />
            </div>
          ))}
        </div>
      )}

      {assignments.length === 0 && <div className="card muted">暂无已发布作业。</div>}

      {assignments.map((assignment) => (
        <div className="card" key={assignment.id}>
          <div className="row space">
            <div>
              <h3 style={{ margin: "0 0 6px" }}>{assignment.title}</h3>
              <div className="muted">
                截止：{assignment.dueAt ? new Date(assignment.dueAt).toLocaleString() : "未设置"}
              </div>
            </div>
          </div>
          {assignment.questions.map((question) => {
            const session = sessions[question.assignmentQuestionId];
            const mode = sessionModes[question.assignmentQuestionId] ?? session?.mode ?? "terminal";
            const startLabel = session
              ? (session.mode === mode ? "刷新入口" : (mode === "ide" ? "切换到 IDE" : "切换到终端"))
              : (mode === "ide" ? "启动 IDE" : "开始终端");
            return (
              <div key={question.assignmentQuestionId} style={{ borderTop: "1px solid #e2e8f0", marginTop: 16, paddingTop: 16 }}>
                <div className="row space">
                  <div>
                    <strong>{question.title}</strong>
                    <div className="muted">满分 {question.maxScore} · gdb {question.gdbRequired ? "必需" : "可选"}</div>
                  </div>
                  {isStudent && (
                    <div className="row">
                      <label title="终端使用 ttyd；IDE 使用 code-server">
                        模式
                        <select
                          value={mode}
                          onChange={(event) => {
                            const nextMode = event.target.value;
                            setSessionModes((prev) => ({ ...prev, [question.assignmentQuestionId]: nextMode }));
                          }}
                          style={{ marginLeft: 6 }}
                        >
                          <option value="terminal">终端</option>
                          <option value="ide">IDE</option>
                        </select>
                      </label>
                      <label className="row" title="开启 SYS_PTRACE 并重建会话代次">
                        <input
                          type="checkbox"
                          checked={gdbFlags[question.assignmentQuestionId] ?? false}
                          onChange={(event) => {
                            const checked = event.target.checked;
                            setGdbFlags((prev) => ({ ...prev, [question.assignmentQuestionId]: checked }));
                          }}
                        />
                        gdb
                      </label>
                      <button onClick={() => startSession(question.assignmentQuestionId, gdbFlags[question.assignmentQuestionId] ?? false, mode)}>
                        {startLabel}
                      </button>
                      <button
                        className="secondary"
                        disabled={!session}
                        onClick={() => {
                          if (session?.terminalUrl) window.open(session.terminalUrl, "_blank", "noopener");
                        }}
                      >
                        {session?.mode === "ide" || (!session && mode === "ide") ? "打开 IDE" : "打开终端"}
                      </button>
                      <button
                        className="secondary"
                        disabled={!session || !!compiling[question.assignmentQuestionId]}
                        onClick={() => void compile(question.assignmentQuestionId)}
                      >
                        {compiling[question.assignmentQuestionId] ? "编译中…" : "编译"}
                      </button>
                      <button
                        disabled={!session || ["queued", "preparing", "running"].includes(eventStatus)}
                        onClick={() => submit(question.assignmentQuestionId)}
                      >
                        提交
                      </button>
                      <button
                        className="secondary"
                        onClick={() => void openLatestSubmission(assignment.id, question.assignmentQuestionId)}
                      >
                        最近提交 / 申诉
                      </button>
                    </div>
                  )}
                </div>
                {session?.terminalUrl && (
                  <div style={{ marginTop: 10 }}>
                    <a href={session.terminalUrl} target="_blank" rel="noreferrer">
                      在新的浏览器标签打开{session.mode === "ide" ? " IDE" : "终端"}（入口 60 秒内有效）
                    </a>
                    <div className="muted">会话状态：{session.status} · mode {session.mode} · generation {session.generation}</div>
                  </div>
                )}
                {compileResults[question.assignmentQuestionId] && (
                  <div style={{ marginTop: 10 }}>
                    <div className="row space">
                      <strong>编译输出</strong>
                      <span className="muted">
                        exit {compileResults[question.assignmentQuestionId].exitCode ?? "-"}
                        {compileResults[question.assignmentQuestionId].timedOut ? " · 超时" : ""}
                        {compileResults[question.assignmentQuestionId].truncated ? " · 已截断" : ""}
                      </span>
                    </div>
                    <pre style={{ maxHeight: 260, overflow: "auto", background: "#0f172a", color: "#e2e8f0", padding: 10, borderRadius: 6 }}>
                      {compileResults[question.assignmentQuestionId].stdout}
                      {compileResults[question.assignmentQuestionId].stderr}
                    </pre>
                  </div>
                )}
                {submission && submission.assignmentQuestionId === question.assignmentQuestionId && submission.run && (
                  <div className="result">
                    <div className="row space">
                      <div>
                        <span className="chip">提交 #{submission.attemptNo}</span>
                        <span className="chip">{eventStatus || submission.run.status}</span>
                      </div>
                    </div>
                    <div className="row" style={{ marginTop: 10 }}>
                      <div className="score">{submission.run.score ?? "—"}<span style={{ fontSize: 16 }}> / {submission.run.maxScore}</span></div>
                      <div className="muted">
                        通过 {submission.run.validationsPassed}/{submission.run.validationsTotal} 项 validation
                      </div>
                    </div>
                    {submission.run.compileError && (
                      <>
                        <div style={{ marginTop: 10, fontWeight: 600 }}>编译错误</div>
                        <pre>{submission.run.compileError}</pre>
                      </>
                    )}
                  </div>
                )}
                {submission && submission.assignmentQuestionId === question.assignmentQuestionId && (
                  <StudentAppealPanel submissionId={submission.id} />
                )}
              </div>
            );
          })}
        </div>
      ))}
        </>
      )}
    </div>
  );
}

export default App;
