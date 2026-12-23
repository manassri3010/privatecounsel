import { vi } from "vitest";

type Reply = { status: number; body?: unknown; headers?: Record<string, string> };

/** Stubs fetch with replies keyed by "METHOD /path", and records every call. */
export function stubFetch(replies: Record<string, Reply | Reply[]>) {
  const calls: { method: string; path: string; headers: Record<string, string>; body: unknown }[] = [];
  const queues = Object.fromEntries(Object.entries(replies).map(([k, v]) => [k, Array.isArray(v) ? [...v] : [v]]));
  vi.stubGlobal("fetch", vi.fn(async (path: string, init: RequestInit = {}) => {
    const method = init.method ?? "GET";
    const headers = (init.headers ?? {}) as Record<string, string>;
    calls.push({ method, path, headers, body: init.body ? JSON.parse(init.body as string) : undefined });
    const queue = queues[`${method} ${path}`];
    if (!queue?.length) throw new Error(`unexpected ${method} ${path}`);
    const reply = queue.length > 1 ? queue.shift()! : queue[0];
    return new Response(reply.body === undefined ? null : JSON.stringify(reply.body),
      { status: reply.status, headers: { "Content-Type": "application/json", ...reply.headers } });
  }));
  return calls;
}

export const ME = { email: "advocate@firm.example", is_admin: false, csrf_token: "csrf-123" };
export const NOT_LOGGED_IN = { status: 401, body: { error: { code: "not_logged_in", message: "Log in first." } } };
