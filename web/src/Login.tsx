import { useState, type FormEvent } from "react";
import { ApiError, logIn, type Me } from "./api";
import { Logo } from "./Logo";
import "./Login.css";

/** "3 minutes", "1 minute", "45 seconds". */
export function waitText(seconds: number): string {
  if (seconds < 60) return `${seconds} second${seconds === 1 ? "" : "s"}`;
  const minutes = Math.ceil(seconds / 60);
  return `${minutes} minute${minutes === 1 ? "" : "s"}`;
}

function errorText(e: unknown): string {
  if (!(e instanceof ApiError)) return "Something went wrong. Try again.";
  if (e.code === "rate_limited" && e.retryAfter) return `${e.message} Try again in ${waitText(e.retryAfter)}.`;
  return e.message; // docs/api.md: show the server's message as it is
}

export function Login({ onLoggedIn, expired = false }: { onLoggedIn: (me: Me) => void; expired?: boolean }) {
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function submit(event: FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError(null);
    try {
      onLoggedIn(await logIn(email.trim(), password));
    } catch (e) {
      setError(errorText(e));
      setPassword(""); // never keep a rejected password in the form; the email stays
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="login-page">
      <div className="login-frame">
        <section className="login-pitch">
          <Logo size={21} />
          <div className="grow" />
          <p className="login-headline">Ask your case files.<br />Get answers that cite the page.</p>
          <ul className="login-promises">
            <li>Runs on your firm's own server. Documents never leave it.</li>
            <li>Each matter is walled off. You only see matters you're added to.</li>
            <li>Every answer is checked against the page it cites.</li>
          </ul>
        </section>
        <section className="login-form-panel">
          <h1>Sign in</h1>
          <p className="login-sub">Use the account your firm's admin set up for you.</p>
          {expired && !error && <div role="status" className="login-note login-expired">Your session ended. Sign in again to carry on.</div>}
          <form onSubmit={submit} noValidate={false}>
            <label>
              Email
              <input type="email" required autoComplete="username" value={email}
                onChange={(e) => setEmail(e.target.value)} />
            </label>
            <label>
              Password
              <input type="password" required autoComplete="current-password" value={password}
                onChange={(e) => setPassword(e.target.value)} />
            </label>
            {error && <div role="alert" className="login-error">{error}</div>}
            <button type="submit" disabled={busy}>{busy ? "Signing in…" : "Sign in"}</button>
          </form>
          <div role="note" className="login-note">
            Forgot your password? Ask your firm's admin to reset it. There's no email reset, because nothing here
            talks to the internet.
          </div>
          <div className="login-footer">
            <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2"
              aria-hidden="true"><rect x="5" y="11" width="14" height="10" rx="2" /><path d="M8 11V7a4 4 0 0 1 8 0v4" /></svg>
            {window.isSecureContext ? "Secure connection" : "Not a secure connection"} · office network
          </div>
        </section>
      </div>
    </div>
  );
}
