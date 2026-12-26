import { useEffect, useState } from "react";

import { apiJson, authFetch } from "./api";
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

  const rerunQuestion = (question: TeacherQuestion) =>
    runAction("rerun", async () => {
      if (!window.confirm(`确认重跑「${question.title}」全部已接受提交？会为每条提交创建新的判分 run，成功后才替换当前成绩。`)) {
        return null;
      }
      const result = await apiJson<{ regradeBatchId: string; totalSubmissions: number }>(
        `/teacher/assignments/${assignment.id}/questions/${question.assignmentQuestionId}/regrades`,
        {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ reason: "manual question rerun" }),
        },
      );
      setBatchId(result.regradeBatchId);
      return `已创建本题重判批次（共 ${result.totalSubmissions} 条提交）`;
    });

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

  return (
    <div className="card">
      <div className="row space">
        <div>
          <h3 style={{ margin: "0 0 6px" }}>{assignment.title}</h3>
          <div className="muted">
            {assignment.status === "draft" ? "草稿" : "已发布"} · 日程版本 {assignment.scheduleVersion} · {assignment.questions.length} 题
          </div>
        </div>
        {assignment.status === "draft" && (
          <button disabled={busy || assignment.questions.length === 0} onClick={() => void publish()}>
            发布实验
          </button>
        )}
      </div>

      {error && <div className="error" style={{ marginTop: 12 }}>{error}</div>}
      {notice && <div className="success" style={{ marginTop: 12 }}>{notice}</div>}

      <div className="form-grid" style={{ marginTop: 14 }}>
        <label className="field">
          开放时间
          <input type="datetime-local" value={opens} onChange={(event) => setOpens(event.target.value)} />
        </label>
        <label className="field">
          截止时间
          <input type="datetime-local" value={due} onChange={(event) => setDue(event.target.value)} />
        </label>
        <div className="field field-action">
          <button className="secondary" disabled={busy} onClick={() => void saveSchedule()}>保存日程</button>
        </div>
      </div>

      {assignment.questions.map((question) => {
        const bank = questionBank.find((item) => item.versions.some((version) => version.id === question.questionVersionId));
        const versions = bank?.versions ?? [];
        return (
          <div key={question.assignmentQuestionId} style={{ borderTop: "1px solid #e2e8f0", marginTop: 16, paddingTop: 16 }}>
            <div className="row space">
              <div>
                <strong>{question.title}</strong>
                <div className="muted">
                  题包 v{question.version} · AQV {question.assignmentQuestionVersionStatus} · {question.assignmentQuestionId.slice(0, 8)}
                </div>
              </div>
              <button className="danger" disabled={busy} onClick={() => void archiveQuestion(question)}>移除题目</button>
            </div>
            <div className="form-grid" style={{ marginTop: 12 }}>
              <label className="field">
                题目版本
                <select
                  value={versionDrafts[question.assignmentQuestionId] ?? question.questionVersionId}
                  onChange={(event) => setVersionDrafts((prev) => ({ ...prev, [question.assignmentQuestionId]: event.target.value }))}
                  disabled={versions.length === 0}
                >
                  {versions.map((version) => (
                    <option key={version.id} value={version.id}>v{version.version}（{version.status}）</option>
                  ))}
                </select>
              </label>
              <label className="field">
                实验题满分
                <input
                  type="number"
                  min={1}
                  max={100000}
                  value={maxDrafts[question.assignmentQuestionId] ?? String(question.maxScore)}
                  onChange={(event) => setMaxDrafts((prev) => ({ ...prev, [question.assignmentQuestionId]: event.target.value }))}
                />
              </label>
              <div className="field field-action">
                <button disabled={busy} onClick={() => void updateQuestion(question)}>
                  {assignment.status === "published" ? "保存并重判" : "保存草稿修改"}
                </button>
                <button
                  className="secondary"
                  disabled={busy}
                  title="对本题当前版本的全部已接受提交重新判分"
                  onClick={() => void rerunQuestion(question)}
                >
                  重跑本题
                </button>
              </div>
            </div>
          </div>
        );
      })}

      {assignment.questions.length === 0 && <div className="muted" style={{ marginTop: 14 }}>还没有题目。</div>}

      {addOptions.length > 0 && (
        <div style={{ borderTop: "1px solid #e2e8f0", marginTop: 16, paddingTop: 16 }}>
          <div style={{ fontWeight: 600, marginBottom: 8 }}>从题库添加题目</div>
          <div className="form-grid">
            <label className="field">
              题目版本
              <select value={selectedAddVersion} onChange={(event) => setAddVersionId(event.target.value)}>
                {addOptions.map((option) => (
                  <option key={option.id} value={option.id}>{option.label}</option>
                ))}
              </select>
            </label>
            <label className="field">
              覆盖满分（留空用题库默认）
              <input type="number" min={1} max={100000} value={addMaxScore} onChange={(event) => setAddMaxScore(event.target.value)} />
            </label>
            <div className="field field-action">
              <button disabled={busy || !selectedAddVersion} onClick={() => void addQuestion()}>加入实验</button>
            </div>
          </div>
        </div>
      )}

      {batchId && <RegradeBatchView batchId={batchId} />}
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
    <div style={{ marginTop: 6 }}>
      <button type="button" className="secondary" style={{ padding: "2px 8px", fontSize: 12 }} onClick={() => setOpen((value) => !value)}>
        {open ? "收起分类/标签" : "分类/标签"}
      </button>
      {open && (
        <div className="row" style={{ marginTop: 8, flexWrap: "wrap", alignItems: "flex-end" }}>
          <label>
            <div className="muted">目录</div>
            <select value={categoryId} onChange={(event) => setCategoryId(event.target.value)}>
              <option value="">未分类</option>
              {categories.map((category) => (
                <option key={category.id} value={category.id}>{category.name}</option>
              ))}
            </select>
          </label>
          <div>
            <div className="muted">标签</div>
            <div className="row" style={{ flexWrap: "wrap", gap: 6 }}>
              {tags.length === 0 && <span className="muted">暂无标签（由管理员在题目列表页维护）</span>}
              {tags.map((tag) => {
                const checked = selectedTags.includes(tag.code);
                return (
                  <label key={tag.id} className="row" style={{ gap: 4 }}>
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
                    {tag.name}
                  </label>
                );
              })}
            </div>
          </div>
          <button disabled={busy} onClick={() => void save()}>{busy ? "保存中…" : "保存分类/标签"}</button>
          {error && <span className="error">{error}</span>}
          {notice && <span className="success">{notice}</span>}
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
}: {
  questions: BankQuestion[];
  onRefresh: () => Promise<void>;
  hideImport?: boolean;
  importOnly?: boolean;
}) {
  const [file, setFile] = useState<File | null>(null);
  const [busy, setBusy] = useState(false);
  const [replaceDraft, setReplaceDraft] = useState(false);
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
  };

  const patchDetail = (patch: Partial<BankVersionDetail>) => {
    setCaseDetail((previous) => (previous ? { ...previous, ...patch } : previous));
  };

  const importQuestions = async () => {
    if (!file) {
      setError("请选择题目包 zip 文件");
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
      await onRefresh();
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  };

  const changeVersionStatus = async (questionId: string, version: number, action: "publish" | "archive") => {
    setVersionBusy(`${questionId}:${version}`);
    setError("");
    setNotice("");
    try {
      const response = await apiJson<{
        appliedAssignments?: { assignmentId: string; regradeBatchId: string | null; totalSubmissions?: number }[];
      }>(`/teacher/questions/${questionId}/versions/${version}/${action}`, { method: "POST" });
      const applied = response?.appliedAssignments ?? [];
      if (action === "publish") {
        setNotice(
          applied.length > 0
            ? `v${version} 已发布，并已应用到 ${applied.length} 个已发布实验，自动重判批次已创建（共 ${applied.reduce((sum, item) => sum + (item.totalSubmissions ?? 0), 0)} 条提交）`
            : `v${version} 已发布`,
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

  const openEditCase = (item: BankCase) => {
    setCaseEditTarget(item.testId);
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
      if (caseForm.inputContent) payload.inputContent = caseForm.inputContent;
      if (caseForm.expectedContent) payload.expectedContent = caseForm.expectedContent;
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
      <div className="card">
        <h3 style={{ marginTop: 0 }}>题库导入</h3>
        <p className="muted">
          上传 zip 题目包。zip 需在顶层包含题目目录（例如 <code>os-sched/question.yaml</code>），
          或直接把 <code>question.yaml</code> 放在 zip 根目录。
        </p>
        <p className="muted" style={{ marginBottom: 0 }}>
          已发布版本只读；要修改题面或用例，请先点题目上的“新建草稿版本”。草稿必须先通过校验，并运行
          golden-run 取得参考解满分后才能发布。
        </p>
        <div className="row" style={{ marginTop: 12 }}>
          <input
            type="file"
            accept=".zip,application/zip"
            style={{ maxWidth: 420 }}
            onChange={(event) => setFile(event.target.files?.[0] ?? null)}
          />
          <label className="row" title="仅允许覆盖同 id/version 的草稿版本；已发布版本不可覆盖">
            <input
              type="checkbox"
              checked={replaceDraft}
              onChange={(event) => setReplaceDraft(event.target.checked)}
            />
            覆盖同版本草稿
          </label>
          <button disabled={busy || !file} onClick={() => void importQuestions()}>
            {busy ? "导入中…" : "导入题目包"}
          </button>
        </div>
      </div>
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
        <div className="card" key={question.id}>
          <div className="row space">
            <div>
              <h3 style={{ margin: "0 0 6px" }}>{question.title}</h3>
              <div className="muted">
                {question.slug} · {question.category?.name ?? "未分类"} · {question.status}
                {(question.tags ?? []).length > 0 ? ` · ${(question.tags ?? []).map((tag) => tag.name).join("、")}` : ""}
              </div>
              <QuestionMetaEditor
                question={question}
                categories={categories}
                tags={allTags}
                onRefresh={onRefresh}
              />
            </div>
            <div className="row">
              <span className="chip">{question.versions.length} 个版本</span>
              <button
                className="secondary"
                disabled={versionBusy === `new:${question.id}`}
                onClick={() => void createVersion(question.id)}
              >
                {versionBusy === `new:${question.id}` ? "创建中…" : "新建草稿版本"}
              </button>
            </div>
          </div>
          <table style={{ marginTop: 12 }}>
            <thead><tr><th>版本</th><th>满分</th><th>状态</th><th>环境</th><th title="golden-run：用题目包内的参考解运行全部 validation，取得本题满分后才能发布草稿">golden</th><th>content hash</th><th>操作</th></tr></thead>
            <tbody>
              {question.versions.map((version) => (
                <tr key={version.id}>
                  <td>v{version.version}</td>
                  <td>{version.maxScore}</td>
                  <td>{version.status}</td>
                  <td>{version.envProfile}</td>
                  <td>{version.goldenStatus === "passed" ? "通过" : version.goldenStatus === "failed" ? "失败" : "未运行"}</td>
                  <td title={version.contentHash}>{version.contentHash.slice(0, 12)}…</td>
                  <td>
                    <div className="row">
                      {version.status === "draft" && (
                        <button
                          disabled={
                            versionBusy === `${question.id}:${version.version}` ||
                            (version.goldenStatus ?? "not_run") !== "passed"
                          }
                          title={(version.goldenStatus ?? "not_run") === "passed" ? "发布" : "先运行 golden-run 并取得满分"}
                          onClick={() => void changeVersionStatus(question.id, version.version, "publish")}
                        >
                          发布
                        </button>
                      )}
                      {version.status === "published" && (
                        <button
                          className="secondary"
                          disabled={versionBusy === `${question.id}:${version.version}`}
                          onClick={() => void changeVersionStatus(question.id, version.version, "archive")}
                        >
                          归档
                        </button>
                      )}
                      <button
                        className="secondary"
                        disabled={versionBusy === `${question.id}:${version.version}`}
                        title={
                          version.status === "published"
                            ? "编辑已发布题目：自动基于该版本创建新草稿，发布后自动应用到已发布实验并重判"
                            : version.status === "draft"
                              ? "编辑草稿版本的用例"
                              : "已归档版本只读"
                        }
                        onClick={() => void editVersion(question.id, version.version, version.status)}
                      >
                        {versionBusy === `${question.id}:${version.version}`
                          ? "处理中…"
                          : version.status === "archived"
                            ? "查看用例"
                            : "编辑"}
                      </button>
                      {version.status === "draft" && (
                        <>
                          <button
                            className="secondary"
                            disabled={versionBusy === `${question.id}:${version.version}:validate`}
                            onClick={() => void validateVersion()}
                            hidden={caseDetail?.questionId !== question.id || caseDetail.version !== version.version}
                          >
                            校验
                          </button>
                          <button
                            className="secondary"
                            disabled={versionBusy === `${question.id}:${version.version}:golden`}
                            onClick={() => void runGolden()}
                            hidden={caseDetail?.questionId !== question.id || caseDetail.version !== version.version}
                          >
                            {versionBusy === `${question.id}:${version.version}:golden` ? "golden-run 运行中…" : "golden-run"}
                          </button>
                        </>
                      )}
                      <button
                        className="secondary"
                        disabled={versionBusy === `${question.id}:${version.version}`}
                        onClick={() => void deleteVersion(question.id, version.version)}
                      >
                        删除
                      </button>
                    </div>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
          {caseDetail && caseDetail.questionId === question.id && (
            <div style={{ marginTop: 12 }}>
              <h4 style={{ margin: "0 0 8px" }}>
                v{caseDetail.version}（{caseDetail.status === "draft" ? "草稿可编辑" : "只读"}）
              </h4>
              {caseDetail.status === "draft" && (
                <div className="card" style={{ background: "#f8fafc" }}>
                  <h4 style={{ marginTop: 0 }}>版本设置</h4>
                  <div className="row" style={{ flexWrap: "wrap", alignItems: "flex-end" }}>
                    <label>
                      <div className="muted">标题</div>
                      <input
                        style={{ minWidth: 260 }}
                        value={caseDetail.title}
                        onChange={(event) => patchDetail({ title: event.target.value })}
                      />
                    </label>
                    <label>
                      <div className="muted">满分</div>
                      <input
                        type="number"
                        min={1}
                        value={caseDetail.maxScore}
                        style={{ width: 90 }}
                        onChange={(event) => patchDetail({ maxScore: Number(event.target.value) })}
                      />
                    </label>
                    <label>
                      <div className="muted">rubric 版本</div>
                      <input
                        value={caseDetail.rubricVersion}
                        style={{ width: 100 }}
                        onChange={(event) => patchDetail({ rubricVersion: event.target.value })}
                      />
                    </label>
                    <label>
                      <div className="muted">环境档案</div>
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
                    <label className="row">
                      <input
                        type="checkbox"
                        checked={caseDetail.gdbRequired}
                        onChange={(event) => patchDetail({ gdbRequired: event.target.checked })}
                      />
                      需要 gdb
                    </label>
                  </div>
                  <div className="row" style={{ marginTop: 10, alignItems: "flex-start", flexWrap: "wrap" }}>
                    <label style={{ flex: 1, minWidth: 260 }}>
                      <div className="muted">rubric JSON</div>
                      <textarea
                        rows={6}
                        value={rubricText}
                        onChange={(event) => setRubricText(event.target.value)}
                      />
                    </label>
                    <label style={{ flex: 1, minWidth: 260 }}>
                      <div className="muted">题面 public/README.md（可编辑）</div>
                      <textarea
                        rows={6}
                        value={caseDetail.readme ?? ""}
                        onChange={(event) => patchDetail({ readme: event.target.value })}
                      />
                    </label>
                  </div>
                  <div className="row" style={{ marginTop: 10 }}>
                    <button disabled={draftSaving} onClick={() => void saveDraft()}>
                      {draftSaving ? "保存中…" : "保存版本设置"}
                    </button>
                    <button className="secondary" disabled={versionBusy.endsWith(":validate")} onClick={() => void validateVersion()}>
                      校验
                    </button>
                    <button
                      className="secondary"
                      disabled={versionBusy.endsWith(":golden")}
                      onClick={() => void runGolden()}
                    >
                      {versionBusy.endsWith(":golden") ? "golden-run 运行中…" : "golden-run"}
                    </button>
                    <span className="muted">
                      golden：{caseDetail.goldenResult?.status ?? "未运行"}
                      {caseDetail.goldenResult?.score != null ? `（${caseDetail.goldenResult.score}/${caseDetail.goldenResult.maxScore ?? caseDetail.maxScore}）` : ""}
                      {caseDetail.goldenResult?.errorKind ? ` · ${caseDetail.goldenResult.errorKind}` : ""}
                    </span>
                  </div>
                  <div className="muted" style={{ marginTop: 6 }}>
                    golden-run 使用题目包 private/reference 参考解生成快照并判分；修改版本或任何用例都会清空 golden 结果。
                  </div>
                  {error && <div className="error" style={{ marginTop: 8 }}>{error}</div>}
                  {notice && <div className="success" style={{ marginTop: 8 }}>{notice}</div>}
                  {caseDetail.goldenResult?.errorKind && (
                    <div className="error" style={{ marginTop: 8 }}>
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
                </div>
              )}
              <table>
                <thead><tr><th>用例</th><th>类型</th><th>分值</th><th>层</th><th>validator</th><th>input</th><th>expected</th><th>依赖</th><th>操作</th></tr></thead>
                <tbody>
                  {caseDetail.cases.map((item) => (
                    <tr key={item.id}>
                      <td>{item.testId}</td>
                      <td>{item.kind}</td>
                      <td>
                        {caseDetail.status === "draft" && item.kind === "validation" ? (
                          <input
                            type="number"
                            min={0}
                            value={item.points}
                            style={{ width: 80 }}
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
                        {caseDetail.status === "draft" && (
                          <div className="row">
                            <button className="secondary" onClick={() => openEditCase(item)}>编辑</button>
                            <button className="secondary" disabled={caseSaving} onClick={() => void deleteCase(item.testId)}>删除</button>
                          </div>
                        )}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
              {caseDetail.status === "draft" && (
                <>
                  <div className="row" style={{ marginTop: 8 }}>
                    <span className="muted">validation 合计 {caseTotal} / {caseDetail.maxScore}</span>
                    <button
                      disabled={caseSaving || caseTotal !== caseDetail.maxScore}
                      onClick={() => void saveCasePoints()}
                    >
                      {caseSaving ? "保存中…" : "保存用例分值"}
                    </button>
                    <button className="secondary" onClick={openNewCase}>新增用例</button>
                  </div>
                  {caseForm && (
                    <div className="card" style={{ background: "#f8fafc", marginTop: 10 }}>
                      <h4 style={{ marginTop: 0 }}>{caseEditTarget ? `编辑用例 ${caseEditTarget}` : "新增用例"}</h4>
                      <div className="row" style={{ flexWrap: "wrap", alignItems: "flex-end" }}>
                        <label>
                          <div className="muted">testId</div>
                          <input
                            value={caseForm.testId}
                            disabled={!!caseEditTarget}
                            onChange={(event) => setCaseForm({ ...caseForm, testId: event.target.value })}
                          />
                        </label>
                        <label>
                          <div className="muted">类型</div>
                          <select value={caseForm.kind} onChange={(event) => setCaseForm({ ...caseForm, kind: event.target.value })}>
                            <option value="validation">validation</option>
                            <option value="sample">sample</option>
                          </select>
                        </label>
                        <label>
                          <div className="muted">分值</div>
                          <input
                            type="number"
                            min={0}
                            style={{ width: 80 }}
                            value={caseForm.points}
                            onChange={(event) => setCaseForm({ ...caseForm, points: Number(event.target.value) })}
                          />
                        </label>
                        <label>
                          <div className="muted">层</div>
                          <select value={caseForm.layer} onChange={(event) => setCaseForm({ ...caseForm, layer: event.target.value })}>
                            {["L0", "L1", "L2", "L3", "L4"].map((layer) => <option key={layer} value={layer}>{layer}</option>)}
                          </select>
                        </label>
                        <label>
                          <div className="muted">validator</div>
                          <select value={caseForm.validator} onChange={(event) => setCaseForm({ ...caseForm, validator: event.target.value })}>
                            {["stdout", "semantic", "invariant"].map((validator) => <option key={validator} value={validator}>{validator}</option>)}
                          </select>
                        </label>
                        <label>
                          <div className="muted">timeoutMs</div>
                          <input
                            type="number"
                            min={1}
                            style={{ width: 100 }}
                            value={caseForm.timeoutMs}
                            onChange={(event) => setCaseForm({ ...caseForm, timeoutMs: Number(event.target.value) })}
                          />
                        </label>
                        <label>
                          <div className="muted">input</div>
                          <input
                            value={caseForm.input}
                            placeholder="相对 public/ 或 private/"
                            onChange={(event) => setCaseForm({ ...caseForm, input: event.target.value })}
                          />
                        </label>
                        <label>
                          <div className="muted">expected</div>
                          <input
                            value={caseForm.expected}
                            onChange={(event) => setCaseForm({ ...caseForm, expected: event.target.value })}
                          />
                        </label>
                        <label>
                          <div className="muted">依赖 testId（逗号分隔）</div>
                          <input
                            value={caseForm.dependencies}
                            onChange={(event) => setCaseForm({ ...caseForm, dependencies: event.target.value })}
                          />
                        </label>
                      </div>
                      <div className="row" style={{ marginTop: 10, alignItems: "flex-start", flexWrap: "wrap" }}>
                        <label style={{ flex: 1, minWidth: 260 }}>
                          <div className="muted">config JSON</div>
                          <textarea
                            rows={4}
                            value={caseForm.configText}
                            onChange={(event) => setCaseForm({ ...caseForm, configText: event.target.value })}
                          />
                        </label>
                        <label style={{ flex: 1, minWidth: 260 }}>
                          <div className="muted">input 文件内容（可选，填写后会写入包内）</div>
                          <textarea
                            rows={4}
                            value={caseForm.inputContent}
                            onChange={(event) => setCaseForm({ ...caseForm, inputContent: event.target.value })}
                          />
                        </label>
                        <label style={{ flex: 1, minWidth: 260 }}>
                          <div className="muted">expected 文件内容（可选）</div>
                          <textarea
                            rows={4}
                            value={caseForm.expectedContent}
                            onChange={(event) => setCaseForm({ ...caseForm, expectedContent: event.target.value })}
                          />
                        </label>
                      </div>
                      <div className="row" style={{ marginTop: 8 }}>
                        <button disabled={caseSaving} onClick={() => void saveCase()}>
                          {caseSaving ? "保存中…" : "保存用例"}
                        </button>
                        <button
                          className="secondary"
                          onClick={() => {
                            setCaseForm(null);
                            setCaseEditTarget(null);
                          }}
                        >
                          取消
                        </button>
                      </div>
                    </div>
                  )}
                </>
              )}
              <div className="muted" style={{ marginTop: 8 }}>
                新增/修改/删除用例会清空 golden 结果；输入/期望文件可通过上方文件内容写入包内，或通过覆盖草稿导入更新。
                已发布版本不可编辑，请新建草稿版本。
              </div>
            </div>
          )}
        </div>
      ))}
    </>
  );
}

export function SubmissionsPanel({ submissions }: { submissions: TeacherSubmission[] }) {
  return (
    <div className="card">
      <div className="row space">
        <h3 style={{ margin: 0 }}>提交记录</h3>
        <span className="muted">共 {submissions.length} 条（最近 200 条）</span>
      </div>
      {submissions.length === 0 && <div className="muted" style={{ marginTop: 12 }}>暂无提交。</div>}
      {submissions.length > 0 && (
        <table style={{ marginTop: 12 }}>
          <thead><tr><th>学生</th><th>实验题</th><th>状态</th><th>分数</th><th>尝试</th><th>validation</th></tr></thead>
          <tbody>
            {submissions.map((item) => (
              <tr key={item.submissionId}>
                <td>{item.displayName}（{item.username}）</td>
                <td title={item.assignmentQuestionId}>{item.assignmentQuestionId.slice(0, 8)}</td>
                <td>{item.run?.status ?? "queued"}</td>
                <td>{item.run?.score ?? "—"} / {item.run?.maxScore ?? "—"}</td>
                <td>{item.attemptNo}</td>
                <td>
                  {item.run?.tests && item.run.tests.length > 0 ? (
                    <details>
                      <summary>查看 {item.run.tests.length} 项</summary>
                      <table>
                        <thead><tr><th>用例</th><th>状态</th><th>得分</th><th>消息</th></tr></thead>
                        <tbody>
                          {item.run.tests.map((test) => (
                            <tr key={test.testId}>
                              <td>{test.testId}</td>
                              <td>{test.status}</td>
                              <td>{test.points}/{test.maxPoints}</td>
                              <td>{test.message ?? ""}</td>
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    </details>
                  ) : (
                    <span className="muted">—</span>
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
