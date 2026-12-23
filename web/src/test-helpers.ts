import { vi } from "vitest";
import type { Me } from "./api";

type Reply = { status: number; body?: unknown; headers?: Record<string, string> };

/** Stubs fetch with replies keyed by "METHOD /path", and records every call. */
export function stubFetch(replies: Record<string, Reply | Reply[]>) {
  const calls: { method: string; path: string; headers: Record<string, string>; body: unknown }[] = [];
  const queues = Object.fromEntries(Object.entries(replies).map(([k, v]) => [k, Array.isArray(v) ? [...v] : [v]]));
  vi.stubGlobal("fetch", vi.fn(async (path: string, init: RequestInit = {}) => {
    const method = init.method ?? "GET";
    const headers = (init.headers ?? {}) as Record<string, string>;
    const body = init.body instanceof FormData ? init.body : init.body ? JSON.parse(init.body as string) : undefined;
    calls.push({ method, path, headers, body });
    const queue = queues[`${method} ${path}`];
    if (!queue?.length) throw new Error(`unexpected ${method} ${path}`);
    const reply = queue.length > 1 ? queue.shift()! : queue[0];
    return new Response(reply.body === undefined ? null : JSON.stringify(reply.body),
      { status: reply.status, headers: { "Content-Type": "application/json", ...reply.headers } });
  }));
  return calls;
}

export const ME: Me = { user_id: 1, email: "advocate@firm.example", name: "A. Iyer", initials: "AI", title: "associate",
  is_admin: false, csrf_token: "csrf-123" };
export const ADMIN: Me = { ...ME, user_id: 2, email: "admin@firm.example", name: "Manas S.", initials: "MS", title: null,
  is_admin: true };
export const HEALTH = { status: 200, body: { status: "ok", database: "ok", model: "Qwen/Qwen3-8B-AWQ" } };

export function person(user_id: number, name: string, initials: string, is_admin = false) {
  return { user_id, email: `${initials.toLowerCase()}@firm.example`, name, initials, title: null, is_admin };
}

export function matter(overrides: Record<string, unknown> = {}) {
  return { id: "mehta-lease", name: "Mehta Traders: lease dispute", client: "Mehta Traders",
    description: "Early exit from a shop licence, Thane.", status: "active", document_count: 4,
    last_activity_at: new Date().toISOString(), members: [person(2, "Manas S.", "MS", true), person(1, "A. Iyer", "AI")],
    ...overrides };
}

export function doc(overrides: Record<string, unknown> = {}) {
  return { id: 12, upload_id: 31, title: "Leave and Licence Agreement", pages: 9, uploaded_at: "2026-12-20T10:00:00Z",
    status: "done", added_by: "Manas S.", flags: { ocr_pages: [], ai_text_pages: [7] }, pages_done: null, error: null,
    ...overrides };
}
export const NOT_LOGGED_IN = { status: 401, body: { error: { code: "not_logged_in", message: "Log in first." } } };
