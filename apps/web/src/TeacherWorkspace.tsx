import { Fragment, useEffect, useState } from "react";

import { apiJson, authFetch } from "./api";
import { Dialog, SearchInput } from "./ConsoleUI";
import { AppealsPanel, ExportsPanel, GradesPanel } from "./TeacherGovernance";

type Course = {
  id: string;
  code: string;
  title: string;
  status: string;
};

export type BankVersion = {
  id: string;
  version: number;
  title: string;
  maxScore: number;
  status: string;
  gdbRequired: boolean;
  envProfile: string;
  rubricVersion: string;
  contentHash: string;
  goldenStatus: string;
  publishedAt: string | null;
};

export type BankQuestion = {
  id: string;
  slug: string;
  title: string;
  status: string;
  category: { id?: string; code: string; name: string; parentId?: string | null } | null;
  tags?: { id: string; code: string; name: string }[];
  versions: BankVersion[];
};

export type QuestionCategory = {
  id: string;
  code: string;
  name: string;
  parentId: string | null;
  sortOrder: number;
  questionCount?: number;
};

export type QuestionTag = {
  id: string;
  code: string;
  name: string;
  questionCount?: number;
};

type ImportPreviewPackage = {
  package: string;
  action: "create" | "replace_draft" | "exists" | "conflict" | "error" | string;
  question?: string;
  version?: number;
  title?: string;
  maxScore?: number;
  category?: string;
  categoryName?: string;
  tags?: string[];
  sampleCount?: number;
  validationCount?: number;
  status?: string;
  questionId?: string | null;
  questionVersionId?: string | null;
  message?: string;
  error?: string;
};

type ImportPreview = {
  valid: boolean;
  packages: ImportPreviewPackage[];
  summary: {
    total: number;
    create: number;
    replaceDraft: number;
    exists: number;
    conflict: number;
    error: number;
  };
};

type CaseContent = {
  testId: string;
  kind: string;
  inputKey: string | null;
  expectedKey: string | null;
  inputContent: string | null;
  expectedContent: string | null;
  readOnly: boolean;
};

type VersionDiffField = {
  field: string;
  before: unknown;
  after: unknown;
  changed: boolean;
};

type VersionDiffCaseChange = {
  testId: string;
  changes: { field: string; before: unknown; after: unknown }[];
  contentDiffs: { file: string; diff: string }[];
};

type VersionDiff = {
  questionId: string;
  slug: string;
  fromVersion: number;
  toVersion: number;
  changed: boolean;
  fields: VersionDiffField[];
  readme: { changed: boolean; diff: string };
  cases: {
    added: Record<string, unknown>[];
    removed: Record<string, unknown>[];
    changed: VersionDiffCaseChange[];
    unchanged: number;
  };
};

type PublishPreviewTarget = {
  assignmentId: string;
  assignmentTitle: string;
  assignmentQuestionId: string;
  currentAssignmentQuestionVersionId: string;
  currentQuestionVersionId: string;
  currentQuestionVersion: number;
  maxScore: number;
  totalSubmissions: number;
  studentCount: number;
  activeSessions: number;
};

type PublishPreview = {
  questionId: string;
  slug: string;
  title: string;
  versionId: string;
  version: number;
  status: string;
  maxScore: number;
  contentHash: string;
  goldenPassed: boolean;
  goldenScore: number | null;
  targets: PublishPreviewTarget[];
  totalAssignments: number;
  totalSubmissions: number;
  totalStudents: number;
  totalActiveSessions: number;
  willAutoRegrade: boolean;
};

const DIFF_FIELD_LABELS: Record<string, string> = {
  title: "标题",
  maxScore: "满分",
  envProfile: "环境档案",
  gdbRequired: "需要 gdb",
  partialCredit: "部分分",
  rubricVersion: "rubric 版本",
  rubric: "rubric",
  kind: "类型",
  points: "分值",
  layer: "层级",
  validator: "validator",
  config: "config",
  inputKey: "input 路径",
  expectedKey: "expected 路径",
  timeoutMs: "超时(ms)",
  dependencies: "依赖",
};

function formatDiffValue(value: unknown): string {
  if (value === null || value === undefined) return "—";
  if (typeof value === "string") return value;
  if (typeof value === "boolean") return value ? "true" : "false";
  return JSON.stringify(value, null, 2);
}

const IMPORT_ACTION_LABELS: Record<string, string> = {
  create: "新建草稿",
  replace_draft: "覆盖草稿",
  exists: "已存在",
  conflict: "冲突",
  error: "校验失败",
};

type BankCase = {
  id: string;
  testId: string;
  kind: string;
  points: number;
  layer: string;
  validator: string;
  config: Record<string, unknown>;
  inputKey: string | null;
  expectedKey: string | null;
  timeoutMs: number;
  dependencies: string[];
};

type BankVersionDetail = {
  id: string;
  questionId: string;
  title: string;
  version: number;
  status: string;
  maxScore: number;
  gdbRequired: boolean;
  envProfile: string;
  rubric: Record<string, unknown>;
  rubricVersion: string;
  contentHash: string;
  goldenResult: {
    status?: string;
    score?: number | null;
    maxScore?: number;
    errorKind?: string | null;
    tests?: { test_id?: string; testId?: string; status?: string; points?: number; max_points?: number; message?: string }[];
  } | null;
  goldenAt: string | null;
  publishedAt: string | null;
  readme: string | null;
  cases: BankCase[];
};

type EnvProfile = {
  id: string;
  code: string;
  version: number;
  name: string;
  status: string;
};

type CaseForm = {
  testId: string;
  kind: string;
  points: number;
  layer: string;
  validator: string;
  input: string;
  expected: string;
  timeoutMs: number;
  dependencies: string;
  configText: string;
  inputContent: string;
  expectedContent: string;
};

export type TeacherQuestion = {
  assignmentQuestionId: string;
  ordinal: number;
  status: string;
  title: string;
  questionVersionId: string;
  assignmentQuestionVersionId: string;
  assignmentQuestionVersionStatus: string;
  version: number;
  maxScore: number;
  gdbRequired: boolean;
};

export type TeacherAssignment = {
  id: string;
  courseId: string;
  title: string;
  status: string;
  opensAt: string | null;
  dueAt: string | null;
  scheduleVersion: number;
  questions: TeacherQuestion[];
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

export type TeacherSubmission = {
  submissionId: string;
  username: string;
  displayName: string;
  attemptNo: number;
  assignmentId: string;
  assignmentQuestionId: string;
  createdAt: string;
  run: Run | null;
};

type RegradeRun = {
  runId: string;
  submissionId: string;
  username: string | null;
  displayName: string | null;
  attemptNo: number | null;
  status: string;
  score: number | null;
  maxScore: number;
  errorKind: string | null;
};

type RegradeBatch = {
  id: string;
  trigger: string;
  status: string;
  totalSubmissions: number;
  completed: number;
  failed: number;
  active: number;
  totalRuns?: number;
  retryCount?: number;
  runs: RegradeRun[];
};

type RegradePreview = {
  assignmentId: string;
  assignmentTitle: string;
  assignmentQuestionId: string;
  questionTitle: string;
  questionVersionId: string;
  questionVersion: number;
  maxScore: number;
  totalSubmissions: number;
  studentCount: number;
  scoredSubmissions: number;
  unscoredSubmissions: number;
  activeRuns: number;
  averageScore: number | null;
  scoreDistribution: { score: number | null; count: number }[];
  students: {
    username: string;
    displayName: string;
    submissionCount: number;
    latestScore: number | null;
    latestStatus: string | null;
  }[];
};

const TERMINAL_BATCH_STATES = new Set(["done", "failed", "partial_failed"]);

function pad(value: number): string {
  return String(value).padStart(2, "0");
}

function toLocalInput(value: string | null): string {
  if (!value) return "";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return "";
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())}T${pad(date.getHours())}:${pad(date.getMinutes())}`;
}

function fromLocalInput(value: string): string | null {
  if (!value) return null;
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return null;
  return date.toISOString();
}

async function responseError(response: Response): Promise<string> {
  let detail = `${response.status}`;
  try {
    const body = await response.json();
    detail = body.detail ?? detail;
  } catch {
    // ignore
  }
  return String(detail);
}

function RegradeBatchView({ batchId }: { batchId: string }) {
  const [batch, setBatch] = useState<RegradeBatch | null>(null);
  const [error, setError] = useState("");
  const [retryBusy, setRetryBusy] = useState(false);
  const [pollKey, setPollKey] = useState(0);
  useEffect(() => {
    let cancelled = false;
    let timer: number | undefined;
    const load = async () => {
      try {
        const data = await apiJson<RegradeBatch>(`/teacher/regrade-batches/${batchId}`);
        if (cancelled) return;
        setBatch(data);
        setError("");
        if (!TERMINAL_BATCH_STATES.has(data.status)) {
          timer = window.setTimeout(() => void load(), 2000);
        }
      } catch (e) {
        if (!cancelled) setError(e instanceof Error ? e.message : String(e));
      }
    };
    void load();
    return () => {
      cancelled = true;
      if (timer) window.clearTimeout(timer);
    };
  }, [batchId, pollKey]);
  const retry = async () => {
    setRetryBusy(true);
    setError("");
    try {
      const data = await apiJson<RegradeBatch>(`/teacher/regrade-batches/${batchId}/retry`, { method: "POST" });
      setBatch(data);
      setPollKey((value) => value + 1);
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setRetryBusy(false);
    }
  };
  if (error) return <div className="error">重判批次查询失败：{error}</div>;
  if (!batch) return <div className="muted">正在查询重判批次…</div>;
  return (
    <div style={{ marginTop: 10, padding: 10, background: "#f8fafc", borderRadius: 8 }}>
      <div className="row space">
        <span>
          重判批次 <code>{batch.id.slice(0, 8)}</code> · {batch.trigger} · <strong>{batch.status}</strong>
        </span>
        <div className="row">
          <span className="muted">
            {batch.completed}/{batch.totalSubmissions} 完成 · {batch.failed} 失败
            {batch.retryCount ? ` · 已重试 ${batch.retryCount} 次` : ""}
          </span>
          {(batch.status === "failed" || batch.status === "partial_failed") && (
            <button disabled={retryBusy} onClick={() => void retry()}>重试失败项</button>
          )}
        </div>
      </div>
      {batch.runs.length > 0 && (
        <table style={{ marginTop: 8 }}>
          <thead><tr><th>学生</th><th>尝试</th><th>状态</th><th>分数</th></tr></thead>
          <tbody>
            {batch.runs.map((run) => (
              <tr key={run.runId}>
                <td>{run.displayName ?? run.username ?? run.submissionId.slice(0, 8)}</td>
                <td>{run.attemptNo ?? "—"}</td>
                <td>{run.status}{run.errorKind ? ` (${run.errorKind})` : ""}</td>
                <td>{run.score ?? "—"} / {run.maxScore}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </div>
  );
}

export function AssignmentCard({
  assignment,
  questionBank,
  onRefresh,
}: {
  assignment: TeacherAssignment;
  questionBank: BankQuestion[];
  onRefresh: () => Promise<void>;
}) {
  const [opens, setOpens] = useState(toLocalInput(assignment.opensAt));
  const [due, setDue] = useState(toLocalInput(assignment.dueAt));
  const [maxDrafts, setMaxDrafts] = useState<Record<string, string>>({});
  const [versionDrafts, setVersionDrafts] = useState<Record<string, string>>({});
  const [addVersionId, setAddVersionId] = useState("");
  const [addMaxScore, setAddMaxScore] = useState("");
  const [batchId, setBatchId] = useState("");
  const [regradePreview, setRegradePreview] = useState<{ question: TeacherQuestion; preview: RegradePreview } | null>(null);
  const [previewLoading, setPreviewLoading] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");

  useEffect(() => {
    setOpens(toLocalInput(assignment.opensAt));
    setDue(toLocalInput(assignment.dueAt));
    setMaxDrafts(Object.fromEntries(assignment.questions.map((q) => [q.assignmentQuestionId, String(q.maxScore)])));
    setVersionDrafts(Object.fromEntries(assignment.questions.map((q) => [q.assignmentQuestionId, q.questionVersionId])));
  }, [assignment]);

  const activeQuestionIds = new Set<string>();
  for (const question of assignment.questions) {
    const bank = questionBank.find((item) => item.versions.some((version) => version.id === question.questionVersionId));
    if (bank) activeQuestionIds.add(bank.id);
  }
  const addOptions = questionBank
    .filter((question) => !activeQuestionIds.has(question.id))
    .flatMap((question) =>
      question.versions.map((version) => ({
        id: version.id,
        label: `${question.title} — v${version.version} (${question.slug})`,
      })),
    );
  const selectedAddVersion = addOptions.some((option) => option.id === addVersionId)
    ? addVersionId
    : (addOptions[0]?.id ?? "");

  const runAction = async (action: string, task: () => Promise<string | null>) => {
    setBusy(true);
    setError("");
    setNotice("");
    try {
      const message = await task();
      await onRefresh();
      if (message) setNotice(message);
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
    }
    return action;
  };

  const saveSchedule = () =>
    runAction("schedule", async () => {
      await apiJson(`/teacher/assignments/${assignment.id}/schedule`, {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ opensAt: fromLocalInput(opens), dueAt: fromLocalInput(due) }),
      });
      return "日程已保存";
    });

  const updateQuestion = (question: TeacherQuestion) =>
    runAction("question", async () => {
      const maxText = maxDrafts[question.assignmentQuestionId] ?? String(question.maxScore);
      const maxScore = Number(maxText);
      if (!Number.isInteger(maxScore) || maxScore < 1 || maxScore > 100000) {
        throw new Error("maxScore 必须是 1–100000 的整数");
      }
      const versionId = versionDrafts[question.assignmentQuestionId] ?? question.questionVersionId;
      const body: Record<string, unknown> = {};
      if (versionId !== question.questionVersionId) body.questionVersionId = versionId;
      if (maxScore !== question.maxScore) body.maxScore = maxScore;
      if (Object.keys(body).length === 0) {
        throw new Error("没有修改");
      }
      const result = await apiJson<{ regradeBatchId: string | null; regradeStatus: string }>(
        `/teacher/assignments/${assignment.id}/questions/${question.assignmentQuestionId}`,
        {
          method: "PUT",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(body),
        },
      );
      if (result.regradeBatchId) {
        setBatchId(result.regradeBatchId);
        return "修改已保存，自动重判批次已创建";
      }
      return "草稿修改已保存（未生成重判批次）";
    });

  const rerunQuestion = async (question: TeacherQuestion) => {
    setPreviewLoading(true);
    setError("");
    setNotice("");
    try {
      const preview = await apiJson<RegradePreview>(
        `/teacher/assignments/${assignment.id}/questions/${question.assignmentQuestionId}/regrades/preview`,
      );
      setRegradePreview({ question, preview });
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setPreviewLoading(false);
    }
  };

  const confirmRerunQuestion = () => {
    const target = regradePreview;
    if (!target) return;
    setRegradePreview(null);
    void runAction("rerun", async () => {
      const result = await apiJson<{ regradeBatchId: string; totalSubmissions: number }>(
        `/teacher/assignments/${assignment.id}/questions/${target.question.assignmentQuestionId}/regrades`,
        {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ reason: "manual question rerun" }),
        },
      );
      setBatchId(result.regradeBatchId);
      return `已创建本题重判批次（共 ${result.totalSubmissions} 条提交）`;
    });
  };

  const archiveQuestion = (question: TeacherQuestion) =>
    runAction("archive", async () => {
      if (!window.confirm(`确认从实验中移除「${question.title}」？历史提交和运行记录会保留。`)) {
        return null;
      }
      await apiJson(`/teacher/assignments/${assignment.id}/questions/${question.assignmentQuestionId}`, {
        method: "DELETE",
      });
      return "题目已归档移除";
    });

  const addQuestion = () =>
    runAction("add", async () => {
      if (!selectedAddVersion) throw new Error("题库中没有可添加的题目版本");
      const body: Record<string, unknown> = { questionVersionId: selectedAddVersion };
      if (addMaxScore.trim()) {
        const maxScore = Number(addMaxScore);
        if (!Number.isInteger(maxScore) || maxScore < 1 || maxScore > 100000) {
          throw new Error("maxScore 必须是 1–100000 的整数");
        }
        body.maxScore = maxScore;
      }
      await apiJson(`/teacher/assignments/${assignment.id}/questions`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body),
      });
      setAddMaxScore("");
      return "题目已加入实验";
    });

  const publish = () =>
    runAction("publish", async () => {
      await apiJson(`/teacher/assignments/${assignment.id}/publish`, { method: "POST" });
      return "实验已发布";
    });

  const copyAssignment = () =>
    runAction("copy", async () => {
      const created = await apiJson<{ id: string; title: string }>(
        `/teacher/assignments/${assignment.id}/copy`,
        {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({}),
        },
      );
      return `已复制为草稿「${created.title}」`;
    });

  const statusLabel = assignment.status === "draft" ? "草稿" : "已发布";

  return (
    <div className="adm-editor-page">
      <header className="adm-editor-head">
        <div>
          <div className="adm-kicker"><span>实验编排</span><span>EXPERIMENT EDITOR</span></div>
          <h1 className="adm-editor-title">{assignment.title}</h1>
          <p className="adm-editor-sub">
            <span className={`exp-status exp-status-${assignment.status}`}>{statusLabel}</span>
            <span>日程版本 {assignment.scheduleVersion}</span>
            <span>{assignment.questions.length} 道题目</span>
            <span className="adm-mono">{assignment.id.slice(0, 8)}</span>
          </p>
        </div>
        <div className="adm-editor-actions">
          <button
            type="button"
            className="secondary"
            disabled={busy}
            title="复制题目、满分和日程为新的草稿实验"
            onClick={() => void copyAssignment()}
          >
            复制为草稿
          </button>
          {assignment.status === "draft" && (
            <button disabled={busy || assignment.questions.length === 0} onClick={() => void publish()}>
              发布实验
            </button>
          )}
        </div>
      </header>

      {error && <div className="error">{error}</div>}
      {notice && <div className="success">{notice}</div>}

      <div className="adm-editor-layout">
        <div className="adm-editor-main">
          <section className="adm-surface">
            <div className="adm-surface-head">
              <div>
                <h2>实验题目</h2>
                <span className="adm-surface-kicker">QUESTIONS · {assignment.questions.length}</span>
              </div>
              <span className="adm-subtle">
                {assignment.status === "published" ? "修改版本或满分后保存，将自动创建重判批次" : "草稿修改实时保存，不生成重判批次"}
              </span>
            </div>
            {assignment.questions.length === 0 ? (
              <div className="adm-empty">还没有题目。请从右侧题库添加题目。</div>
            ) : (
              <div className="exp-question-list">
                {assignment.questions.map((question, index) => {
                  const bank = questionBank.find((item) => item.versions.some((version) => version.id === question.questionVersionId));
                  const versions = bank?.versions ?? [];
                  return (
                    <article className="exp-question-card" key={question.assignmentQuestionId}>
                      <div className="exp-question-head">
                        <span className="exp-question-no">{String(index + 1).padStart(2, "0")}</span>
                        <div className="exp-question-info">
                          <strong className="exp-question-title">{question.title}</strong>
                          <div className="exp-question-meta">
                            <span>题包 v{question.version}</span>
                            <span className={`exp-pill exp-pill-${question.assignmentQuestionVersionStatus}`}>
                              AQV {question.assignmentQuestionVersionStatus}
                            </span>
                            <span className="adm-mono">{question.assignmentQuestionId.slice(0, 8)}</span>
                          </div>
                        </div>
                        <button
                          type="button"
                          className="adm-btn-danger-text exp-remove"
                          disabled={busy}
                          onClick={() => void archiveQuestion(question)}
                        >
                          移除题目
                        </button>
                      </div>
                      <div className="exp-question-fields">
                        <label className="exp-field">
                          <span>题目版本</span>
                          <select
                            value={versionDrafts[question.assignmentQuestionId] ?? question.questionVersionId}
                            onChange={(event) =>
                              setVersionDrafts((prev) => ({ ...prev, [question.assignmentQuestionId]: event.target.value }))
                            }
                            disabled={versions.length === 0}
                          >
                            {versions.map((version) => (
                              <option key={version.id} value={version.id}>v{version.version}（{version.status}）</option>
                            ))}
                          </select>
                        </label>
                        <label className="exp-field exp-field-score">
                          <span>实验题满分</span>
                          <input
                            type="number"
                            min={1}
                            max={100000}
                            value={maxDrafts[question.assignmentQuestionId] ?? String(question.maxScore)}
                            onChange={(event) =>
                              setMaxDrafts((prev) => ({ ...prev, [question.assignmentQuestionId]: event.target.value }))
                            }
                          />
                        </label>
                        <div className="exp-question-actions">
                          <button disabled={busy} onClick={() => void updateQuestion(question)}>
                            {assignment.status === "published" ? "保存并重判" : "保存草稿修改"}
                          </button>
                          <button
                            className="secondary"
                            disabled={busy || previewLoading}
                            title="对本题当前版本的全部已接受提交重新判分（先预览影响范围）"
                            onClick={() => void rerunQuestion(question)}
                          >
                            {previewLoading ? "加载预览…" : "重跑本题"}
                          </button>
                        </div>
                      </div>
                    </article>
                  );
                })}
              </div>
            )}
          </section>

          {regradePreview && (
            <Dialog
              open={Boolean(regradePreview)}
              title="重判影响预览"
              onClose={() => setRegradePreview(null)}
              width={640}
              footer={
                <>
                  <button type="button" className="secondary" onClick={() => setRegradePreview(null)}>
                    取消
                  </button>
                  <button type="button" disabled={busy} onClick={confirmRerunQuestion}>
                    {busy ? "提交中…" : "确认重跑"}
                  </button>
                </>
              }
            >
              <div className="regrade-preview">
                <div className="regrade-preview-title">
                  {regradePreview.question.title}
                  <span className="adm-subtle"> · 题包 v{regradePreview.preview.questionVersion}</span>
                </div>
                <div className="regrade-preview-stats">
                  <div>
                    <span>影响提交</span>
                    <strong>{regradePreview.preview.totalSubmissions}</strong>
                  </div>
                  <div>
                    <span>涉及学生</span>
                    <strong>{regradePreview.preview.studentCount}</strong>
                  </div>
                  <div>
                    <span>已出分</span>
                    <strong>{regradePreview.preview.scoredSubmissions}</strong>
                  </div>
                  <div>
                    <span>未出分</span>
                    <strong>{regradePreview.preview.unscoredSubmissions}</strong>
                  </div>
                  <div>
                    <span>平均分</span>
                    <strong>
                      {regradePreview.preview.averageScore ?? "—"}
                      {regradePreview.preview.averageScore !== null ? ` / ${regradePreview.preview.maxScore}` : ""}
                    </strong>
                  </div>
                </div>
                <div className="regrade-preview-section-title">当前分数分布</div>
                {regradePreview.preview.scoreDistribution.length === 0 ? (
                  <div className="adm-subtle">暂无已接受提交，重跑不会创建判分任务。</div>
                ) : (
                  <div className="regrade-preview-dist">
                    {regradePreview.preview.scoreDistribution.map((item, index) => {
                      const maxCount = Math.max(
                        1,
                        ...regradePreview.preview.scoreDistribution.map((row) => row.count),
                      );
                      return (
                        <div className="regrade-preview-distrow" key={`${item.score ?? "none"}-${index}`}>
                          <span className="regrade-preview-score">
                            {item.score === null ? "未评分" : `${item.score} / ${regradePreview.preview.maxScore}`}
                          </span>
                          <div className="regrade-preview-bar">
                            <i style={{ width: `${Math.max(4, (item.count / maxCount) * 100)}%` }} />
                          </div>
                          <span className="regrade-preview-count">{item.count} 条</span>
                        </div>
                      );
                    })}
                  </div>
                )}
                {regradePreview.preview.activeRuns > 0 && (
                  <div className="regrade-preview-warn">
                    本题当前还有 {regradePreview.preview.activeRuns} 个排队/运行中的判分任务，重跑会在其后加入新任务。
                  </div>
                )}
                <p className="adm-subtle regrade-preview-note">
                  确认后会为每条已接受提交创建新的判分 run；只有新 run 成功后才会替换当前成绩，失败时保留旧成绩并可重试。
                </p>
              </div>
            </Dialog>
          )}

          {batchId && (
            <section className="adm-surface">
              <div className="adm-surface-head">
                <div>
                  <h2>重判批次</h2>
                  <span className="adm-surface-kicker">REGRADE BATCH</span>
                </div>
              </div>
              <div className="adm-surface-body">
                <RegradeBatchView batchId={batchId} />
              </div>
            </section>
          )}
        </div>

        <aside className="adm-editor-side">
          <section className="adm-surface">
            <div className="adm-surface-head">
              <div>
                <h2>日程安排</h2>
                <span className="adm-surface-kicker">SCHEDULE</span>
              </div>
            </div>
            <div className="adm-surface-body exp-side-form">
              <label className="exp-field">
                <span>开放时间</span>
                <input type="datetime-local" value={opens} onChange={(event) => setOpens(event.target.value)} />
              </label>
              <label className="exp-field">
                <span>截止时间</span>
                <input type="datetime-local" value={due} onChange={(event) => setDue(event.target.value)} />
              </label>
              <button type="button" className="secondary" disabled={busy} onClick={() => void saveSchedule()}>
                保存日程
              </button>
            </div>
          </section>

          <section className="adm-surface">
            <div className="adm-surface-head">
              <div>
                <h2>从题库添加题目</h2>
                <span className="adm-surface-kicker">ADD FROM BANK</span>
              </div>
            </div>
            <div className="adm-surface-body exp-side-form">
              {addOptions.length > 0 ? (
                <>
                  <label className="exp-field">
                    <span>题目版本</span>
                    <select value={selectedAddVersion} onChange={(event) => setAddVersionId(event.target.value)}>
                      {addOptions.map((option) => (
                        <option key={option.id} value={option.id}>{option.label}</option>
                      ))}
                    </select>
                  </label>
                  <label className="exp-field">
                    <span>覆盖满分（留空用题库默认）</span>
                    <input type="number" min={1} max={100000} value={addMaxScore} onChange={(event) => setAddMaxScore(event.target.value)} />
                  </label>
                  <button type="button" disabled={busy || !selectedAddVersion} onClick={() => void addQuestion()}>
                    加入实验
                  </button>
                </>
              ) : (
                <p className="adm-subtle exp-side-note">题库中没有其他可添加的题目版本。</p>
              )}
            </div>
          </section>

          {assignment.status === "draft" && (
            <section className="adm-surface exp-publish-card">
              <div className="adm-surface-body">
                <span className="adm-surface-kicker">PUBLISH</span>
                <h2>发布实验</h2>
                <p className="adm-subtle">
                  {assignment.questions.length === 0
                    ? "请先添加至少一道题目后再发布。"
                    : "发布后学生端可见该实验，并允许进入工作台与提交。"}
                </p>
                <button type="button" disabled={busy || assignment.questions.length === 0} onClick={() => void publish()}>
                  发布实验
                </button>
              </div>
            </section>
          )}
        </aside>
      </div>
    </div>
  );
}

export function QuestionMetaEditor({
  question,
  categories,
  tags,
  onRefresh,
}: {
  question: BankQuestion;
  categories: QuestionCategory[];
  tags: QuestionTag[];
  onRefresh: () => Promise<void>;
}) {
  const [categoryId, setCategoryId] = useState(question.category?.id ?? "");
  const [selectedTags, setSelectedTags] = useState<string[]>((question.tags ?? []).map((tag) => tag.code));
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [open, setOpen] = useState(false);

  useEffect(() => {
    setCategoryId(question.category?.id ?? "");
    setSelectedTags((question.tags ?? []).map((tag) => tag.code));
  }, [question]);

  const save = async () => {
    setBusy(true);
    setError("");
    setNotice("");
    try {
      await apiJson(`/teacher/questions/${question.id}`, {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ categoryId: categoryId || null, tags: selectedTags }),
      });
      await onRefresh();
      setNotice("分类与标签已保存");
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="qedit-meta-editor">
      <button type="button" className="secondary adm-btn-small" onClick={() => setOpen((value) => !value)}>
        {open ? "收起分类 / 标签" : "分类 / 标签"}
      </button>
      {open && (
        <div className="qedit-meta-panel">
          <div className="qedit-meta-panel-head">
            <strong>分类与标签</strong>
            <span className="adm-subtle">目录用于单元归类，题目可同时拥有多个标签</span>
          </div>
          <div className="qedit-meta-grid">
            <label className="exp-field">
              <span>目录</span>
              <select value={categoryId} onChange={(event) => setCategoryId(event.target.value)}>
                <option value="">未分类</option>
                {categories.map((category) => (
                  <option key={category.id} value={category.id}>{category.name}</option>
                ))}
              </select>
            </label>
            <div className="qedit-meta-tags">
              <span className="qedit-meta-label">标签</span>
              <div className="qedit-meta-taglist">
                {tags.length === 0 && <span className="adm-subtle">暂无标签（由管理员在题目列表页维护）</span>}
                {tags.map((tag) => {
                  const checked = selectedTags.includes(tag.code);
                  return (
                    <label key={tag.id} className={`qedit-tag-option${checked ? " checked" : ""}`}>
                      <input
                        type="checkbox"
                        checked={checked}
                        onChange={(event) =>
                          setSelectedTags((previous) =>
                            event.target.checked
                              ? [...previous, tag.code]
                              : previous.filter((code) => code !== tag.code),
                          )
                        }
                      />
                      #{tag.name}
                    </label>
                  );
                })}
              </div>
            </div>
          </div>
          <div className="qedit-meta-actions">
            <button type="button" disabled={busy} onClick={() => void save()}>{busy ? "保存中…" : "保存分类 / 标签"}</button>
            {error && <span className="error">{error}</span>}
            {notice && <span className="success">{notice}</span>}
          </div>
        </div>
      )}
    </div>
  );
}

export function QuestionBankPanel({
  questions,
  onRefresh,
  hideImport = false,
  importOnly = false,
  hideHeader = false,
}: {
  questions: BankQuestion[];
  onRefresh: () => Promise<void>;
  hideImport?: boolean;
  importOnly?: boolean;
  hideHeader?: boolean;
}) {
  const [file, setFile] = useState<File | null>(null);
  const [busy, setBusy] = useState(false);
  const [replaceDraft, setReplaceDraft] = useState(false);
  const [importPreview, setImportPreview] = useState<ImportPreview | null>(null);
  const [previewBusy, setPreviewBusy] = useState(false);
  const [caseSaving, setCaseSaving] = useState(false);
  const [versionBusy, setVersionBusy] = useState("");
  const [caseDetail, setCaseDetail] = useState<(BankVersionDetail & { questionId: string }) | null>(null);
  const [envProfiles, setEnvProfiles] = useState<EnvProfile[]>([]);
  const [categories, setCategories] = useState<QuestionCategory[]>([]);
  const [allTags, setAllTags] = useState<QuestionTag[]>([]);
  const [rubricText, setRubricText] = useState("{}");
  const [draftSaving, setDraftSaving] = useState(false);
  const [caseForm, setCaseForm] = useState<CaseForm | null>(null);
  const [caseEditTarget, setCaseEditTarget] = useState<string | null>(null);
  const [caseContent, setCaseContent] = useState<{
    testId: string;
    inputContent: string | null;
    expectedContent: string | null;
  } | null>(null);
  const [caseViewer, setCaseViewer] = useState<CaseContent | null>(null);
  const [caseViewerLoading, setCaseViewerLoading] = useState(false);
  const [diffState, setDiffState] = useState<{
    question: BankQuestion;
    fromVersion: number;
    toVersion: number;
    data: VersionDiff | null;
    loading: boolean;
    error: string;
  } | null>(null);
  const [publishPreview, setPublishPreview] = useState<{
    question: BankQuestion;
    version: BankVersion;
    preview: PublishPreview | null;
    apply: boolean;
    loading: boolean;
    error: string;
  } | null>(null);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");

  useEffect(() => {
    void apiJson<EnvProfile[]>("/env-profiles")
      .then(setEnvProfiles)
      .catch(() => undefined);
    void apiJson<QuestionCategory[]>("/question-categories")
      .then(setCategories)
      .catch(() => undefined);
    void apiJson<QuestionTag[]>("/question-tags")
      .then(setAllTags)
      .catch(() => undefined);
  }, []);

  const applyDetail = (detail: BankVersionDetail, questionId: string) => {
    setCaseDetail({ ...detail, questionId });
    setRubricText(JSON.stringify(detail.rubric ?? {}, null, 2));
    setCaseForm(null);
    setCaseEditTarget(null);
    setCaseContent(null);
  };

  const patchDetail = (patch: Partial<BankVersionDetail>) => {
    setCaseDetail((previous) => (previous ? { ...previous, ...patch } : previous));
  };

  const previewImport = async () => {
    if (!file) {
      setError("请选择题目包 zip 文件");
      return;
    }
    setPreviewBusy(true);
    setError("");
    setNotice("");
    setImportPreview(null);
    try {
      const form = new FormData();
      form.append("file", file);
      form.append("replaceDraft", replaceDraft ? "true" : "false");
      const response = await authFetch("/questions/import/preview", { method: "POST", body: form });
      if (!response.ok) throw new Error(await responseError(response));
      const body = (await response.json()) as ImportPreview;
      setImportPreview(body);
      if (body.valid) {
        setNotice(
          `预览完成：共 ${body.summary.total} 个题包，新建 ${body.summary.create}，覆盖草稿 ${body.summary.replaceDraft}，已存在 ${body.summary.exists}；确认后可导入`,
        );
      } else {
        setError(
          `预览发现问题：冲突 ${body.summary.conflict}，校验失败 ${body.summary.error}，请先处理后再导入`,
        );
      }
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setPreviewBusy(false);
    }
  };

  const importQuestions = async () => {
    if (!file) {
      setError("请选择题目包 zip 文件");
      return;
    }
    if (importPreview && !importPreview.valid) {
      setError("预览存在问题，请先处理后再导入");
      return;
    }
    setBusy(true);
    setError("");
    setNotice("");
    try {
      const form = new FormData();
      form.append("file", file);
      form.append("publish", "false");
      form.append("replaceDraft", replaceDraft ? "true" : "false");
      const response = await authFetch("/questions/import", { method: "POST", body: form });
      if (!response.ok) throw new Error(await responseError(response));
      const body = (await response.json()) as {
        imported: { question: string; version: number; title: string; created: boolean; replaced?: boolean; status?: string }[];
      };
      const summary = body.imported
        .map((item) => `${item.question} v${item.version}${item.replaced ? "（覆盖草稿）" : item.created ? "（新建）" : "（已存在）"}${item.status ? ` ${item.status}` : ""}`)
        .join("，");
      setNotice(`导入完成：${summary}`);
      setFile(null);
      setImportPreview(null);
      await onRefresh();
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  };

  const changeVersionStatus = async (
    questionId: string,
    version: number,
    action: "publish" | "archive",
    applyToPublishedAssignments = true,
  ) => {
    setVersionBusy(`${questionId}:${version}`);
    setError("");
    setNotice("");
    try {
      const response = await apiJson<{
        appliedAssignments?: { assignmentId: string; regradeBatchId: string | null; totalSubmissions?: number }[];
      }>(`/teacher/questions/${questionId}/versions/${version}/${action}`, {
        method: "POST",
        ...(action === "publish"
          ? {
              headers: { "Content-Type": "application/json" },
              body: JSON.stringify({ applyToPublishedAssignments }),
            }
          : {}),
      });
      const applied = response?.appliedAssignments ?? [];
      if (action === "publish") {
        setNotice(
          applied.length > 0
            ? `v${version} 已发布，并已应用到 ${applied.length} 个已发布实验，自动重判批次已创建（共 ${applied.reduce((sum, item) => sum + (item.totalSubmissions ?? 0), 0)} 条提交）`
            : applyToPublishedAssignments
              ? `v${version} 已发布`
              : `v${version} 已发布（未应用到已发布实验）`,
        );
      } else {
        setNotice(`v${version} 已归档`);
      }
      await onRefresh();
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setVersionBusy("");
    }
  };

  const openPublishPreview = async (question: BankQuestion, version: BankVersion) => {
    setPublishPreview({
      question,
      version,
      preview: null,
      apply: true,
      loading: true,
      error: "",
    });
    try {
      const preview = await apiJson<PublishPreview>(
        `/teacher/questions/${question.id}/versions/${version.version}/publish-preview`,
      );
      setPublishPreview((previous) =>
        previous && previous.question.id === question.id && previous.version.version === version.version
          ? { ...previous, preview, apply: true, loading: false, error: "" }
          : previous,
      );
    } catch (e) {
      setPublishPreview((previous) =>
        previous && previous.question.id === question.id && previous.version.version === version.version
          ? { ...previous, loading: false, error: e instanceof Error ? e.message : String(e) }
          : previous,
      );
    }
  };

  const confirmPublishVersion = () => {
    const target = publishPreview;
    if (!target || !target.preview) return;
    setPublishPreview(null);
    void changeVersionStatus(
      target.question.id,
      target.version.version,
      "publish",
      target.apply,
    );
  };

  const loadCases = async (questionId: string, version: number) => {
    setVersionBusy(`${questionId}:${version}`);
    setError("");
    setNotice("");
    try {
      const detail = await apiJson<BankVersionDetail>(`/teacher/questions/${questionId}/versions/${version}`);
      applyDetail(detail, questionId);
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setVersionBusy("");
    }
  };

  const editVersion = async (questionId: string, version: number, status: string) => {
    if (status !== "published") {
      await loadCases(questionId, version);
      return;
    }
    setVersionBusy(`${questionId}:${version}`);
    setError("");
    setNotice("");
    try {
      const detail = await apiJson<BankVersionDetail>(`/teacher/questions/${questionId}/versions`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ sourceVersion: version }),
      });
      applyDetail(detail, questionId);
      setNotice(
        `已基于 v${version} 创建草稿 v${detail.version}；修改题面或用例后请重新校验、运行 golden-run 再发布（发布后会自动应用到已发布实验并重判全部提交）`,
      );
      await onRefresh();
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setVersionBusy("");
    }
  };

  const createVersion = async (questionId: string) => {
    setVersionBusy(`new:${questionId}`);
    setError("");
    setNotice("");
    try {
      const detail = await apiJson<BankVersionDetail>(`/teacher/questions/${questionId}/versions`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: "{}",
      });
      applyDetail(detail, questionId);
      setNotice(`已创建草稿 v${detail.version}，可修改题面、用例和 rubric 后执行校验与 golden-run`);
      await onRefresh();
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setVersionBusy("");
    }
  };

  const validateVersion = async () => {
    if (!caseDetail) return;
    setVersionBusy(`${caseDetail.questionId}:${caseDetail.version}:validate`);
    setError("");
    setNotice("");
    try {
      const response = await apiJson<{ valid: boolean; maxScore: number; sampleCount: number; validationCount: number }>(
        `/teacher/questions/${caseDetail.questionId}/versions/${caseDetail.version}/validate`,
        { method: "POST" },
      );
      setNotice(`v${caseDetail.version} 校验通过：${response.sampleCount} 个样例、${response.validationCount} 个验证用例，满分 ${response.maxScore}`);
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setVersionBusy("");
    }
  };

  const runGolden = async () => {
    if (!caseDetail) return;
    setVersionBusy(`${caseDetail.questionId}:${caseDetail.version}:golden`);
    setError("");
    setNotice("");
    try {
      const response = await apiJson<{
        goldenPassed: boolean;
        result: { score: number | null; maxScore: number; status: string; errorKind?: string | null };
      }>(`/teacher/questions/${caseDetail.questionId}/versions/${caseDetail.version}/golden-run`, { method: "POST" });
      setNotice(
        response.goldenPassed
          ? `v${caseDetail.version} 参考解 golden-run 满分通过（${response.result.score}/${response.result.maxScore}）`
          : `v${caseDetail.version} golden-run 未通过：${response.result.errorKind ?? response.result.status}（${response.result.score ?? "-"}/${response.result.maxScore}）`,
      );
      const detail = await apiJson<BankVersionDetail>(
        `/teacher/questions/${caseDetail.questionId}/versions/${caseDetail.version}`,
      );
      applyDetail(detail, caseDetail.questionId);
      await onRefresh();
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setVersionBusy("");
    }
  };

  const deleteVersion = async (questionId: string, version: number) => {
    if (!window.confirm(`删除 v${version}？被实验引用的版本会被拒绝删除。`)) return;
    setVersionBusy(`${questionId}:${version}`);
    setError("");
    setNotice("");
    try {
      await apiJson(`/teacher/questions/${questionId}/versions/${version}`, { method: "DELETE" });
      setNotice(`v${version} 已删除`);
      if (caseDetail?.questionId === questionId && caseDetail.version === version) {
        setCaseDetail(null);
        setCaseForm(null);
        setCaseEditTarget(null);
      }
      await onRefresh();
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setVersionBusy("");
    }
  };

  const saveDraft = async () => {
    if (!caseDetail) return;
    let rubric: Record<string, unknown>;
    try {
      rubric = JSON.parse(rubricText) as Record<string, unknown>;
      if (!rubric || Array.isArray(rubric) || typeof rubric !== "object") throw new Error("rubric 必须是 JSON 对象");
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
      return;
    }
    setDraftSaving(true);
    setError("");
    setNotice("");
    try {
      const detail = await apiJson<BankVersionDetail>(
        `/teacher/questions/${caseDetail.questionId}/versions/${caseDetail.version}`,
        {
          method: "PUT",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            title: caseDetail.title,
            maxScore: caseDetail.maxScore,
            gdbRequired: caseDetail.gdbRequired,
            envProfile: caseDetail.envProfile,
            rubricVersion: caseDetail.rubricVersion,
            rubric,
            readme: caseDetail.readme ?? "",
          }),
        },
      );
      applyDetail(detail, caseDetail.questionId);
      setNotice(`v${detail.version} 草稿已保存；请重新校验/golden-run 后发布`);
      await onRefresh();
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setDraftSaving(false);
    }
  };

  const emptyCaseForm = (): CaseForm => ({
    testId: "",
    kind: "validation",
    points: 0,
    layer: "L0",
    validator: "stdout",
    input: "",
    expected: "",
    timeoutMs: 5000,
    dependencies: "",
    configText: "{}",
    inputContent: "",
    expectedContent: "",
  });

  const openNewCase = () => {
    setCaseEditTarget(null);
    setCaseForm(emptyCaseForm());
  };

  const openEditCase = async (item: BankCase) => {
    if (!caseDetail) return;
    const questionId = caseDetail.questionId;
    const version = caseDetail.version;
    setCaseEditTarget(item.testId);
    setCaseContent(null);
    setCaseForm({
      testId: item.testId,
      kind: item.kind,
      points: item.points,
      layer: item.layer,
      validator: item.validator,
      input: item.inputKey ?? "",
      expected: item.expectedKey ?? "",
      timeoutMs: item.timeoutMs,
      dependencies: (item.dependencies ?? []).join(", "),
      configText: JSON.stringify(item.config ?? {}, null, 2),
      inputContent: "",
      expectedContent: "",
    });
    try {
      const content = await apiJson<CaseContent>(
        `/teacher/questions/${questionId}/versions/${version}/cases/${encodeURIComponent(item.testId)}/content`,
      );
      setCaseContent({
        testId: item.testId,
        inputContent: content.inputContent,
        expectedContent: content.expectedContent,
      });
      setCaseForm((previous) =>
        previous && previous.testId === item.testId
          ? {
              ...previous,
              inputContent: content.inputContent ?? "",
              expectedContent: content.expectedContent ?? "",
            }
          : previous,
      );
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    }
  };

  const openCaseViewer = async (item: BankCase) => {
    if (!caseDetail) return;
    setCaseViewerLoading(true);
    setError("");
    try {
      const content = await apiJson<CaseContent>(
        `/teacher/questions/${caseDetail.questionId}/versions/${caseDetail.version}/cases/${encodeURIComponent(item.testId)}/content`,
      );
      setCaseViewer(content);
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setCaseViewerLoading(false);
    }
  };

  const loadVersionDiff = async (question: BankQuestion, fromVersion: number, toVersion: number) => {
    setDiffState({
      question,
      fromVersion,
      toVersion,
      data: null,
      loading: true,
      error: "",
    });
    try {
      const data = await apiJson<VersionDiff>(
        `/teacher/questions/${question.id}/version-diff?fromVersion=${fromVersion}&toVersion=${toVersion}`,
      );
      setDiffState((previous) =>
        previous && previous.question.id === question.id
          ? { ...previous, data, loading: false, error: "" }
          : previous,
      );
    } catch (e) {
      setDiffState((previous) =>
        previous && previous.question.id === question.id
          ? { ...previous, loading: false, error: e instanceof Error ? e.message : String(e) }
          : previous,
      );
    }
  };

  const openVersionDiff = (question: BankQuestion) => {
    const sorted = [...question.versions].sort((a, b) => a.version - b.version);
    if (sorted.length < 2) return;
    void loadVersionDiff(question, sorted[0].version, sorted[sorted.length - 1].version);
  };

  const saveCase = async () => {
    if (!caseDetail || !caseForm) return;
    let config: Record<string, unknown>;
    try {
      config = JSON.parse(caseForm.configText || "{}") as Record<string, unknown>;
      if (!config || Array.isArray(config) || typeof config !== "object") throw new Error("config 必须是 JSON 对象");
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
      return;
    }
    setCaseSaving(true);
    setError("");
    setNotice("");
    try {
      const payload: Record<string, unknown> = {
        testId: caseForm.testId,
        kind: caseForm.kind,
        points: Number(caseForm.points),
        layer: caseForm.layer,
        validator: caseForm.validator,
        timeoutMs: Number(caseForm.timeoutMs),
        dependencies: caseForm.dependencies.split(",").map((item) => item.trim()).filter(Boolean),
        config,
      };
      if (caseForm.input.trim()) payload.input = caseForm.input.trim();
      if (caseForm.expected.trim()) payload.expected = caseForm.expected.trim();
      const existingHasInput =
        Boolean(caseEditTarget) &&
        caseContent?.testId === caseEditTarget &&
        caseContent.inputContent !== null;
      const existingHasExpected =
        Boolean(caseEditTarget) &&
        caseContent?.testId === caseEditTarget &&
        caseContent.expectedContent !== null;
      if (caseForm.inputContent !== "" || existingHasInput) payload.inputContent = caseForm.inputContent;
      if (caseForm.expectedContent !== "" || existingHasExpected) payload.expectedContent = caseForm.expectedContent;
      const detail = await apiJson<BankVersionDetail>(
        caseEditTarget
          ? `/teacher/questions/${caseDetail.questionId}/versions/${caseDetail.version}/cases/${encodeURIComponent(caseEditTarget)}`
          : `/teacher/questions/${caseDetail.questionId}/versions/${caseDetail.version}/cases`,
        {
          method: caseEditTarget ? "PUT" : "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(payload),
        },
      );
      applyDetail(detail, caseDetail.questionId);
      setCaseContent(null);
      setNotice(caseEditTarget ? `用例 ${caseForm.testId} 已更新` : `用例 ${caseForm.testId} 已创建`);
      await onRefresh();
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setCaseSaving(false);
    }
  };

  const deleteCase = async (testId: string) => {
    if (!caseDetail) return;
    if (!window.confirm(`删除用例 ${testId}？`)) return;
    setCaseSaving(true);
    setError("");
    setNotice("");
    try {
      const detail = await apiJson<BankVersionDetail>(
        `/teacher/questions/${caseDetail.questionId}/versions/${caseDetail.version}/cases/${encodeURIComponent(testId)}`,
        { method: "DELETE" },
      );
      applyDetail(detail, caseDetail.questionId);
      setNotice(`用例 ${testId} 已删除`);
      await onRefresh();
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setCaseSaving(false);
    }
  };

  const saveCasePoints = async () => {
    if (!caseDetail) return;
    setCaseSaving(true);
    setError("");
    setNotice("");
    try {
      const cases = caseDetail.cases
        .filter((item) => item.kind === "validation")
        .map((item) => ({ testId: item.testId, points: item.points }));
      const detail = await apiJson<BankVersionDetail>(
        `/teacher/questions/${caseDetail.questionId}/versions/${caseDetail.version}/cases`,
        {
          method: "PATCH",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ cases }),
        },
      );
      applyDetail(detail, caseDetail.questionId);
      setNotice(`v${detail.version} 用例分值已保存，content hash 已更新`);
      await onRefresh();
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setCaseSaving(false);
    }
  };

  const setCasePoints = (testId: string, points: number) => {
    if (!caseDetail) return;
    setCaseDetail({
      ...caseDetail,
      cases: caseDetail.cases.map((item) => (item.testId === testId ? { ...item, points: Number.isFinite(points) ? points : 0 } : item)),
    });
  };

  const caseTotal =
    caseDetail?.cases
      .filter((item) => item.kind === "validation")
      .reduce((sum, item) => sum + item.points, 0) ?? 0;

  const importCard = (
    <section className="adm-surface import-surface">
      <div className="adm-surface-head">
        <div>
          <h2>导入题目包</h2>
          <span className="adm-surface-kicker">IMPORT ZIP PACKAGE</span>
        </div>
        <span className="adm-subtle">已发布版本只读；导入只创建草稿</span>
      </div>
      <div className="import-body">
        <p className="adm-subtle import-desc">
          上传 zip 题目包。zip 需在顶层包含题目目录（例如 <code>os-sched/question.yaml</code>），
          或直接把 <code>question.yaml</code> 放在 zip 根目录。
        </p>
        <div className="import-controls">
          <label className="import-file-field">
            <span>题目包 zip</span>
            <input
              type="file"
              accept=".zip,application/zip"
              onChange={(event) => {
                setFile(event.target.files?.[0] ?? null);
                setImportPreview(null);
                setError("");
                setNotice("");
              }}
            />
          </label>
          <label className="import-check" title="仅允许覆盖同 id/version 的草稿版本；已发布版本不可覆盖">
            <input
              type="checkbox"
              checked={replaceDraft}
              onChange={(event) => {
                setReplaceDraft(event.target.checked);
                setImportPreview(null);
              }}
            />
            覆盖同版本草稿
          </label>
          <button type="button" className="secondary" disabled={busy || previewBusy || !file} onClick={() => void previewImport()}>
            {previewBusy ? "预览中…" : "预览导入"}
          </button>
          <button
            type="button"
            disabled={busy || previewBusy || !file || !importPreview || !importPreview.valid}
            onClick={() => void importQuestions()}
          >
            {busy ? "导入中…" : "确认导入"}
          </button>
        </div>
        {importPreview && (
          <div className={`import-preview${importPreview.valid ? "" : " invalid"}`}>
            <div className="import-preview-summary">
              <strong>导入预览</strong>
              <span>共 {importPreview.summary.total} 个题包</span>
              <span className="import-preview-pill create">新建 {importPreview.summary.create}</span>
              <span className="import-preview-pill replace">覆盖草稿 {importPreview.summary.replaceDraft}</span>
              <span className="import-preview-pill exists">已存在 {importPreview.summary.exists}</span>
              {(importPreview.summary.conflict > 0 || importPreview.summary.error > 0) && (
                <span className="import-preview-pill bad">
                  问题 {importPreview.summary.conflict + importPreview.summary.error}
                </span>
              )}
              <span className={importPreview.valid ? "import-preview-ok" : "import-preview-bad"}>
                {importPreview.valid ? "校验通过，可确认导入" : "存在问题，请修正后再导入"}
              </span>
            </div>
            <div className="import-preview-list">
              {importPreview.packages.map((pkg, index) => (
                <div
                  key={`${pkg.package}-${pkg.question ?? index}`}
                  className={`import-preview-row import-preview-${pkg.action}`}
                >
                  <span className="import-preview-badge">{IMPORT_ACTION_LABELS[pkg.action] ?? pkg.action}</span>
                  <div className="import-preview-main">
                    <strong>{pkg.title ?? pkg.package}</strong>
                    <div className="adm-subtle">
                      {pkg.question
                        ? `${pkg.question} v${pkg.version} · 满分 ${pkg.maxScore} · ${pkg.categoryName ?? pkg.category ?? "未分类"} · 样例 ${pkg.sampleCount ?? 0} · 验证 ${pkg.validationCount ?? 0}`
                        : pkg.package}
                      {(pkg.tags ?? []).length > 0
                        ? ` · 标签 ${(pkg.tags ?? []).map((tag) => `#${tag}`).join(" ")}`
                        : ""}
                    </div>
                    {pkg.message && !pkg.error && <div className="import-preview-msg">{pkg.message}</div>}
                    {pkg.error && <div className="import-preview-error">{pkg.error}</div>}
                  </div>
                </div>
              ))}
            </div>
          </div>
        )}
        <p className="import-note">
          已发布版本只读；要修改题面或用例，请先新建草稿版本。草稿必须先通过校验，并运行 golden-run 取得参考解满分后才能发布。
        </p>
      </div>
    </section>
  );
  const banners = (
    <>
      {error && <div className="error" style={{ marginTop: 10 }}>{error}</div>}
      {notice && <div className="success" style={{ marginTop: 10 }}>{notice}</div>}
    </>
  );
  if (importOnly) {
    return (
      <>
        {banners}
        {importCard}
      </>
    );
  }

  return (
    <>
      {banners}
      {!hideImport && importCard}

      {questions.length === 0 && <div className="card muted">题库为空。</div>}
      {questions.map((question) => (
        <div className="qedit-question" key={question.id}>
          <div className="qedit-question-bar">
            {!hideHeader ? (
              <div className="qedit-question-summary">
                <h3>{question.title}</h3>
                <div className="qedit-question-meta">
                  <span className="adm-mono">{question.slug}</span>
                  <span>{question.category?.name ?? "未分类"}</span>
                  <span>
                    {question.status === "published" ? "已发布" : question.status === "draft" ? "草稿" : question.status === "archived" ? "已归档" : question.status}
                  </span>
                  {(question.tags ?? []).map((tag) => (
                    <span key={tag.id} className="qedit-minitag">#{tag.name}</span>
                  ))}
                </div>
              </div>
            ) : (
              <div className="qedit-question-summary" />
            )}
            <div className="qedit-question-tools">
              <span className="qedit-version-count"><strong>{question.versions.length}</strong> 个版本</span>
              <QuestionMetaEditor
                question={question}
                categories={categories}
                tags={allTags}
                onRefresh={onRefresh}
              />
              {question.versions.length >= 2 && (
                <button
                  type="button"
                  className="secondary adm-btn-small"
                  onClick={() => openVersionDiff(question)}
                >
                  版本对比
                </button>
              )}
              <button
                type="button"
                className="secondary adm-btn-small"
                disabled={versionBusy === `new:${question.id}`}
                onClick={() => void createVersion(question.id)}
              >
                {versionBusy === `new:${question.id}` ? "创建中…" : "新建草稿版本"}
              </button>
            </div>
          </div>

          <section className="adm-surface qedit-versions">
            <div className="adm-surface-head">
              <div>
                <h2>版本记录</h2>
                <span className="adm-surface-kicker">VERSIONS</span>
              </div>
              <span className="adm-subtle">已发布版本只读；点击编辑草稿或用例，在版本工作区执行校验与 golden-run</span>
            </div>
            <table>
              <thead>
                <tr>
                  <th>版本</th>
                  <th>状态</th>
                  <th>满分</th>
                  <th>环境</th>
                  <th>Golden</th>
                  <th>内容哈希</th>
                  <th>操作</th>
                </tr>
              </thead>
              <tbody>
                {question.versions.map((version) => {
                  const statusTone = version.status === "published" ? "success" : version.status === "draft" ? "warning" : "info";
                  const statusLabel =
                    version.status === "published"
                      ? "已发布"
                      : version.status === "draft"
                        ? "草稿"
                        : version.status === "archived"
                          ? "已归档"
                          : version.status;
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
                  const busyVersion = versionBusy === `${question.id}:${version.version}`;
                  const isActive =
                    caseDetail?.questionId === question.id && caseDetail.version === version.version;
                  return (
                    <tr key={version.id} className={isActive ? "is-active" : ""}>
                      <td><strong className="adm-mono">v{version.version}</strong></td>
                      <td><span className={`adm-tag adm-tag-${statusTone}`}>{statusLabel}</span></td>
                      <td className="adm-mono">{version.maxScore}</td>
                      <td className="adm-mono">{version.envProfile}</td>
                      <td>
                        <span className={`qedit-golden qedit-golden-${goldenTone}`}>{goldenLabel}</span>
                      </td>
                      <td className="adm-mono" title={version.contentHash}>{version.contentHash.slice(0, 12)}…</td>
                      <td>
                        <div className="qedit-version-actions">
                          {version.status === "draft" && (
                            <button
                              type="button"
                              className="adm-btn-small"
                              disabled={busyVersion || (version.goldenStatus ?? "not_run") !== "passed"}
                              title={(version.goldenStatus ?? "not_run") === "passed" ? "发布" : "先运行 golden-run 并取得满分"}
                              onClick={() => void openPublishPreview(question, version)}
                            >
                              发布
                            </button>
                          )}
                          {version.status === "published" && (
                            <button
                              type="button"
                              className="secondary adm-btn-small"
                              disabled={busyVersion}
                              onClick={() => void changeVersionStatus(question.id, version.version, "archive")}
                            >
                              归档
                            </button>
                          )}
                          <button
                            type="button"
                            className="secondary adm-btn-small"
                            disabled={busyVersion}
                            title={
                              version.status === "published"
                                ? "编辑已发布题目：自动基于该版本创建新草稿，发布后自动应用到已发布实验并重判"
                                : version.status === "draft"
                                  ? "编辑草稿版本的用例"
                                  : "已归档版本只读"
                            }
                            onClick={() => void editVersion(question.id, version.version, version.status)}
                          >
                            {busyVersion
                              ? "处理中…"
                              : version.status === "archived"
                                ? "查看用例"
                                : "编辑用例"}
                          </button>
                          <button
                            type="button"
                            className="adm-btn-danger-text adm-btn-small"
                            disabled={busyVersion}
                            onClick={() => void deleteVersion(question.id, version.version)}
                          >
                            删除
                          </button>
                        </div>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </section>

          {caseDetail && caseDetail.questionId === question.id && (
            <div className="qedit-workbench">
              <div className="qedit-workbench-head">
                <div>
                  <div className="adm-kicker"><span>版本工作区</span><span>VERSION WORKBENCH</span></div>
                  <h3>v{caseDetail.version} · {caseDetail.title}</h3>
                  <div className="qedit-workbench-meta">
                    <span className={`adm-tag adm-tag-${caseDetail.status === "draft" ? "warning" : "info"}`}>
                      {caseDetail.status === "draft" ? "草稿可编辑" : "只读"}
                    </span>
                    <span>满分 {caseDetail.maxScore}</span>
                    <span>gdb {caseDetail.gdbRequired ? "需要" : "可选"}</span>
                    <span>环境 <span className="adm-mono">{caseDetail.envProfile}</span></span>
                    <span className="qedit-workbench-golden">
                      Golden：{caseDetail.goldenResult?.status ?? "未运行"}
                      {caseDetail.goldenResult?.score != null
                        ? `（${caseDetail.goldenResult.score}/${caseDetail.goldenResult.maxScore ?? caseDetail.maxScore}）`
                        : ""}
                      {caseDetail.goldenResult?.errorKind ? ` · ${caseDetail.goldenResult.errorKind}` : ""}
                    </span>
                  </div>
                </div>
                <div className="qedit-workbench-actions">
                  {caseDetail.status === "draft" && (
                    <>
                      <button
                        type="button"
                        className="secondary adm-btn-small"
                        disabled={versionBusy.endsWith(":validate")}
                        onClick={() => void validateVersion()}
                      >
                        校验
                      </button>
                      <button
                        type="button"
                        className="secondary adm-btn-small"
                        disabled={versionBusy.endsWith(":golden")}
                        onClick={() => void runGolden()}
                      >
                        {versionBusy.endsWith(":golden") ? "golden-run 运行中…" : "golden-run"}
                      </button>
                    </>
                  )}
                </div>
              </div>

              {caseDetail.status === "draft" && (
                <section className="qedit-panel">
                  <div className="qedit-panel-head">
                    <div>
                      <h4>版本设置</h4>
                      <span>修改题面、满分、环境与 rubric 后保存</span>
                    </div>
                  </div>
                  <div className="qedit-form-grid">
                    <label className="exp-field qedit-field-wide">
                      <span>标题</span>
                      <input
                        value={caseDetail.title}
                        onChange={(event) => patchDetail({ title: event.target.value })}
                      />
                    </label>
                    <label className="exp-field">
                      <span>满分</span>
                      <input
                        type="number"
                        min={1}
                        value={caseDetail.maxScore}
                        onChange={(event) => patchDetail({ maxScore: Number(event.target.value) })}
                      />
                    </label>
                    <label className="exp-field">
                      <span>rubric 版本</span>
                      <input
                        value={caseDetail.rubricVersion}
                        onChange={(event) => patchDetail({ rubricVersion: event.target.value })}
                      />
                    </label>
                    <label className="exp-field">
                      <span>环境档案</span>
                      <select
                        value={caseDetail.envProfile}
                        onChange={(event) => patchDetail({ envProfile: event.target.value })}
                      >
                        {!envProfiles.some((profile) => profile.code === caseDetail.envProfile) && (
                          <option value={caseDetail.envProfile}>{caseDetail.envProfile}</option>
                        )}
                        {envProfiles.map((profile) => (
                          <option key={profile.id} value={profile.code}>
                            {profile.code}（v{profile.version}）
                          </option>
                        ))}
                      </select>
                    </label>
                    <label className="qedit-check">
                      <input
                        type="checkbox"
                        checked={caseDetail.gdbRequired}
                        onChange={(event) => patchDetail({ gdbRequired: event.target.checked })}
                      />
                      <span>需要 gdb</span>
                    </label>
                  </div>
                  <div className="qedit-text-grid">
                    <label className="exp-field">
                      <span>rubric JSON</span>
                      <textarea
                        rows={7}
                        value={rubricText}
                        onChange={(event) => setRubricText(event.target.value)}
                      />
                    </label>
                    <label className="exp-field">
                      <span>题面 public/README.md（可编辑）</span>
                      <textarea
                        rows={7}
                        value={caseDetail.readme ?? ""}
                        onChange={(event) => patchDetail({ readme: event.target.value })}
                      />
                    </label>
                  </div>
                  <div className="qedit-panel-actions">
                    <button type="button" disabled={draftSaving} onClick={() => void saveDraft()}>
                      {draftSaving ? "保存中…" : "保存版本设置"}
                    </button>
                    <span className="adm-subtle">
                      golden-run 使用题目包 private/reference 参考解生成快照并判分；修改版本或任何用例都会清空 golden 结果。
                    </span>
                  </div>
                  {error && <div className="error">{error}</div>}
                  {notice && <div className="success">{notice}</div>}
                  {caseDetail.goldenResult?.errorKind && (
                    <div className="error">
                      golden-run 错误：{caseDetail.goldenResult.errorKind}
                      {caseDetail.goldenResult.tests && caseDetail.goldenResult.tests.some((item) => item.status && item.status !== "pass") && (
                        <ul style={{ margin: "6px 0 0 18px" }}>
                          {caseDetail.goldenResult.tests
                            .filter((item) => item.status && item.status !== "pass")
                            .slice(0, 8)
                            .map((item, index) => (
                              <li key={`${item.test_id ?? item.testId ?? index}`}>
                                {(item.test_id ?? item.testId ?? "case")}: {item.status} {item.message ?? ""}
                              </li>
                            ))}
                        </ul>
                      )}
                    </div>
                  )}
                </section>
              )}

              <section className="qedit-panel">
                <div className="qedit-panel-head">
                  <div>
                    <h4>测试用例</h4>
                    <span>{caseDetail.cases.length} 个用例 · validation 合计 {caseTotal} / {caseDetail.maxScore}</span>
                  </div>
                  {caseDetail.status === "draft" && (
                    <div className="qedit-panel-actions-inline">
                      <button type="button" className="secondary adm-btn-small" onClick={openNewCase}>新增用例</button>
                      <button
                        type="button"
                        className="adm-btn-small"
                        disabled={caseSaving || caseTotal !== caseDetail.maxScore}
                        onClick={() => void saveCasePoints()}
                      >
                        {caseSaving ? "保存中…" : "保存用例分值"}
                      </button>
                    </div>
                  )}
                </div>
                <table>
                  <thead>
                    <tr>
                      <th>用例</th>
                      <th>类型</th>
                      <th>分值</th>
                      <th>层</th>
                      <th>validator</th>
                      <th>input</th>
                      <th>expected</th>
                      <th>依赖</th>
                      <th>操作</th>
                    </tr>
                  </thead>
                  <tbody>
                    {caseDetail.cases.map((item) => (
                      <tr key={item.id}>
                        <td><strong className="adm-mono">{item.testId}</strong></td>
                        <td><span className={`adm-tag adm-tag-${item.kind === "validation" ? "primary" : "info"}`}>{item.kind}</span></td>
                        <td>
                          {caseDetail.status === "draft" && item.kind === "validation" ? (
                            <input
                              type="number"
                              min={0}
                              className="qedit-points-input"
                              value={item.points}
                              onChange={(event) => setCasePoints(item.testId, Number(event.target.value))}
                            />
                          ) : (
                            item.points
                          )}
                        </td>
                        <td>{item.layer}</td>
                        <td>{item.validator}</td>
                        <td>{item.inputKey ?? "—"}</td>
                        <td>{item.expectedKey ?? "—"}</td>
                        <td>{(item.dependencies ?? []).join(", ") || "—"}</td>
                        <td>
                          {caseDetail.status === "draft" ? (
                            <div className="qedit-case-actions">
                              <button
                                type="button"
                                className="secondary adm-btn-small"
                                onClick={() => void openEditCase(item)}
                              >
                                编辑
                              </button>
                              <button
                                type="button"
                                className="adm-btn-danger-text adm-btn-small"
                                disabled={caseSaving}
                                onClick={() => void deleteCase(item.testId)}
                              >
                                删除
                              </button>
                            </div>
                          ) : (
                            <div className="qedit-case-actions">
                              <button
                                type="button"
                                className="secondary adm-btn-small"
                                disabled={caseViewerLoading}
                                onClick={() => void openCaseViewer(item)}
                              >
                                查看内容
                              </button>
                            </div>
                          )}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
                {caseDetail.status === "draft" && caseForm && (
                  <div className="qedit-case-form">
                    <div className="qedit-panel-head">
                      <div>
                        <h4>{caseEditTarget ? `编辑用例 ${caseEditTarget}` : "新增用例"}</h4>
                        <span>输入 / 期望文件可通过文件内容写入包内</span>
                      </div>
                    </div>
                    <div className="qedit-form-grid qedit-case-grid">
                      <label className="exp-field">
                        <span>testId</span>
                        <input
                          value={caseForm.testId}
                          disabled={!!caseEditTarget}
                          onChange={(event) => setCaseForm({ ...caseForm, testId: event.target.value })}
                        />
                      </label>
                      <label className="exp-field">
                        <span>类型</span>
                        <select value={caseForm.kind} onChange={(event) => setCaseForm({ ...caseForm, kind: event.target.value })}>
                          <option value="validation">validation</option>
                          <option value="sample">sample</option>
                        </select>
                      </label>
                      <label className="exp-field">
                        <span>分值</span>
                        <input
                          type="number"
                          min={0}
                          value={caseForm.points}
                          onChange={(event) => setCaseForm({ ...caseForm, points: Number(event.target.value) })}
                        />
                      </label>
                      <label className="exp-field">
                        <span>层</span>
                        <select value={caseForm.layer} onChange={(event) => setCaseForm({ ...caseForm, layer: event.target.value })}>
                          {["L0", "L1", "L2", "L3", "L4"].map((layer) => <option key={layer} value={layer}>{layer}</option>)}
                        </select>
                      </label>
                      <label className="exp-field">
                        <span>validator</span>
                        <select value={caseForm.validator} onChange={(event) => setCaseForm({ ...caseForm, validator: event.target.value })}>
                          {["stdout", "semantic", "invariant"].map((validator) => <option key={validator} value={validator}>{validator}</option>)}
                        </select>
                      </label>
                      <label className="exp-field">
                        <span>timeoutMs</span>
                        <input
                          type="number"
                          min={1}
                          value={caseForm.timeoutMs}
                          onChange={(event) => setCaseForm({ ...caseForm, timeoutMs: Number(event.target.value) })}
                        />
                      </label>
                      <label className="exp-field qedit-case-wide">
                        <span>input</span>
                        <input
                          value={caseForm.input}
                          placeholder="相对 public/ 或 private/"
                          onChange={(event) => setCaseForm({ ...caseForm, input: event.target.value })}
                        />
                      </label>
                      <label className="exp-field qedit-case-wide">
                        <span>expected</span>
                        <input
                          value={caseForm.expected}
                          onChange={(event) => setCaseForm({ ...caseForm, expected: event.target.value })}
                        />
                      </label>
                      <label className="exp-field qedit-case-wide">
                        <span>依赖 testId（逗号分隔）</span>
                        <input
                          value={caseForm.dependencies}
                          onChange={(event) => setCaseForm({ ...caseForm, dependencies: event.target.value })}
                        />
                      </label>
                    </div>
                    <div className="qedit-text-grid qedit-case-text-grid">
                      <label className="exp-field">
                        <span>config JSON</span>
                        <textarea
                          rows={5}
                          value={caseForm.configText}
                          onChange={(event) => setCaseForm({ ...caseForm, configText: event.target.value })}
                        />
                      </label>
                      <label className="exp-field">
                        <span>input 文件内容（可选）</span>
                        <textarea
                          rows={5}
                          value={caseForm.inputContent}
                          onChange={(event) => setCaseForm({ ...caseForm, inputContent: event.target.value })}
                        />
                      </label>
                      <label className="exp-field">
                        <span>expected 文件内容（可选）</span>
                        <textarea
                          rows={5}
                          value={caseForm.expectedContent}
                          onChange={(event) => setCaseForm({ ...caseForm, expectedContent: event.target.value })}
                        />
                      </label>
                    </div>
                    <div className="qedit-panel-actions">
                      <button type="button" disabled={caseSaving} onClick={() => void saveCase()}>
                        {caseSaving ? "保存中…" : "保存用例"}
                      </button>
                      <button
                        type="button"
                        className="secondary"
                        onClick={() => {
                          setCaseForm(null);
                          setCaseEditTarget(null);
                          setCaseContent(null);
                        }}
                      >
                        取消
                      </button>
                    </div>
                  </div>
                )}
              </section>

              <p className="qedit-note">
                新增 / 修改 / 删除用例会清空 golden 结果；输入 / 期望文件可通过上方文件内容写入包内，或通过覆盖草稿导入更新。
                已发布版本不可编辑，请新建草稿版本。
              </p>
            </div>
          )}
        </div>
      ))}

      {publishPreview && (
        <Dialog
          open={Boolean(publishPreview)}
          title={`发布确认 · v${publishPreview.version.version}`}
          onClose={() => setPublishPreview(null)}
          width={700}
          footer={
            <>
              <button type="button" className="secondary" onClick={() => setPublishPreview(null)}>
                取消
              </button>
              <button
                type="button"
                disabled={publishPreview.loading || !publishPreview.preview || !publishPreview.preview.goldenPassed}
                onClick={confirmPublishVersion}
              >
                确认发布
              </button>
            </>
          }
        >
          <div className="publish-preview">
            {publishPreview.loading && <div className="adm-subtle">正在分析发布影响…</div>}
            {publishPreview.error && <div className="error">{publishPreview.error}</div>}
            {publishPreview.preview && (
              <>
                <div className="publish-preview-head">
                  <strong>{publishPreview.preview.title}</strong>
                  <span className="adm-subtle">
                    {publishPreview.preview.slug} · v{publishPreview.preview.version} · 满分 {publishPreview.preview.maxScore}
                  </span>
                </div>
                <div className="publish-preview-status">
                  {publishPreview.preview.goldenPassed ? (
                    <span className="publish-preview-ok">
                      ✓ golden-run 通过（{publishPreview.preview.goldenScore ?? "—"} / {publishPreview.preview.maxScore}）
                    </span>
                  ) : (
                    <span className="publish-preview-warn">golden-run 未通过或内容已变化，需重新运行后发布</span>
                  )}
                </div>
                {publishPreview.preview.targets.length === 0 ? (
                  <div className="publish-preview-empty">
                    当前没有已发布实验引用该题的旧版本；本次发布只更新题库，不会触发自动重判。
                  </div>
                ) : (
                  <>
                    <div className="publish-preview-summary">
                      <div><span>影响实验</span><strong>{publishPreview.preview.totalAssignments}</strong></div>
                      <div><span>影响提交</span><strong>{publishPreview.preview.totalSubmissions}</strong></div>
                      <div><span>涉及学生</span><strong>{publishPreview.preview.totalStudents}</strong></div>
                      <div><span>活跃会话</span><strong>{publishPreview.preview.totalActiveSessions}</strong></div>
                    </div>
                    <div className="publish-preview-section-title">将受影响的已发布实验</div>
                    <div className="publish-preview-targets">
                      {publishPreview.preview.targets.map((target) => (
                        <div key={target.assignmentQuestionId} className="publish-preview-target">
                          <div>
                            <strong>{target.assignmentTitle}</strong>
                            <span className="adm-subtle">
                              v{target.currentQuestionVersion} → v{publishPreview.preview?.version} · 实验题满分 {target.maxScore}
                            </span>
                          </div>
                          <div className="publish-preview-target-meta">
                            <span>{target.totalSubmissions} 条提交</span>
                            <span>{target.studentCount} 名学生</span>
                            {target.activeSessions > 0 && <span>{target.activeSessions} 个活跃会话将被停止</span>}
                          </div>
                        </div>
                      ))}
                    </div>
                    <label className="publish-preview-option">
                      <input
                        type="checkbox"
                        checked={publishPreview.apply}
                        onChange={(event) =>
                          setPublishPreview((previous) =>
                            previous ? { ...previous, apply: event.target.checked } : previous,
                          )
                        }
                      />
                      <span>
                        同时应用到已发布实验并自动重判全部已接受提交
                        <small>
                          取消勾选后只发布新版本到题库，已发布实验保持当前题目版本，不会创建重判批次。
                        </small>
                      </span>
                    </label>
                  </>
                )}
                <p className="adm-subtle publish-preview-note">
                  发布后版本内容不可再修改；如需要后续调整，请从该版本创建新的草稿版本。
                </p>
              </>
            )}
          </div>
        </Dialog>
      )}

      {caseViewer && (
        <Dialog
          open={Boolean(caseViewer)}
          title={`用例内容 · ${caseViewer.testId}`}
          onClose={() => setCaseViewer(null)}
          width={760}
        >
          <div className="qedit-case-viewer">
            <div className="adm-subtle">
              {caseViewer.kind} · input: {caseViewer.inputKey ?? "—"} · expected: {caseViewer.expectedKey ?? "—"}
            </div>
            <div className="qdiff-section">
              <h4>input 文件内容</h4>
              <pre className="qdiff-pre">{caseViewer.inputContent ?? "（无 input 文件）"}</pre>
            </div>
            <div className="qdiff-section">
              <h4>expected 文件内容</h4>
              <pre className="qdiff-pre">{caseViewer.expectedContent ?? "（无 expected 文件）"}</pre>
            </div>
          </div>
        </Dialog>
      )}

      {diffState && (
        <Dialog
          open={Boolean(diffState)}
          title={`版本对比 · ${diffState.question.title}`}
          onClose={() => setDiffState(null)}
          width={860}
        >
          <div className="qdiff">
            <div className="qdiff-controls">
              <label>
                <span>从版本</span>
                <select
                  value={diffState.fromVersion}
                  onChange={(event) =>
                    setDiffState((previous) =>
                      previous ? { ...previous, fromVersion: Number(event.target.value) } : previous,
                    )
                  }
                >
                  {[...diffState.question.versions]
                    .sort((a, b) => a.version - b.version)
                    .map((version) => (
                      <option key={version.id} value={version.version}>
                        v{version.version}（{version.status}）
                      </option>
                    ))}
                </select>
              </label>
              <label>
                <span>到版本</span>
                <select
                  value={diffState.toVersion}
                  onChange={(event) =>
                    setDiffState((previous) =>
                      previous ? { ...previous, toVersion: Number(event.target.value) } : previous,
                    )
                  }
                >
                  {[...diffState.question.versions]
                    .sort((a, b) => a.version - b.version)
                    .map((version) => (
                      <option key={version.id} value={version.version}>
                        v{version.version}（{version.status}）
                      </option>
                    ))}
                </select>
              </label>
              <button
                type="button"
                disabled={diffState.loading}
                onClick={() => void loadVersionDiff(diffState.question, diffState.fromVersion, diffState.toVersion)}
              >
                {diffState.loading ? "对比中…" : "开始对比"}
              </button>
            </div>
            {diffState.error && <div className="error">{diffState.error}</div>}
            {diffState.loading && <div className="adm-subtle">正在计算版本差异…</div>}
            {diffState.data && !diffState.data.changed && (
              <div className="adm-subtle">v{diffState.fromVersion} 与 v{diffState.toVersion} 内容一致。</div>
            )}
            {diffState.data && diffState.data.changed && (
              <div className="qdiff-results">
                {diffState.data.fields.some((item) => item.changed) && (
                  <div className="qdiff-section">
                    <h4>基础信息</h4>
                    <table>
                      <thead>
                        <tr>
                          <th>字段</th>
                          <th>v{diffState.data.fromVersion}</th>
                          <th>v{diffState.data.toVersion}</th>
                        </tr>
                      </thead>
                      <tbody>
                        {diffState.data.fields
                          .filter((item) => item.changed)
                          .map((item) => (
                            <tr key={item.field}>
                              <td>{DIFF_FIELD_LABELS[item.field] ?? item.field}</td>
                              <td><pre className="qdiff-inline-pre">{formatDiffValue(item.before)}</pre></td>
                              <td><pre className="qdiff-inline-pre">{formatDiffValue(item.after)}</pre></td>
                            </tr>
                          ))}
                      </tbody>
                    </table>
                  </div>
                )}
                {diffState.data.readme.changed && (
                  <div className="qdiff-section">
                    <h4>题面 README.md</h4>
                    <pre className="qdiff-pre">{diffState.data.readme.diff || "（无文本差异）"}</pre>
                  </div>
                )}
                {(diffState.data.cases.added.length > 0 ||
                  diffState.data.cases.removed.length > 0 ||
                  diffState.data.cases.changed.length > 0) && (
                  <div className="qdiff-section">
                    <h4>测试用例</h4>
                    {diffState.data.cases.added.length > 0 && (
                      <div className="qdiff-case-group">
                        <strong>新增用例（{diffState.data.cases.added.length}）</strong>
                        {diffState.data.cases.added.map((item) => (
                          <div key={`added-${String(item.testId)}`} className="qdiff-case-line">
                            + {String(item.testId)} · {String(item.kind ?? "validation")} · {String(item.points ?? 0)} 分 · {String(item.layer ?? "L0")} · {String(item.validator ?? "stdout")}
                          </div>
                        ))}
                      </div>
                    )}
                    {diffState.data.cases.removed.length > 0 && (
                      <div className="qdiff-case-group">
                        <strong>删除用例（{diffState.data.cases.removed.length}）</strong>
                        {diffState.data.cases.removed.map((item) => (
                          <div key={`removed-${String(item.testId)}`} className="qdiff-case-line">
                            - {String(item.testId)} · {String(item.kind ?? "validation")} · {String(item.points ?? 0)} 分 · {String(item.layer ?? "L0")} · {String(item.validator ?? "stdout")}
                          </div>
                        ))}
                      </div>
                    )}
                    {diffState.data.cases.changed.length > 0 && (
                      <div className="qdiff-case-group">
                        <strong>修改用例（{diffState.data.cases.changed.length}）</strong>
                        {diffState.data.cases.changed.map((item) => (
                          <div key={`changed-${item.testId}`} className="qdiff-changed-case">
                            <div className="qdiff-case-name">{item.testId}</div>
                            {item.changes.map((change) => (
                              <div key={change.field} className="qdiff-change-line">
                                <span>{DIFF_FIELD_LABELS[change.field] ?? change.field}</span>
                                <code>{formatDiffValue(change.before)}</code>
                                <span>→</span>
                                <code>{formatDiffValue(change.after)}</code>
                              </div>
                            ))}
                            {item.contentDiffs.map((contentDiff) => (
                              <div key={contentDiff.file} className="qdiff-content-diff">
                                <div className="adm-subtle">{contentDiff.file} 文件差异</div>
                                <pre className="qdiff-pre">{contentDiff.diff || "（内容已变化）"}</pre>
                              </div>
                            ))}
                          </div>
                        ))}
                      </div>
                    )}
                    <div className="adm-subtle">
                      未变化用例 {diffState.data.cases.unchanged} 个
                    </div>
                  </div>
                )}
              </div>
            )}
          </div>
        </Dialog>
      )}
    </>
  );
}

export function SubmissionsPanel({
  submissions,
  loading = false,
  onRefresh,
}: {
  submissions: TeacherSubmission[];
  loading?: boolean;
  onRefresh?: () => void | Promise<void>;
}) {
  const [keyword, setKeyword] = useState("");
  const [statusFilter, setStatusFilter] = useState("");
  const [expandedId, setExpandedId] = useState("");

  const statusMeta = (status: string): { label: string; tone: string } => {
    switch (status) {
      case "done":
        return { label: "完成", tone: "success" };
      case "error":
        return { label: "错误", tone: "danger" };
      case "timeout":
        return { label: "超时", tone: "danger" };
      case "cancelled":
        return { label: "已取消", tone: "info" };
      case "running":
        return { label: "运行中", tone: "primary" };
      case "preparing":
        return { label: "准备中", tone: "warning" };
      case "queued":
        return { label: "排队中", tone: "warning" };
      default:
        return { label: status, tone: "info" };
    }
  };

  const filtered = submissions.filter((item) => {
    const status = item.run?.status ?? "queued";
    if (statusFilter && status !== statusFilter) return false;
    const kw = keyword.trim().toLowerCase();
    if (!kw) return true;
    return [item.displayName, item.username, item.assignmentQuestionId, item.assignmentId, status, item.run?.errorKind ?? ""]
      .join(" ")
      .toLowerCase()
      .includes(kw);
  });

  const scoredCount = submissions.filter((item) => item.run?.score != null).length;
  const compileErrorCount = submissions.filter((item) => Boolean(item.run?.compileError)).length;
  const activeCount = submissions.filter(
    (item) => !item.run || ["queued", "preparing", "running"].includes(item.run.status),
  ).length;

  return (
    <div className="adm-page">
      <header className="adm-page-head">
        <div>
          <div className="adm-kicker"><span>教学</span><span>SUBMISSIONS</span></div>
          <h1 className="adm-page-title">提交记录</h1>
          <p className="adm-page-sub">
            查看最近 200 条提交的判分状态、分数、编译错误与用例明细；按学生或题目标识快速筛选。
          </p>
        </div>
        <div className="adm-page-actions">
          {onRefresh && (
            <button type="button" className="secondary" onClick={() => void onRefresh()}>刷新</button>
          )}
        </div>
      </header>

      <section className="adm-ledger" aria-label="提交概览">
        <div className="adm-ledger-item">
          <span className="adm-ledger-label">提交总数</span>
          <div className="adm-ledger-figure"><strong>{submissions.length}</strong><span>最近 200 条</span></div>
        </div>
        <div className="adm-ledger-item">
          <span className="adm-ledger-label">已出成绩</span>
          <div className="adm-ledger-figure"><strong>{scoredCount}</strong><span>已有判分结果</span></div>
        </div>
        <div className="adm-ledger-item">
          <span className="adm-ledger-label">进行中</span>
          <div className="adm-ledger-figure"><strong>{activeCount}</strong><span>排队或判分中</span></div>
        </div>
        <div className="adm-ledger-item">
          <span className="adm-ledger-label">编译错误</span>
          <div className="adm-ledger-figure"><strong>{compileErrorCount}</strong><span>含 compileError</span></div>
        </div>
      </section>

      <section className="adm-surface">
        <div className="adm-surface-toolbar">
          <SearchInput
            value={keyword}
            onChange={setKeyword}
            placeholder="搜索学生 / 题目标识 / 状态"
          />
          <label className="submission-filter">
            <span>状态</span>
            <select value={statusFilter} onChange={(event) => setStatusFilter(event.target.value)}>
              <option value="">全部状态</option>
              <option value="queued">排队中</option>
              <option value="preparing">准备中</option>
              <option value="running">运行中</option>
              <option value="done">完成</option>
              <option value="error">错误</option>
              <option value="timeout">超时</option>
              <option value="cancelled">已取消</option>
            </select>
          </label>
          <div className="adm-toolbar-meta">
            共 <strong>{filtered.length}</strong> 条
          </div>
        </div>

        {loading ? (
          <div className="adm-empty">正在加载提交记录…</div>
        ) : filtered.length === 0 ? (
          <div className="adm-empty">{submissions.length === 0 ? "暂无提交。" : "没有符合条件的提交。"}</div>
        ) : (
          <table className="submission-table">
            <thead>
              <tr>
                <th>#</th>
                <th>学生</th>
                <th>实验题</th>
                <th>状态</th>
                <th>分数</th>
                <th>尝试</th>
                <th>提交时间</th>
                <th>用例</th>
              </tr>
            </thead>
            <tbody>
              {filtered.map((item, index) => {
                const meta = statusMeta(item.run?.status ?? "queued");
                const expanded = expandedId === item.submissionId;
                return (
                  <Fragment key={item.submissionId}>
                    <tr>
                      <td className="adm-row-no">{String(index + 1).padStart(2, "0")}</td>
                      <td>
                        <strong className="adm-cell-title">{item.displayName}</strong>
                        <span className="adm-mono submission-username">{item.username}</span>
                      </td>
                      <td>
                        <span className="adm-mono" title={item.assignmentQuestionId}>
                          {item.assignmentQuestionId.slice(0, 8)}
                        </span>
                      </td>
                      <td>
                        <span className={`adm-tag adm-tag-${meta.tone}`}>{meta.label}</span>
                        {item.run?.errorKind && <span className="adm-subtle submission-errkind"> · {item.run.errorKind}</span>}
                      </td>
                      <td>
                        <strong className="submission-score">{item.run?.score ?? "—"}</strong>
                        <span className="submission-max">/ {item.run?.maxScore ?? "—"}</span>
                      </td>
                      <td className="adm-mono">{item.attemptNo}</td>
                      <td>
                        {item.createdAt
                          ? new Date(item.createdAt).toLocaleString("zh-CN", { hour12: false })
                          : "—"}
                      </td>
                      <td>
                        {item.run?.tests && item.run.tests.length > 0 ? (
                          <button
                            type="button"
                            className="submission-detail-toggle"
                            aria-expanded={expanded}
                            onClick={() => setExpandedId(expanded ? "" : item.submissionId)}
                          >
                            {expanded ? "收起用例" : `查看 ${item.run.tests.length} 项用例`}
                          </button>
                        ) : (
                          <span className="adm-subtle">—</span>
                        )}
                      </td>
                    </tr>
                    {expanded && item.run && (
                      <tr className="submission-detail-row">
                        <td colSpan={8}>
                          <div className="submission-detail-body">
                            <div className="submission-detail-title">Validation 明细</div>
                            {item.run.tests && item.run.tests.length > 0 ? (
                              <table>
                                <thead>
                                  <tr><th>用例</th><th>状态</th><th>得分</th><th>消息</th></tr>
                                </thead>
                                <tbody>
                                  {item.run.tests.map((test) => (
                                    <tr key={test.testId}>
                                      <td className="adm-mono">{test.testId}</td>
                                      <td>{test.status}</td>
                                      <td className="adm-mono">{test.points}/{test.maxPoints}</td>
                                      <td>{test.message ?? "—"}</td>
                                    </tr>
                                  ))}
                                </tbody>
                              </table>
                            ) : (
                              <div className="adm-subtle">暂无用例明细。</div>
                            )}
                            {item.run.compileError && (
                              <>
                                <div className="submission-detail-title">编译错误</div>
                                <pre className="submission-code-block">{item.run.compileError}</pre>
                              </>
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
        <div className="adm-surface-foot">
          <span className="adm-subtle">
            显示 {filtered.length} 条提交{filtered.length !== submissions.length ? `（全部 ${submissions.length} 条）` : ""}
          </span>
        </div>
      </section>
    </div>
  );
}

export default function TeacherWorkspace() {
  const [tab, setTab] = useState<"assignments" | "questions" | "submissions" | "appeals" | "grades" | "exports">("assignments");
  const [assignments, setAssignments] = useState<TeacherAssignment[]>([]);
  const [questions, setQuestions] = useState<BankQuestion[]>([]);
  const [courses, setCourses] = useState<Course[]>([]);
  const [submissions, setSubmissions] = useState<TeacherSubmission[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [newCourseId, setNewCourseId] = useState("");
  const [newTitle, setNewTitle] = useState("");
  const [newOpens, setNewOpens] = useState("");
  const [newDue, setNewDue] = useState("");
  const [busy, setBusy] = useState(false);

  const refresh = async () => {
    setError("");
    try {
      const [list, bank, courseRows, submissionRows] = await Promise.all([
        apiJson<Omit<TeacherAssignment, "questions">[]>("/teacher/assignments"),
        apiJson<BankQuestion[]>("/questions"),
        apiJson<Course[]>("/courses"),
        apiJson<TeacherSubmission[]>("/teacher/submissions"),
      ]);
      const details = await Promise.all(list.map((item) => apiJson<TeacherAssignment>(`/teacher/assignments/${item.id}`)));
      setAssignments(details);
      setQuestions(bank);
      setCourses(courseRows);
      setSubmissions(submissionRows);
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    void refresh();
  }, []);

  useEffect(() => {
    if (!newCourseId && courses.length > 0) setNewCourseId(courses[0].id);
  }, [courses, newCourseId]);

  const createAssignment = async () => {
    if (!newCourseId || !newTitle.trim()) {
      setError("请选择课程并填写实验标题");
      return;
    }
    setBusy(true);
    setError("");
    setNotice("");
    try {
      await apiJson("/teacher/assignments", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          courseId: newCourseId,
          title: newTitle.trim(),
          opensAt: fromLocalInput(newOpens),
          dueAt: fromLocalInput(newDue),
        }),
      });
      setNewTitle("");
      setNewOpens("");
      setNewDue("");
      await refresh();
      setNotice("草稿实验已创建");
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  };

  return (
    <>
      <div className="card">
        <div className="row space">
          <div>
            <h2 style={{ margin: 0 }}>教师 / 管理员工作台</h2>
            <div className="muted">题库、实验组题、日程、改题重判、提交记录、申诉、人工调分与导出</div>
          </div>
          <button className="secondary" onClick={() => void refresh()}>刷新</button>
        </div>
        {error && <div className="error" style={{ marginTop: 12 }}>{error}</div>}
        {notice && <div className="success" style={{ marginTop: 12 }}>{notice}</div>}
        <div className="tabs">
          <button className={tab === "assignments" ? "tab active" : "tab"} onClick={() => setTab("assignments")}>实验</button>
          <button className={tab === "questions" ? "tab active" : "tab"} onClick={() => setTab("questions")}>题库</button>
          <button className={tab === "submissions" ? "tab active" : "tab"} onClick={() => setTab("submissions")}>提交记录</button>
          <button className={tab === "appeals" ? "tab active" : "tab"} onClick={() => setTab("appeals")}>申诉</button>
          <button className={tab === "grades" ? "tab active" : "tab"} onClick={() => setTab("grades")}>成绩 / 调分</button>
          <button className={tab === "exports" ? "tab active" : "tab"} onClick={() => setTab("exports")}>导出</button>
        </div>
      </div>

      {loading && <div className="card muted">正在加载教师工作台…</div>}

      {!loading && tab === "assignments" && (
        <>
          <div className="card">
            <h3 style={{ marginTop: 0 }}>新建草稿实验</h3>
            <div className="form-grid">
              <label className="field">
                课程
                <select value={newCourseId} onChange={(event) => setNewCourseId(event.target.value)}>
                  {courses.map((course) => (
                    <option key={course.id} value={course.id}>{course.code} {course.title}</option>
                  ))}
                </select>
              </label>
              <label className="field">
                实验标题
                <input value={newTitle} onChange={(event) => setNewTitle(event.target.value)} placeholder="例如：实验2：内存与并发" />
              </label>
              <label className="field">
                开放时间（可选）
                <input type="datetime-local" value={newOpens} onChange={(event) => setNewOpens(event.target.value)} />
              </label>
              <label className="field">
                截止时间（可选）
                <input type="datetime-local" value={newDue} onChange={(event) => setNewDue(event.target.value)} />
              </label>
              <div className="field field-action">
                <button disabled={busy || !courses.length || !newTitle.trim()} onClick={() => void createAssignment()}>
                  创建草稿
                </button>
              </div>
            </div>
          </div>

          {assignments.length === 0 && <div className="card muted">还没有实验。</div>}
          {assignments.map((assignment) => (
            <AssignmentCard
              key={assignment.id}
              assignment={assignment}
              questionBank={questions}
              onRefresh={refresh}
            />
          ))}
        </>
      )}

      {!loading && tab === "questions" && <QuestionBankPanel questions={questions} onRefresh={refresh} />}
      {!loading && tab === "submissions" && <SubmissionsPanel submissions={submissions} />}
      {!loading && tab === "appeals" && <AppealsPanel courses={courses} />}
      {!loading && tab === "grades" && <GradesPanel courses={courses} />}
      {!loading && tab === "exports" && <ExportsPanel courses={courses} />}
    </>
  );
}
