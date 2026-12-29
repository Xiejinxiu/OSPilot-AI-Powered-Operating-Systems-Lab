import { useEffect, useRef, useState } from "react";

import { apiJson, authFetch } from "./api";

type ExportJob = {
  id: string;
  type: string;
  format: string;
  status: string;
  fileName: string | null;
  error: string | null;
  downloadAvailable: boolean;
};

const STATUS_TEXT: Record<string, string> = {
  queued: "排队中",
  processing: "生成中",
  done: "完成",
  failed: "失败",
};

export default function StudentExports({ courseId }: { courseId: string }) {
  const [format, setFormat] = useState("both");
  const [job, setJob] = useState<ExportJob | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const timerRef = useRef<number | null>(null);

  const stopPolling = () => {
    if (timerRef.current !== null) {
      window.clearTimeout(timerRef.current);
      timerRef.current = null;
    }
  };

  useEffect(() => stopPolling, []);

  const poll = (id: string) => {
    stopPolling();
    const tick = async () => {
      try {
        const data = await apiJson<ExportJob>(`/exports/${id}`);
        setJob(data);
        if (data.status === "queued" || data.status === "processing") {
          timerRef.current = window.setTimeout(() => void tick(), 1500);
        }
      } catch (e) {
        setError(e instanceof Error ? e.message : String(e));
      }
    };
    void tick();
  };

  const create = async (type: "gradebook" | "submissions") => {
    stopPolling();
    setBusy(true);
    setError("");
    setNotice("");
    try {
      const data = await apiJson<ExportJob>("/exports", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ type, format, courseId }),
      });
      setJob(data);
      setNotice("导出任务已创建，正在后台生成");
      poll(data.id);
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  };

  const retry = async () => {
    if (!job) return;
    stopPolling();
    setError("");
    try {
      const data = await apiJson<ExportJob>(`/exports/${job.id}/retry`, { method: "POST" });
      setJob(data);
      setNotice("导出任务已重新排队");
      poll(data.id);
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    }
  };

  const download = async () => {
    if (!job) return;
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

  return (
    <div className="stu-export">
      <div className="stu-export-row">
        <label className="stu-inline-field">
          导出格式
          <select value={format} onChange={(event) => setFormat(event.target.value)}>
            <option value="xlsx">XLSX</option>
            <option value="csv">CSV</option>
            <option value="both">XLSX + CSV（ZIP）</option>
          </select>
        </label>
        <button type="button" className="stu-btn stu-btn-outline stu-btn-small" disabled={busy} onClick={() => void create("gradebook")}>
          {busy ? "创建中…" : "成绩单"}
        </button>
        <button type="button" className="stu-btn stu-btn-outline stu-btn-small" disabled={busy} onClick={() => void create("submissions")}>
          {busy ? "创建中…" : "提交明细"}
        </button>
      </div>
      {job && (
        <div className="stu-export-status">
          <span>导出任务：{STATUS_TEXT[job.status] ?? job.status}</span>
          {job.status === "done" && job.downloadAvailable && (
            <button type="button" className="stu-btn stu-btn-text stu-btn-small" onClick={() => void download()}>下载</button>
          )}
          {job.status === "failed" && (
            <>
              <span className="stu-export-error">{job.error ?? "失败"}</span>
              <button type="button" className="stu-btn stu-btn-text stu-btn-small" onClick={() => void retry()}>重试</button>
            </>
          )}
        </div>
      )}
      {error && <div className="stu-alert stu-alert-error">{error}</div>}
      {notice && <div className="stu-alert stu-alert-success">{notice}</div>}
    </div>
  );
}
