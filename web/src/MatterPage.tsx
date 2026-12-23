import { useCallback, useEffect, useState } from "react";
import { Link, NavLink, Route, Routes, useParams } from "react-router";
import { ApiError, getMatter, type Matter, type Me } from "./api";
import { Documents } from "./Documents";
import { Icon } from "./Icon";
import { People } from "./People";
import { LAST_MATTER } from "./Shell";

export function MatterPage({ me }: { me: Me }) {
  const { matterId = "" } = useParams();
  const [matter, setMatter] = useState<Matter | null>(null);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(() => {
    getMatter(matterId).then((m) => {
      setMatter(m);
      localStorage.setItem(LAST_MATTER, m.id);
    }).catch((e) => {
      if (e instanceof ApiError && e.status === 404) localStorage.removeItem(LAST_MATTER);
      setError(e instanceof ApiError && e.status === 404
        ? "This matter doesn't exist, or you're not a member of it." : (e as Error).message);
    });
  }, [matterId]);
  useEffect(() => { load(); }, [load]);

  if (error) {
    return (
      <main className="panel main">
        <p role="alert" className="empty">{error} <Link to="/matters">Back to your matters</Link></p>
      </main>
    );
  }
  if (!matter) return <main className="panel main" aria-busy="true" />;
  const base = `/matters/${encodeURIComponent(matter.id)}`;
  return (
    <main className="panel main">
      <header className="panel-header">
        <span className="matter-icon matter-icon-large" aria-hidden="true"><Icon name="folder" colour="#fff" /></span>
        <h1 className="grow matter-title">{matter.name}</h1>
      </header>
      <nav className="tabs" aria-label="Matter sections">
        <NavLink to={base} end>Chat</NavLink>
        <NavLink to={`${base}/documents`}>Documents · {matter.document_count}</NavLink>
        <NavLink to={`${base}/people`}>People · {matter.members.length}</NavLink>
      </nav>
      <div className="tab-body">
        <Routes>
          {/* The chat screen is #89; until then the old page at / answers questions. */}
          <Route index element={<p className="empty">The chat for this matter arrives with the next release. Until
            then, ask questions on the <a href="/">classic page</a>.</p>} />
          <Route path="documents" element={<Documents matterId={matter.id} onChange={load} />} />
          <Route path="people" element={<People matterId={matter.id} me={me} onChange={load} />} />
        </Routes>
      </div>
    </main>
  );
}
