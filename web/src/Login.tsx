import { useState, type FormEvent } from "react";
import { ApiError, logIn, type Me } from "./api";
import { Icon } from "./Icon";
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
      <section className="login-pitch">
        <Logo />
        <svg className="login-wave" aria-hidden="true" viewBox="0 0 760 900" preserveAspectRatio="none">
          <defs>
            <linearGradient id="login-wave-fill" x1="0" y1="0" x2="0" y2="1">
              <stop offset="0" stopColor="#4c8dff" stopOpacity=".25" />
              <stop offset="1" stopColor="#4c8dff" stopOpacity="0" />
            </linearGradient>
          </defs>
          <path d="M0,520 C160,520 200,330 330,300 C470,268 560,560 760,600 L760,900 L0,900 Z" fill="url(#login-wave-fill)" />
          <path d="M0,520 C160,520 200,330 330,300 C470,268 560,560 760,600" fill="none" stroke="#4c8dff" strokeWidth="2"
            vectorEffect="non-scaling-stroke" />
        </svg>
        <div className="login-pitch-text">
          <p className="login-headline">Your server,<br />running your firm.</p>
          <ul className="login-promises">
            <li><Icon name="lock" size={15} colour="var(--accent)" />Runs on your firm's own server. Documents never leave it.</li>
            <li><Icon name="folder" size={15} colour="var(--accent)" />Each matter is walled off. You only see matters you're added to.</li>
            <li><Icon name="check" size={15} colour="var(--accent)" />Every answer is checked against the page it cites.</li>
          </ul>
        </div>
      </section>
      <section className="login-form-panel">
        <div className="login-form-inner">
          <h1>Sign in</h1>
          <p className="login-sub">Use the account your firm's admin set up for you.</p>
          {expired && !error && <div role="status" className="login-expired">Your session ended. Sign in again to carry on.</div>}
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
            <button type="submit" className="login-submit" disabled={busy}>
              {busy ? "Signing in…" : "Sign in"}
            </button>
          </form>
          <p role="note" className="login-note">
            Forgot your password? Ask your firm's admin to reset it. There's no email reset, because nothing here
            talks to the internet.
          </p>
          <div className="login-footer">
            <Icon name="lock" size={13} />
            {window.isSecureContext ? "Secure connection" : "Not a secure connection"} · office network
          </div>
        </div>
      </section>
    </div>
  );
}
