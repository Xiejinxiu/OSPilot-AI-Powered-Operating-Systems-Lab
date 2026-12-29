import StudentExports from "./StudentExports";
import { formatDateTime } from "./format";
import { runStatusLabel } from "./statusLabels";

export type GradeAdjustment = {
  id: string;
  delta: number;
  autoTotal: number;
  adjustmentTotal: number;
  courseMax: number;
  finalTotal: number;
  reason: string;
  createdAt: string;
};

export type GradeItem = {
  assignmentId: string;
  assignmentTitle: string;
  assignmentQuestionId: string;
  questionTitle: string;
  maxScore: number;
  bestScore: number | null;
  bestAttemptNo?: number | null;
  bestSubmissionId?: string | null;
  bestAt?: string | null;
  latestAttemptNo?: number | null;
  latestStatus?: string | null;
  hasActiveRun?: boolean;
  attempts: number;
  opensAt?: string | null;
  dueAt?: string | null;
};

export type MyGrade = {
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
    items: GradeItem[];
    adjustments: GradeAdjustment[];
  };
};

function itemStatus(item: GradeItem, courseClosed: boolean): { label: string; tone: "scored" | "pending" | "failed" | "none" } {
  if (item.hasActiveRun) return { label: "评测中", tone: "pending" };
  if (item.bestScore !== null && item.bestScore !== undefined) {
    return { label: "已评分", tone: "scored" };
  }
  if (item.latestStatus === "error" || item.latestStatus === "timeout" || item.latestStatus === "cancelled") {
    return { label: "上次评测失败", tone: "failed" };
  }
  if (item.latestStatus === "done") return { label: "已完成未计入", tone: "none" };
  if (item.latestAttemptNo) return { label: "已提交待评分", tone: "pending" };
  return { label: courseClosed ? "已截止未提交" : "未提交", tone: "none" };
}

function formatDelta(value: number): string {
  return value >= 0 ? `+${value}` : String(value);
}

export default function StudentGrades({
  grades,
  loading = false,
  onRefresh,
}: {
  grades: MyGrade[];
  loading?: boolean;
  onRefresh: () => void;
}) {
  return (
    <section className="stu-grades-page" aria-label="成绩中心">
      <div className="stu-section-head">
        <div>
          <span className="stu-kicker">GRADES · 成绩</span>
          <h2>成绩中心</h2>
          <p className="stu-grades-note">
            每道题按截止前有效提交中的最高分计入课程成绩，人工调整由教师填写。
          </p>
        </div>
        <div className="stu-grades-actions">
          <span className="stu-count">共 {grades.length} 门课程</span>
          <button
            type="button"
            className="stu-btn stu-btn-outline stu-btn-small"
            disabled={loading}
            onClick={onRefresh}
          >
            {loading ? "刷新中…" : "刷新"}
          </button>
        </div>
      </div>

      {loading && grades.length === 0 && (
        <div className="stu-empty">
          <strong>正在读取成绩…</strong>
          <span>请稍候，正在加载课程与题目明细。</span>
        </div>
      )}

      {!loading && grades.length === 0 && (
        <div className="stu-empty">
          <strong>暂无成绩记录</strong>
          <span>提交并判分后，课程成绩会显示在这里。</span>
        </div>
      )}

      {grades.map((grade) => {
        const student = grade.student;
        const percent =
          grade.courseMax > 0
            ? Math.max(0, Math.min(100, (student.finalTotal / grade.courseMax) * 100))
            : 0;
        return (
          <article className="stu-grade-card" key={grade.courseId}>
            <header className="stu-grade-card-head">
              <div>
                <div className="stu-grade-course">
                  <span className="stu-mono">{grade.courseCode}</span>
                  <strong>{grade.courseTitle}</strong>
                </div>
                <div className="stu-grade-meta">
                  <span>自动总分 {student.autoTotal}</span>
                  <span>人工调整 {formatDelta(student.adjustmentTotal)}</span>
                  <span>累计提交 {student.attempts} 次</span>
                </div>
              </div>
              <div className="stu-grade-total">
                <strong>{student.finalTotal}</strong>
                <span>/ {grade.courseMax}</span>
                <div className="stu-grade-track" aria-hidden="true">
                  <i style={{ width: `${percent}%` }} />
                </div>
              </div>
            </header>

            <div className="stu-grade-items">
              <div className="stu-grade-items-head">
                <span>题目</span>
                <span>计入成绩（最佳分）</span>
                <span>提交次数</span>
                <span>最近一次</span>
              </div>
              {student.items.map((item) => {
                const due = item.dueAt ?? null;
                const courseClosed = Boolean(due && new Date(due).getTime() < Date.now());
                const status = itemStatus(item, courseClosed);
                return (
                  <div className="stu-grade-item" key={item.assignmentQuestionId}>
                    <div className="stu-grade-item-title">
                      <strong>{item.questionTitle}</strong>
                      <span>
                        {item.assignmentTitle} · 满分 {item.maxScore}
                      </span>
                    </div>
                    <div className="stu-grade-item-score">
                      <span className={`stu-status-pill stu-status-${status.tone}`}>{status.label}</span>
                      {item.bestScore !== null && item.bestScore !== undefined ? (
                        <strong>
                          {item.bestScore} <small>/ {item.maxScore}</small>
                        </strong>
                      ) : (
                        <strong className="stu-grade-noscore">—</strong>
                      )}
                      {item.bestScore !== null && item.bestScore !== undefined && (
                        <span className="stu-grade-item-sub">
                          {item.bestAttemptNo ? `第 ${item.bestAttemptNo} 次提交` : "已计入"}
                          {item.bestAt ? ` · ${formatDateTime(item.bestAt)}` : ""}
                        </span>
                      )}
                    </div>
                    <div className="stu-grade-item-meta">{item.attempts} 次</div>
                    <div className="stu-grade-item-meta">
                      {item.latestAttemptNo ? (
                        <>
                          <span>第 {item.latestAttemptNo} 次 · {runStatusLabel(item.latestStatus)}</span>
                          {item.dueAt && <span>截止 {formatDateTime(item.dueAt)}</span>}
                        </>
                      ) : (
                        <span>{item.dueAt ? `截止 ${formatDateTime(item.dueAt)}` : "暂无提交"}</span>
                      )}
                    </div>
                  </div>
                );
              })}
              {student.items.length === 0 && (
                <div className="stu-side-empty">本课程暂无已发布的实验题目。</div>
              )}
            </div>

            {student.adjustments.length > 0 && (
              <div className="stu-grade-adjustments">
                <div className="stu-grade-adjustments-head">教师人工调整</div>
                {student.adjustments.map((adjustment) => (
                  <div className="stu-grade-adjustment" key={adjustment.id}>
                    <span className="stu-grade-adjustment-delta">{formatDelta(adjustment.delta)}</span>
                    <span className="stu-grade-adjustment-reason">{adjustment.reason}</span>
                    <span className="stu-grade-adjustment-time">{formatDateTime(adjustment.createdAt)}</span>
                  </div>
                ))}
              </div>
            )}

            {student.items.some(
              (item) =>
                item.latestStatus &&
                ["error", "timeout", "cancelled"].includes(item.latestStatus),
            ) && (
              <div className="stu-grade-hint">
                最近一次评测失败或超时的题目不会覆盖你已有的最佳成绩，可在实验工作台重新提交或发起申诉。
              </div>
            )}

            <footer className="stu-grade-card-foot">
              <StudentExports courseId={grade.courseId} />
            </footer>
          </article>
        );
      })}
    </section>
  );
}
