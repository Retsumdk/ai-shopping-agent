/** One typed door to /api/v1. Nothing here decides what to show; it only asks and reports. */

export class ApiError extends Error {
  hint: string;

  constructor(message: string, hint = "") {
    super(message);
    this.name = "ApiError";
    this.hint = hint;
  }
}

interface ErrorBody {
  error?: { code?: string; message?: string; hint?: string };
}

export async function api<T>(path: string, options: RequestInit = {}): Promise<T> {
  const response = await fetch(path, {
    headers: { Accept: "application/json", "Content-Type": "application/json" },
    ...options,
  });
  let body: unknown = {};
  try {
    body = await response.json();
  } catch {
    body = {};
  }
  if (!response.ok) {
    const error = (body as ErrorBody)?.error;
    throw new ApiError(error?.message || `The request failed (${response.status}).`, error?.hint || "");
  }
  return body as T;
}

export const post = <T,>(path: string, payload?: unknown) =>
  api<T>(path, { method: "POST", body: payload === undefined ? undefined : JSON.stringify(payload) });

export const put = <T,>(path: string, payload: unknown) =>
  api<T>(path, { method: "PUT", body: JSON.stringify(payload) });

export const patch = <T,>(path: string, payload: unknown) =>
  api<T>(path, { method: "PATCH", body: JSON.stringify(payload) });

export const remove = <T,>(path: string) => api<T>(path, { method: "DELETE" });

/** A guest identity for the passport: a browser-local id, never a login. */
export function passportUserId(): string {
  const key = "passport_user";
  let id = window.localStorage.getItem(key);
  if (!id) {
    id = `usr_${Math.random().toString(36).slice(2, 10)}`;
    window.localStorage.setItem(key, id);
  }
  return id;
}
