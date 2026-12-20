import { useEffect, useState } from "react";

import { apiJson } from "./api";

type AdminUser = {
  id: string;
  username: string;
  displayName: string;
  isActive: boolean;
  mustChangePassword: boolean;
  roles: string[];
  createdAt: string | null;
};

type AdminRole = { id: string; code: string; name: string };

type EnvProfile = {
  id: string;
  code: string;
  version: number;
  name: string;
  description: string;
  terminalImage: string;
  ideImage: string;
  toolchainImage: string;
  status: string;
  createdAt: string | null;
};

type Tab = "users" | "profiles" | "settings";

function errorText(error: unknown): string {
  return error instanceof Error ? error.message : String(error);
}

export default function AdminWorkspace() {
  const [tab, setTab] = useState<Tab>("users");
  const [users, setUsers] = useState<AdminUser[]>([]);
  const [roles, setRoles] = useState<AdminRole[]>([]);
  const [profiles, setProfiles] = useState<EnvProfile[]>([]);
  const [settingsText, setSettingsText] = useState("{}");
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [busy, setBusy] = useState(false);

  const [newUsername, setNewUsername] = useState("");
  const [newDisplayName, setNewDisplayName] = useState("");
  const [newPassword, setNewPassword] = useState("");
  const [newRoles, setNewRoles] = useState<string[]>(["teacher"]);

  const [profileCode, setProfileCode] = useState("");
  const [profileName, setProfileName] = useState("");
  const [profileDescription, setProfileDescription] = useState("");
  const [profileTerminal, setProfileTerminal] = useState("ospilot-toolchain:dev");
  const [profileIde, setProfileIde] = useState("ospilot-ide:dev");
  const [profileToolchain, setProfileToolchain] = useState("ospilot-toolchain:dev");

  const loadUsers = async () => {
    const [userRows, roleRows] = await Promise.all([
      apiJson<AdminUser[]>("/admin/users"),
      apiJson<AdminRole[]>("/admin/roles"),
    ]);
    setUsers(userRows);
    setRoles(roleRows);
    setNewRoles((previous) => (previous.length > 0 ? previous : ["teacher"]));
  };

  const loadProfiles = async () => {
    setProfiles(await apiJson<EnvProfile[]>("/admin/env-profiles"));
  };

  const loadSettings = async () => {
    const data = await apiJson<{ settings: Record<string, unknown> }>("/admin/settings");
    setSettingsText(JSON.stringify(data.settings ?? {}, null, 2));
  };

  const refresh = async (which: Tab = tab) => {
    setBusy(true);
    setError("");
    try {
      if (which === "users") await loadUsers();
      else if (which === "profiles") await loadProfiles();
      else await loadSettings();
    } catch (e) {
      setError(errorText(e));
    } finally {
      setBusy(false);
    }
  };

  useEffect(() => {
    void refresh(tab);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [tab]);

  const createUser = async () => {
    setBusy(true);
    setError("");
    setNotice("");
    try {
      const result = await apiJson<AdminUser & { temporaryPassword?: string }>("/admin/users", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          username: newUsername,
          displayName: newDisplayName,
          password: newPassword || undefined,
          roles: newRoles,
        }),
      });
      setNotice(
        `已创建账号 ${result.username}${result.temporaryPassword ? `，临时密码：${result.temporaryPassword}` : ""}`,
      );
      setNewUsername("");
      setNewDisplayName("");
      setNewPassword("");
      await loadUsers();
    } catch (e) {
      setError(errorText(e));
    } finally {
      setBusy(false);
    }
  };

  const updateUser = async (user: AdminUser, patch: Partial<AdminUser>) => {
    const next = { ...user, ...patch };
    setBusy(true);
    setError("");
    setNotice("");
    try {
      const result = await apiJson<AdminUser>(`/admin/users/${user.id}`, {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          displayName: next.displayName,
          isActive: next.isActive,
          roles: next.roles,
        }),
      });
      setUsers((rows) => rows.map((row) => (row.id === result.id ? result : row)));
      setNotice(`账号 ${result.username} 已更新`);
    } catch (e) {
      setError(errorText(e));
      await loadUsers();
    } finally {
      setBusy(false);
    }
  };

  const resetPassword = async (user: AdminUser) => {
    setBusy(true);
    setError("");
    setNotice("");
    try {
      const result = await apiJson<{ username: string; temporaryPassword: string }>(
        `/users/${user.id}/reset-password`,
        { method: "POST" },
      );
      setNotice(`账号 ${result.username} 临时密码：${result.temporaryPassword}`);
    } catch (e) {
      setError(errorText(e));
    } finally {
      setBusy(false);
    }
  };

  const createProfile = async () => {
    setBusy(true);
    setError("");
    setNotice("");
    try {
      const result = await apiJson<EnvProfile>("/admin/env-profiles", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          code: profileCode,
          name: profileName,
          description: profileDescription,
          terminalImage: profileTerminal,
          ideImage: profileIde,
          toolchainImage: profileToolchain,
        }),
      });
      setNotice(`已创建环境档案 ${result.code} v${result.version}；旧活动版本已归档，已有题目版本继续使用各自快照`);
      setProfileCode("");
      setProfileName("");
      setProfileDescription("");
      await loadProfiles();
    } catch (e) {
      setError(errorText(e));
    } finally {
      setBusy(false);
    }
  };

  const archiveProfile = async (profile: EnvProfile) => {
    if (!window.confirm(`归档 ${profile.code} v${profile.version}？`)) return;
    setBusy(true);
    setError("");
    setNotice("");
    try {
      await apiJson(`/admin/env-profiles/${profile.id}/archive`, { method: "POST" });
      setNotice(`已归档 ${profile.code} v${profile.version}`);
      await loadProfiles();
    } catch (e) {
      setError(errorText(e));
    } finally {
      setBusy(false);
    }
  };

  const saveSettings = async () => {
    let parsed: Record<string, unknown>;
    try {
      parsed = JSON.parse(settingsText) as Record<string, unknown>;
      if (!parsed || Array.isArray(parsed) || typeof parsed !== "object") throw new Error("设置必须是 JSON 对象");
    } catch (e) {
      setError(errorText(e));
      return;
    }
    setBusy(true);
    setError("");
    setNotice("");
    try {
      const result = await apiJson<{ settings: Record<string, unknown> }>("/admin/settings", {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ settings: parsed }),
      });
      setSettingsText(JSON.stringify(result.settings ?? {}, null, 2));
      setNotice("平台设置已保存");
    } catch (e) {
      setError(errorText(e));
    } finally {
      setBusy(false);
    }
  };

  return (
    <>
      <div className="card">
        <div className="row space">
          <div>
            <h2 style={{ margin: "0 0 4px" }}>系统管理</h2>
            <div className="muted">账号与角色、环境档案、平台设置</div>
          </div>
          <div className="row">
            <button className={tab === "users" ? "" : "secondary"} onClick={() => setTab("users")}>账号与角色</button>
            <button className={tab === "profiles" ? "" : "secondary"} onClick={() => setTab("profiles")}>环境档案</button>
            <button className={tab === "settings" ? "" : "secondary"} onClick={() => setTab("settings")}>平台设置</button>
          </div>
        </div>
        {error && <div className="error" style={{ marginTop: 12 }}>{error}</div>}
        {notice && <div className="success" style={{ marginTop: 12 }}>{notice}</div>}
      </div>

      {tab === "users" && (
        <>
          <div className="card">
            <h3 style={{ marginTop: 0 }}>创建账号</h3>
            <div className="row" style={{ flexWrap: "wrap", alignItems: "flex-end" }}>
              <label>
                <div className="muted">用户名</div>
                <input value={newUsername} onChange={(event) => setNewUsername(event.target.value)} />
              </label>
              <label>
                <div className="muted">显示名</div>
                <input value={newDisplayName} onChange={(event) => setNewDisplayName(event.target.value)} />
              </label>
              <label>
                <div className="muted">初始密码（留空则生成）</div>
                <input
                  type="password"
                  value={newPassword}
                  onChange={(event) => setNewPassword(event.target.value)}
                />
              </label>
              <div className="row">
                {roles.map((role) => (
                  <label className="row" key={role.id}>
                    <input
                      type="checkbox"
                      checked={newRoles.includes(role.code)}
                      onChange={(event) =>
                        setNewRoles((previous) =>
                          event.target.checked
                            ? [...new Set([...previous, role.code])]
                            : previous.filter((code) => code !== role.code),
                        )
                      }
                    />
                    {role.name}
                  </label>
                ))}
              </div>
              <button disabled={busy || !newUsername || !newDisplayName} onClick={() => void createUser()}>
                创建
              </button>
            </div>
            <div className="muted" style={{ marginTop: 6 }}>新账号首次登录必须修改密码。</div>
          </div>

          <div className="card">
            <div className="row space">
              <h3 style={{ margin: 0 }}>账号</h3>
              <button className="secondary" disabled={busy} onClick={() => void refresh("users")}>刷新</button>
            </div>
            <table style={{ marginTop: 12 }}>
              <thead><tr><th>用户名</th><th>显示名</th><th>角色</th><th>状态</th><th>操作</th></tr></thead>
              <tbody>
                {users.map((user) => (
                  <tr key={user.id}>
                    <td>{user.username}</td>
                    <td>
                      <input
                        value={user.displayName}
                        onChange={(event) => setUsers((rows) => rows.map((row) => (row.id === user.id ? { ...row, displayName: event.target.value } : row)))}
                      />
                    </td>
                    <td>
                      <div className="row" style={{ flexWrap: "wrap" }}>
                        {roles.map((role) => (
                          <label className="row" key={role.id}>
                            <input
                              type="checkbox"
                              checked={user.roles.includes(role.code)}
                              onChange={(event) =>
                                setUsers((rows) =>
                                  rows.map((row) =>
                                    row.id === user.id
                                      ? {
                                          ...row,
                                          roles: event.target.checked
                                            ? [...new Set([...row.roles, role.code])]
                                            : row.roles.filter((code) => code !== role.code),
                                        }
                                      : row,
                                  ),
                                )
                              }
                            />
                            {role.code}
                          </label>
                        ))}
                      </div>
                    </td>
                    <td>
                      <label className="row">
                        <input
                          type="checkbox"
                          checked={user.isActive}
                          onChange={(event) => setUsers((rows) => rows.map((row) => (row.id === user.id ? { ...row, isActive: event.target.checked } : row)))}
                        />
                        {user.isActive ? "启用" : "停用"}
                      </label>
                      {user.mustChangePassword && <div className="muted">待改密码</div>}
                    </td>
                    <td>
                      <div className="row">
                        <button disabled={busy} onClick={() => void updateUser(user, {})}>保存</button>
                        <button className="secondary" disabled={busy} onClick={() => void resetPassword(user)}>重置密码</button>
                      </div>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </>
      )}

      {tab === "profiles" && (
        <>
          <div className="card">
            <h3 style={{ marginTop: 0 }}>新建环境档案版本</h3>
            <div className="row" style={{ flexWrap: "wrap", alignItems: "flex-end" }}>
              <label>
                <div className="muted">code</div>
                <input value={profileCode} onChange={(event) => setProfileCode(event.target.value)} />
              </label>
              <label>
                <div className="muted">名称</div>
                <input value={profileName} onChange={(event) => setProfileName(event.target.value)} />
              </label>
              <label>
                <div className="muted">终端镜像</div>
                <input value={profileTerminal} onChange={(event) => setProfileTerminal(event.target.value)} />
              </label>
              <label>
                <div className="muted">IDE 镜像</div>
                <input value={profileIde} onChange={(event) => setProfileIde(event.target.value)} />
              </label>
              <label>
                <div className="muted">判分工具链镜像</div>
                <input value={profileToolchain} onChange={(event) => setProfileToolchain(event.target.value)} />
              </label>
            </div>
            <div className="row" style={{ marginTop: 10 }}>
              <label style={{ flex: 1 }}>
                <div className="muted">说明</div>
                <input value={profileDescription} onChange={(event) => setProfileDescription(event.target.value)} />
              </label>
              <button disabled={busy || !profileCode || !profileName} onClick={() => void createProfile()}>创建新版本</button>
            </div>
            <div className="muted" style={{ marginTop: 6 }}>
              已发布档案不原地修改镜像；新建同 code 版本会自动归档旧活动版本。题目版本创建时冻结当前档案快照。
            </div>
          </div>
          <div className="card">
            <div className="row space">
              <h3 style={{ margin: 0 }}>环境档案</h3>
              <button className="secondary" disabled={busy} onClick={() => void refresh("profiles")}>刷新</button>
            </div>
            <table style={{ marginTop: 12 }}>
              <thead><tr><th>code</th><th>版本</th><th>名称</th><th>终端镜像</th><th>IDE 镜像</th><th>判分镜像</th><th>状态</th><th>操作</th></tr></thead>
              <tbody>
                {profiles.map((profile) => (
                  <tr key={profile.id}>
                    <td>{profile.code}</td>
                    <td>v{profile.version}</td>
                    <td>{profile.name}</td>
                    <td>{profile.terminalImage}</td>
                    <td>{profile.ideImage}</td>
                    <td>{profile.toolchainImage}</td>
                    <td>{profile.status}</td>
                    <td>
                      {profile.status === "active" && (
                        <button className="secondary" disabled={busy} onClick={() => void archiveProfile(profile)}>归档</button>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </>
      )}

      {tab === "settings" && (
        <div className="card">
          <div className="row space">
            <h3 style={{ margin: 0 }}>平台设置</h3>
            <button className="secondary" disabled={busy} onClick={() => void refresh("settings")}>刷新</button>
          </div>
          <p className="muted">以 JSON 对象保存平台级配置键值；值为 null 时删除该键。</p>
          <textarea
            rows={14}
            value={settingsText}
            onChange={(event) => setSettingsText(event.target.value)}
            style={{ width: "100%", fontFamily: "monospace" }}
          />
          <div className="row" style={{ marginTop: 10 }}>
            <button disabled={busy} onClick={() => void saveSettings()}>保存设置</button>
          </div>
        </div>
      )}
    </>
  );
}
