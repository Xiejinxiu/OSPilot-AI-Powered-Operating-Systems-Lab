export const API = "/api/v1";
const TOKEN_KEY = "ospilot_access_token";
export const AUTH_EXPIRED_EVENT = "ospilot-auth-expired";
const AUTH_CHANNEL = "ospilot-auth-v1";
const REFRESH_LOCK = "ospilot-refresh-access-token";

type AuthBusMessage =
  | { type: "token"; token: string; issuedAt: number }
  | { type: "clear" };

let authChannel: BroadcastChannel | null = null;
let sharedToken: { token: string; issuedAt: number } | null = null;
let refreshInFlight: Promise<string | null> | null = null;

export function getToken(): string | null {
  return sessionStorage.getItem(TOKEN_KEY);
}

export function setToken(token: string | null) {
  if (token) sessionStorage.setItem(TOKEN_KEY, token);
  else sessionStorage.removeItem(TOKEN_KEY);
}

function notifyAuthExpired() {
  if (typeof window !== "undefined") {
    window.dispatchEvent(new Event(AUTH_EXPIRED_EVENT));
  }
}

function ensureAuthChannel() {
  if (authChannel || typeof window === "undefined" || typeof BroadcastChannel === "undefined") {
    return;
  }
  try {
    const channel = new BroadcastChannel(AUTH_CHANNEL);
    channel.onmessage = (event: MessageEvent<AuthBusMessage>) => {
      const message = event.data;
      if (!message || typeof message !== "object") return;
      if (message.type === "token" && typeof message.token === "string") {
        sharedToken = { token: message.token, issuedAt: Number(message.issuedAt) || Date.now() };
        setToken(message.token);
      } else if (message.type === "clear") {
        sharedToken = null;
        setToken(null);
        notifyAuthExpired();
      }
    };
    authChannel = channel;
  } catch {
    authChannel = null;
  }
}

function broadcastToken(token: string) {
  const message: AuthBusMessage = { type: "token", token, issuedAt: Date.now() };
  sharedToken = { token, issuedAt: message.issuedAt };
  ensureAuthChannel();
  authChannel?.postMessage(message);
}

function broadcastClear() {
  sharedToken = null;
  ensureAuthChannel();
  authChannel?.postMessage({ type: "clear" } as AuthBusMessage);
}

type LockManagerLike = {
  request: <T>(name: string, callback: () => Promise<T>) => Promise<T>;
};

async function withRefreshLock<T>(task: () => Promise<T>): Promise<T> {
  const locks =
    typeof navigator !== "undefined"
      ? (navigator as unknown as { locks?: LockManagerLike }).locks
      : undefined;
  if (!locks) return task();
  return locks.request(REFRESH_LOCK, task);
}

async function performRefresh(): Promise<string | null> {
  ensureAuthChannel();
  const before = sharedToken?.token ?? null;
  return withRefreshLock(async () => {
    // Another tab refreshed while this request was waiting for the lock.
    if (sharedToken && sharedToken.token !== before) {
      setToken(sharedToken.token);
      return sharedToken.token;
    }
    let response: Response;
    try {
      response = await fetch(`${API}/auth/refresh`, {
        method: "POST",
        credentials: "include",
      });
    } catch {
      return null;
    }
    if (!response.ok) {
      if (response.status === 401 || response.status === 403) {
        setToken(null);
        broadcastClear();
        notifyAuthExpired();
      }
      return null;
    }
    const data = await response.json().catch(() => null);
    const token = data && typeof data.accessToken === "string" ? data.accessToken : null;
    if (!token) return null;
    setToken(token);
    broadcastToken(token);
    return token;
  });
}

export function refreshAccessToken(): Promise<string | null> {
  if (refreshInFlight) return refreshInFlight;
  const inFlight = performRefresh().finally(() => {
    refreshInFlight = null;
  });
  refreshInFlight = inFlight;
  return inFlight;
}

export async function authFetch(
  path: string,
  init: RequestInit = {},
  retry = true,
  idempotencyKey?: string,
): Promise<Response> {
  const token = getToken();
  const headers = new Headers(init.headers);
  if (token) headers.set("Authorization", `Bearer ${token}`);
  const method = (init.method ?? "GET").toUpperCase();
  const isWrite = method === "POST" || method === "PUT" || method === "PATCH" || method === "DELETE";
  const key =
    idempotencyKey ??
    (isWrite && !path.startsWith("/auth/")
      ? headers.get("Idempotency-Key") ?? newIdempotencyKey()
      : undefined);
  if (key && isWrite && !path.startsWith("/auth/")) headers.set("Idempotency-Key", key);
  const response = await fetch(`${API}${path}`, { ...init, headers, credentials: "include" });
  if (response.status === 401 && retry) {
    // A parallel request or another tab may already have refreshed the token.
    // Reuse that token before starting another rotation.
    const current = getToken();
    if (current && current !== token) {
      return authFetch(path, init, false, key);
    }
    const refreshed = await refreshAccessToken();
    if (refreshed) return authFetch(path, init, false, key);
  }
  return response;
}

export class ApiError extends Error {
  status: number;
  code: string;
  retryAfterSeconds: number | null;
  detail: unknown;

  constructor(
    message: string,
    status: number,
    code: string,
    retryAfterSeconds: number | null,
    detail: unknown,
  ) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.code = code;
    this.retryAfterSeconds = retryAfterSeconds;
    this.detail = detail;
  }
}

export function isApiError(error: unknown): error is ApiError {
  return error instanceof ApiError;
}

export async function apiJson<T>(path: string, init: RequestInit = {}): Promise<T> {
  const response = await authFetch(path, init);
  if (!response.ok) {
    let detail: unknown = `${response.status}`;
    let code = "";
    try {
      const body = await response.json();
      detail = body.detail ?? detail;
      code = typeof body.code === "string" ? body.code : "";
    } catch {
      // ignore non-json errors
    }
    let retryAfter: number | null = null;
    const header = response.headers.get("Retry-After");
    if (header && Number.isFinite(Number(header))) retryAfter = Number(header);
    if (detail && typeof detail === "object") {
      const obj = detail as Record<string, unknown>;
      if (typeof obj.code === "string") code = obj.code;
      if (typeof obj.retryAfterSeconds === "number") retryAfter = obj.retryAfterSeconds;
      if (typeof obj.action === "string" && !code) code = obj.action;
    }
    const message =
      typeof detail === "string"
        ? detail
        : detail && typeof detail === "object"
          ? code || `请求失败（${response.status}）`
          : String(detail);
    throw new ApiError(message, response.status, code, retryAfter, detail);
  }
  return (await response.json()) as T;
}

export function newIdempotencyKey(): string {
  if (typeof crypto !== "undefined" && "randomUUID" in crypto) return crypto.randomUUID();
  return `s-${Date.now()}-${Math.random().toString(36).slice(2)}`;
}

// Start listening immediately so an idle tab can adopt a token broadcast by a
// tab that refreshed (for example, a newly opened tab or a parallel request).
if (typeof window !== "undefined") {
  ensureAuthChannel();
}
