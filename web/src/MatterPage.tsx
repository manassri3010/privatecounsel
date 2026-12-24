import { useCallback, useEffect, useState } from "react";
import { Link, NavLink, Route, Routes, useParams } from "react-router";
import { ApiError, getMatter, type Matter, type Me } from "./api";
import { Documents } from "./Documents";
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
        <h1 className="grow">{matter.name}</h1>
        <nav className="seg" aria-label="Matter sections">
          <NavLink to={base} end>Ask</NavLink>
          <NavLink to={`${base}/documents`}>Documents · {matter.document_count}</NavLink>
          <NavLink to={`${base}/people`}>People · {matter.members.length}</NavLink>
        </nav>
      </header>
      <div className="tab-body">
        <Routes>
          {/* The chat screen is #89; until then the old page at / answers questions. */}
          <Route index element={<p className="empty">Asking questions in this matter arrives with the next release.
            Until then, ask them on the <a href="/">classic page</a>.</p>} />
          <Route path="documents" element={<Documents matterId={matter.id} onChange={load} />} />
          <Route path="people" element={<People matterId={matter.id} me={me} onChange={load} />} />
        </Routes>
      </div>
    </main>
  );
}
