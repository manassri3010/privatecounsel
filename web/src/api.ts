// The API client. Formats are in docs/api.md.

export type Person = {
  user_id: number;
  email: string;
  name: string;
  initials: string;
  title: string | null;
  is_admin: boolean;
};
export type Me = Person & { csrf_token: string };
export type AdminUser = Person & { disabled: boolean };

export type MatterStatus = "active" | "on_hold" | "closed";
export type Matter = {
  id: string;
  name: string;
  client: string | null;
  description: string | null;
  status: MatterStatus;
  document_count: number;
  last_activity_at: string;
  members: Person[];
};

/** An upload state (docs/api.md); "done" for a document that can be searched. */
export type DocumentStatus = "queued" | "parsing" | "ocr" | "embedding" | "done" | "failed";
export type DocumentRow = {
  id: number | null;
  upload_id: number | null;
  title: string;
  pages: number | null;
  uploaded_at: string;
  status: DocumentStatus;
  added_by: string | null;
  flags: { ocr_pages: number[]; ai_text_pages: number[] } | null;
  pages_done: number | null;
  error: string | null;
};

export type Health = { status: string; database: string; model: string };

export class ApiError extends Error {
  status: number;
  code: string;
  retryAfter: number | null;

  constructor(status: number, code: string, message: string, retryAfter: number | null = null) {
    super(message);
    this.status = status;
    this.code = code;
    this.retryAfter = retryAfter;
  }
}

let csrfToken: string | null = null;
let onLoggedOut: (() => void) | null = null;

/** Called when the session ends mid-use (401 not_logged_in): the app goes back to the sign-in form. */
export function whenLoggedOut(handler: (() => void) | null) {
  onLoggedOut = handler;
}

async function request<T>(method: string, path: string, body?: unknown): Promise<T> {
  const headers: Record<string, string> = {};
  const isForm = body instanceof FormData;
  if (body !== undefined && !isForm) headers["Content-Type"] = "application/json";
  if (method !== "GET" && csrfToken) headers["X-CSRF-Token"] = csrfToken;
  let response: Response;
  try {
    response = await fetch(path, {
      method,
      headers,
      body: body === undefined ? undefined : isForm ? body : JSON.stringify(body),
      credentials: "same-origin",
    });
  } catch {
    throw new ApiError(0, "network", "Can't reach the server. Check that it's running and try again.");
  }
  if (response.ok) {
    return (response.status === 204 ? undefined : await response.json()) as T;
  }
  let code = "unknown";
  let message = `The server answered ${response.status}.`;
  try {
    const parsed = await response.json();
    code = parsed.error?.code ?? code;
    message = parsed.error?.message ?? message;
  } catch {
    // not our error envelope, e.g. a proxy's page: keep the generic message
  }
  if (response.status === 401 && code === "not_logged_in" && path !== "/me") {
    csrfToken = null;
    onLoggedOut?.();
  }
  const retry = Number(response.headers.get("Retry-After"));
  throw new ApiError(response.status, code, message, Number.isFinite(retry) && retry > 0 ? retry : null);
}

/** The logged-in user, or null when there's no session. Remembers the CSRF token for later requests. */
export async function getMe(): Promise<Me | null> {
  try {
    const me = await request<Me>("GET", "/me");
    csrfToken = me.csrf_token;
    return me;
  } catch (e) {
    if (e instanceof ApiError && e.status === 401) {
      csrfToken = null;
      return null;
    }
    throw e;
  }
}

export async function logIn(email: string, password: string): Promise<Me> {
  await request<void>("POST", "/login", { email, password });
  const me = await getMe();
  if (me === null) throw new ApiError(401, "not_logged_in", "The server didn't keep the session. Try again.");
  return me;
}

export async function logOut(): Promise<void> {
  try {
    await request<void>("POST", "/logout");
  } finally {
    csrfToken = null;
  }
}

const m = (id: string) => `/matters/${encodeURIComponent(id)}`;

export const listMatters = () => request<Matter[]>("GET", "/matters");
export const getMatter = (id: string) => request<Matter>("GET", m(id));
export const createMatter = (body: { name: string; client?: string; description?: string }) =>
  request<Matter>("POST", "/matters", body);
export const listDocuments = (id: string) => request<DocumentRow[]>("GET", `${m(id)}/documents`);
export const documentFileUrl = (id: string, documentId: number, page?: number) =>
  `${m(id)}/documents/${documentId}/file${page ? `#page=${page}` : ""}`;

export function uploadDocument(id: string, file: File) {
  const form = new FormData();
  form.append("file", file, file.name);
  return request<{ upload_id: number; state: string }>("POST", `${m(id)}/documents`, form);
}

export const retryUpload = (id: string, uploadId: number) =>
  request<{ upload_id: number; state: string }>("POST", `${m(id)}/uploads/${uploadId}/retry`);
export const listMembers = (id: string) => request<Person[]>("GET", `${m(id)}/members`);
export const addMember = (id: string, userId: number) =>
  request<Person[]>("POST", `${m(id)}/members`, { user_id: userId });
export const removeMember = (id: string, userId: number) =>
  request<void>("DELETE", `${m(id)}/members/${userId}`);
export const listUsers = () => request<AdminUser[]>("GET", "/admin/users");

/** The server's state, for the sidebar's status card. A 503 still has a body; anything else is "offline". */
export async function getHealth(): Promise<Health | null> {
  try {
    const r = await fetch("/health", { credentials: "same-origin" });
    return (await r.json()) as Health;
  } catch {
    return null;
  }
}
