export const API = "/api/v1";
const TOKEN_KEY = "ospilot_access_token";
export const AUTH_EXPIRED_EVENT = "ospilot-auth-expired";

let refreshPromise: Promise<string | null> | null = null;

export function getToken(): string | null {
  return sessionStorage.getItem(TOKEN_KEY);
}

export function setToken(token: string | null) {
  if (token) sessionStorage.setItem(TOKEN_KEY, token);
  else sessionStorage.removeItem(TOKEN_KEY);
}

export function refreshAccessToken(): Promise<string | null> {
  // Single-flight: concurrent 401 responses share one refresh request so the
  // rotating refresh token is never submitted twice (which server treats as
  // reuse and revokes every session for the account).
  if (!refreshPromise) {
    refreshPromise = (async () => {
      try {
        const response = await fetch(`${API}/auth/refresh`, { method: "POST", credentials: "include" });
        if (!response.ok) {
          setToken(null);
          if (response.status === 401 || response.status === 403) {
            window.dispatchEvent(new Event(AUTH_EXPIRED_EVENT));
          }
          return null;
        }
        const data = await response.json();
        setToken(data.accessToken);
        return data.accessToken as string;
      } catch {
        setToken(null);
        return null;
      } finally {
        refreshPromise = null;
      }
    })();
  }
  return refreshPromise;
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
    const refreshed = await refreshAccessToken();
    if (refreshed) return authFetch(path, init, false, key);
  }
  return response;
}

export async function apiJson<T>(path: string, init: RequestInit = {}): Promise<T> {
  const response = await authFetch(path, init);
  if (!response.ok) {
    let detail = `${response.status}`;
    try {
      const body = await response.json();
      detail = body.detail ?? detail;
    } catch {
      // ignore non-json errors
    }
    throw new Error(String(detail));
  }
  return (await response.json()) as T;
}

export function newIdempotencyKey(): string {
  if (typeof crypto !== "undefined" && "randomUUID" in crypto) return crypto.randomUUID();
  return `s-${Date.now()}-${Math.random().toString(36).slice(2)}`;
}
