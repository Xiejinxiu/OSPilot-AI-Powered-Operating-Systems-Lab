import { useEffect, useState } from "react";

import { apiJson } from "./api";
import { formatDateTime } from "./format";
import StudentAppealPanel from "./StudentAppeals";
import type { GradeItem } from "./StudentGrades";
import { errorKindLabel, runStatusLabel } from "./statusLabels";

type SubmissionRun = {
  runId: string;
  status: string;
  score: number | null;
  maxScore: number;
  validationsPassed: number;
  validationsTotal: number;
  compileError: string;
  errorKind: string | null;
  kind?: string;
  createdAt?: string | null;
  finishedAt?: string | null;
};

type Submission = {
  id: string;
  attemptNo: number;
  assignmentQuestionId: string;
  createdAt?: string;
  run: SubmissionRun | null;
};

type DrawerAssignment = {
  id: string;
  title: string;
};

type DrawerQuestion = {
  assignmentQuestionId: string;
  title: string;
  maxScore: number;
};

function isActive(status: string | null | undefined): boolean {
  return status === "queued" || status === "preparing" || status === "running";
}

export default function QuestionDetailDrawer({
  assignment,
  question,
  gradeItem,
  onClose,
  onEnterWorkspace,
}: {
  assignment: DrawerAssignment;
  question: DrawerQuestion;
  gradeItem?: GradeItem;
  onClose: () => void;
  onEnterWorkspace: () => void;
}) {
  const [items, setItems] = useState<Submission[] | null>(null);
  const [selectedId, setSelectedId] = useState("");
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [reloadTick, setReloadTick] = useState(0);

  useEffect(() => {
    let cancelled = false;
    setLoading(true);
    setError("");
    apiJson<Submission[]>(`/assignment-questions/${question.assignmentQuestionId}/submissions`)
      .then((data) => {
        if (cancelled) return;
        setItems(data);
        setSelectedId((previous) =>
          data.some((item) => item.id === previous) ? previous : (data[0]?.id ?? ""),
        );
        setLoading(false);
      })
      .catch((reason) => {
        if (cancelled) return;
        setError(reason instanceof Error ? reason.message : String(reason));
        setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [question.assignmentQuestionId, reloadTick]);

  useEffect(() => {
    if (!items || !items.some((item) => isActive(item.run?.status))) return;
    const timer = window.setTimeout(() => setReloadTick((value) => value + 1), 2000);
    return () => window.clearTimeout(timer);
  }, [items]);

  useEffect(() => {
    const previousOverflow = document.body.style.overflow;
    document.body.style.overflow = "hidden";
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") onClose();
    };
    window.addEventListener("keydown", onKeyDown);
    return () => {
      document.body.style.overflow = previousOverflow;
      window.removeEventListener("keydown", onKeyDown);
    };
  }, [onClose]);

  const selected = items?.find((item) => item.id === selectedId) ?? items?.[0] ?? null;

  return (
    <div className="stu-drawer-backdrop" role="presentation" onClick={onClose}>
      <aside
        className="stu-drawer"
        role="dialog"
        aria-modal="true"
        aria-label={`${question.title} 提交详情`}
        onClick={(event) => event.stopPropagation()}
      >
        <header className="stu-drawer-head">
          <div>
            <span className="stu-kicker">SUBMISSIONS · 提交记录</span>
            <h2>{question.title}</h2>
            <p className="stu-drawer-sub">
              {assignment.title} · 满分 {question.maxScore}
              {gradeItem && gradeItem.bestScore !== null && gradeItem.bestScore !== undefined
                ? ` · 计入成绩最佳分 ${gradeItem.bestScore} / ${gradeItem.maxScore}`
                : " · 暂无计入成绩的分数"}
            </p>
          </div>
          <button type="button" className="stu-btn stu-btn-outline stu-btn-small" onClick={onClose}>
            关闭
          </button>
        </header>

        <div className="stu-drawer-actions">
          <button type="button" className="stu-btn stu-btn-primary stu-btn-small" onClick={onEnterWorkspace}>
            进入实验工作台
          </button>
          <button
            type="button"
            className="stu-btn stu-btn-outline stu-btn-small"
            onClick={() => setReloadTick((value) => value + 1)}
            disabled={loading}
          >
            {loading ? "刷新中…" : "刷新"}
          </button>
        </div>

        <div className="stu-drawer-body">
          {error && <div className="stu-alert stu-alert-error">{error}</div>}
          {loading && !items && <div className="stu-side-empty">正在读取提交记录…</div>}
          {items && items.length === 0 && (
            <div className="stu-empty">
              <strong>暂无提交记录</strong>
              <span>进入实验工作台完成代码后点击“提交评测”。</span>
            </div>
          )}
          {items && items.length > 0 && (
            <>
              {selected && (
                <section className="stu-result stu-drawer-result">
                  <div className="stu-result-head">
                    <div className="stu-result-tags">
                      <span className="stu-pill">提交 #{selected.attemptNo}</span>
                      <span className={`stu-pill stu-pill-${selected.run?.status ?? "none"}`}>
                        {runStatusLabel(selected.run?.status)}
                      </span>
                      {gradeItem?.bestSubmissionId === selected.id && (
                        <span className="stu-pill stu-pill-best">计入成绩</span>
                      )}
                    </div>
                    {selected.run && (
                      <div className="stu-result-score">
                        <strong>{selected.run.score ?? "—"}</strong>
                        <span>/ {selected.run.maxScore}</span>
                      </div>
                    )}
                  </div>
                  {selected.run ? (
                    <div className="stu-result-meta">
                      通过 {selected.run.validationsPassed}/{selected.run.validationsTotal} 项评测
                      {selected.run.errorKind ? ` · ${errorKindLabel(selected.run.errorKind)}` : ""}
                      {selected.createdAt ? ` · 提交于 ${formatDateTime(selected.createdAt)}` : ""}
                    </div>
                  ) : (
                    <div className="stu-result-meta">已生成提交记录，正在等待判分。</div>
                  )}
                  {selected.run?.compileError && (
                    <>
                      <div className="stu-result-label">编译错误</div>
                      <pre className="stu-code-block">{selected.run.compileError}</pre>
                    </>
                  )}
                </section>
              )}

              <section className="stu-drawer-history">
                <div className="stu-history-head">
                  <strong>历史提交</strong>
                  <span>共 {items.length} 次 · 最佳分计入课程成绩</span>
                </div>
                <div className="stu-history-list">
                  {items.map((item) => {
                    const run = item.run;
                    const active = selected?.id === item.id;
                    return (
                      <button
                        type="button"
                        key={item.id}
                        className={`stu-history-item${active ? " selected" : ""}`}
                        onClick={() => setSelectedId(item.id)}
                      >
                        <span className="stu-history-attempt">#{item.attemptNo}</span>
                        <span className={`stu-history-status stu-history-status-${run?.status ?? "none"}`}>
                          {runStatusLabel(run?.status)}
                        </span>
                        <span className="stu-history-score">
                          {run && run.score !== null && run.score !== undefined
                            ? `${run.score} / ${run.maxScore}`
                            : "—"}
                          {gradeItem?.bestSubmissionId === item.id ? " · 最佳" : ""}
                        </span>
                        <span className="stu-history-time">{formatDateTime(item.createdAt)}</span>
                      </button>
                    );
                  })}
                </div>
              </section>

              {selected && <StudentAppealPanel submissionId={selected.id} />}
            </>
          )}
        </div>
      </aside>
    </div>
  );
}
