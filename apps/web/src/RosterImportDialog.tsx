import { useEffect, useRef, useState, type DragEvent } from "react";

import { apiJson, authFetch } from "./api";
import { Alert, Dialog, Icon, Tag, errorText, formatBytes } from "./ConsoleUI";

export type RosterImportConflict = {
  row: number;
  student_no: string;
  reason: string;
  existingRoles?: string[];
};

export type RosterImportResult = {
  total: number;
  processed: number;
  created: { username: string; initialPassword: string }[];
  createdCount: number;
  existing: number;
  enrolled: number;
  updated: number;
  skipped: number;
  conflicts: RosterImportConflict[];
};

export type RosterAddStudentResult = {
  userId: string;
  username: string;
  displayName: string;
  created: boolean;
  enrolled: boolean;
  alreadyEnrolled: boolean;
  courseRole: string;
  initialPassword?: string;
};

export type RosterCourseOption = {
  id: string;
  code: string;
  title: string;
  status: string;
};

const MAX_ROSTER_BYTES = 2 * 1024 * 1024;

export function rosterConflictText(reason: string): string {
  const labels: Record<string, string> = {
    existing_non_student_account: "账号已是教师/管理员等非学生角色",
    account_inactive: "账号已停用",
    existing_non_student_enrollment: "该账号在本课程中已有非学生身份",
    duplicate_student_no_in_file: "文件中重复学号（仅首条有效行生效）",
    missing_student_no: "缺少学号",
    missing_name: "缺少姓名",
    field_too_long: "学号或姓名超过 128 字符",
    invalid_student_no: "学号格式不符合要求",
    invalid_name: "姓名包含非法字符",
  };
  return labels[reason] ?? reason;
}

function importErrorText(detail: string): string {
  const labels: Record<string, string> = {
    "roster too large": "文件超过 2 MB 上限",
    unsupported_encoding: "文件编码无法识别，请使用 UTF-8（带 BOM）或 GB18030 编码的 CSV",
    "invalid CSV": "CSV 语法错误，请检查引号、逗号与换行",
    "CSV must contain student_no and name columns": "CSV 表头必须包含 student_no 和 name 两列",
    "course is archived": "课程已归档，不能导入名册",
    "course roster access denied": "无权导入该课程名册",
    "teachers may only use safe import mode": "教师只能使用安全模式导入",
    "mode must be safe or update_profile": "导入模式无效",
    "course not found": "课程不存在",
    "roster changed during import; retry the import": "名册发生并发变更，请重试导入",
    "invalid courseId": "目标课程无效",
    "student role missing": "系统缺少 student 角色，请联系管理员",
  };
  return labels[detail] ?? detail;
}

function manualAddErrorText(detail: string): string {
  const labels: Record<string, string> = {
    missing_student_no: "请输入学号",
    invalid_student_no: "学号格式需为 1–128 位字母、数字、点（.）、下划线（_）或连字符（-）",
    missing_name: "请输入姓名",
    invalid_name: "姓名不能包含换行或控制字符",
    field_too_long: "学号或姓名超过 128 字符",
    existing_non_student_account: "该学号已是教师/管理员等非学生账号，不能加入学生名册",
    account_inactive: "该学号对应的账号已停用，无法加入课程",
    existing_non_student_enrollment: "该账号在本课程中已有非学生身份（如负责教师），不能转为学生",
    "course is archived": "课程已归档，不能添加学生",
    "course roster access denied": "无权管理该课程名册",
    "course not found": "课程不存在",
    "roster changed during import; retry the import": "名册发生并发变更，请重试",
    "student role missing": "系统缺少 student 角色，请联系管理员",
  };
  return labels[detail] ?? detail;
}

async function responseError(response: Response): Promise<string> {
  try {
    const body = (await response.json()) as { detail?: unknown };
    return String(body.detail ?? response.status);
  } catch {
    return String(response.status);
  }
}

async function copyText(value: string): Promise<boolean> {
  try {
    if (navigator.clipboard?.writeText) {
      await navigator.clipboard.writeText(value);
      return true;
    }
  } catch {
    // fall through to the legacy path
  }
  try {
    const area = document.createElement("textarea");
    area.value = value;
    area.style.position = "fixed";
    area.style.opacity = "0";
    document.body.appendChild(area);
    area.select();
    const ok = document.execCommand("copy");
    document.body.removeChild(area);
    return ok;
  } catch {
    return false;
  }
}

function escapeCsvCell(value: string): string {
  return /[",\r\n]/.test(value) ? `"${value.replace(/"/g, '""')}"` : value;
}

function downloadBlob(blob: Blob, filename: string) {
  const url = URL.createObjectURL(blob);
  const anchor = document.createElement("a");
  anchor.href = url;
  anchor.download = filename;
  document.body.appendChild(anchor);
  anchor.click();
  document.body.removeChild(anchor);
  URL.revokeObjectURL(url);
}

function TemplateFormatPanel() {
  return (
    <div className="roster-template-panel">
      <div className="roster-template-table-wrap">
        <table>
          <thead>
            <tr>
              <th>列名</th>
              <th>中文含义</th>
              <th>类型</th>
              <th>必填</th>
              <th>长度</th>
              <th>规则</th>
              <th>示例</th>
            </tr>
          </thead>
          <tbody>
            <tr>
              <td>
                <code>student_no</code>
              </td>
              <td>学号 / 登录用户名</td>
              <td>文本</td>
              <td>是</td>
              <td>1–128 字符</td>
              <td>唯一；区分大小写；保留前导零；仅允许字母、数字、点（.）、下划线（_）、连字符（-）</td>
              <td>
                <code>2024001</code>
              </td>
            </tr>
            <tr>
              <td>
                <code>name</code>
              </td>
              <td>姓名 / 显示名</td>
              <td>文本</td>
              <td>是</td>
              <td>1–128 字符</td>
              <td>不允许空白或换行；允许重名；中英文均可</td>
              <td>张三</td>
            </tr>
          </tbody>
        </table>
      </div>
      <div className="roster-template-sample">
        <span>示例（仅用于查看，模板文件只包含表头）：</span>
        <pre>{`student_no,name
2024001,张三
2024002,李四`}</pre>
      </div>
      <ul className="roster-template-notes">
        <li>CSV 格式，UTF-8（带 BOM）或 GB18030 编码均可，文件不超过 2 MB，一行一名学生。</li>
        <li>
          第 1 行必须是表头 <code>student_no,name</code>，不要添加标题行或修改列名；多余列会被忽略。
        </li>
        <li>Excel 中请将学号列设为“文本”格式，避免前导零丢失或长数字变成科学计数法。</li>
        <li>初始密码由系统自动生成，不在 CSV 中填写。</li>
      </ul>
    </div>
  );
}

export function RosterImportDialog({
  open,
  title,
  importPath,
  templatePath,
  allowModeSelect,
  courseSelector,
  onClose,
  onImported,
}: {
  open: boolean;
  title: string;
  importPath: string;
  templatePath: string;
  allowModeSelect: boolean;
  courseSelector?: {
    value: string;
    onChange: (value: string) => void;
    courses: RosterCourseOption[];
  };
  onClose: () => void;
  onImported?: (result: RosterImportResult) => void;
}) {
  const [step, setStep] = useState<"select" | "result">("select");
  const [mode, setMode] = useState<"safe" | "update_profile">("safe");
  const [file, setFile] = useState<File | null>(null);
  const [fileError, setFileError] = useState("");
  const [fileChecking, setFileChecking] = useState(false);
  const [fileInputKey, setFileInputKey] = useState(0);
  const [dragging, setDragging] = useState(false);
  const [showTemplate, setShowTemplate] = useState(false);
  const [importing, setImporting] = useState(false);
  const [error, setError] = useState("");
  const [result, setResult] = useState<RosterImportResult | null>(null);
  const [credentialsHandled, setCredentialsHandled] = useState(false);
  const [credentialsNotice, setCredentialsNotice] = useState("");
  const fileInputRef = useRef<HTMLInputElement>(null);

  useEffect(() => {
    if (!open) return;
    setStep("select");
    setMode("safe");
    setFile(null);
    setFileError("");
    setFileChecking(false);
    setFileInputKey((key) => key + 1);
    setDragging(false);
    setShowTemplate(false);
    setImporting(false);
    setError("");
    setResult(null);
    setCredentialsHandled(false);
    setCredentialsNotice("");
  }, [open]);

  const clearFile = () => {
    setFile(null);
    setFileError("");
    setError("");
    setFileInputKey((key) => key + 1);
  };

  const chooseFile = async (next: File | null) => {
    setError("");
    setFileError("");
    setCredentialsNotice("");
    if (!next) {
      setFile(null);
      return;
    }
    if (!next.name.toLowerCase().endsWith(".csv")) {
      setFile(null);
      setFileError("仅支持 .csv 文件，请使用下载的 CSV 模板");
      return;
    }
    if (next.size === 0) {
      setFile(null);
      setFileError("文件为空，请选择包含表头的数据文件");
      return;
    }
    if (next.size > MAX_ROSTER_BYTES) {
      setFile(null);
      setFileError(`文件大小 ${formatBytes(next.size)} 超过 2 MB 上限`);
      return;
    }
    setFileChecking(true);
    try {
      const text = await next.text();
      const firstLine = (text.replace(/^\ufeff/, "").split(/\r?\n/, 1)[0] ?? "").trim();
      const headers = firstLine.split(",").map((cell) => cell.trim());
      if (!headers.includes("student_no") || !headers.includes("name")) {
        setFile(null);
        setFileError("CSV 表头需包含 student_no 和 name 两列，请使用模板文件");
        return;
      }
      setFile(next);
    } catch {
      setFile(null);
      setFileError("无法读取文件内容");
    } finally {
      setFileChecking(false);
    }
  };

  const onDrop = (event: DragEvent<HTMLDivElement>) => {
    event.preventDefault();
    setDragging(false);
    void chooseFile(event.dataTransfer.files?.[0] ?? null);
  };

  const downloadTemplate = async () => {
    setError("");
    try {
      const response = await authFetch(templatePath);
      if (!response.ok) throw new Error(importErrorText(await responseError(response)));
      downloadBlob(await response.blob(), "roster_template.csv");
    } catch (e) {
      setError(importErrorText(errorText(e)));
    }
  };

  const submitImport = async () => {
    if (!file) {
      setFileError("请选择 CSV 名册文件");
      return;
    }
    setImporting(true);
    setError("");
    try {
      const form = new FormData();
      form.append("file", file);
      form.append("mode", allowModeSelect ? mode : "safe");
      if (courseSelector?.value) form.append("courseId", courseSelector.value);
      const response = await authFetch(importPath, { method: "POST", body: form });
      if (!response.ok) throw new Error(importErrorText(await responseError(response)));
      const data = (await response.json()) as RosterImportResult;
      setResult(data);
      setStep("result");
      setCredentialsHandled(data.createdCount === 0);
      setCredentialsNotice("");
      onImported?.(data);
    } catch (e) {
      setError(importErrorText(errorText(e)));
    } finally {
      setImporting(false);
    }
  };

  const requestClose = () => {
    if (step === "result" && result && result.createdCount > 0 && !credentialsHandled) {
      if (!window.confirm("还有未复制或导出的初始密码，关闭后将无法再次查看。确认关闭？")) return;
    }
    onClose();
  };

  const resetForNext = () => {
    if (step === "result" && result && result.createdCount > 0 && !credentialsHandled) {
      if (!window.confirm("还有未复制或导出的初始密码，继续导入后将无法再次查看。确认继续？")) {
        return;
      }
    }
    setStep("select");
    setMode("safe");
    setFile(null);
    setFileError("");
    setFileChecking(false);
    setFileInputKey((key) => key + 1);
    setDragging(false);
    setShowTemplate(false);
    setError("");
    setResult(null);
    setCredentialsHandled(false);
    setCredentialsNotice("");
  };

  const copyAllCredentials = async () => {
    if (!result || result.created.length === 0) return;
    const text = result.created.map((item) => `${item.username}\t${item.initialPassword}`).join("\n");
    const ok = await copyText(text);
    if (ok) {
      setCredentialsHandled(true);
      setCredentialsNotice("已复制全部初始密码。");
    } else {
      setError("复制失败，请手动选中复制或导出 CSV");
    }
  };

  const exportCredentials = () => {
    if (!result || result.created.length === 0) return;
    const lines = ["username,initialPassword"];
    for (const item of result.created) {
      lines.push(`${escapeCsvCell(item.username)},${escapeCsvCell(item.initialPassword)}`);
    }
    downloadBlob(
      new Blob([`\ufeff${lines.join("\r\n")}\r\n`], { type: "text/csv;charset=utf-8" }),
      "roster_credentials.csv",
    );
    setCredentialsHandled(true);
    setCredentialsNotice("已导出凭据 CSV，请妥善保管。");
  };

  const footer =
    step === "select" ? (
      <>
        <button type="button" className="secondary" onClick={requestClose}>
          取消
        </button>
        <button type="button" disabled={importing || fileChecking || !file} onClick={() => void submitImport()}>
          {importing ? "导入中…" : "开始导入"}
        </button>
      </>
    ) : (
      <>
        <button type="button" className="secondary" onClick={resetForNext}>
          继续导入
        </button>
        <button type="button" onClick={requestClose}>
          关闭
        </button>
      </>
    );

  return (
    <Dialog open={open} title={title} onClose={requestClose} footer={footer} width={780}>
      {error && <Alert>{error}</Alert>}
      {step === "select" ? (
        <div className="roster-import">
          {courseSelector && (
            <div className="roster-import-block">
              <div className="roster-import-block-head">
                <span className="roster-import-step">目标课程</span>
              </div>
              <label className="adm-field">
                <span className="adm-field-label">导入到课程</span>
                <select
                  value={courseSelector.value}
                  onChange={(event) => courseSelector.onChange(event.target.value)}
                >
                  <option value="">不加入课程，仅创建学生账号</option>
                  {courseSelector.courses.map((course) => (
                    <option key={course.id} value={course.id} disabled={course.status === "archived"}>
                      {course.code} · {course.title}
                      {course.status === "archived" ? "（已归档，不可导入）" : ""}
                    </option>
                  ))}
                </select>
                <span className="adm-field-hint">
                  选择课程后会同时创建学生账号和选课关系；不选择时只创建学生账号，不加入任何课程。
                </span>
              </label>
            </div>
          )}

          <div className="roster-import-block">
            <div className="roster-import-block-head">
              <span className="roster-import-step">① 模板</span>
              <div className="roster-import-template-actions">
                <button type="button" className="secondary" onClick={() => void downloadTemplate()}>
                  <Icon name="download" size={14} />
                  下载 CSV 模板
                </button>
                <button
                  type="button"
                  className="adm-btn-text"
                  onClick={() => setShowTemplate((value) => !value)}
                >
                  {showTemplate ? "收起模板格式" : "查看模板格式"}
                </button>
              </div>
            </div>
            {showTemplate && <TemplateFormatPanel />}
          </div>

          <div className="roster-import-block">
            <div className="roster-import-block-head">
              <span className="roster-import-step">② 导入模式</span>
            </div>
            {allowModeSelect ? (
              <div className="roster-mode-options">
                <label className={`roster-mode-card${mode === "safe" ? " active" : ""}`}>
                  <input
                    type="radio"
                    name="roster-import-mode"
                    checked={mode === "safe"}
                    onChange={() => setMode("safe")}
                  />
                  <span>
                    <strong>安全模式（默认）</strong>
                    <span>只补充缺失的账号和选课，不覆盖已有学生姓名。</span>
                  </span>
                </label>
                <label className={`roster-mode-card${mode === "update_profile" ? " active" : ""}`}>
                  <input
                    type="radio"
                    name="roster-import-mode"
                    checked={mode === "update_profile"}
                    onChange={() => setMode("update_profile")}
                  />
                  <span>
                    <strong>更新学生姓名</strong>
                    <span>可更新已有纯学生账号的显示名；非学生或停用账号仍会跳过。</span>
                  </span>
                </label>
              </div>
            ) : (
              <p className="adm-subtle" style={{ margin: 0 }}>
                教师导入固定为安全模式：只补充账号与选课，不修改已有学生姓名。
              </p>
            )}
          </div>

          <div className="roster-import-block">
            <div className="roster-import-block-head">
              <span className="roster-import-step">③ 选择文件</span>
              <span className="adm-subtle">仅支持 CSV，≤ 2 MB</span>
            </div>
            <input
              key={fileInputKey}
              ref={fileInputRef}
              type="file"
              accept=".csv,text/csv"
              className="roster-file-input"
              onChange={(event) => {
                const next = event.target.files?.[0] ?? null;
                event.target.value = "";
                void chooseFile(next);
              }}
            />
            <div
              className={`roster-dropzone${dragging ? " is-dragging" : ""}${file ? " has-file" : ""}`}
              onDragOver={(event) => {
                event.preventDefault();
                setDragging(true);
              }}
              onDragLeave={() => setDragging(false)}
              onDrop={onDrop}
              onClick={() => {
                if (!file && !fileChecking) fileInputRef.current?.click();
              }}
            >
              {file ? (
                <div className="roster-file-card">
                  <span className="roster-file-icon">
                    <Icon name="file" size={20} />
                  </span>
                  <span className="roster-file-meta">
                    <strong>{file.name}</strong>
                    <span>{formatBytes(file.size)} · 表头校验通过</span>
                  </span>
                  <button
                    type="button"
                    className="secondary roster-file-clear"
                    aria-label="清除已选文件"
                    title="清除已选文件"
                    onClick={(event) => {
                      event.stopPropagation();
                      clearFile();
                    }}
                  >
                    <Icon name="close" size={14} />
                  </button>
                </div>
              ) : (
                <div className="roster-dropzone-empty">
                  <Icon name="upload" size={22} />
                  <div>
                    <strong>{fileChecking ? "正在校验文件…" : "拖拽 CSV 文件到这里"}</strong>
                    <span>
                      或{" "}
                      <button
                        type="button"
                        className="adm-btn-text"
                        disabled={fileChecking}
                        onClick={(event) => {
                          event.stopPropagation();
                          fileInputRef.current?.click();
                        }}
                      >
                        选择文件
                      </button>
                    </span>
                  </div>
                </div>
              )}
            </div>
            {file && (
              <div className="roster-file-actions">
                <button
                  type="button"
                  className="adm-btn-text"
                  onClick={() => fileInputRef.current?.click()}
                >
                  重新选择文件
                </button>
              </div>
            )}
            {fileError && <div className="roster-file-error">{fileError}</div>}
          </div>
        </div>
      ) : (
        result && (
          <div className="roster-result">
            <div className="roster-result-stats">
              <div className="roster-stat">
                <span>总行数</span>
                <strong>{result.total}</strong>
              </div>
              <div className="roster-stat">
                <span>处理</span>
                <strong>{result.processed}</strong>
              </div>
              <div className="roster-stat">
                <span>跳过</span>
                <strong>{result.skipped}</strong>
              </div>
              <div className="roster-stat">
                <span>新建账号</span>
                <strong>{result.createdCount}</strong>
              </div>
              <div className="roster-stat">
                <span>复用账号</span>
                <strong>{result.existing}</strong>
              </div>
              <div className="roster-stat">
                <span>新选课</span>
                <strong>{result.enrolled}</strong>
              </div>
              <div className="roster-stat">
                <span>更新姓名</span>
                <strong>{result.updated}</strong>
              </div>
            </div>

            {result.total === 0 && <Alert kind="info">文件只有表头，没有可导入的数据行。</Alert>}

            {result.conflicts.length > 0 && (
              <div className="roster-result-section">
                <div className="roster-result-section-head">
                  <h3>
                    跳过 / 冲突明细 <span>{result.skipped} 行</span>
                  </h3>
                </div>
                <div className="roster-result-table-wrap">
                  <table>
                    <thead>
                      <tr>
                        <th>CSV 行号</th>
                        <th>学号</th>
                        <th>跳过原因</th>
                        <th>现有系统角色</th>
                      </tr>
                    </thead>
                    <tbody>
                      {result.conflicts.map((item, index) => (
                        <tr key={`${item.row}-${item.student_no}-${index}`}>
                          <td className="adm-row-no">{item.row}</td>
                          <td className="adm-mono">{item.student_no || "—"}</td>
                          <td>{rosterConflictText(item.reason)}</td>
                          <td>{item.existingRoles?.join(" / ") || "—"}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </div>
            )}

            {result.created.length > 0 && (
              <div className="roster-result-section">
                <div className="roster-result-section-head">
                  <h3>
                    新建账号与初始密码 <span>仅显示一次</span>
                  </h3>
                  <div className="roster-result-actions">
                    <button
                      type="button"
                      className="secondary adm-btn-small"
                      onClick={() => void copyAllCredentials()}
                    >
                      复制全部
                    </button>
                    <button type="button" className="secondary adm-btn-small" onClick={exportCredentials}>
                      <Icon name="download" size={14} />
                      导出 CSV
                    </button>
                  </div>
                </div>
                {credentialsNotice && <Alert kind="success">{credentialsNotice}</Alert>}
                <div className="roster-result-table-wrap">
                  <table>
                    <thead>
                      <tr>
                        <th>学号 / 用户名</th>
                        <th>初始密码</th>
                      </tr>
                    </thead>
                    <tbody>
                      {result.created.map((item) => (
                        <tr key={item.username}>
                          <td className="adm-mono">{item.username}</td>
                          <td>
                            <code>{item.initialPassword}</code>
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
                <p className="adm-subtle roster-result-hint">
                  初始密码只在此处显示一次；如未保存，请在用户管理中重置密码。
                </p>
              </div>
            )}
          </div>
        )
      )}
    </Dialog>
  );
}

export function RosterAddStudentDialog({
  open,
  courseId,
  courseCode,
  onClose,
  onAdded,
}: {
  open: boolean;
  courseId: string;
  courseCode: string;
  onClose: () => void;
  onAdded?: (result: RosterAddStudentResult) => void;
}) {
  const [studentNo, setStudentNo] = useState("");
  const [name, setName] = useState("");
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");
  const [result, setResult] = useState<RosterAddStudentResult | null>(null);
  const [copied, setCopied] = useState(false);

  useEffect(() => {
    if (!open) return;
    setStudentNo("");
    setName("");
    setSaving(false);
    setError("");
    setResult(null);
    setCopied(false);
  }, [open]);

  const submit = async () => {
    if (!studentNo.trim()) {
      setError("学号不能为空");
      return;
    }
    if (!name.trim()) {
      setError("姓名不能为空");
      return;
    }
    setSaving(true);
    setError("");
    try {
      const created = await apiJson<RosterAddStudentResult>(`/courses/${courseId}/roster/students`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ studentNo: studentNo.trim(), name: name.trim() }),
      });
      setResult(created);
      setCopied(false);
      onAdded?.(created);
    } catch (e) {
      setError(manualAddErrorText(errorText(e)));
    } finally {
      setSaving(false);
    }
  };

  const copyPassword = async () => {
    if (!result?.initialPassword) return;
    const ok = await copyText(result.initialPassword);
    if (ok) setCopied(true);
    else setError("复制失败，请手动选中密码复制");
  };

  const confirmDiscardCredential = () => {
    if (!result?.created || copied) return true;
    return window.confirm("初始密码尚未复制，继续操作后将无法再次查看。确认继续？");
  };

  const resetForm = () => {
    if (!confirmDiscardCredential()) return;
    setStudentNo("");
    setName("");
    setError("");
    setResult(null);
    setCopied(false);
  };

  const requestClose = () => {
    if (!confirmDiscardCredential()) return;
    onClose();
  };

  const footer = result ? (
    <>
      <button type="button" className="secondary" onClick={resetForm}>
        继续添加
      </button>
      <button type="button" onClick={requestClose}>
        关闭
      </button>
    </>
  ) : (
    <>
      <button type="button" className="secondary" onClick={requestClose}>
        取消
      </button>
      <button type="button" disabled={saving} onClick={() => void submit()}>
        {saving ? "添加中…" : "添加学生"}
      </button>
    </>
  );

  return (
    <Dialog
      open={open}
      title={`手动添加学生 · ${courseCode}`}
      onClose={requestClose}
      footer={footer}
      width={460}
    >
      {error && <Alert>{error}</Alert>}
      {result ? (
        <div className="roster-add-result">
          <Alert kind="success">
            {result.created
              ? `已创建学生账号 ${result.username}（${result.displayName}）并加入课程。`
              : result.alreadyEnrolled
                ? `学号 ${result.username}（${result.displayName}）已在课程名册中，无需重复添加。`
                : `已将已有学生账号 ${result.username}（${result.displayName}）加入课程。`}
          </Alert>
          {!result.created && !result.alreadyEnrolled && name.trim() !== result.displayName ? (
            <p className="adm-subtle">
              复用了已有学生账号，显示名保持为“{result.displayName}”，不会被覆盖。
            </p>
          ) : null}
          {result.created && result.initialPassword && (
            <div className="roster-credential-card">
              <div>
                <span>初始密码（仅显示一次）</span>
                <code>{result.initialPassword}</code>
              </div>
              <button type="button" className="secondary adm-btn-small" onClick={() => void copyPassword()}>
                {copied ? "已复制" : "复制"}
              </button>
            </div>
          )}
        </div>
      ) : (
        <div className="roster-add-form">
          <label className="adm-field">
            <span className="adm-field-label">学号 / 用户名</span>
            <input
              value={studentNo}
              placeholder="例如 2024001"
              onChange={(event) => setStudentNo(event.target.value)}
            />
            <span className="adm-field-hint">1–128 位字母、数字、点（.）、下划线（_）或连字符（-），区分大小写。</span>
          </label>
          <label className="adm-field">
            <span className="adm-field-label">姓名</span>
            <input
              value={name}
              placeholder="例如 张三"
              onChange={(event) => setName(event.target.value)}
            />
            <span className="adm-field-hint">
              学号不存在时会创建新学生账号并生成初始密码；已存在的纯学生账号会直接加入课程，不覆盖原有姓名。
            </span>
          </label>
          <div className="roster-add-tags">
            <Tag tone="info">固定安全模式</Tag>
            <Tag tone="info">仅纯学生账号</Tag>
          </div>
        </div>
      )}
    </Dialog>
  );
}
