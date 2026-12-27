import { Fragment, useEffect, useState } from "react";

import { apiJson, authFetch } from "./api";

type Course = {
  id: string;
  code: string;
  title: string;
  status: string;
};

type Appeal = {
  id: string;
  submissionId: string;
  courseId: string;
  assignmentQuestionId: string;
  studentId: string;
  username: string | null;
  displayName: string | null;
  attemptNo: number | null;
  assignmentTitle: string | null;
  questionTitle: string | null;
  reason: string;
  target: string;
  status: string;
  handlerName: string | null;
  resolutionNote: string | null;
  resolvedAt: string | null;
  regradeRunId: string | null;
  createdAt: string;
  currentScore: number | null;
  currentMaxScore: number | null;
  currentRunStatus: string | null;
};

type Adjustment = {
  id: string;
  delta: number;
  autoTotal: number;
  adjustmentTotal: number;
  courseMax: number;
  finalTotal: number;
  reason: string;
  actorName: string | null;
  createdAt: string;
};

type GradeItem = {
  assignmentId: string;
  assignmentTitle: string;
  assignmentQuestionId: string;
  questionTitle: string;
  maxScore: number;
  bestScore: number | null;
  attempts: number;
};

type GradeStudent = {
  studentId: string;
  username: string;
  displayName: string;
  autoTotal: number;
  adjustmentTotal: number;
  courseMax: number;
  finalTotal: number;
  attempts: number;
  items: GradeItem[];
  adjustments: Adjustment[];
};

type Gradebook = {
  courseId: string;
  courseCode: string;
  courseTitle: string;
  courseMax: number;
  questions: { assignmentId: string; assignmentTitle: string; assignmentQuestionId: string; questionTitle: string; maxScore: number }[];
  students: GradeStudent[];
};

const APPEAL_STATUS: Record<string, string> = {
  open: "待处理",
  upheld: "维持",
  rejected: "驳回",
  regraded: "已重判",
};

const APPEAL_TARGET: Record<string, string> = {
  review: "复核",
  regrade: "重判",
};

function formatTime(value: string | null): string {
  if (!value) return "";
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? value : date.toLocaleString();
}

export function AppealsPanel({ courses }: { courses: Course[] }) {
  const [appeals, setAppeals] = useState<Appeal[]>([]);
  const [statusFilter, setStatusFilter] = useState("open");
  const [courseFilter, setCourseFilter] = useState("");
  const [notes, setNotes] = useState<Record<string, string>>({});
  const [loading, setLoading] = useState(true);
  const [busyId, setBusyId] = useState("");
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");

  const load = async () => {
    setLoading(true);
    setError("");
    try {
      const params = new URLSearchParams({ limit: "200" });
      if (statusFilter) params.set("status", statusFilter);
      if (courseFilter) params.set("courseId", courseFilter);
      setAppeals(await apiJson<Appeal[]>(`/teacher/appeals?${params.toString()}`));
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    void load();
  }, [statusFilter, courseFilter]);

  const resolve = async (appeal: Appeal, action: "uphold" | "reject" | "regrade") => {
    const note = (notes[appeal.id] ?? "").trim();
    if (!note) {
      setError("请填写处理说明");
      return;
    }
    setBusyId(appeal.id);
    setError("");
    setNotice("");
    try {
      await apiJson(`/teacher/appeals/${appeal.id}`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ action, note }),
      });
      setNotice(action === "regrade" ? "申诉已标记为重判，并已创建新的判分 run" : "申诉已处理");
      await load();
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setBusyId("");
    }
  };

  return (
    <div className="card">
      <div className="row space">
        <div>
          <h3 style={{ margin: 0 }}>申诉工作台</h3>
          <div className="muted">学生提交、教师/管理员查看并处理；无多级审批；处理动作显式触发重判或维持/驳回。</div>
        </div>
        <button className="secondary" onClick={() => void load()}>刷新</button>
      </div>
      <div className="form-grid" style={{ marginTop: 12 }}>
        <label className="field">
          状态
          <select value={statusFilter} onChange={(event) => setStatusFilter(event.target.value)}>
            <option value="">全部</option>
            <option value="open">待处理</option>
            <option value="upheld">维持</option>
            <option value="rejected">驳回</option>
            <option value="regraded">已重判</option>
          </select>
        </label>
        <label className="field">
          课程
          <select value={courseFilter} onChange={(event) => setCourseFilter(event.target.value)}>
            <option value="">全部课程</option>
            {courses.map((course) => (
              <option key={course.id} value={course.id}>{course.code} {course.title}</option>
            ))}
          </select>
        </label>
      </div>
      {error && <div className="error" style={{ marginTop: 12 }}>{error}</div>}
      {notice && <div className="success" style={{ marginTop: 12 }}>{notice}</div>}
      {loading && <div className="muted" style={{ marginTop: 12 }}>正在加载申诉…</div>}
      {!loading && appeals.length === 0 && <div className="muted" style={{ marginTop: 12 }}>没有符合条件的申诉。</div>}
      {appeals.map((appeal) => (
        <div key={appeal.id} style={{ borderTop: "1px solid #e2e8f0", marginTop: 16, paddingTop: 16 }}>
          <div className="row space">
            <div>
              <strong>{appeal.displayName ?? appeal.username ?? "学生"}</strong>
              <span className="muted"> · {appeal.assignmentTitle ?? "实验"} / {appeal.questionTitle ?? "题目"} · 提交 #{appeal.attemptNo ?? "?"}</span>
            </div>
            <span className="chip">{APPEAL_STATUS[appeal.status] ?? appeal.status}</span>
          </div>
          <div className="muted" style={{ marginTop: 6 }}>
            目标：{APPEAL_TARGET[appeal.target] ?? appeal.target} · 当前分：{appeal.currentScore ?? "—"} / {appeal.currentMaxScore ?? "—"} · 提交时间：{formatTime(appeal.createdAt)}
          </div>
          <div style={{ marginTop: 8 }}>理由：{appeal.reason}</div>
          {appeal.status === "open" ? (
            <div style={{ marginTop: 10 }}>
              <textarea
                rows={2}
                placeholder="处理说明（必填）"
                value={notes[appeal.id] ?? ""}
                onChange={(event) => setNotes((prev) => ({ ...prev, [appeal.id]: event.target.value }))}
                style={{ width: "100%", boxSizing: "border-box" }}
              />
              <div className="row" style={{ marginTop: 8 }}>
                <button disabled={busyId === appeal.id} onClick={() => void resolve(appeal, "uphold")}>维持</button>
                <button disabled={busyId === appeal.id} onClick={() => void resolve(appeal, "reject")}>驳回</button>
                <button disabled={busyId === appeal.id} onClick={() => void resolve(appeal, "regrade")}>重判</button>
              </div>
            </div>
          ) : (
            <div className="muted" style={{ marginTop: 8 }}>
              处理人：{appeal.handlerName ?? "—"} · 处理时间：{formatTime(appeal.resolvedAt)} · 说明：{appeal.resolutionNote ?? "—"}
              {appeal.regradeRunId && <> · 重判 run：<code>{appeal.regradeRunId.slice(0, 8)}</code></>}
            </div>
          )}
        </div>
      ))}
    </div>
  );
}

export function GradesPanel({ courses }: { courses: Course[] }) {
  const [courseId, setCourseId] = useState("");
  const [gradebook, setGradebook] = useState<Gradebook | null>(null);
  const [studentId, setStudentId] = useState("");
  const [expandedStudentId, setExpandedStudentId] = useState("");
  const [delta, setDelta] = useState("");
  const [reason, setReason] = useState("");
  const [loading, setLoading] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");

  const load = async (selectedCourse = courseId) => {
    if (!selectedCourse) {
      setGradebook(null);
      return;
    }
    setLoading(true);
    setError("");
    try {
      const data = await apiJson<Gradebook>(`/teacher/courses/${selectedCourse}/gradebook`);
      setGradebook(data);
      setStudentId((current) =>
        data.students.some((student) => student.studentId === current)
          ? current
          : (data.students[0]?.studentId ?? ""),
      );
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    if (!courseId && courses.length > 0) {
      setCourseId(courses[0].id);
    }
  }, [courseId, courses]);

  useEffect(() => {
    if (courseId) {
      void load(courseId);
    }
  }, [courseId]);

  const submitAdjustment = async () => {
    if (!courseId || !studentId) {
      setError("请选择课程和学生");
      return;
    }
    const parsed = Number(delta);
    if (!Number.isFinite(parsed) || parsed === 0) {
      setError("delta 必须是非零整数");
      return;
    }
    if (!reason.trim()) {
      setError("请填写调分理由");
      return;
    }
    setBusy(true);
    setError("");
    setNotice("");
    try {
      await apiJson("/teacher/grade-adjustments", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ courseId, studentId, delta: Math.trunc(parsed), reason: reason.trim() }),
      });
      setDelta("");
      setReason("");
      setNotice("调分已记录，自动总分与既有 run 不受影响");
      await load(courseId);
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  };

  const students = gradebook?.students ?? [];
  const selectedStudent = students.find((student) => student.studentId === studentId) ?? null;
  const averageFinal = students.length > 0
    ? (students.reduce((sum, student) => sum + student.finalTotal, 0) / students.length).toFixed(1)
    : "—";
  const adjustedStudents = students.filter((student) => student.adjustments.length > 0).length;

  return (
    <div className="adm-page">
      <header className="adm-page-head">
        <div>
          <div className="adm-kicker"><span>教学</span><span>GRADES</span></div>
          <h1 className="adm-page-title">成绩与调分</h1>
          <p className="adm-page-sub">
            按课程查看学生总分，并在课程总分级维护人工调分 delta；不修改 run / test_results / best，最终总分限制在 [0, courseMax]。
          </p>
        </div>
        <div className="adm-page-actions">
          <label className="adm-course-select">
            <span>课程</span>
            <select value={courseId} onChange={(event) => setCourseId(event.target.value)}>
              <option value="">请选择课程</option>
              {courses.map((course) => (
                <option key={course.id} value={course.id}>{course.code} {course.title}</option>
              ))}
            </select>
          </label>
          <button type="button" className="secondary" onClick={() => void load()}>刷新</button>
        </div>
      </header>

      <section className="adm-ledger" aria-label="成绩概览">
        <div className="adm-ledger-item">
          <span className="adm-ledger-label">选课学生</span>
          <div className="adm-ledger-figure"><strong>{students.length}</strong><span>已统计成绩</span></div>
        </div>
        <div className="adm-ledger-item">
          <span className="adm-ledger-label">课程满分</span>
          <div className="adm-ledger-figure"><strong>{gradebook?.courseMax ?? "—"}</strong><span>当前课程</span></div>
        </div>
        <div className="adm-ledger-item">
          <span className="adm-ledger-label">平均最终分</span>
          <div className="adm-ledger-figure"><strong>{averageFinal}</strong><span>按最终总分计算</span></div>
        </div>
        <div className="adm-ledger-item">
          <span className="adm-ledger-label">有调分记录</span>
          <div className="adm-ledger-figure"><strong>{adjustedStudents}</strong><span>名学生</span></div>
        </div>
      </section>

      {error && <div className="error">{error}</div>}
      {notice && <div className="success">{notice}</div>}
      {loading && <div className="adm-empty">正在加载成绩…</div>}
      {!loading && !gradebook && <div className="adm-empty">请选择课程查看成绩册。</div>}

      {gradebook && (
        <div className="grade-layout">
          <div className="grade-main">
            <section className="adm-surface">
              <div className="adm-surface-head">
                <div>
                  <h2>成绩册 · {gradebook.courseCode}</h2>
                  <span className="adm-surface-kicker">{gradebook.courseTitle} · {students.length} 名学生</span>
                </div>
                <span className="adm-subtle">最终总分 = 自动总分 + 调整累计，并限制在 [0, {gradebook.courseMax}]</span>
              </div>
              {students.length === 0 ? (
                <div className="adm-empty">该课程没有学生。</div>
              ) : (
                <table className="grade-table">
                  <thead>
                    <tr>
                      <th>#</th>
                      <th>学生</th>
                      <th>自动总分</th>
                      <th>调整累计</th>
                      <th>最终总分</th>
                      <th>尝试</th>
                      <th>明细</th>
                    </tr>
                  </thead>
                  <tbody>
                    {students.map((student, index) => {
                      const expanded = expandedStudentId === student.studentId;
                      return (
                        <Fragment key={student.studentId}>
                          <tr className={student.studentId === studentId ? "is-selected" : ""}>
                            <td className="adm-row-no">{String(index + 1).padStart(2, "0")}</td>
                            <td>
                              <strong className="adm-cell-title">{student.displayName}</strong>
                              <span className="adm-mono grade-username">{student.username}</span>
                            </td>
                            <td className="adm-mono">{student.autoTotal}</td>
                            <td className="adm-mono">
                              {student.adjustmentTotal === 0
                                ? "—"
                                : student.adjustmentTotal > 0
                                  ? `+${student.adjustmentTotal}`
                                  : student.adjustmentTotal}
                            </td>
                            <td>
                              <strong className="grade-final">{student.finalTotal}</strong>
                              <span className="grade-max">/ {student.courseMax}</span>
                            </td>
                            <td className="adm-mono">{student.attempts}</td>
                            <td>
                              <button
                                type="button"
                                className="grade-detail-toggle"
                                aria-expanded={expanded}
                                onClick={() => setExpandedStudentId(expanded ? "" : student.studentId)}
                              >
                                {expanded ? "收起明细" : "题目与调分历史"}
                              </button>
                            </td>
                          </tr>
                          {expanded && (
                            <tr className="grade-detail-row">
                              <td colSpan={7}>
                                <div className="grade-detail-body">
                                  <div className="grade-detail-title">题目得分</div>
                                  <table>
                                    <thead><tr><th>题目</th><th>实验</th><th>best</th><th>max</th><th>尝试</th></tr></thead>
                                    <tbody>
                                      {student.items.map((item) => (
                                        <tr key={item.assignmentQuestionId}>
                                          <td>{item.questionTitle}</td>
                                          <td>{item.assignmentTitle}</td>
                                          <td>{item.bestScore ?? "—"}</td>
                                          <td>{item.maxScore}</td>
                                          <td>{item.attempts}</td>
                                        </tr>
                                      ))}
                                    </tbody>
                                  </table>
                                  <div className="grade-detail-title">调分历史</div>
                                  {student.adjustments.length === 0 ? (
                                    <div className="adm-subtle">暂无调分记录。</div>
                                  ) : (
                                    <table>
                                      <thead><tr><th>时间</th><th>delta</th><th>自动总分</th><th>调整累计</th><th>最终</th><th>理由</th><th>操作者</th></tr></thead>
                                      <tbody>
                                        {student.adjustments.map((item) => (
                                          <tr key={item.id}>
                                            <td>{formatTime(item.createdAt)}</td>
                                            <td>{item.delta > 0 ? `+${item.delta}` : item.delta}</td>
                                            <td>{item.autoTotal}</td>
                                            <td>{item.adjustmentTotal}</td>
                                            <td>{item.finalTotal}</td>
                                            <td>{item.reason}</td>
                                            <td>{item.actorName ?? "—"}</td>
                                          </tr>
                                        ))}
                                      </tbody>
                                    </table>
                                  )}
                                </div>
                              </td>
                            </tr>
                          )}
                        </Fragment>
                      );
                    })}
                  </tbody>
                </table>
              )}
            </section>
          </div>

          <aside className="grade-side">
            <section className="adm-surface">
              <div className="adm-surface-head">
                <div>
                  <h2>人工调分</h2>
                  <span className="adm-surface-kicker">ADJUSTMENT</span>
                </div>
              </div>
              <div className="adm-surface-body grade-form">
                <label className="exp-field">
                  <span>学生</span>
                  <select value={studentId} onChange={(event) => setStudentId(event.target.value)} disabled={students.length === 0}>
                    {students.map((student) => (
                      <option key={student.studentId} value={student.studentId}>{student.displayName}（{student.username}）</option>
                    ))}
                  </select>
                </label>
                {selectedStudent && (
                  <div className="grade-selected">
                    <div>
                      <strong>{selectedStudent.displayName}</strong>
                      <span>当前最终总分</span>
                    </div>
                    <div className="grade-selected-score">
                      <strong>{selectedStudent.finalTotal}</strong>
                      <span>/ {selectedStudent.courseMax}</span>
                    </div>
                  </div>
                )}
                <label className="exp-field">
                  <span>调分值 delta</span>
                  <input type="number" value={delta} onChange={(event) => setDelta(event.target.value)} placeholder="例如 +5 或 -10" />
                </label>
                <label className="exp-field">
                  <span>调分理由</span>
                  <input value={reason} onChange={(event) => setReason(event.target.value)} placeholder="调分理由（必填）" />
                </label>
                <button type="button" disabled={busy || !studentId} onClick={() => void submitAdjustment()}>
                  {busy ? "提交中…" : "新增调分"}
                </button>
                <p className="adm-subtle grade-form-note">
                  调分记录课程总分级 delta，不修改既有 run / test_results / best；最终总分限制在 [0, courseMax]。
                </p>
              </div>
            </section>
          </aside>
        </div>
      )}
    </div>
  );
}

type ExportJob = {
  id: string;
  type: string;
  format: string;
  status: string;
  fileName: string | null;
  rowCount: number;
  error: string | null;
  createdAt: string | null;
  startedAt: string | null;
  finishedAt: string | null;
  expiresAt: string | null;
  downloadAvailable: boolean;
};

const EXPORT_TYPE_TEXT: Record<string, string> = {
  gradebook: "成绩单",
  question: "单题成绩",
  submissions: "提交明细",
  cases: "用例结果",
};

const EXPORT_STATUS_TEXT: Record<string, string> = {
  queued: "排队中",
  processing: "生成中",
  done: "完成",
  failed: "失败",
};

export function ExportsPanel({ courses }: { courses: Course[] }) {
  const [courseId, setCourseId] = useState("");
  const [type, setType] = useState("gradebook");
  const [format, setFormat] = useState("xlsx");
  const [questionId, setQuestionId] = useState("");
  const [studentId, setStudentId] = useState("");
  const [gradebook, setGradebook] = useState<Gradebook | null>(null);
  const [jobs, setJobs] = useState<ExportJob[]>([]);
  const [activeId, setActiveId] = useState("");
  const [pollKey, setPollKey] = useState(0);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");

  useEffect(() => {
    if (!courseId && courses.length > 0) setCourseId(courses[0].id);
  }, [courseId, courses]);

  useEffect(() => {
    if (!courseId) {
      setGradebook(null);
      return;
    }
    let cancelled = false;
    (async () => {
      try {
        const data = await apiJson<Gradebook>(`/teacher/courses/${courseId}/gradebook`);
        if (cancelled) return;
        setGradebook(data);
        setQuestionId("");
        setStudentId("");
      } catch (e) {
        if (!cancelled) setError(e instanceof Error ? e.message : String(e));
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [courseId]);

  useEffect(() => {
    if (!activeId) return;
    let cancelled = false;
    let timer: number | undefined;
    const tick = async () => {
      try {
        const job = await apiJson<ExportJob>(`/exports/${activeId}`);
        if (cancelled) return;
        setJobs((prev) => [job, ...prev.filter((item) => item.id !== job.id)]);
        if (job.status === "queued" || job.status === "processing") {
          timer = window.setTimeout(() => void tick(), 1500);
        }
      } catch (e) {
        if (!cancelled) setError(e instanceof Error ? e.message : String(e));
      }
    };
    void tick();
    return () => {
      cancelled = true;
      if (timer) window.clearTimeout(timer);
    };
  }, [activeId, pollKey]);

  const create = async () => {
    if (!courseId) {
      setError("请选择课程");
      return;
    }
    if (type === "question" && !questionId) {
      setError("单题成绩导出必须选择题目");
      return;
    }
    setBusy(true);
    setError("");
    setNotice("");
    try {
      const payload: Record<string, string> = { courseId, type, format };
      if (questionId && type !== "gradebook") payload.assignmentQuestionId = questionId;
      if (studentId) payload.studentId = studentId;
      const job = await apiJson<ExportJob>("/exports", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
      setJobs((prev) => [job, ...prev.filter((item) => item.id !== job.id)]);
      setActiveId(job.id);
      setPollKey((value) => value + 1);
      setNotice("导出任务已创建，正在后台生成");
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  };

  const retry = async (job: ExportJob) => {
    setError("");
    setNotice("");
    try {
      const newJob = await apiJson<ExportJob>(`/exports/${job.id}/retry`, { method: "POST" });
      setJobs((prev) => [newJob, ...prev.filter((item) => item.id !== newJob.id)]);
      setActiveId(newJob.id);
      setPollKey((value) => value + 1);
      setNotice("导出任务已重新排队");
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    }
  };

  const download = async (job: ExportJob) => {
    setError("");
    try {
      const response = await authFetch(`/exports/${job.id}/download`);
      if (!response.ok) {
        let detail = String(response.status);
        try {
          const body = await response.json();
          detail = body.detail ?? detail;
        } catch {
          // ignore
        }
        throw new Error(String(detail));
      }
      const blob = await response.blob();
      const url = URL.createObjectURL(blob);
      const link = document.createElement("a");
      link.href = url;
      link.download = job.fileName ?? "export";
      document.body.appendChild(link);
      link.click();
      link.remove();
      URL.revokeObjectURL(url);
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    }
  };

  const showQuestionFilter = type === "question" || type === "submissions" || type === "cases";

  return (
    <div className="card">
      <div className="row space">
        <div>
          <h3 style={{ margin: 0 }}>导出</h3>
          <div className="muted">异步生成四类教学数据；XLSX/CSV；不导出源码或快照；下载链接 24 小时内有效。</div>
        </div>
      </div>
      <div className="form-grid" style={{ marginTop: 12 }}>
        <label className="field">
          课程
          <select value={courseId} onChange={(event) => setCourseId(event.target.value)}>
            <option value="">请选择课程</option>
            {courses.map((course) => (
              <option key={course.id} value={course.id}>{course.code} {course.title}</option>
            ))}
          </select>
        </label>
        <label className="field">
          类型
          <select value={type} onChange={(event) => setType(event.target.value)}>
            <option value="gradebook">成绩单</option>
            <option value="question">单题成绩</option>
            <option value="submissions">提交明细</option>
            <option value="cases">用例结果</option>
          </select>
        </label>
        <label className="field">
          格式
          <select value={format} onChange={(event) => setFormat(event.target.value)}>
            <option value="xlsx">XLSX</option>
            <option value="csv">CSV</option>
            <option value="both">XLSX + CSV（ZIP）</option>
          </select>
        </label>
        {showQuestionFilter && (
          <label className="field">
            题目
            <select value={questionId} onChange={(event) => setQuestionId(event.target.value)}>
              <option value="">{type === "question" ? "请选择题目" : "全部题目"}</option>
              {(gradebook?.questions ?? []).map((item) => (
                <option key={item.assignmentQuestionId} value={item.assignmentQuestionId}>
                  {item.assignmentTitle} / {item.questionTitle}
                </option>
              ))}
            </select>
          </label>
        )}
        <label className="field">
          学生
          <select value={studentId} onChange={(event) => setStudentId(event.target.value)}>
            <option value="">全部学生</option>
            {(gradebook?.students ?? []).map((student) => (
              <option key={student.studentId} value={student.studentId}>{student.displayName}（{student.username}）</option>
            ))}
          </select>
        </label>
        <div className="field field-action">
          <button disabled={busy || !courseId} onClick={() => void create()}>创建导出</button>
        </div>
      </div>
      {error && <div className="error" style={{ marginTop: 12 }}>{error}</div>}
      {notice && <div className="success" style={{ marginTop: 12 }}>{notice}</div>}
      {jobs.length > 0 && (
        <table style={{ marginTop: 16 }}>
          <thead>
            <tr><th>类型</th><th>格式</th><th>状态</th><th>行数</th><th>过期时间</th><th>操作</th></tr>
          </thead>
          <tbody>
            {jobs.map((job) => (
              <tr key={job.id}>
                <td>{EXPORT_TYPE_TEXT[job.type] ?? job.type}</td>
                <td>{job.format}</td>
                <td>{EXPORT_STATUS_TEXT[job.status] ?? job.status}</td>
                <td>{job.rowCount}</td>
                <td>{formatTime(job.expiresAt)}</td>
                <td>
                  {job.status === "done" && job.downloadAvailable && (
                    <button onClick={() => void download(job)}>下载</button>
                  )}
                  {job.status === "failed" && (
                    <>
                      <span className="muted" title={job.error ?? ""}>{job.error ?? "失败"}</span>
                      <button style={{ marginLeft: 6 }} onClick={() => void retry(job)}>重试</button>
                    </>
                  )}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </div>
  );
}
