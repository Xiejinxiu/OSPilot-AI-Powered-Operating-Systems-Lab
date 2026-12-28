import { useEffect, useState } from "react";

import { API, authFetch, setToken } from "./api";

type InviteUser = {
  id: string;
  username: string;
  displayName: string;
  mustChangePassword: boolean;
  roles: ("student" | "teacher" | "admin")[];
};

type InvitePreview = {
  valid: boolean;
  reason?: string;
  course?: { id: string; code: string; title: string; term: string };
  createdByName?: string | null;
  expiresAt?: string;
  maxUses?: number;
  usedCount?: number;
  remainingUses?: number;
};

function inviteTokenFromHash(): string {
  const raw = window.location.hash.replace(/^#/, "");
  if (!raw) return "";
  if (raw.includes("=")) {
    return new URLSearchParams(raw).get("t") ?? "";
  }
  try {
    return decodeURIComponent(raw);
  } catch {
    return raw;
  }
}

function invalidReasonText(reason: string): string {
  const labels: Record<string, string> = {
    invalid: "邀请链接无效，请确认链接是否完整",
    expired: "邀请链接已过期，请联系任课教师重新生成",
    revoked: "邀请链接已被撤销",
    exhausted: "邀请链接使用人数已达上限",
    course_not_active: "课程当前未开放加入",
  };
  return labels[reason] ?? "邀请链接当前不可用";
}

function acceptErrorText(detail: string): string {
  const labels: Record<string, string> = {
    invite_invalid: "邀请链接无效",
    invite_expired: "邀请链接已过期，请联系任课教师重新生成",
    invite_revoked: "邀请链接已被撤销",
    invite_exhausted: "邀请链接使用人数已达上限",
    course_not_active: "课程当前未开放加入",
    account_not_student: "当前登录账号不是学生账号，不能通过邀请加入课程",
    enrollment_conflict: "该账号在本课程中已有其他身份，无法以学生身份加入",
    "authentication required": "请先登录后再加入课程",
    "access session revoked": "登录已过期，请重新登录",
  };
  return labels[detail] ?? detail;
}

function loginErrorText(response: Response, detail: string): string {
  if (response.status === 429) return "尝试次数过多，请稍后再试";
  if (detail === "invalid credentials") return "账号或密码错误；如尚无平台账号，请联系任课教师或管理员创建";
  return detail || "登录失败";
}

function formatTime(value?: string): string {
  if (!value) return "";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return value;
  return date.toLocaleString("zh-CN", {
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
    hour12: false,
  });
}

export default function InviteJoinPage({
  user,
  onLoggedIn,
}: {
  user: InviteUser | null;
  onLoggedIn: (user: InviteUser) => void;
}) {
  const token = inviteTokenFromHash();
  const [preview, setPreview] = useState<InvitePreview | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");

  useEffect(() => {
    let cancelled = false;
    const load = async () => {
      if (!token) {
        setPreview({ valid: false, reason: "invalid" });
        setLoading(false);
        return;
      }
      try {
        const response = await fetch(`${API}/invites/preview`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ token }),
        });
        if (!response.ok) throw new Error("preview failed");
        const data = (await response.json()) as InvitePreview;
        if (!cancelled) setPreview(data);
      } catch {
        if (!cancelled) setError("无法加载邀请信息，请检查网络后重试");
      } finally {
        if (!cancelled) setLoading(false);
      }
    };
    void load();
    return () => {
      cancelled = true;
    };
  }, [token]);

  const accept = async () => {
    setBusy(true);
    setError("");
    try {
      const response = await authFetch("/invites/accept", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ token }),
      });
      if (!response.ok) {
        const body = await response.json().catch(() => ({}));
        if (response.status === 401) {
          setToken(null);
          if (user) window.location.reload();
          throw new Error("登录已过期，请重新登录后加入课程");
        }
        throw new Error(acceptErrorText(String(body.detail ?? "加入课程失败")));
      }
      window.location.replace("/");
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
      setBusy(false);
    }
  };

  const loginAndAccept = async () => {
    if (!username.trim() || !password) {
      setError("请输入账号和密码");
      return;
    }
    setBusy(true);
    setError("");
    try {
      const response = await fetch(`${API}/auth/login`, {
        method: "POST",
        credentials: "include",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ username: username.trim(), password }),
      });
      const body = await response.json().catch(() => ({}));
      if (!response.ok) {
        throw new Error(loginErrorText(response, String(body.detail ?? "")));
      }
      setToken(body.accessToken);
      onLoggedIn(body.user as InviteUser);
      await accept();
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
      setBusy(false);
    }
  };

  const logoutAndRetry = async () => {
    try {
      await authFetch("/auth/logout", { method: "POST" });
    } catch {
      // Local state must still be cleared.
    }
    setToken(null);
    window.location.reload();
  };

  const course = preview?.valid ? preview.course : undefined;
  const pureStudent = user ? user.roles.length === 1 && user.roles[0] === "student" : false;

  return (
    <div className="stu-login-page">
      <div className="stu-login-card stu-login-card-single">
        <div className="stu-login-form">
          <div className="stu-kicker">COURSE INVITE · 课程邀请</div>
          {loading ? (
            <h2>正在加载邀请信息…</h2>
          ) : !preview?.valid ? (
            <>
              <h2>邀请不可用</h2>
              <div className="stu-alert stu-alert-error">
                {invalidReasonText(preview?.reason ?? "invalid")}
              </div>
              <button
                type="button"
                className="stu-btn stu-btn-outline stu-btn-block"
                onClick={() => window.location.replace("/")}
              >
                前往登录页
              </button>
            </>
          ) : (
            <>
              <h2>加入课程</h2>
              <p className="stu-login-hint">
                你正在通过邀请加入以下课程。邀请仅对已有平台账号的学生开放，未注册账号不会自动创建。
              </p>
              {error && <div className="stu-alert stu-alert-error">{error}</div>}
              <div className="invite-course-card">
                <span className="invite-course-code">{course?.code}</span>
                <strong>{course?.title}</strong>
                <div className="invite-course-meta">
                  {course?.term && <span>学期 {course.term}</span>}
                  {preview.createdByName && <span>邀请人 {preview.createdByName}</span>}
                  {preview.expiresAt && <span>有效期至 {formatTime(preview.expiresAt)}</span>}
                  {typeof preview.remainingUses === "number" && (
                    <span>剩余名额 {preview.remainingUses}</span>
                  )}
                </div>
              </div>

              {user ? (
                <>
                  <div className="invite-account-row">
                    <span>当前登录账号</span>
                    <strong>{user.displayName || user.username}</strong>
                    <span className="stu-mono">{user.username}</span>
                  </div>
                  {pureStudent ? (
                    <button
                      type="button"
                      className="stu-btn stu-btn-primary stu-btn-block"
                      disabled={busy}
                      onClick={() => void accept()}
                    >
                      {busy ? "正在加入…" : "确认加入课程"}
                    </button>
                  ) : (
                    <div className="stu-alert stu-alert-error">
                      当前登录账号不是学生账号，不能通过邀请加入课程。请退出后使用学生账号登录。
                    </div>
                  )}
                  <button
                    type="button"
                    className="stu-btn stu-btn-outline stu-btn-block"
                    disabled={busy}
                    onClick={() => void logoutAndRetry()}
                  >
                    退出当前账号
                  </button>
                </>
              ) : (
                <>
                  <label className="stu-field">
                    <span>学号 / 账号</span>
                    <input
                      value={username}
                      disabled={busy}
                      placeholder="输入已有平台账号"
                      autoFocus
                      onChange={(event) => setUsername(event.target.value)}
                    />
                  </label>
                  <label className="stu-field">
                    <span>密码</span>
                    <input
                      type="password"
                      value={password}
                      disabled={busy}
                      placeholder="输入账号密码"
                      onChange={(event) => setPassword(event.target.value)}
                      onKeyDown={(event) => {
                        if (event.key === "Enter" && !busy) void loginAndAccept();
                      }}
                    />
                  </label>
                  <button
                    type="button"
                    className="stu-btn stu-btn-primary stu-btn-block"
                    disabled={busy || !username || !password}
                    onClick={() => void loginAndAccept()}
                  >
                    {busy ? "正在登录并加入…" : "登录并加入课程"}
                  </button>
                  <p className="stu-login-foot">
                    尚无平台账号？请联系任课教师或管理员先创建账号，再打开此邀请链接。
                  </p>
                </>
              )}
            </>
          )}
        </div>
      </div>
    </div>
  );
}
