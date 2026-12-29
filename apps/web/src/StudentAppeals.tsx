import { useEffect, useState } from "react";

import { apiJson } from "./api";
import { formatDateTime } from "./format";

type Appeal = {
  id: string;
  submissionId: string;
  reason: string;
  target: string;
  status: string;
  handlerName: string | null;
  resolutionNote: string | null;
  resolvedAt: string | null;
  regradeRunId: string | null;
  createdAt: string;
};

const STATUS_TEXT: Record<string, string> = {
  open: "待处理",
  upheld: "维持",
  rejected: "驳回",
  regraded: "已重判",
};

const TARGET_TEXT: Record<string, string> = {
  review: "复核",
  regrade: "重判",
};

export default function StudentAppealPanel({ submissionId }: { submissionId: string }) {
  const [appeals, setAppeals] = useState<Appeal[]>([]);
  const [target, setTarget] = useState("review");
  const [reason, setReason] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [loading, setLoading] = useState(true);

  const load = async () => {
    setLoading(true);
    try {
      setAppeals(await apiJson<Appeal[]>(`/submissions/${submissionId}/appeals`));
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    setAppeals([]);
    setReason("");
    setError("");
    setNotice("");
    void load();
  }, [submissionId]);

  const submit = async () => {
    if (!reason.trim()) {
      setError("请填写申诉理由");
      return;
    }
    setBusy(true);
    setError("");
    setNotice("");
    try {
      await apiJson(`/submissions/${submissionId}/appeals`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ reason: reason.trim(), target }),
      });
      setReason("");
      setNotice("申诉已提交，等待教师/管理员处理");
      await load();
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="stu-appeal">
      <div className="stu-appeal-head">
        <strong>我的申诉</strong>
        <span>对本次提交提出复核或重判请求</span>
      </div>
      {loading && appeals.length === 0 && (
        <div className="stu-side-empty">正在读取申诉记录…</div>
      )}
      {!loading && appeals.length === 0 && (
        <div className="stu-side-empty">暂无申诉记录。</div>
      )}
      {appeals.length > 0 && (
        <div className="stu-appeal-list">
          {appeals.map((appeal) => (
            <div key={appeal.id} className="stu-appeal-item">
              <div className="stu-appeal-item-head">
                <span className="stu-pill">{TARGET_TEXT[appeal.target] ?? appeal.target}</span>
                <span className="stu-mono">{formatDateTime(appeal.createdAt)}</span>
                <span className="stu-pill">{STATUS_TEXT[appeal.status] ?? appeal.status}</span>
              </div>
              <div className="stu-appeal-reason">理由：{appeal.reason}</div>
              {appeal.status !== "open" && (
                <div className="stu-appeal-resolution">
                  处理人：{appeal.handlerName ?? "—"} · 说明：{appeal.resolutionNote ?? "—"}
                  {appeal.regradeRunId && <> · 已触发重判</>}
                </div>
              )}
            </div>
          ))}
        </div>
      )}
      <div className="stu-appeal-form">
        <div className="stu-appeal-row">
          <label className="stu-inline-field">
            目标
            <select value={target} onChange={(event) => setTarget(event.target.value)}>
              <option value="review">复核</option>
              <option value="regrade">重判</option>
            </select>
          </label>
          <button type="button" className="stu-btn stu-btn-primary stu-btn-small" disabled={busy} onClick={() => void submit()}>
            提交申诉
          </button>
        </div>
        <textarea
          rows={2}
          placeholder="申诉理由（必填）"
          value={reason}
          onChange={(event) => setReason(event.target.value)}
        />
        {error && <div className="stu-alert stu-alert-error">{error}</div>}
        {notice && <div className="stu-alert stu-alert-success">{notice}</div>}
      </div>
    </div>
  );
}
