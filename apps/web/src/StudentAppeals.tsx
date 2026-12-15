import { useEffect, useState } from "react";

import { apiJson } from "./api";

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

function formatTime(value: string | null): string {
  if (!value) return "";
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? value : date.toLocaleString();
}

export default function StudentAppealPanel({ submissionId }: { submissionId: string }) {
  const [appeals, setAppeals] = useState<Appeal[]>([]);
  const [target, setTarget] = useState("review");
  const [reason, setReason] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");

  const load = async () => {
    try {
      setAppeals(await apiJson<Appeal[]>(`/submissions/${submissionId}/appeals`));
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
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
    <div style={{ marginTop: 12, borderTop: "1px solid #e2e8f0", paddingTop: 12 }}>
      <div className="row space">
        <strong>我的申诉</strong>
        <span className="muted">对本次提交提出复核或重判请求</span>
      </div>
      {appeals.length > 0 && (
        <div className="stack" style={{ marginTop: 8 }}>
          {appeals.map((appeal) => (
            <div key={appeal.id} style={{ padding: 8, background: "#f8fafc", borderRadius: 8 }}>
              <div className="row space">
                <span>
                  {TARGET_TEXT[appeal.target] ?? appeal.target} · {formatTime(appeal.createdAt)}
                </span>
                <span className="chip">{STATUS_TEXT[appeal.status] ?? appeal.status}</span>
              </div>
              <div className="muted">理由：{appeal.reason}</div>
              {appeal.status !== "open" && (
                <div className="muted">
                  处理人：{appeal.handlerName ?? "—"} · 说明：{appeal.resolutionNote ?? "—"}
                  {appeal.regradeRunId && <> · 已触发重判</>}
                </div>
              )}
            </div>
          ))}
        </div>
      )}
      <div style={{ marginTop: 10 }}>
        <div className="row">
          <label>
            目标
            <select value={target} onChange={(event) => setTarget(event.target.value)} style={{ marginLeft: 6 }}>
              <option value="review">复核</option>
              <option value="regrade">重判</option>
            </select>
          </label>
        </div>
        <textarea
          rows={2}
          placeholder="申诉理由（必填）"
          value={reason}
          onChange={(event) => setReason(event.target.value)}
          style={{ width: "100%", boxSizing: "border-box", marginTop: 6 }}
        />
        <div className="row" style={{ marginTop: 6 }}>
          <button disabled={busy} onClick={() => void submit()}>提交申诉</button>
        </div>
        {error && <div className="error" style={{ marginTop: 6 }}>{error}</div>}
        {notice && <div className="success" style={{ marginTop: 6 }}>{notice}</div>}
      </div>
    </div>
  );
}
