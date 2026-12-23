// The API client. Formats are in docs/api.md.

export type Me = { email: string; is_admin: boolean; csrf_token: string };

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

async function request<T>(method: string, path: string, body?: unknown): Promise<T> {
  const headers: Record<string, string> = {};
  if (body !== undefined) headers["Content-Type"] = "application/json";
  if (method !== "GET" && csrfToken) headers["X-CSRF-Token"] = csrfToken;
  let response: Response;
  try {
    response = await fetch(path, {
      method,
      headers,
      body: body === undefined ? undefined : JSON.stringify(body),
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
