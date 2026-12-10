import { useAuth } from "../stores/auth";

export class ApiError extends Error {
  constructor(public status: number, public title: string, detail: string, public requestId?: string, public errors?: unknown[]) {
    super(detail);
  }
}

const BASE = "/api/v1";

export async function api<T>(path: string, init: RequestInit = {}): Promise<T> {
  const token = useAuth.getState().token;
  const headers = new Headers(init.headers);
  if (token) headers.set("Authorization", `Bearer ${token}`);
  if (init.body && !(init.body instanceof URLSearchParams) && !(init.body instanceof FormData) && !headers.has("Content-Type")) headers.set("Content-Type", "application/json");
  let res: Response;
  try {
    res = await fetch(BASE + path, { ...init, headers });
  } catch {
    throw new ApiError(0, "Network error", "ATLAS API is unreachable");
  }
  if (res.status === 401 && token) useAuth.getState().logout(); // expired/revoked session
  if (!res.ok) {
    let body: { title?: string; detail?: string; request_id?: string; errors?: unknown[] } = {};
    try { body = await res.json(); } catch { /* non-JSON error body */ }
    throw new ApiError(res.status, body.title ?? res.statusText, body.detail ?? `HTTP ${res.status}`, body.request_id, body.errors);
  }
  return (await res.json()) as T;
}

export async function login(username: string, password: string): Promise<string> {
  const r = await api<{ access_token: string }>("/auth/login", { method: "POST", body: new URLSearchParams({ username, password }) });
  return r.access_token;
}
