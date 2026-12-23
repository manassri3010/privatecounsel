import { useEffect, useState, type FormEvent } from "react";
import { Link, useNavigate } from "react-router";
import { ApiError, createMatter, listMatters, type Matter, type MatterStatus, type Me } from "./api";
import { ago, avatarColour, plural, STATUS_TEXT } from "./format";
import { Icon } from "./Icon";

type Filter = "all" | MatterStatus;
const FILTERS: Filter[] = ["all", "active", "on_hold", "closed"];
export const STATUS_COLOUR = { active: "#3fa45a", on_hold: "#d29a2a", closed: "#8b8372" } as const;

export function Avatars({ people }: { people: Matter["members"] }) {
  return (
    <span className="avatars">
      {people.slice(0, 4).map((p) => (
        <span key={p.user_id} className="avatar avatar-stacked" style={{ background: avatarColour(p.user_id) }}
          title={p.name}>{p.initials}</span>
      ))}
      {people.length > 4 && <span className="avatar avatar-stacked avatar-more">+{people.length - 4}</span>}
    </span>
  );
}

function MatterCard({ matter }: { matter: Matter }) {
  return (
    <Link to={`/matters/${encodeURIComponent(matter.id)}`} className="matter-card">
      <div className="matter-card-title">
        <span className="matter-icon" aria-hidden="true"><Icon name="folder" colour="#fff" /></span>
        <span>{matter.name}</span>
      </div>
      <div className="matter-card-description">{matter.description}</div>
      <div className="matter-card-meta">
        <span className="with-dot">
          <span className="dot" style={{ background: STATUS_COLOUR[matter.status] }} aria-hidden="true" />
          {STATUS_TEXT[matter.status]} · {plural(matter.document_count, "document")}
        </span>
        <Avatars people={matter.members} />
      </div>
      <div className="matter-card-footer">
        {matter.client ? `${matter.client} · ` : ""}last activity {ago(matter.last_activity_at)}
      </div>
    </Link>
  );
}

function NewMatterForm({ onCancel }: { onCancel: () => void }) {
  const navigate = useNavigate();
  const [name, setName] = useState("");
  const [client, setClient] = useState("");
  const [description, setDescription] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function submit(event: FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError(null);
    try {
      const matter = await createMatter({ name, client, description });
      navigate(`/matters/${encodeURIComponent(matter.id)}/documents`);
    } catch (e) {
      setError(e instanceof ApiError ? e.message : "The matter couldn't be created. Try again.");
      setBusy(false);
    }
  }

  return (
    <form className="panel-form" onSubmit={submit} aria-label="New matter">
      <label>Name<input required value={name} onChange={(e) => setName(e.target.value)}
        placeholder="Mehta Traders: lease dispute" /></label>
      <label>Client<input value={client} onChange={(e) => setClient(e.target.value)} /></label>
      <label>Description<input value={description} onChange={(e) => setDescription(e.target.value)} /></label>
      {error && <div role="alert" className="form-error">{error}</div>}
      <div className="form-buttons">
        <button type="button" className="button" onClick={onCancel}>Cancel</button>
        <button type="submit" className="button button-accent" disabled={busy}>Create matter</button>
      </div>
      <p className="form-note">You'll be added to it. Add other people from its People tab.</p>
    </form>
  );
}

export function Matters({ me }: { me: Me }) {
  const [matters, setMatters] = useState<Matter[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [filter, setFilter] = useState<Filter>("all");
  const [search, setSearch] = useState("");
  const [creating, setCreating] = useState(false);

  useEffect(() => {
    listMatters().then(setMatters).catch((e: Error) => setError(e.message));
  }, []);

  const words = search.toLowerCase().split(/\s+/).filter(Boolean);
  const matching = (matters ?? []).filter((m) => {
    const text = [m.name, m.client, m.description].join(" ").toLowerCase();
    return words.every((w) => text.includes(w));
  });
  const shown = matching.filter((m) => filter === "all" || m.status === filter);
  const count = (f: Filter) => matching.filter((m) => f === "all" || m.status === f).length;

  return (
    <main className="panel main">
      <header className="panel-header">
        <div className="grow">
          <h1>Matters</h1>
          {matters && <div className="subtle">{plural(matters.length, "matter")} you have access to</div>}
        </div>
        <label className="search">
          <Icon name="search" size={14} />
          <span className="visually-hidden">Search matters</span>
          <input type="search" placeholder="Search matters or clients" value={search}
            onChange={(e) => setSearch(e.target.value)} />
        </label>
        {me.is_admin && !creating && (
          <button type="button" className="button button-accent" onClick={() => setCreating(true)}>+ New matter</button>
        )}
      </header>
      {creating && <NewMatterForm onCancel={() => setCreating(false)} />}
      <div className="pills" role="group" aria-label="Filter by status">
        {FILTERS.map((f) => (
          <button key={f} type="button" className={`pill ${filter === f ? "pill-on" : ""}`} aria-pressed={filter === f}
            onClick={() => setFilter(f)}>
            {f === "all" ? "All" : STATUS_TEXT[f]} · {count(f)}
          </button>
        ))}
      </div>
      {error && <p role="alert" className="form-error inset">{error}</p>}
      {matters && matters.length === 0 && (
        <p className="empty">
          You're not a member of any matter yet.{" "}
          {me.is_admin ? "Create one with + New matter." : "Ask your firm's admin to add you to one."}
        </p>
      )}
      {matters && matters.length > 0 && shown.length === 0 && <p className="empty">No matters match.</p>}
      <div className="matter-grid">
        {shown.map((m) => <MatterCard key={m.id} matter={m} />)}
      </div>
      <p className="footnote">
        Only matters you're a member of appear here. An admin adds people to a matter from its People tab.
      </p>
    </main>
  );
}
