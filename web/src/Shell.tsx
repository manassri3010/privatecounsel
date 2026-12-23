import { useEffect, useRef, useState, type ReactNode } from "react";
import { NavLink, useMatch } from "react-router";
import { getHealth, type Health, type Me } from "./api";
import { avatarColour } from "./format";
import { Icon } from "./Icon";
import { Logo } from "./Logo";

/** The last matter opened, so "Documents" in the nav goes back to it. */
export const LAST_MATTER = "privatecounsel:last-matter";

function ServerStatus() {
  const [health, setHealth] = useState<Health | null | undefined>(undefined);
  useEffect(() => {
    let live = true;
    const check = () => getHealth().then((h) => live && setHealth(h));
    check();
    const timer = setInterval(check, 60_000);
    return () => {
      live = false;
      clearInterval(timer);
    };
  }, []);
  if (health === undefined) return null;
  const ok = health?.status === "ok";
  return (
    <div className="server-status" role="status">
      <div className="server-status-line">
        <span className="dot" style={{ background: ok ? "var(--online)" : "var(--danger)" }} aria-hidden="true" />
        {ok ? "Private server online" : health ? "Server can't reach its database" : "Server not reachable"}
      </div>
      {health && <div>{health.model.split("/").pop()} · runs on your hardware</div>}
    </div>
  );
}

function UserMenu({ me, onSignOut }: { me: Me; onSignOut: () => void }) {
  const [open, setOpen] = useState(false);
  const ref = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!open) return;
    const close = (e: MouseEvent | KeyboardEvent) => {
      if (e instanceof KeyboardEvent ? e.key === "Escape" : !ref.current?.contains(e.target as Node)) setOpen(false);
    };
    document.addEventListener("mousedown", close);
    document.addEventListener("keydown", close);
    return () => {
      document.removeEventListener("mousedown", close);
      document.removeEventListener("keydown", close);
    };
  }, [open]);
  return (
    <div className="user-menu" ref={ref}>
      <button type="button" className="nav-link" aria-haspopup="menu" aria-expanded={open} onClick={() => setOpen(!open)}>
        <span className="avatar" style={{ background: avatarColour(me.user_id) }} aria-hidden="true">{me.initials}</span>
        {me.name}
      </button>
      {open && (
        <div role="menu" className="menu">
          <div className="menu-who">{me.email}{me.title ? ` · ${me.title}` : ""}</div>
          {/* Change password comes with #128 */}
          <button type="button" role="menuitem" onClick={onSignOut}>Sign out</button>
        </div>
      )}
    </div>
  );
}

export function Shell({ me, onSignOut, children }: { me: Me; onSignOut: () => void; children: ReactNode }) {
  const inMatter = useMatch("/matters/:matterId/*");
  const matterId = inMatter?.params.matterId ?? localStorage.getItem(LAST_MATTER);
  return (
    <div className="page">
      <div className="frame">
        <nav className="sidebar" aria-label="Main">
          <div className="sidebar-logo"><Logo /></div>
          <NavLink to="/matters" end className="nav-link"><Icon name="folder" />Matters</NavLink>
          {matterId ? (
            <NavLink to={`/matters/${encodeURIComponent(matterId)}/documents`} className="nav-link">
              <Icon name="file" />Documents
            </NavLink>
          ) : (
            <span className="nav-link nav-link-off" title="Open a matter first"><Icon name="file" />Documents</span>
          )}
          <div className="grow" />
          <UserMenu me={me} onSignOut={onSignOut} />
          <ServerStatus />
        </nav>
        {children}
      </div>
    </div>
  );
}
