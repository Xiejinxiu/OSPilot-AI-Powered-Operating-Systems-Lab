import { useEffect, useState } from "react";

import { authFetch, setToken } from "./api";

function friendlyError(detail: string): string {
  const labels: Record<string, string> = {
    "old password incorrect": "原密码不正确",
    "new password must not be blank": "新密码不能为空",
    "new password must differ from the old password": "新密码不能与原密码相同",
    "request validation failed": "密码格式不符合要求",
  };
  return labels[detail] ?? detail;
}

export default function ChangePasswordDialog({
  open,
  onClose,
  onChanged,
}: {
  open: boolean;
  onClose: () => void;
  onChanged: () => void;
}) {
  const [oldPassword, setOldPassword] = useState("");
  const [newPassword, setNewPassword] = useState("");
  const [confirmPassword, setConfirmPassword] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    if (!open) return;
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape" && !busy) onClose();
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [open, busy, onClose]);

  useEffect(() => {
    if (!open) {
      setOldPassword("");
      setNewPassword("");
      setConfirmPassword("");
      setError("");
      setBusy(false);
    }
  }, [open]);

  if (!open) return null;

  const submit = async () => {
    setError("");
    if (!oldPassword) {
      setError("请输入原密码");
      return;
    }
    if (newPassword.length < 8) {
      setError("新密码至少 8 位");
      return;
    }
    if (newPassword.length > 128) {
      setError("新密码不能超过 128 位");
      return;
    }
    if (!newPassword.trim()) {
      setError("新密码不能为空");
      return;
    }
    if (newPassword !== confirmPassword) {
      setError("两次输入的新密码不一致");
      return;
    }
    if (newPassword === oldPassword) {
      setError("新密码不能与原密码相同");
      return;
    }
    setBusy(true);
    try {
      const response = await authFetch("/auth/change-password", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ oldPassword, newPassword }),
      });
      if (!response.ok) {
        const body = await response.json().catch(() => ({}));
        if (response.status === 401) throw new Error("登录已过期，请重新登录");
        throw new Error(friendlyError(String(body.detail ?? "修改失败")));
      }
      setToken(null);
      onChanged();
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
      setBusy(false);
    }
  };

  return (
    <div
      className="pw-dialog-mask"
      role="presentation"
      onMouseDown={(event) => {
        if (event.target === event.currentTarget && !busy) onClose();
      }}
    >
      <div className="pw-dialog" role="dialog" aria-modal="true" aria-labelledby="pw-dialog-title">
        <div className="pw-dialog-head">
          <h2 id="pw-dialog-title">修改密码</h2>
          <button type="button" className="pw-dialog-close" onClick={onClose} disabled={busy} aria-label="关闭">
            ×
          </button>
        </div>
        <p className="pw-dialog-hint">修改成功后，当前账号在所有设备上的登录都会失效，需要使用新密码重新登录。</p>
        {error && <div className="stu-alert stu-alert-error">{error}</div>}
        <label className="pw-field">
          <span>原密码</span>
          <input
            type="password"
            autoComplete="current-password"
            value={oldPassword}
            disabled={busy}
            autoFocus
            onChange={(event) => setOldPassword(event.target.value)}
          />
        </label>
        <label className="pw-field">
          <span>新密码</span>
          <input
            type="password"
            autoComplete="new-password"
            placeholder="至少 8 位"
            value={newPassword}
            disabled={busy}
            onChange={(event) => setNewPassword(event.target.value)}
          />
        </label>
        <label className="pw-field">
          <span>确认新密码</span>
          <input
            type="password"
            autoComplete="new-password"
            value={confirmPassword}
            disabled={busy}
            onChange={(event) => setConfirmPassword(event.target.value)}
            onKeyDown={(event) => {
              if (event.key === "Enter" && !busy) void submit();
            }}
          />
        </label>
        <div className="pw-dialog-foot">
          <button type="button" className="secondary" onClick={onClose} disabled={busy}>
            取消
          </button>
          <button type="button" onClick={() => void submit()} disabled={busy}>
            {busy ? "修改中…" : "确认修改"}
          </button>
        </div>
      </div>
    </div>
  );
}
