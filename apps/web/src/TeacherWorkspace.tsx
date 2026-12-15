import { useEffect, useState } from "react";

import { apiJson, authFetch } from "./api";
import { AppealsPanel, ExportsPanel, GradesPanel } from "./TeacherGovernance";

type Course = {
  id: string;
  code: string;
  title: string;
  status: string;
};

type BankVersion = {
  id: string;
  version: number;
  maxScore: number;
  status: string;
  gdbRequired: boolean;
  envProfile: string;
  rubricVersion: string;
  contentHash: string;
  publishedAt: string | null;
};

type BankQuestion = {
  id: string;
  slug: string;
  title: string;
  status: string;
  category: { code: string; name: string } | null;
  versions: BankVersion[];
};

type BankCase = {
  id: string;
  testId: string;
  kind: string;
  points: number;
  layer: string;
  validator: string;
  inputKey: string | null;
  expectedKey: string | null;
};

type BankVersionDetail = {
  id: string;
  questionId: string;
  version: number;
  status: string;
  maxScore: number;
  cases: BankCase[];
};

type TeacherQuestion = {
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

type TeacherAssignment = {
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

type TeacherSubmission = {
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

function AssignmentCard({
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

  const archiveQuestion = (question: TeacherQuestion) =>
    runAction("archive", async () => {
      if (!window.confirm(`确认从作业中移除「${question.title}」？历史提交和运行记录会保留。`)) {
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
      return "题目已加入作业";
    });

  const publish = () =>
    runAction("publish", async () => {
      await apiJson(`/teacher/assignments/${assignment.id}/publish`, { method: "POST" });
      return "作业已发布";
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
            发布作业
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
                作业题满分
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
              <button disabled={busy || !selectedAddVersion} onClick={() => void addQuestion()}>加入作业</button>
            </div>
          </div>
        </div>
      )}

      {batchId && <RegradeBatchView batchId={batchId} />}
    </div>
  );
}

function QuestionBankPanel({ questions, onRefresh }: { questions: BankQuestion[]; onRefresh: () => Promise<void> }) {
  const [file, setFile] = useState<File | null>(null);
  const [busy, setBusy] = useState(false);
  const [publishOnImport, setPublishOnImport] = useState(true);
  const [replaceDraft, setReplaceDraft] = useState(false);
  const [caseSaving, setCaseSaving] = useState(false);
  const [versionBusy, setVersionBusy] = useState("");
  const [caseDetail, setCaseDetail] = useState<(BankVersionDetail & { questionId: string }) | null>(null);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");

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
      form.append("publish", publishOnImport ? "true" : "false");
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
      await apiJson(`/questions/${questionId}/versions/${version}/${action}`, { method: "POST" });
      setNotice(`v${version} 已${action === "publish" ? "发布" : "归档"}`);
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
    try {
      const detail = await apiJson<BankVersionDetail>(`/questions/${questionId}/versions/${version}`);
      setCaseDetail({ ...detail, questionId });
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setVersionBusy("");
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
        `/questions/${caseDetail.questionId}/versions/${caseDetail.version}/cases`,
        {
          method: "PATCH",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ cases }),
        },
      );
      setCaseDetail({ ...detail, questionId: caseDetail.questionId });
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

  return (
    <>
      <div className="card">
        <h3 style={{ marginTop: 0 }}>题库导入</h3>
        <p className="muted">
          上传 zip 题目包。zip 需在顶层包含题目目录（例如 <code>os-sched/question.yaml</code>），
          或直接把 <code>question.yaml</code> 放在 zip 根目录。
        </p>
        {error && <div className="error">{error}</div>}
        {notice && <div className="success" style={{ marginTop: 10 }}>{notice}</div>}
        <div className="row" style={{ marginTop: 12 }}>
          <input
            type="file"
            accept=".zip,application/zip"
            style={{ maxWidth: 420 }}
            onChange={(event) => setFile(event.target.files?.[0] ?? null)}
          />
          <label className="row" title="取消勾选时入库为 draft，稍后再发布">
            <input
              type="checkbox"
              checked={publishOnImport}
              onChange={(event) => setPublishOnImport(event.target.checked)}
            />
            导入后直接发布
          </label>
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

      {questions.length === 0 && <div className="card muted">题库为空。</div>}
      {questions.map((question) => (
        <div className="card" key={question.id}>
          <div className="row space">
            <div>
              <h3 style={{ margin: "0 0 6px" }}>{question.title}</h3>
              <div className="muted">
                {question.slug} · {question.category?.name ?? "未分类"} · {question.status}
              </div>
            </div>
            <span className="chip">{question.versions.length} 个版本</span>
          </div>
          <table style={{ marginTop: 12 }}>
            <thead><tr><th>版本</th><th>满分</th><th>状态</th><th>gdb</th><th>rubric</th><th>content hash</th><th>操作</th></tr></thead>
            <tbody>
              {question.versions.map((version) => (
                <tr key={version.id}>
                  <td>v{version.version}</td>
                  <td>{version.maxScore}</td>
                  <td>{version.status}</td>
                  <td>{version.gdbRequired ? "必需" : "可选"}</td>
                  <td>{version.rubricVersion}</td>
                  <td title={version.contentHash}>{version.contentHash.slice(0, 12)}…</td>
                  <td>
                    <div className="row">
                      {version.status === "draft" && (
                        <button
                          disabled={versionBusy === `${question.id}:${version.version}`}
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
                        onClick={() => void loadCases(question.id, version.version)}
                      >
                        用例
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
                v{caseDetail.version} 用例（{caseDetail.status === "draft" ? "草稿可编辑分值" : "只读"}）
              </h4>
              <table>
                <thead><tr><th>用例</th><th>类型</th><th>分值</th><th>层</th><th>validator</th><th>input</th><th>expected</th></tr></thead>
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
                    </tr>
                  ))}
                </tbody>
              </table>
              {caseDetail.status === "draft" && (
                <div className="row" style={{ marginTop: 8 }}>
                  <span className="muted">validation 合计 {caseTotal} / {caseDetail.maxScore}</span>
                  <button
                    disabled={caseSaving || caseTotal !== caseDetail.maxScore}
                    onClick={() => void saveCasePoints()}
                  >
                    {caseSaving ? "保存中…" : "保存用例分值"}
                  </button>
                </div>
              )}
              <div className="muted" style={{ marginTop: 8 }}>
                草稿可调整用例分值或勾选“覆盖同版本草稿”重新导入包；input/expected 文件内容通过覆盖草稿更新。
                已发布版本不可覆盖，改题请导入新的 question_version。
              </div>
            </div>
          )}
        </div>
      ))}
    </>
  );
}

function SubmissionsPanel({ submissions }: { submissions: TeacherSubmission[] }) {
  return (
    <div className="card">
      <div className="row space">
        <h3 style={{ margin: 0 }}>提交记录</h3>
        <span className="muted">共 {submissions.length} 条（最近 200 条）</span>
      </div>
      {submissions.length === 0 && <div className="muted" style={{ marginTop: 12 }}>暂无提交。</div>}
      {submissions.length > 0 && (
        <table style={{ marginTop: 12 }}>
          <thead><tr><th>学生</th><th>作业题</th><th>状态</th><th>分数</th><th>尝试</th><th>validation</th></tr></thead>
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
      setError("请选择课程并填写作业标题");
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
      setNotice("草稿作业已创建");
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
            <div className="muted">题库、作业组题、日程、改题重判、提交记录、申诉、人工调分与导出</div>
          </div>
          <button className="secondary" onClick={() => void refresh()}>刷新</button>
        </div>
        {error && <div className="error" style={{ marginTop: 12 }}>{error}</div>}
        {notice && <div className="success" style={{ marginTop: 12 }}>{notice}</div>}
        <div className="tabs">
          <button className={tab === "assignments" ? "tab active" : "tab"} onClick={() => setTab("assignments")}>作业</button>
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
            <h3 style={{ marginTop: 0 }}>新建草稿作业</h3>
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
                作业标题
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

          {assignments.length === 0 && <div className="card muted">还没有作业。</div>}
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
