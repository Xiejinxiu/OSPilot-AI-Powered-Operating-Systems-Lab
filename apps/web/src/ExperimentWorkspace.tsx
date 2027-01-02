import { useEffect, useMemo, useRef, useState } from "react";
import type { CSSProperties, PointerEvent as ReactPointerEvent, ReactNode } from "react";

import { apiJson, isApiError, newIdempotencyKey } from "./api";
import { formatDateTime } from "./format";
import { streamSubmissionEvents } from "./submissionEvents";
import { errorKindLabel, runStatusLabel } from "./statusLabels";
import "./workspace.css";

type Role = "student" | "teacher" | "admin";

type WorkbenchUser = {
  displayName: string;
  username: string;
  roles: Role[];
};

type WorkbenchQuestion = {
  assignmentQuestionId: string;
  ordinal: number;
  title: string;
  maxScore: number;
  gdbRequired: boolean;
};

type WorkbenchAssignment = {
  id: string;
  courseId: string;
  title: string;
  dueAt: string | null;
  questions: WorkbenchQuestion[];
};

type Props = {
  user: WorkbenchUser;
  assignment: WorkbenchAssignment;
  question: WorkbenchQuestion;
  onExit: () => void;
  onLogout: () => void;
};

type QuestionDetail = {
  readme: string | null;
  binary: string;
  buildCommand: string[];
  sampleId: string | null;
  samples?: {
    testId: string;
    inputKey: string;
    expectedKey: string;
  }[];
};

type SampleRunView = {
  sampleId: string | null;
  expectedPath: string;
  expected: string | null;
  actual: string;
  matched: boolean | null;
  exitCode: number | null;
  timedOut: boolean;
  compileFailed: boolean;
  compileLog: string;
  stderr: string;
};

type PanelLayout = {
  leftWidth: number;
  rightWidth: number;
  bottomHeight: number;
};

type Session = {
  id: string;
  generation: number;
  mode: string;
  status: string;
  nodeId?: string;
  createdAt?: string | null;
  terminalUrl?: string;
  runBusy?: boolean;
  nextRunAllowedAt?: string | null;
  runCooldownSeconds?: number;
};

type SubmitState = {
  nextSubmitAllowedAt: string | null;
  activeRunId: string | null;
  submitCooldownSeconds: number;
  maxInFlight: number;
};

type FileNode = {
  name: string;
  path: string;
  type: "file" | "dir";
  readOnly?: boolean;
  size?: number;
  children?: FileNode[];
};

type WorkspaceTree = {
  root: string;
  entries: FileNode[];
};

type WorkspaceFile = {
  path: string;
  content: string;
  readOnly: boolean;
  size: number;
};

type ProcessResult = {
  id: string;
  kind: string;
  command: string[] | string;
  exitCode: number | null;
  timedOut: boolean;
  stdout: string;
  stderr: string;
  truncated: boolean;
  createdAt?: string | null;
};

type RunResult = {
  stage: "compile" | "run";
  sampleId?: string | null;
  compile: ProcessResult;
  run: ProcessResult | null;
};

type SubmissionRun = {
  runId: string;
  status: string;
  score: number | null;
  maxScore: number;
  validationsPassed: number;
  validationsTotal: number;
  compileError: string;
  errorKind: string | null;
  kind: string;
  createdAt: string | null;
  finishedAt: string | null;
};

type Submission = {
  id: string;
  attemptNo: number;
  assignmentQuestionId: string;
  run: SubmissionRun | null;
};

type Progress = {
  questions: {
    assignmentQuestionId: string;
    attempts: number;
    bestScore: number | null;
    latestSubmissionId: string | null;
  }[];
};

type MyGrade = {
  courseId: string;
  courseCode: string;
  courseTitle: string;
  courseMax: number;
  student: {
    finalTotal: number;
    autoTotal: number;
    adjustmentTotal: number;
  };
};

type Message = {
  role: "ai" | "me";
  text: string;
  ref?: string;
};

type Reply = {
  text: string;
  ref?: string;
};

// The hidden validation cases are teacher/admin-only.  This student bundle must
// not carry a label dictionary naming them: shipping it would describe the
// hidden test set to every student who opens devtools.

const CODE_KEYWORDS = new Set([
  "int",
  "char",
  "void",
  "for",
  "while",
  "if",
  "else",
  "return",
  "break",
  "continue",
  "struct",
  "typedef",
  "sizeof",
  "const",
  "static",
  "unsigned",
  "long",
  "short",
  "double",
  "float",
  "NULL",
  "do",
  "switch",
  "case",
  "default",
  "goto",
  "extern",
  "volatile",
  "enum",
  "union",
  "size_t",
]);

const CODE_TYPES = new Set([
  "sem_t",
  "pthread_t",
  "pthread_mutex_t",
  "pthread_cond_t",
  "FILE",
  "ssize_t",
  "uint8_t",
  "uint16_t",
  "uint32_t",
  "uint64_t",
  "int8_t",
  "int16_t",
  "int32_t",
  "int64_t",
]);

const CODE_TOKEN =
  /(\/\*[\s\S]*?\*\/|\/\/[^\n]*)|("(?:\\.|[^"\\])*")|(^[ \t]*#[ \t]*\w+)|(\b\d+\b)|(\b[A-Za-z_]\w*\b)/gm;

function escapeHtml(value: string): string {
  return value.replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");
}

function highlightCode(source: string): string {
  let out = "";
  let last = 0;
  const token = new RegExp(CODE_TOKEN.source, CODE_TOKEN.flags);
  let match: RegExpExecArray | null;
  while ((match = token.exec(source))) {
    out += escapeHtml(source.slice(last, match.index));
    const text = match[0];
    if (match[1]) out += `<span class="wb-com">${escapeHtml(text)}</span>`;
    else if (match[2]) out += `<span class="wb-str">${escapeHtml(text)}</span>`;
    else if (match[3]) out += `<span class="wb-pre">${escapeHtml(text)}</span>`;
    else if (match[4]) out += `<span class="wb-num">${escapeHtml(text)}</span>`;
    else if (CODE_KEYWORDS.has(text)) out += `<span class="wb-kw">${escapeHtml(text)}</span>`;
    else if (CODE_TYPES.has(text)) out += `<span class="wb-ty">${escapeHtml(text)}</span>`;
    else {
      const rest = source.slice(match.index + text.length);
      out += /^\s*\(/.test(rest)
        ? `<span class="wb-fn">${escapeHtml(text)}</span>`
        : escapeHtml(text);
    }
    last = match.index + text.length;
  }
  out += escapeHtml(source.slice(last));
  return out + "\n";
}

function renderInline(text: string): ReactNode[] {
  const nodes: ReactNode[] = [];
  const pattern = /`([^`\n]+)`|\*\*([^*\n]+)\*\*/g;
  let last = 0;
  let key = 0;
  let match: RegExpExecArray | null;
  while ((match = pattern.exec(text))) {
    if (match.index > last) nodes.push(text.slice(last, match.index));
    if (match[1] !== undefined) {
      nodes.push(<code key={`i-${key++}`}>{match[1]}</code>);
    } else if (match[2] !== undefined) {
      nodes.push(<strong key={`i-${key++}`}>{match[2]}</strong>);
    }
    last = match.index + match[0].length;
  }
  if (last < text.length) nodes.push(text.slice(last));
  return nodes;
}

function markdownBlockStart(line: string): boolean {
  return (
    line.trim() === "" ||
    line.trim().startsWith("```") ||
    /^#{1,6}\s/.test(line) ||
    /^\s*[-*]\s+/.test(line) ||
    /^\s*\d+\.\s+/.test(line)
  );
}

function MarkdownContent({ text, compact = false }: { text: string; compact?: boolean }) {
  const lines = text.replace(/\r\n/g, "\n").split("\n");
  const blocks: ReactNode[] = [];
  let index = 0;
  let key = 0;

  while (index < lines.length) {
    const line = lines[index];
    const trimmed = line.trim();

    if (trimmed.startsWith("```")) {
      index += 1;
      const code: string[] = [];
      while (index < lines.length && !lines[index].trim().startsWith("```")) {
        code.push(lines[index]);
        index += 1;
      }
      if (index < lines.length) index += 1;
      blocks.push(
        <pre className="wb-md-code" key={`m-${key++}`}>
          {code.join("\n")}
        </pre>,
      );
      continue;
    }

    const heading = /^(#{1,6})\s+(.*)$/.exec(line);
    if (heading) {
      blocks.push(
        <div className={`wb-md-h wb-md-h${heading[1].length}`} key={`m-${key++}`}>
          {renderInline(heading[2])}
        </div>,
      );
      index += 1;
      continue;
    }

    if (/^\s*[-*]\s+/.test(line)) {
      const items: string[] = [];
      while (index < lines.length && /^\s*[-*]\s+/.test(lines[index])) {
        items.push(lines[index].replace(/^\s*[-*]\s+/, ""));
        index += 1;
      }
      blocks.push(
        <ul key={`m-${key++}`}>
          {items.map((item, itemIndex) => (
            <li key={itemIndex}>{renderInline(item)}</li>
          ))}
        </ul>,
      );
      continue;
    }

    if (/^\s*\d+\.\s+/.test(line)) {
      const items: string[] = [];
      while (index < lines.length && /^\s*\d+\.\s+/.test(lines[index])) {
        items.push(lines[index].replace(/^\s*\d+\.\s+/, ""));
        index += 1;
      }
      blocks.push(
        <ol key={`m-${key++}`}>
          {items.map((item, itemIndex) => (
            <li key={itemIndex}>{renderInline(item)}</li>
          ))}
        </ol>,
      );
      continue;
    }

    if (trimmed === "") {
      index += 1;
      continue;
    }

    const paragraph: string[] = [];
    while (index < lines.length && !markdownBlockStart(lines[index])) {
      paragraph.push(lines[index]);
      index += 1;
    }
    blocks.push(
      <p key={`m-${key++}`}>{renderInline(compact ? paragraph.join("\n") : paragraph.join(" "))}</p>,
    );
  }

  return <div className={`wb-md${compact ? " compact" : ""}`}>{blocks}</div>;
}

function CodeEditor({
  value,
  onChange,
  readOnly,
}: {
  value: string;
  onChange: (next: string) => void;
  readOnly: boolean;
}) {
  const textareaRef = useRef<HTMLTextAreaElement | null>(null);
  const highlightRef = useRef<HTMLPreElement | null>(null);
  const gutterRef = useRef<HTMLPreElement | null>(null);
  const lineCount = value.split("\n").length;
  const gutter = Array.from({ length: Math.max(1, lineCount) }, (_, index) => index + 1).join("\n");

  const syncScroll = () => {
    const textarea = textareaRef.current;
    if (!textarea) return;
    if (highlightRef.current) {
      highlightRef.current.scrollTop = textarea.scrollTop;
      highlightRef.current.scrollLeft = textarea.scrollLeft;
    }
    if (gutterRef.current) gutterRef.current.scrollTop = textarea.scrollTop;
  };

  return (
    <div className="wb-editor" key={readOnly ? "ro" : "rw"}>
      <pre className="wb-gutter" ref={gutterRef} aria-hidden="true">
        {gutter}
      </pre>
      <div className="wb-codewrap">
        <pre
          className="wb-hl"
          ref={highlightRef}
          aria-hidden="true"
          dangerouslySetInnerHTML={{ __html: highlightCode(value) }}
        />
        <textarea
          ref={textareaRef}
          className="wb-code"
          value={value}
          readOnly={readOnly}
          spellCheck={false}
          autoCapitalize="off"
          autoCorrect="off"
          wrap="off"
          onChange={(event) => onChange(event.target.value)}
          onScroll={syncScroll}
          onKeyDown={(event) => {
            if (event.key !== "Tab" || readOnly) return;
            event.preventDefault();
            const target = event.currentTarget;
            const start = target.selectionStart;
            const end = target.selectionEnd;
            const next = value.slice(0, start) + "    " + value.slice(end);
            onChange(next);
            window.requestAnimationFrame(() => {
              target.selectionStart = target.selectionEnd = start + 4;
            });
          }}
          aria-label="代码编辑器"
        />
      </div>
    </div>
  );
}

function fileIcon(name: string): string {
  const lower = name.toLowerCase();
  if (lower === "makefile" || lower === "gnumakefile") {
    return "≡";
  }
  if (lower.endsWith(".c")) return "C";
  if (lower.endsWith(".h")) return "H";
  if (lower.endsWith(".md")) return "?";
  if (lower.endsWith(".in") || lower.endsWith(".out") || lower.endsWith(".txt")) return "≡";
  return "·";
}

function formatClock(seconds: number): string {
  const safe = Math.max(0, Math.floor(seconds));
  const hours = String(Math.floor(safe / 3600)).padStart(2, "0");
  const minutes = String(Math.floor((safe % 3600) / 60)).padStart(2, "0");
  const secs = String(safe % 60).padStart(2, "0");
  return `${hours}:${minutes}:${secs}`;
}

function deadlineSummary(
  dueAt: string | null | undefined,
  nowMs: number,
): { label: string; tone: "open" | "soon" | "closed" | "none" } {
  if (!dueAt) return { label: "无截止时间", tone: "none" };
  const due = new Date(dueAt).getTime();
  if (Number.isNaN(due)) return { label: String(dueAt), tone: "none" };
  const diff = due - nowMs;
  if (diff <= 0) return { label: "已截止", tone: "closed" };
  const hours = Math.floor(diff / 3_600_000);
  if (hours < 24) {
    if (hours >= 1) {
      return { label: `剩余 ${hours} 小时 ${Math.floor((diff % 3_600_000) / 60_000)} 分`, tone: diff < 3_600_000 ? "soon" : "open" };
    }
    return { label: `剩余 ${Math.max(1, Math.floor(diff / 60_000))} 分钟`, tone: "soon" };
  }
  const days = Math.floor(hours / 24);
  return { label: `剩余 ${days} 天 ${hours % 24} 小时`, tone: "open" };
}

function errorMessage(error: unknown): string {
  return error instanceof Error ? error.message : String(error);
}

const LAYOUT_STORAGE_KEY = "ospilot-workbench-layout-v1";

function clamp(value: number, minimum: number, maximum: number): number {
  return Math.min(maximum, Math.max(minimum, value));
}

function readLayout(): PanelLayout {
  const fallback: PanelLayout = { leftWidth: 286, rightWidth: 372, bottomHeight: 250 };
  if (typeof window === "undefined") return fallback;
  try {
    const raw = window.localStorage.getItem(LAYOUT_STORAGE_KEY);
    if (!raw) return fallback;
    const parsed = JSON.parse(raw) as Partial<PanelLayout>;
    return {
      leftWidth: clamp(Number(parsed.leftWidth) || fallback.leftWidth, 200, 520),
      rightWidth: clamp(Number(parsed.rightWidth) || fallback.rightWidth, 260, 560),
      bottomHeight: clamp(Number(parsed.bottomHeight) || fallback.bottomHeight, 160, 560),
    };
  } catch {
    return fallback;
  }
}

function normalizeOutput(text: string): string {
  const lines = String(text || "")
    .replace(/\r\n/g, "\n")
    .replace(/\r/g, "\n")
    .split("\n")
    .map((line) => line.replace(/\s+$/, ""));
  while (lines.length && lines[lines.length - 1] === "") lines.pop();
  while (lines.length && lines[0] === "") lines.shift();
  return `${lines.join("\n")}\n`;
}

function terminalUrl(relative: string): string {
  try {
    return new URL(relative, window.location.origin).toString();
  } catch {
    return relative;
  }
}

function flattenFiles(entries: FileNode[]): FileNode[] {
  const files: FileNode[] = [];
  for (const entry of entries) {
    if (entry.type === "file") files.push(entry);
    else if (entry.children) files.push(...flattenFiles(entry.children));
  }
  return files;
}

function pickDefaultFile(files: FileNode[]): FileNode | undefined {
  return (
    files.find((file) => file.path === "main.c") ??
    files.find((file) => !file.readOnly && file.name.endsWith(".c")) ??
    files.find((file) => !file.readOnly) ??
    files[0]
  );
}

function commandText(command: string[] | string): string {
  return Array.isArray(command) ? command.join(" ") : String(command || "");
}

function processLog(process: ProcessResult, includeEmptySuccess = false): string {
  const lines: string[] = [];
  const command = commandText(process.command);
  if (command) lines.push(`$ ${command}`);
  if (process.stdout) lines.push(process.stdout.replace(/\s+$/, ""));
  if (process.stderr) lines.push(process.stderr.replace(/\s+$/, ""));
  if (process.timedOut) lines.push("（执行超时）");
  else if (process.exitCode !== null && process.exitCode !== 0) lines.push(`（退出码 ${process.exitCode}）`);
  else if (includeEmptySuccess && !process.stdout && !process.stderr) lines.push("（成功，无输出）");
  return lines.join("\n");
}

function assistantReply(question: string, context: {
  fileName: string;
  lineCount: number;
  runLog: string;
  runLogLines: number;
  runSummary: string;
  submission: Submission | null;
  hasReadme: boolean;
  binary: string;
}): Reply {
  const lower = question.toLowerCase();
  const runSummary = context.runSummary || (context.runLogLines ? "最近一次运行已有输出" : "还没有运行记录");
  // Only the aggregate counters are available to students; the hidden case
  // rows stay with the teacher.
  const runCounts = context.submission?.run;
  const failing = runCounts ? Math.max(0, runCounts.validationsTotal - runCounts.validationsPassed) : 0;

  if (/完整|全部代码|直接给|帮我写|答案/.test(lower)) {
    return {
      text:
        "我不会直接给完整答案。这个实验需要你把核心逻辑自己补齐。\n\n" +
        "可以先检查三件事：\n" +
        "1. 题目要求的输入/输出格式是否全部覆盖；\n" +
        "2. 你当前实现的接口或入口函数是否与实验要求一致；\n" +
        "3. 运行公开样例后，失败发生在编译、输出格式还是边界条件。\n\n" +
        "你可以把具体卡住的现象或报错发我，我会继续给检查方向。",
      ref: `演示回复 · 依据：${context.fileName}${context.hasReadme ? " · 实验要求" : ""}`,
    };
  }

  if (/卡住|死锁|超时|hang|没反应|运行|输出|报错|编译|测试|评测/.test(lower)) {
    const parts: string[] = [`你的当前文件是 **${context.fileName}**（${context.lineCount} 行），最近一次运行：**${runSummary}**。`];
    if (context.runLogLines > 0) {
      parts.push(
        `底部“运行输出”中有 ${context.runLogLines} 行日志。先看第一处错误或输出不一致的位置，再对照实验要求逐项检查。`,
      );
    } else {
      parts.push("还没有运行输出。可以先点击上方“运行”执行公开样例，再回来告诉我具体现象或报错。");
    }
    if (context.submission?.run) {
      parts.push(`最近一次提交得分 **${context.submission.run.score ?? 0}/${context.submission.run.maxScore}**。`);
      if (failing > 0) {
        // Only the aggregate is available to students; the hidden case names
        // stay with the teacher.
        parts.push(
          `还有 ${failing} 项评测未通过。逐项名称属于隐藏测试，请对照题目要求检查输出格式、边界条件和性能。`,
        );
      }
    }
    return {
      text: parts.join("\n\n"),
      ref: "演示回复 · 依据：编辑器上下文 · 运行/评测输出",
    };
  }

  if (/下一步|怎么做|思路|检查什么|从哪开始|建议/.test(lower)) {
    const steps = context.hasReadme
      ? "先通读左侧任务要求中的输入/输出格式与评分点，再从最小的公开样例开始验证。"
      : "先确认题目要求，再写一个最小可运行版本。";
    return {
      text:
        `${steps}\n\n` +
        "建议按下面顺序推进：\n" +
        "1. 确认接口和输入格式；\n" +
        "2. 只实现最关键的正常路径，先跑通公开样例；\n" +
        `3. 对照底部的运行/评测输出修复第一处失败；\n` +
        "4. 再补边界条件、错误输入和性能。\n\n" +
        `当前运行摘要：${runSummary}。`,
      ref: "演示回复 · 依据：实验要求 · 当前文件",
    };
  }

  if (/要求|目标|任务|题目/.test(lower)) {
    return {
      text: context.hasReadme
        ? "左侧已经载入了本题的公开说明。重点先看“命令/输入/输出/语义”几节；评分器会按这些约束执行隐藏测试。"
        : `这道题的公开说明暂未加载，当前可执行文件是 **${context.binary || "程序"}**。可以查看左侧文件中的 README.md。`,
      ref: "演示回复 · 依据：实验要求",
    };
  }

  if (/信号量|semaphore|互斥|同步/.test(lower)) {
    return {
      text:
        "**信号量**是带计数的同步原语：`sem_wait` 等待并减计数，`sem_post` 增计数并唤醒等待者。\n\n" +
        "在生产者-消费者里，常见角色是：\n" +
        "- `empty`：空位数量，生产者先 wait，消费者归还；\n" +
        "- `full`：产品数量，生产者归还，消费者先 wait；\n" +
        "- `mutex`：保护缓冲区读写，**先拿信号量，再拿互斥锁**。\n\n" +
        "关键是分清每个信号量“谁减、谁加”。",
      ref: "演示回复 · 课程知识",
    };
  }

  if (/调度|fcfs|sjf|srtf|rr|优先级/.test(lower)) {
    return {
      text:
        "CPU 调度题的共同流程是：按到达时间推进时钟，维护就绪队列，再按策略选择下一个进程。\n\n" +
        "- FCFS：先到先服务；\n" +
        "- SJF：原始 burst 最短；\n" +
        "- SRTF：剩余时间最短，严格更短才抢占；\n" +
        "- RR：时间片轮转，注意同一时刻到达的入队顺序；\n" +
        "- PRIO：priority 数值更小优先，不抢占。\n\n" +
        "先用公开样例核对输出格式和平均值，再查边界。",
      ref: "演示回复 · 课程知识",
    };
  }

  if (/死锁|银行家|安全/.test(lower)) {
    return {
      text:
        "银行家算法的核心是安全性检查：对每个尚未完成的进程，检查 `Need <= Work`，若能满足就假设它完成并归还 `Allocation`。\n\n" +
        "请求处理还要依次检查：PID、向量长度/负数、是否超过 Need、是否超过 Available，最后才判断授予后是否仍安全。",
      ref: "演示回复 · 课程知识",
    };
  }

  if (/页面置换|fifo|lru|opt|clock/.test(lower)) {
    return {
      text:
        "页面置换题要严格按题目定义的命中、缺页和替换规则模拟。\n\n" +
        "- FIFO：替换最早进入的页；\n" +
        "- LRU：替换最久未访问的页；\n" +
        "- OPT：替换未来最长时间不再访问的页；\n" +
        "- CLOCK：按引用位和指针循环扫描。\n\n" +
        "边界情况通常包括 `frames > n`、全命中、全缺页和指针回绕。",
      ref: "演示回复 · 课程知识",
    };
  }

  if (/分配器|first-fit|malloc/.test(lower)) {
    return {
      text:
        "简化动态分配器要先维护堆的头部信息，再在空闲块中按地址从小到大寻找 first-fit 块。\n\n" +
        "注意：地址 16 字节对齐、分配不重叠、相邻空闲块合并、`realloc` 保留 `min(old,new)` 字节且扩容失败时原块保持有效。",
      ref: "演示回复 · 课程知识",
    };
  }

  return {
    text:
      `我已读取当前文件 **${context.fileName}**（${context.lineCount} 行）和最近运行摘要。\n\n` +
      "当前是演示模式，回复由前端模拟；接入真实模型后，我会结合 `main.c`、运行输出和实验要求一起分析。\n\n" +
      "你可以问我：\n" +
      "- 为什么卡住 / 为什么报错\n" +
      "- 下一步该检查什么\n" +
      "- 某个概念怎么理解",
    ref: "演示回复 · 依据：当前文件 · 运行日志",
  };
}

export default function ExperimentWorkspace({ user, assignment, question, onExit, onLogout }: Props) {
  const [detail, setDetail] = useState<QuestionDetail | null>(null);
  const [session, setSession] = useState<Session | null>(null);
  const [terminalSrc, setTerminalSrc] = useState("");
  const [tree, setTree] = useState<FileNode[]>([]);
  const [activePath, setActivePath] = useState("");
  const [content, setContent] = useState("");
  const [activeReadOnly, setActiveReadOnly] = useState(false);
  const [saveState, setSaveState] = useState<"saved" | "dirty" | "saving" | "error">("saved");
  const [starting, setStarting] = useState(true);
  const [fatal, setFatal] = useState("");
  const [loadingTree, setLoadingTree] = useState(false);
  const [loadingFile, setLoadingFile] = useState(false);
  const [running, setRunning] = useState(false);
  const [resetting, setResetting] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [eventStatus, setEventStatus] = useState("");
  const [runLog, setRunLog] = useState("");
  const [runLogOpen, setRunLogOpen] = useState(false);
  const [sampleRun, setSampleRun] = useState<SampleRunView | null>(null);
  const [runSummary, setRunSummary] = useState("");
  const [submission, setSubmission] = useState<Submission | null>(null);
  const [bestScore, setBestScore] = useState<number | null>(null);
  const [bottomTab, setBottomTab] = useState<"terminal" | "results">("terminal");
  const [messages, setMessages] = useState<Message[]>([]);
  const [ask, setAsk] = useState("");
  const [typing, setTyping] = useState(false);
  const [toast, setToast] = useState("");
  const [progressOpen, setProgressOpen] = useState(false);
  const [progress, setProgress] = useState<MyGrade | null>(null);
  const [progressError, setProgressError] = useState("");
  const [clock, setClock] = useState(Date.now());
  const [bootNonce, setBootNonce] = useState(0);
  const [runBusy, setRunBusy] = useState(false);
  const [runCooldownUntil, setRunCooldownUntil] = useState(0);
  const [submitState, setSubmitState] = useState<SubmitState | null>(null);
  const [submitCooldownUntil, setSubmitCooldownUntil] = useState(0);
  const [attemptCount, setAttemptCount] = useState(0);
  const [confirmSubmitOpen, setConfirmSubmitOpen] = useState(false);
  const [leftTab, setLeftTab] = useState<"task" | "files">("task");
  const [aiOpen, setAiOpen] = useState(false);
  const initialLayoutRef = useRef<PanelLayout | null>(null);
  if (!initialLayoutRef.current) initialLayoutRef.current = readLayout();
  const initialLayout = initialLayoutRef.current;
  const [leftWidth, setLeftWidth] = useState(initialLayout.leftWidth);
  const [rightWidth, setRightWidth] = useState(initialLayout.rightWidth);
  const [bottomHeight, setBottomHeight] = useState(initialLayout.bottomHeight);

  const sessionRef = useRef<Session | null>(null);
  const resizeRef = useRef<{
    kind: "left" | "right" | "bottom";
    startX: number;
    startY: number;
    left: number;
    right: number;
    bottom: number;
  } | null>(null);
  const activePathRef = useRef("");
  const contentRef = useRef("");
  const activeReadOnlyRef = useRef(false);
  const dirtyRef = useRef(false);
  const saveTimerRef = useRef<number | null>(null);
  const savingPromiseRef = useRef<Promise<boolean> | null>(null);
  const streamRef = useRef<AbortController | null>(null);
  const idemRef = useRef<string | null>(null);
  const toastTimerRef = useRef<number | null>(null);
  const replyTimerRef = useRef<number | null>(null);
  const chatRef = useRef<HTMLDivElement | null>(null);
  const runRef = useRef<() => void>(() => undefined);
  const runLockRef = useRef(false);
  const submitLockRef = useRef(false);
  const sessionRefreshTimerRef = useRef<number | null>(null);

  const files = useMemo(() => flattenFiles(tree), [tree]);
  // These labs only require the student to maintain main.c. Keep the file
  // panel focused on the deliverable while the task README stays in the left pane.
  const visibleTree = useMemo(() => {
    const main = files.find((file) => file.path === "main.c");
    return main ? [main] : tree;
  }, [files, tree]);
  const readmeBody = useMemo(() => {
    if (!detail?.readme) return "";
    return detail.readme.replace(/^#\s+.*\r?\n+/m, "");
  }, [detail?.readme]);
  const startedAt = session?.createdAt ? new Date(session.createdAt).getTime() : Number.NaN;
  const elapsed = Number.isFinite(startedAt)
    ? Math.max(0, Math.floor((clock - startedAt) / 1000))
    : 0;
  const submitBusy = submitting || (eventStatus !== "" && !["done", "error"].includes(eventStatus));
  const runCooldownRemaining = Math.max(0, Math.ceil((runCooldownUntil - clock) / 1000));
  const submitCooldownRemaining = Math.max(0, Math.ceil((submitCooldownUntil - clock) / 1000));
  const activeRunId = submitState?.activeRunId ?? null;
  const resultsBadge = submission?.run?.status === "done" && submission.run.score !== null
    ? submission.run.score < submission.run.maxScore
    : Boolean(submission?.run && submission.run.status !== "done" && submission.run.status !== "idle");
  const saveLabel =
    saveState === "saving"
      ? "保存中…"
      : saveState === "dirty"
        ? "未保存"
        : saveState === "error"
          ? "保存失败"
          : "已保存";

  const showToast = (message: string) => {
    setToast(message);
    if (toastTimerRef.current) window.clearTimeout(toastTimerRef.current);
    toastTimerRef.current = window.setTimeout(() => setToast(""), 2400);
  };

  const applySession = (data: Session) => {
    sessionRef.current = data;
    setSession(data);
    setTerminalSrc(data.terminalUrl ? terminalUrl(data.terminalUrl) : "");
    setRunBusy(Boolean(data.runBusy));
    const nextRun = data.nextRunAllowedAt ? new Date(data.nextRunAllowedAt).getTime() : 0;
    setRunCooldownUntil(Number.isFinite(nextRun) ? nextRun : 0);
  };

  const refreshSubmitState = async (): Promise<SubmitState | null> => {
    try {
      const data = await apiJson<SubmitState>(
        `/assignment-questions/${question.assignmentQuestionId}/submit-state`,
      );
      setSubmitState(data);
      const nextSubmit = data.nextSubmitAllowedAt ? new Date(data.nextSubmitAllowedAt).getTime() : 0;
      setSubmitCooldownUntil(Number.isFinite(nextSubmit) ? nextSubmit : 0);
      return data;
    } catch {
      return null;
    }
  };

  const refreshSessionState = async () => {
    const current = sessionRef.current;
    if (!current) return;
    try {
      const data = await apiJson<Session>(`/sessions/${current.id}`);
      applySession(data);
    } catch {
      // The next action will surface connectivity problems.
    }
  };

  const applyLoadedFile = (data: WorkspaceFile) => {
    activePathRef.current = data.path;
    contentRef.current = data.content;
    activeReadOnlyRef.current = data.readOnly;
    dirtyRef.current = false;
    setActivePath(data.path);
    setContent(data.content);
    setActiveReadOnly(data.readOnly);
    setSaveState("saved");
  };

  const fetchWorkspaceTree = async (sessionId: string): Promise<FileNode[]> => {
    const data = await apiJson<WorkspaceTree>(`/sessions/${sessionId}/workspace`);
    setTree(data.entries);
    return data.entries;
  };

  const openFileFromApi = async (sessionId: string, path: string): Promise<WorkspaceFile> => {
    const data = await apiJson<WorkspaceFile>(
      `/sessions/${sessionId}/workspace/file?path=${encodeURIComponent(path)}`,
    );
    return data;
  };

  const saveCurrent = async (): Promise<boolean> => {
    if (saveTimerRef.current) {
      window.clearTimeout(saveTimerRef.current);
      saveTimerRef.current = null;
    }
    if (!dirtyRef.current || activeReadOnlyRef.current) return true;
    const currentSession = sessionRef.current;
    const path = activePathRef.current;
    if (!currentSession || !path) return false;
    if (savingPromiseRef.current) {
      const previous = await savingPromiseRef.current;
      if (!previous) return false;
      if (!dirtyRef.current) return true;
      return saveCurrent();
    }
    const text = contentRef.current;
    setSaveState("saving");
    const promise = (async () => {
      try {
        await apiJson(`/sessions/${currentSession.id}/workspace/file`, {
          method: "PUT",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ path, content: text }),
        });
        if (activePathRef.current === path && contentRef.current === text) {
          dirtyRef.current = false;
          setSaveState("saved");
        } else {
          setSaveState("dirty");
        }
        return true;
      } catch (error) {
        setSaveState("error");
        showToast(`保存失败：${errorMessage(error)}`);
        return false;
      }
    })();
    savingPromiseRef.current = promise;
    let ok = false;
    try {
      ok = await promise;
    } finally {
      savingPromiseRef.current = null;
    }
    if (!ok) return false;
    if (dirtyRef.current) return saveCurrent();
    return true;
  };

  const openFile = async (path: string) => {
    if (path === activePathRef.current) return;
    const currentSession = sessionRef.current;
    if (!currentSession) return;
    if (!(await saveCurrent())) return;
    setLoadingFile(true);
    try {
      const data = await openFileFromApi(currentSession.id, path);
      applyLoadedFile(data);
    } catch (error) {
      showToast(`打开文件失败：${errorMessage(error)}`);
    } finally {
      setLoadingFile(false);
    }
  };

  const refreshTerminal = async () => {
    try {
      const data = await apiJson<Session>(`/assignment-questions/${question.assignmentQuestionId}/sessions`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ mode: "terminal", gdb: question.gdbRequired }),
      });
      applySession(data);
      showToast("终端入口已刷新");
    } catch (error) {
      showToast(`刷新终端失败：${errorMessage(error)}`);
    }
  };

  useEffect(() => {
    const previousOverflow = document.body.style.overflow;
    document.body.style.overflow = "hidden";
    return () => {
      document.body.style.overflow = previousOverflow;
    };
  }, []);

  useEffect(() => {
    const timer = window.setInterval(() => setClock(Date.now()), 1000);
    return () => window.clearInterval(timer);
  }, []);

  useEffect(() => {
    try {
      window.localStorage.setItem(
        LAYOUT_STORAGE_KEY,
        JSON.stringify({ leftWidth, rightWidth, bottomHeight }),
      );
    } catch {
      // Layout persistence is optional.
    }
  }, [leftWidth, rightWidth, bottomHeight]);

  useEffect(() => {
    const onPointerMove = (event: PointerEvent) => {
      const drag = resizeRef.current;
      if (!drag) return;
      if (drag.kind === "left") {
        const maxLeft = Math.max(200, Math.min(520, window.innerWidth - drag.right - 330));
        setLeftWidth(clamp(drag.left + (event.clientX - drag.startX), 200, maxLeft));
      } else if (drag.kind === "right") {
        const maxRight = Math.max(260, Math.min(560, window.innerWidth - drag.left - 330));
        setRightWidth(clamp(drag.right - (event.clientX - drag.startX), 260, maxRight));
      } else {
        const maxBottom = Math.max(160, Math.min(560, window.innerHeight - 280));
        setBottomHeight(clamp(drag.bottom - (event.clientY - drag.startY), 160, maxBottom));
      }
    };
    const onPointerUp = () => {
      if (!resizeRef.current) return;
      resizeRef.current = null;
      document.body.style.cursor = "";
      document.body.style.userSelect = "";
    };
    window.addEventListener("pointermove", onPointerMove);
    window.addEventListener("pointerup", onPointerUp);
    window.addEventListener("pointercancel", onPointerUp);
    return () => {
      window.removeEventListener("pointermove", onPointerMove);
      window.removeEventListener("pointerup", onPointerUp);
      window.removeEventListener("pointercancel", onPointerUp);
    };
  }, []);

  const beginResize = (kind: "left" | "right" | "bottom") => (event: ReactPointerEvent<HTMLDivElement>) => {
    event.preventDefault();
    resizeRef.current = {
      kind,
      startX: event.clientX,
      startY: event.clientY,
      left: leftWidth,
      right: rightWidth,
      bottom: bottomHeight,
    };
    event.currentTarget.setPointerCapture?.(event.pointerId);
    document.body.style.cursor = kind === "bottom" ? "row-resize" : "col-resize";
    document.body.style.userSelect = "none";
  };

  useEffect(() => {
    return () => {
      if (saveTimerRef.current) window.clearTimeout(saveTimerRef.current);
      if (toastTimerRef.current) window.clearTimeout(toastTimerRef.current);
      if (replyTimerRef.current) window.clearTimeout(replyTimerRef.current);
      if (sessionRefreshTimerRef.current) window.clearTimeout(sessionRefreshTimerRef.current);
      streamRef.current?.abort();
    };
  }, []);

  useEffect(() => {
    let cancelled = false;
    setStarting(true);
    setFatal("");
    setTree([]);
    setMessages([]);
    setSubmission(null);
    setBestScore(null);
    setAttemptCount(0);
    setSubmitState(null);
    setSubmitCooldownUntil(0);
    setRunBusy(false);
    setRunCooldownUntil(0);
    setConfirmSubmitOpen(false);
    setLeftTab("task");
    setAiOpen(false);
    setRunLog("");
    setRunLogOpen(false);
    setSampleRun(null);
    setRunSummary("");
    setActivePath("");
    setContent("");
    setActiveReadOnly(false);
    setSaveState("saved");
    setTerminalSrc("");
    sessionRef.current = null;
    activePathRef.current = "";
    contentRef.current = "";
    activeReadOnlyRef.current = false;
    dirtyRef.current = false;

    const boot = async () => {
      try {
        const [detailData, progressData, sessionData] = await Promise.all([
          apiJson<QuestionDetail>(
            `/assignments/${assignment.id}/questions/${question.assignmentQuestionId}`,
          ),
          apiJson<Progress>(`/assignments/${assignment.id}/progress`),
          apiJson<Session>(`/assignment-questions/${question.assignmentQuestionId}/sessions`, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ mode: "terminal", gdb: question.gdbRequired }),
          }),
        ]);
        if (cancelled) return;
        setDetail(detailData);
        applySession(sessionData);
        const progressItem = progressData.questions.find(
          (item) => item.assignmentQuestionId === question.assignmentQuestionId,
        );
        setBestScore(progressItem?.bestScore ?? null);
        setAttemptCount(progressItem?.attempts ?? 0);
        void refreshSubmitState();

        const treeEntries = await fetchWorkspaceTree(sessionData.id);
        if (cancelled) return;
        if (progressItem?.latestSubmissionId) {
          try {
            const latest = await apiJson<Submission>(`/submissions/${progressItem.latestSubmissionId}`);
            if (!cancelled) setSubmission(latest);
          } catch {
            // The latest submission is optional context for the workbench.
          }
        }
        const initial = pickDefaultFile(flattenFiles(treeEntries));
        if (initial) {
          setLoadingFile(true);
          try {
            const file = await openFileFromApi(sessionData.id, initial.path);
            if (cancelled) return;
            applyLoadedFile(file);
          } finally {
            if (!cancelled) setLoadingFile(false);
          }
        }
        if (cancelled) return;
        const lineCount = initial ? contentRef.current.split("\n").length : 0;
        setMessages([
          {
            role: "ai",
            text:
              `你好，我是这门课的 AI 助教。当前是**演示模式**，回复由前端模拟；接入真实模型后，我会结合当前文件、运行输出和实验要求一起分析。\n\n` +
              `已读取你的工作区${initial ? `，当前文件是 **${initial.path}**（${lineCount} 行）` : "，暂未打开文件"}。` +
              `可以先点“运行”看公开样例结果，或直接问我。`,
            ref: `演示模式 · 依据：${initial?.path ?? "工作区文件"}${detailData.readme ? " · 实验要求" : ""}`,
          },
        ]);
        setStarting(false);
      } catch (error) {
        if (cancelled) return;
        setFatal(errorMessage(error));
        setStarting(false);
      }
    };
    void boot();
    return () => {
      cancelled = true;
    };
  }, [bootNonce, assignment.id, question.assignmentQuestionId, question.gdbRequired]);

  useEffect(() => {
    if (chatRef.current) chatRef.current.scrollTop = chatRef.current.scrollHeight;
  }, [messages, typing]);

  const handleRun = async () => {
    const currentSession = sessionRef.current;
    if (
      !currentSession ||
      starting ||
      fatal ||
      running ||
      runLockRef.current ||
      submitBusy ||
      loadingFile ||
      runBusy ||
      runCooldownRemaining > 0
    ) {
      return;
    }
    runLockRef.current = true;
    if (!(await saveCurrent())) {
      runLockRef.current = false;
      return;
    }
    setRunning(true);
    setBottomTab("terminal");
    setRunLogOpen(true);
    setRunLog("正在编译并运行公开样例…");
    try {
      const data = await apiJson<RunResult>(`/sessions/${currentSession.id}/run`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(detail?.sampleId ? { sampleId: detail.sampleId } : {}),
      });
      const cooldownSeconds = currentSession.runCooldownSeconds ?? 3;
      setRunBusy(false);
      setRunCooldownUntil(Date.now() + Math.max(0, cooldownSeconds) * 1000);
      const compileFailed = data.stage === "compile" || !data.run;
      const sampleId = data.sampleId ?? detail?.sampleId ?? null;
      const sample =
        detail?.samples?.find((item) => item.testId === sampleId) ?? detail?.samples?.[0];
      let expected: string | null = null;
      if (sample?.expectedKey) {
        try {
          const expectedFile = await apiJson<WorkspaceFile>(
            `/sessions/${currentSession.id}/workspace/file?path=${encodeURIComponent(sample.expectedKey)}`,
          );
          expected = expectedFile.content;
        } catch {
          expected = null;
        }
      }
      const actual = data.run?.stdout ?? "";
      const stderr = data.run?.stderr ?? "";
      const compileLog = processLog(data.compile, false);
      const matched = !compileFailed && expected !== null
        ? normalizeOutput(actual) === normalizeOutput(expected)
        : null;
      setRunLog(actual || compileLog || "（无输出）");
      setSampleRun({
        sampleId,
        expectedPath: sample?.expectedKey ?? "",
        expected,
        actual,
        matched,
        exitCode: data.run?.exitCode ?? null,
        timedOut: Boolean(data.run?.timedOut),
        compileFailed,
        compileLog,
        stderr,
      });
      if (compileFailed) {
        setRunSummary("编译未通过");
        showToast("编译失败，请查看公开样例结果");
      } else if (data.run?.timedOut) {
        setRunSummary("程序运行超时");
        showToast("运行超时，请查看公开样例结果");
      } else if (data.run && data.run.exitCode !== 0) {
        setRunSummary(`程序退出码 ${data.run.exitCode}`);
        showToast("运行结束，但退出码不为 0");
      } else if (matched === true) {
        setRunSummary("公开样例输出一致（退出码 0）");
        showToast("公开样例输出一致");
      } else if (matched === false) {
        setRunSummary("公开样例输出不一致");
        showToast("运行完成，但输出与公开样例不一致");
      } else {
        setRunSummary("程序运行结束（退出码 0）");
        showToast("程序运行结束（退出码 0）");
      }
    } catch (error) {
      if (isApiError(error) && error.status === 429) {
        const seconds = Math.max(1, error.retryAfterSeconds ?? 1);
        setSampleRun(null);
        setRunLogOpen(false);
        if (error.code === "ACTION_IN_PROGRESS") {
          setRunBusy(true);
          setRunSummary("上一次运行尚未结束");
          setRunLog("上一次运行尚未结束，请稍候再试。");
          showToast("上一次运行尚未结束，请稍候");
          if (sessionRefreshTimerRef.current) window.clearTimeout(sessionRefreshTimerRef.current);
          sessionRefreshTimerRef.current = window.setTimeout(() => {
            void refreshSessionState();
          }, seconds * 1000);
        } else {
          setRunCooldownUntil(Date.now() + seconds * 1000);
          setRunSummary("操作过于频繁");
          setRunLog(`运行冷却中，请 ${seconds} 秒后再试。`);
          showToast(`操作过于频繁，请 ${seconds} 秒后再试`);
        }
      } else {
        const message = errorMessage(error);
        setSampleRun(null);
        setRunLogOpen(false);
        setRunLog(`运行失败：${message}`);
        setRunSummary("运行失败");
        showToast(`运行失败：${message}`);
      }
    } finally {
      runLockRef.current = false;
      setRunning(false);
    }
  };

  const handleSubmit = () => {
    const currentSession = sessionRef.current;
    if (
      !currentSession ||
      starting ||
      fatal ||
      running ||
      submitBusy ||
      loadingFile ||
      submitCooldownRemaining > 0 ||
      activeRunId
    ) {
      return;
    }
    setConfirmSubmitOpen(true);
  };

  const confirmSubmit = async () => {
    setConfirmSubmitOpen(false);
    const currentSession = sessionRef.current;
    if (
      !currentSession ||
      starting ||
      fatal ||
      running ||
      submitBusy ||
      submitLockRef.current ||
      loadingFile
    ) {
      return;
    }
    submitLockRef.current = true;
    if (!(await saveCurrent())) {
      submitLockRef.current = false;
      return;
    }
    setSubmitting(true);
    setBottomTab("results");
    setEventStatus("queued");
    streamRef.current?.abort();
    const key = idemRef.current ?? newIdempotencyKey();
    idemRef.current = key;
    try {
      const data = await apiJson<{ submissionId: string; gradeRunId: string | null; status: string }>(
        "/submissions",
        {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            assignmentQuestionId: question.assignmentQuestionId,
            labSessionId: currentSession.id,
            idempotencyKey: key,
          }),
        },
      );
      idemRef.current = null;
      setEventStatus("queued");
      if (data.status === "queued") setAttemptCount((previous) => previous + 1);
      void refreshSubmitState();
      try {
        const initial = await apiJson<Submission>(`/submissions/${data.submissionId}`);
        setSubmission(initial);
      } catch {
        // The SSE stream will refresh the submission when it finishes.
      }
      const controller = new AbortController();
      streamRef.current = controller;
      void streamSubmissionEvents(
        data.submissionId,
        (type) => {
          setEventStatus(type);
          if (type === "done" || type === "error" || type === "reset") {
            void (async () => {
              try {
                const finished = await apiJson<Submission>(`/submissions/${data.submissionId}`);
                setSubmission(finished);
                setBestScore((previous) => {
                  const score = finished.run?.score;
                  if (score === null || score === undefined) return previous;
                  return previous === null ? score : Math.max(previous, score);
                });
                if (finished.run) {
                  // Students receive the aggregate result only; the per-case
                  // rows belong to the teacher.  Judge the outcome from the
                  // counters so the message never claims a false "all passed".
                  const passed = finished.run.validationsPassed ?? 0;
                  const total = finished.run.validationsTotal ?? 0;
                  const remaining = Math.max(0, total - passed);
                  setMessages((previous) => [
                    ...previous,
                    {
                      role: "ai",
                      text:
                        `评测完成：**${finished.run?.score ?? 0}/${finished.run?.maxScore ?? 0}**。` +
                        (remaining > 0
                          ? `\n\n通过了 ${passed}/${total} 项评测，还有 ${remaining} 项未通过。逐项名称属于隐藏测试，请对照题目要求检查输出格式、边界条件和性能。`
                          : "\n\n全部评测项通过，可以继续检查边界与性能。"),
                      ref: "演示回复 · 依据：最近一次评测结果",
                    },
                  ]);
                }
              } catch {
                // Keep the progress status; the student can retry.
              } finally {
                await refreshSubmitState();
              }
            })();
          }
        },
        controller.signal,
      );
    } catch (error) {
      idemRef.current = null;
      setEventStatus("");
      if (isApiError(error) && error.status === 409 && (error.message === "GRADE_IN_FLIGHT" || error.code === "GRADE_IN_FLIGHT")) {
        showToast("上一次评测仍在进行中，请等待完成后再提交");
        void refreshSubmitState();
      } else if (isApiError(error) && error.status === 429) {
        const seconds = Math.max(1, error.retryAfterSeconds ?? 1);
        setSubmitCooldownUntil(Date.now() + seconds * 1000);
        showToast(`提交过于频繁，请 ${seconds} 秒后再试`);
      } else {
        showToast(`提交失败：${errorMessage(error)}`);
      }
    } finally {
      submitLockRef.current = false;
      setSubmitting(false);
    }
  };

  const handleReset = async () => {
    const currentSession = sessionRef.current;
    if (!currentSession || starting || fatal || running || submitBusy || resetting) return;
    if (!window.confirm("将清空 /workspace 并恢复为题目初始文件，已提交的成绩记录不会删除。继续吗？")) return;
    setResetting(true);
    try {
      await saveCurrent();
      await apiJson(`/sessions/${currentSession.id}/workspace/reset`, { method: "POST" });
      dirtyRef.current = false;
      activePathRef.current = "";
      contentRef.current = "";
      activeReadOnlyRef.current = false;
      setActivePath("");
      setContent("");
      setActiveReadOnly(false);
      setRunLog("");
      setRunLogOpen(false);
      setSampleRun(null);
      setRunSummary("");
      const treeEntries = await fetchWorkspaceTree(currentSession.id);
      const initial = pickDefaultFile(flattenFiles(treeEntries));
      if (initial) {
        setLoadingFile(true);
        try {
          const file = await openFileFromApi(currentSession.id, initial.path);
          applyLoadedFile(file);
        } finally {
          setLoadingFile(false);
        }
      }
      await refreshTerminal();
      setBottomTab("terminal");
      showToast("工作区已恢复为初始文件");
    } catch (error) {
      showToast(`重置失败：${errorMessage(error)}`);
    } finally {
      setResetting(false);
    }
  };

  const handleAsk = (raw: string) => {
    const questionText = raw.trim();
    if (!questionText || typing) return;
    setAsk("");
    setMessages((previous) => [...previous, { role: "me", text: questionText }]);
    setTyping(true);
    if (replyTimerRef.current) window.clearTimeout(replyTimerRef.current);
    replyTimerRef.current = window.setTimeout(() => {
      setMessages((previous) => [
        ...previous,
        {
          role: "ai",
          ...assistantReply(questionText, {
            fileName: activePathRef.current || "main.c",
            lineCount: contentRef.current ? contentRef.current.split("\n").length : 0,
            runLog,
            runLogLines: runLog ? runLog.split("\n").length : 0,
            runSummary,
            submission,
            hasReadme: Boolean(detail?.readme),
            binary: detail?.binary ?? "",
          }),
        },
      ]);
      setTyping(false);
    }, 650);
  };

  runRef.current = () => {
    void handleRun();
  };

  useEffect(() => {
    const onKeyDown = (event: KeyboardEvent) => {
      if ((event.ctrlKey || event.metaKey) && event.key === "Enter") {
        event.preventDefault();
        runRef.current();
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, []);

  const openProgress = async () => {
    setProgressOpen(true);
    setProgressError("");
    try {
      const data = await apiJson<MyGrade>(`/courses/${assignment.courseId}/my-grade`);
      setProgress(data);
    } catch (error) {
      setProgressError(errorMessage(error));
    }
  };

  const canRun =
    Boolean(session) &&
    !starting &&
    !fatal &&
    !running &&
    !runBusy &&
    !submitBusy &&
    !loadingFile &&
    runCooldownRemaining <= 0;
  const canSubmit =
    Boolean(session) &&
    !starting &&
    !fatal &&
    !running &&
    !submitBusy &&
    !loadingFile &&
    submitCooldownRemaining <= 0 &&
    !activeRunId;
  const canReset =
    Boolean(session) &&
    !starting &&
    !fatal &&
    !running &&
    !runBusy &&
    !submitBusy &&
    !resetting &&
    runCooldownRemaining <= 0;
  const runButtonLabel = running
    ? "运行中…"
    : runBusy
      ? "运行占用中…"
      : runCooldownRemaining > 0
        ? `冷却 ${runCooldownRemaining}s`
        : "运行";
  const submitButtonLabel = submitBusy
    ? "评测中…"
    : activeRunId
      ? "评测进行中…"
      : submitCooldownRemaining > 0
        ? `冷却 ${submitCooldownRemaining}s`
        : "提交评测";
  const sessionLabel = starting
    ? "正在启动沙箱"
    : fatal
      ? "沙箱不可用"
      : session?.status === "ready" || session?.status === "idle"
        ? "沙箱运行中"
        : "沙箱状态异常";
  const initial = user.displayName || user.username;
  const deadline = deadlineSummary(assignment.dueAt, clock);
  const evalActive = submitBusy || ["queued", "preparing", "running"].includes(submission?.run?.status ?? "");
  const evalStatus = evalActive
    ? submitBusy && eventStatus
      ? eventStatus
      : submission?.run?.status ?? "queued"
    : submission?.run?.status ?? "";
  const evalLabel = evalStatus ? runStatusLabel(evalStatus) : "未提交";
  const rootStyle = {
    "--wb-left-width": `${leftWidth}px`,
    "--wb-right-width": `${rightWidth}px`,
    "--wb-bottom-height": `${bottomHeight}px`,
  } as CSSProperties;

  return (
    <div className={`wb-root${aiOpen ? "" : " ai-collapsed"}`} style={rootStyle}>
      <header className="wb-top">
        <div className="wb-brand">
          <span className="wb-logo">OS</span>
          OSPilot 智能实验平台
        </div>
        <nav className="wb-nav" aria-label="主导航">
          <button type="button" onClick={onExit}>课程</button>
          <button type="button" className="on" aria-current="page">实验</button>
          <button type="button" onClick={() => void openProgress()}>进度</button>
        </nav>
        <div className="wb-spacer" />
        {!starting && !fatal && (
          <div className="wb-statusbar" aria-label="实验状态">
            <span className={`wb-stat wb-stat-deadline wb-stat-${deadline.tone}`} title={`截止 ${formatDateTime(assignment.dueAt)}`}>
              <span className="wb-stat-label">截止</span>
              <strong>{deadline.label}</strong>
            </span>
            <span className="wb-stat">
              <span className="wb-stat-label">最佳</span>
              <strong>{bestScore !== null ? `${bestScore}/${question.maxScore}` : `—/${question.maxScore}`}</strong>
            </span>
            <span className="wb-stat">
              <span className="wb-stat-label">评测</span>
              <strong>{evalLabel}</strong>
            </span>
            {(runCooldownRemaining > 0 || submitCooldownRemaining > 0) && (
              <span className="wb-stat wb-stat-cool">
                <span className="wb-stat-label">冷却</span>
                <strong>
                  {runCooldownRemaining > 0
                    ? `运行 ${runCooldownRemaining}s`
                    : `提交 ${submitCooldownRemaining}s`}
                </strong>
              </span>
            )}
          </div>
        )}
        <div className={`wb-chipstatus${fatal ? " error" : ""}`}>
          <span className="wb-dot" />
          {sessionLabel}
          {!starting && !fatal && session && (
            <span className="wb-clock">· {formatClock(elapsed)}</span>
          )}
        </div>
        <button type="button" className="wb-logout" onClick={onLogout}>退出</button>
        <div className="wb-avatar" title={`${user.displayName}（${user.username}）`}>
          {Array.from(initial)[0]}
        </div>
      </header>

      {starting || fatal ? (
        <main className="wb-state">
          <div className="wb-statecard">
            <div className="wb-statelogo">OS</div>
            {fatal ? (
              <>
                <h2>无法进入实验工作台</h2>
                <p>{fatal}</p>
                <div className="wb-stateactions">
                  <button type="button" className="wb-btn primary" onClick={() => setBootNonce((value) => value + 1)}>
                    重试
                  </button>
                  <button type="button" className="wb-btn" onClick={onExit}>返回课程</button>
                </div>
              </>
            ) : (
              <>
                <h2>正在准备实验环境</h2>
                <p>正在启动隔离沙箱、读取任务说明和工作区文件…</p>
                <div className="wb-typing"><i /><i /><i /></div>
              </>
            )}
          </div>
        </main>
      ) : (
        <>
          <main className="wb-ws">
            <aside className="wb-col wb-left">
              <div className="wb-panehead wb-lefttabs">
                <button
                  type="button"
                  className={`wb-lefttab${leftTab === "task" ? " on" : ""}`}
                  aria-pressed={leftTab === "task"}
                  onClick={() => setLeftTab("task")}
                >
                  任务说明
                </button>
                <button
                  type="button"
                  className={`wb-lefttab${leftTab === "files" ? " on" : ""}`}
                  aria-pressed={leftTab === "files"}
                  onClick={() => setLeftTab("files")}
                >
                  文件
                </button>
                <span className="wb-leftcount">实验 {question.ordinal + 1} / {assignment.questions.length}</span>
              </div>
              {leftTab === "task" ? (
              <div className="wb-task">
                <h2>{question.title}</h2>
                <p className="wb-meta">
                  {assignment.title} · 满分 {question.maxScore} · {detail?.binary ? `可执行文件 ${detail.binary}` : "编译环境就绪"}
                </p>
                <p className="wb-meta">
                  终端与工作区已连接 · 截止时间见顶部状态栏
                </p>
                {readmeBody ? (
                  <MarkdownContent text={readmeBody} />
                ) : (
                  <p className="wb-emptytext">暂无任务说明，切换到“文件”标签查看 README.md。</p>
                )}
                <div className="wb-callout">
                  提交后会自动评测隐藏用例，评测在独立沙箱副本中执行，不会影响当前实验环境。
                </div>
              </div>
              ) : (
              <div className="wb-files">
                <div className="wb-fileshead">
                  <span>文件</span>
                  <span>/workspace</span>
                  <button type="button" className="wb-iconbtn" title="刷新文件树" onClick={() => {
                    void (async () => {
                      if (!sessionRef.current) return;
                      if (!(await saveCurrent())) return;
                      setLoadingTree(true);
                      try {
                        const entries = await fetchWorkspaceTree(sessionRef.current.id);
                        const current = flattenFiles(entries).find((file) => file.path === activePathRef.current);
                        const target = current ?? pickDefaultFile(flattenFiles(entries));
                        if (target && target.path !== activePathRef.current) {
                          const file = await openFileFromApi(sessionRef.current.id, target.path);
                          applyLoadedFile(file);
                        }
                      } catch (error) {
                        showToast(`刷新文件失败：${errorMessage(error)}`);
                      } finally {
                        setLoadingTree(false);
                      }
                    })();
                  }} disabled={loadingTree}>{loadingTree ? "…" : "↻"}</button>
                </div>
                <FileTree
                  entries={visibleTree}
                  activePath={activePath}
                  onSelect={(path) => void openFile(path)}
                />
              </div>
              )}
            </aside>
            <div
              className="wb-splitter v"
              role="separator"
              aria-orientation="vertical"
              aria-label="调整左侧面板宽度"
              title="拖动调整左侧面板宽度"
              onPointerDown={beginResize("left")}
            />

            <section className="wb-col wb-center">
              <div className="wb-panehead wb-editorhead">{activePath || "未打开文件"} — /workspace</div>
              <div className="wb-editorbar">
                <button type="button" className="wb-btn primary" onClick={() => void handleRun()} disabled={!canRun}>
                  ▶ {runButtonLabel}
                </button>
                <button type="button" className="wb-btn wb-btn-submit" onClick={() => handleSubmit()} disabled={!canSubmit}>
                  ⇪ {submitButtonLabel}
                </button>
                <button type="button" className="wb-btn ghost" onClick={() => void handleReset()} disabled={!canReset}>
                  ↺ {resetting ? "重置中…" : "重置沙箱"}
                </button>
                <div className="wb-kbd">
                  <span className={saveState === "error" ? "wb-saveerror" : ""}>{saveLabel}</span>
                  <span> · Ctrl + Enter 运行</span>
                </div>
              </div>
              <div className="wb-editorarea">
                {loadingFile ? (
                  <div className="wb-loading">正在读取文件…</div>
                ) : activePath ? (
                  <CodeEditor
                    key={activePath}
                    value={content}
                    readOnly={activeReadOnly}
                    onChange={(next) => {
                      contentRef.current = next;
                      dirtyRef.current = true;
                      setContent(next);
                      setSaveState("dirty");
                      if (saveTimerRef.current) window.clearTimeout(saveTimerRef.current);
                      saveTimerRef.current = window.setTimeout(() => {
                        void saveCurrent();
                      }, 850);
                    }}
                  />
                ) : (
                  <div className="wb-loading">请选择左侧文件开始编辑。</div>
                )}
                {activeReadOnly && (
                  <div className="wb-readonlyhint">该文件为只读，可以直接查看，但不能在此编辑器中修改。</div>
                )}
              </div>
            </section>
            {aiOpen && (
            <>
            <div
              className="wb-splitter v"
              role="separator"
              aria-orientation="vertical"
              aria-label="调整右侧面板宽度"
              title="拖动调整右侧面板宽度"
              onPointerDown={beginResize("right")}
            />

            <aside className="wb-col wb-right">
              <div className="wb-panehead wb-aihead">
                <span>AI 实验指导 <span className="wb-ai-dot">●</span></span>
                <span className="wb-ai-mode">演示模式</span>
                <button
                  type="button"
                  className="wb-iconbtn wb-ai-close"
                  title="收起 AI 助教"
                  aria-label="收起 AI 助教"
                  onClick={() => setAiOpen(false)}
                >
                  ×
                </button>
              </div>
              <div className="wb-ctx">
                <div className="wb-ctxtitle">已注入上下文</div>
                <div className="wb-chips">
                  <span className="wb-chip">{activePath || "未打开文件"} · <b>{content ? content.split("\n").length : 0}</b> 行</span>
                  <span className="wb-chip">运行输出 · <b>{runLog ? runLog.split("\n").length : 0}</b> 行</span>
                  <span className="wb-chip">实验要求</span>
                </div>
              </div>
              <div className="wb-chat" ref={chatRef}>
                {messages.map((message, index) => (
                  <div className={`wb-msg ${message.role}`} key={index}>
                    <div className="wb-who">{message.role === "ai" ? "AI" : "我"}</div>
                    <div className="wb-bubble">
                      {message.role === "ai" ? (
                        <MarkdownContent text={message.text} compact />
                      ) : (
                        <span className="wb-mytext">{message.text}</span>
                      )}
                      {message.ref && <div className="wb-ref">{message.ref}</div>}
                    </div>
                  </div>
                ))}
                {typing && (
                  <div className="wb-msg ai">
                    <div className="wb-who">AI</div>
                    <div className="wb-bubble wb-bubble-typing">
                      <div className="wb-typing"><i /><i /><i /></div>
                    </div>
                  </div>
                )}
              </div>
              <div className="wb-quick">
                <button type="button" onClick={() => handleAsk("为什么卡住")}>为什么卡住</button>
                <button type="button" onClick={() => handleAsk("下一步该做什么")}>下一步做什么</button>
                <button type="button" onClick={() => handleAsk("解释当前实验要求")}>解释实验要求</button>
              </div>
              <div className="wb-composer">
                <textarea
                  value={ask}
                  rows={1}
                  placeholder="问 AI 助教…（Enter 发送 / Shift+Enter 换行）"
                  onChange={(event) => setAsk(event.target.value)}
                  onKeyDown={(event) => {
                    if (event.key === "Enter" && !event.shiftKey) {
                      event.preventDefault();
                      handleAsk(ask);
                    }
                  }}
                />
                <button type="button" onClick={() => handleAsk(ask)} disabled={!ask.trim() || typing}>发送</button>
              </div>
            </aside>
            </>
            )}
          </main>

          <div
            className="wb-splitter h"
            role="separator"
            aria-orientation="horizontal"
            aria-label="调整底部面板高度"
            title="拖动调整底部面板高度"
            onPointerDown={beginResize("bottom")}
          />

          <footer className="wb-bottom">
            <div className="wb-btabs">
              <button type="button" className={`wb-btab${bottomTab === "terminal" ? " on" : ""}`} onClick={() => setBottomTab("terminal")}>
                终端
              </button>
              <button type="button" className={`wb-btab${bottomTab === "results" ? " on" : ""}`} onClick={() => setBottomTab("results")}>
                评测结果 {resultsBadge && <span className="wb-resultdot">●</span>}
              </button>
            </div>
            <div className="wb-bottombody">
              <div className={`wb-pane wb-term${bottomTab === "terminal" ? " on" : ""}`}>
                <div className="wb-termbar">
                  <span>真实容器终端</span>
                  <button type="button" className="wb-termbtn" onClick={() => void refreshTerminal()}>刷新入口</button>
                  {terminalSrc && (
                    <a href={terminalSrc} target="_blank" rel="noreferrer" className="wb-termlink">新窗口打开</a>
                  )}
                </div>
                {runLogOpen && sampleRun && (
                  <div className="wb-runoverlay">
                    <div className="wb-runoverlayhead">
                      <div className="wb-runoverlaytitle">
                        <strong>公开样例运行结果</strong>
                        <span className="wb-runsample">{sampleRun.sampleId ?? "公开样例"}</span>
                        <span
                          className={`wb-runbadge ${
                            sampleRun.compileFailed || sampleRun.timedOut || sampleRun.matched === false
                              ? "fail"
                              : sampleRun.matched === true
                                ? "pass"
                                : "idle"
                          }`}
                        >
                          {sampleRun.compileFailed
                            ? "编译失败"
                            : sampleRun.timedOut
                              ? "运行超时"
                              : sampleRun.matched === true
                                ? "输出一致"
                                : sampleRun.matched === false
                                  ? "输出不一致"
                                  : "未比对"}
                        </span>
                      </div>
                      <button type="button" className="wb-runclose" onClick={() => setRunLogOpen(false)}>
                        返回终端
                      </button>
                    </div>
                    <div className="wb-runoverlaybody">
                      {sampleRun.compileFailed && (
                        <div className="wb-runfail">编译未通过，请先修复编译错误，再重新运行公开样例。</div>
                      )}
                      <div className="wb-runcompare">
                        <section>
                          <div className="wb-runlabel">真实输出</div>
                          <pre>
                            {sampleRun.actual ||
                              (sampleRun.compileFailed ? "（未生成程序输出）" : "（无输出）")}
                          </pre>
                        </section>
                        <section>
                          <div className="wb-runlabel">
                            期望输出{sampleRun.expectedPath ? ` · ${sampleRun.expectedPath}` : ""}
                          </div>
                          <pre>{sampleRun.expected ?? "（无法读取公开样例期望输出）"}</pre>
                        </section>
                      </div>
                      {sampleRun.stderr && (
                        <section className="wb-runstderr">
                          <div className="wb-runlabel">程序错误输出</div>
                          <pre>{sampleRun.stderr}</pre>
                        </section>
                      )}
                      <details className="wb-compiledetails">
                        <summary>编译记录</summary>
                        <pre>{sampleRun.compileLog || "（无编译输出）"}</pre>
                      </details>
                    </div>
                  </div>
                )}
                {terminalSrc ? (
                  <iframe
                    key={terminalSrc}
                    className="wb-terminal-frame"
                    src={terminalSrc}
                    title="实验终端"
                  />
                ) : (
                  <div className="wb-loading">正在刷新终端入口…</div>
                )}
              </div>
              <div className={`wb-pane wb-results${bottomTab === "results" ? " on" : ""}`}>
                <ResultsPane
                  submission={submission}
                  eventStatus={eventStatus}
                  bestScore={bestScore}
                  maxScore={question.maxScore}
                  submitBusy={submitBusy}
                />
              </div>
            </div>
          </footer>
        </>
      )}

      {progressOpen && (
        <div className="wb-modal-backdrop" role="presentation" onClick={() => setProgressOpen(false)}>
          <div className="wb-modal" role="dialog" aria-modal="true" onClick={(event) => event.stopPropagation()}>
            <div className="wb-modalhead">
              <strong>实验进度</strong>
              <button type="button" className="wb-iconbtn" onClick={() => setProgressOpen(false)}>×</button>
            </div>
            {progressError ? (
              <p className="wb-error">{progressError}</p>
            ) : progress ? (
              <>
                <div className="wb-modalcourse">{progress.courseCode} · {progress.courseTitle}</div>
                <div className="wb-modal-score">
                  {progress.student.finalTotal}<small> / {progress.courseMax}</small>
                </div>
                <p className="wb-mutedline">
                  自动总分 {progress.student.autoTotal} · 人工调整 {progress.student.adjustmentTotal >= 0 ? "+" : ""}
                  {progress.student.adjustmentTotal}
                </p>
                {bestScore !== null && (
                  <p className="wb-mutedline">本题目前最高分：{bestScore} / {question.maxScore}</p>
                )}
              </>
            ) : (
              <div className="wb-loading">正在读取成绩…</div>
            )}
          </div>
        </div>
      )}
      {!starting && !fatal && !aiOpen && (
        <button
          type="button"
          className="wb-ai-fab"
          title="展开 AI 实验指导"
          onClick={() => setAiOpen(true)}
        >
          AI 助教
        </button>
      )}
      {confirmSubmitOpen && (
        <div className="wb-modal-backdrop" role="presentation" onClick={() => setConfirmSubmitOpen(false)}>
          <div className="wb-modal wb-confirm" role="dialog" aria-modal="true" onClick={(event) => event.stopPropagation()}>
            <div className="wb-modalhead">
              <strong>确认提交评测</strong>
              <button type="button" className="wb-iconbtn" onClick={() => setConfirmSubmitOpen(false)}>×</button>
            </div>
            <div className="wb-modalcourse">{assignment.title} · {question.title}</div>
            <ul className="wb-confirm-list">
              <li>
                <span>提交次数</span>
                <strong>第 {attemptCount + 1} 次提交</strong>
              </li>
              <li>
                <span>当前计入成绩最佳分</span>
                <strong>{bestScore !== null ? `${bestScore} / ${question.maxScore}` : "暂无"}</strong>
              </li>
              <li>
                <span>截止时间</span>
                <strong>{formatDateTime(assignment.dueAt)}</strong>
              </li>
            </ul>
            <p className="wb-mutedline">
              提交后会冻结当前工作区快照并排队判分，不会影响你继续在沙箱中编辑；成绩按截止前最高分计入。
            </p>
            <div className="wb-confirmactions">
              <button type="button" className="wb-btn" onClick={() => setConfirmSubmitOpen(false)}>
                取消
              </button>
              <button type="button" className="wb-btn primary" onClick={() => void confirmSubmit()}>
                确认提交
              </button>
            </div>
          </div>
        </div>
      )}
      {toast && <div className="wb-toast">{toast}</div>}
    </div>
  );
}

function FileTree({
  entries,
  activePath,
  onSelect,
}: {
  entries: FileNode[];
  activePath: string;
  onSelect: (path: string) => void;
}) {
  const [collapsed, setCollapsed] = useState<Set<string>>(() => new Set(["samples"]));

  const toggle = (path: string) => {
    setCollapsed((previous) => {
      const next = new Set(previous);
      if (next.has(path)) next.delete(path);
      else next.add(path);
      return next;
    });
  };

  const renderNodes = (nodes: FileNode[], depth: number): ReactNode[] =>
    nodes.map((entry) => {
      if (entry.type === "dir") {
        const isCollapsed = collapsed.has(entry.path);
        return (
          <div key={entry.path}>
            <button
              type="button"
              className="wb-tree-row dir"
              style={{ paddingLeft: 8 + depth * 14 }}
              onClick={() => toggle(entry.path)}
            >
              <span className="wb-tree-ico">{isCollapsed ? "▸" : "▾"}</span>
              <span className="wb-tree-name">{entry.name}</span>
            </button>
            {!isCollapsed && entry.children && renderNodes(entry.children, depth + 1)}
          </div>
        );
      }
      return (
        <button
          type="button"
          key={entry.path}
          className={`wb-tree-row${activePath === entry.path ? " on" : ""}`}
          style={{ paddingLeft: 8 + depth * 14 }}
          onClick={() => onSelect(entry.path)}
        >
          <span className="wb-tree-ico">{fileIcon(entry.name)}</span>
          <span className="wb-tree-name">{entry.name}</span>
          {entry.readOnly && <span className="wb-robadge">只读</span>}
        </button>
      );
    });

  return (
    <div className="wb-tree">
      <div className="wb-tree-root">
        <span className="wb-tree-ico">▾</span>
        <span className="wb-tree-name">/workspace</span>
      </div>
      <div className="wb-tree-children">
        {renderNodes(entries, 1)}
        {entries.length === 0 && <div className="wb-emptytext">工作区为空</div>}
      </div>
    </div>
  );
}

function ResultsPane({
  submission,
  eventStatus,
  bestScore,
  maxScore,
  submitBusy,
}: {
  submission: Submission | null;
  eventStatus: string;
  bestScore: number | null;
  maxScore: number;
  submitBusy: boolean;
}) {
  if (!submission) {
    return (
      <div className="wb-resultsempty">
        {submitBusy || eventStatus ? "评测进行中…" : "还没有提交过评测。点击上方“提交评测”试试。"}
      </div>
    );
  }
  const run = submission.run;
  if (!run) {
    return <div className="wb-resultsempty">提交 #{submission.attemptNo} 已生成，正在等待判分…</div>;
  }
  const active = ["queued", "preparing", "running"].includes(run.status);
  const effectiveStatus = active && submitBusy && eventStatus ? eventStatus : run.status;
  const running = ["queued", "preparing", "running"].includes(effectiveStatus) || submitBusy;
  const failed = ["error", "timeout", "cancelled"].includes(effectiveStatus);
  const percent = run.maxScore > 0 ? Math.max(0, Math.min(100, ((run.score ?? 0) / run.maxScore) * 100)) : 0;
  const scoreColor = percent >= 60 ? "#3fb950" : "#f85149";
  const stepIndex =
    effectiveStatus === "queued"
      ? 0
      : effectiveStatus === "preparing"
        ? 1
        : effectiveStatus === "running"
          ? 2
          : 3;
  const steps: { key: string; label: string }[] = [
    { key: "queued", label: "已提交" },
    { key: "preparing", label: "准备环境" },
    { key: "running", label: "运行判分" },
    { key: "terminal", label: failed ? runStatusLabel(effectiveStatus) : "评测完成" },
  ];
  return (
    <div className="wb-results">
      <div className="wb-scorebar">
        <div className="wb-scorenum" style={{ color: failed ? "#f85149" : scoreColor }}>
          {effectiveStatus === "done" ? (run.score ?? "—") : "—"}
          <small> / {run.maxScore}</small>
        </div>
        <div className="wb-track"><div className="wb-fill" style={{ width: `${effectiveStatus === "done" ? percent : 0}%` }} /></div>
        <div className="wb-resultmeta">
          <span>提交 #{submission.attemptNo}</span>
          <span className={`wb-status-${effectiveStatus}`}>{runStatusLabel(effectiveStatus)}</span>
          {bestScore !== null && <span>计入成绩最佳分 {bestScore}/{maxScore}</span>}
        </div>
      </div>
      <ol className="wb-timeline" aria-label="评测进度">
        {steps.map((step, index) => {
          const state =
            index < stepIndex
              ? "done"
              : index > stepIndex
                ? "pending"
                : index === 3
                  ? failed
                    ? "error"
                    : running
                      ? "active"
                      : "done"
                  : "active";
          return (
            <li key={step.key} className={`wb-step wb-step-${state}`}>
              <i aria-hidden="true" />
              <span>{step.label}</span>
            </li>
          );
        })}
      </ol>
      {failed && run.errorKind && (
        <div className="wb-resultsempty">
          {errorKindLabel(run.errorKind)}。本次评测不计入成绩，可稍后重新提交或发起申诉。
        </div>
      )}
      {run.compileError && (
        <pre className="wb-compileerror">{run.compileError}</pre>
      )}
      {/* Students see the aggregate only; the hidden per-case rows stay with
          the teacher and admin. */}
      {!failed && (
        <div className="wb-resultsempty">
          通过 {run.validationsPassed}/{run.validationsTotal} 项评测
          {running ? "，正在等待详细结果…" : "。"}
        </div>
      )}
    </div>
  );
}
