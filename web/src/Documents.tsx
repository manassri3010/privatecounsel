import { useCallback, useEffect, useRef, useState, type DragEvent } from "react";
import { ApiError, documentFileUrl, listDocuments, retryUpload, uploadDocument, type DocumentRow } from "./api";
import { addedText, pagesText } from "./format";
import { Icon } from "./Icon";

export const POLL_MS = 2000;
const RUNNING = new Set(["queued", "parsing", "ocr", "embedding"]);

/** A file the server never accepted (too large, not a PDF, a duplicate): shown until the page is reloaded. */
type LocalRow = { key: number; title: string; state: "uploading" | "refused"; error?: string; code?: string; at: string };

function Status({ row }: { row: DocumentRow }) {
  if (row.status === "done") return <span className="chip chip-green">Ready</span>;
  if (row.status === "failed") return <span className="chip chip-red chip-wrap">Failed · {row.error ?? "unknown error"}</span>;
  if (row.status === "queued") return <span className="chip chip-blue">Queued</span>;
  const label = row.status === "embedding" ? "Indexing" : row.pages
    ? `Processing · page ${row.pages_done ?? 0} of ${row.pages}` : "Processing";
  const share = row.status === "embedding" ? 100 : row.pages ? Math.round(100 * (row.pages_done ?? 0) / row.pages) : 0;
  return (
    <div className="processing">
      <span className="chip chip-blue">{label}</span>
      <span className="bar" aria-hidden="true"><span style={{ width: `${share}%` }} /></span>
    </div>
  );
}

function Flags({ row }: { row: DocumentRow }) {
  if (RUNNING.has(row.status)) return <span className="muted">Checking</span>;
  if (!row.flags || (!row.flags.ai_text_pages.length && !row.flags.ocr_pages.length)) {
    return <span className="muted">None</span>;
  }
  return (
    <span className="chips">
      {row.flags.ai_text_pages.length > 0 && (
        <span className="chip chip-blue">Text for AI removed · {pagesText(row.flags.ai_text_pages)}</span>
      )}
      {row.flags.ocr_pages.length > 0 && (
        <span className="chip chip-grey">Read by OCR · {pagesText(row.flags.ocr_pages)}</span>
      )}
    </span>
  );
}

export function Documents({ matterId, onChange }: { matterId: string; onChange?: () => void }) {
  const [rows, setRows] = useState<DocumentRow[] | null>(null);
  const [local, setLocal] = useState<LocalRow[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [dragging, setDragging] = useState(false);
  const input = useRef<HTMLInputElement>(null);
  const nextKey = useRef(0);

  const load = useCallback(
    () => listDocuments(matterId).then((r) => { setRows(r); setError(null); return r; })
      .catch((e: Error) => { setError(e.message); return null; }),
    [matterId],
  );

  useEffect(() => { load(); }, [load]);

  // While any upload runs, ask again every 2 seconds (docs/api.md); stop once all are done or failed.
  const running = rows?.some((r) => RUNNING.has(r.status)) ?? false;
  useEffect(() => {
    if (!running) return;
    const timer = setInterval(() => {
      load().then((r) => { if (r && !r.some((x) => RUNNING.has(x.status))) onChange?.(); });
    }, POLL_MS);
    return () => clearInterval(timer);
  }, [running, load, onChange]);

  async function upload(files: File[]) {
    for (const file of files) {
      const key = nextKey.current++;
      setLocal((l) => [...l, { key, title: file.name, state: "uploading", at: new Date().toISOString() }]);
      try {
        await uploadDocument(matterId, file);
        setLocal((l) => l.filter((x) => x.key !== key));
        await load();
      } catch (e) {
        const message = e instanceof ApiError ? e.message : "The upload failed. Try again.";
        const code = e instanceof ApiError ? e.code : undefined;
        setLocal((l) => l.map((x) => (x.key === key ? { ...x, state: "refused", error: message, code } : x)));
      }
    }
    onChange?.();
  }

  function drop(event: DragEvent) {
    event.preventDefault();
    setDragging(false);
    upload([...event.dataTransfer.files]);
  }

  async function retry(uploadId: number) {
    try {
      await retryUpload(matterId, uploadId);
      await load();
    } catch (e) {
      setError(e instanceof ApiError ? e.message : "The retry failed.");
    }
  }

  return (
    <div className="documents">
      <div className={`dropzone ${dragging ? "dropzone-on" : ""}`}
        onDragOver={(e) => { e.preventDefault(); setDragging(true); }} onDragLeave={() => setDragging(false)}
        onDrop={drop}>
        <span className="dropzone-icon" aria-hidden="true"><Icon name="upload" size={20} /></span>
        <div className="dropzone-text">
          <div className="dropzone-title">Drop PDFs here to add them to this matter</div>
          <div className="subtle">PDF only, up to 50 MB each. Scanned pages are read with OCR. Files stay on your server.</div>
        </div>
        <button type="button" className="button button-primary" onClick={() => input.current?.click()}>Choose files</button>
        <input ref={input} type="file" accept="application/pdf,.pdf" multiple hidden aria-label="Choose PDF files"
          onChange={(e) => { upload([...(e.target.files ?? [])]); e.target.value = ""; }} />
      </div>
      {error && <p role="alert" className="form-error">{error}</p>}
      <div className="table-card">
        <table className="table">
          <thead>
            <tr>
              <th scope="col" style={{ width: "26%" }}>Document</th>
              <th scope="col" style={{ width: "7%", textAlign: "right" }}>Pages</th>
              <th scope="col" style={{ width: "19%" }}>Status</th>
              <th scope="col" style={{ width: "20%" }}>Flags</th>
              <th scope="col" style={{ width: "10%" }}>Added by</th>
              <th scope="col" style={{ width: "11%" }}>Added</th>
              <th scope="col" style={{ width: "7%" }}><span className="visually-hidden">Actions</span></th>
            </tr>
          </thead>
          <tbody>
            {local.map((row) => (
              <tr key={`local-${row.key}`}>
                <th scope="row"><span className="doc-title"><Icon name="file" size={15} />{row.title}</span></th>
                <td className="num">—</td>
                <td>{row.state === "uploading"
                  ? <span className="chip chip-blue">Uploading…</span>
                  : <span className="chip chip-red chip-wrap">Failed · {row.error}</span>}</td>
                <td><span className="muted">None</span></td>
                <td>You</td>
                <td className="subtle">{addedText(row.at)}</td>
                <td className="num">{row.state === "refused" && (row.code === "duplicate"
                  ? <button type="button" className="button-small"
                    onClick={() => setLocal((l) => l.filter((x) => x.key !== row.key))}>Dismiss</button>
                  : <button type="button" className="button-small" onClick={() => input.current?.click()}
                    title="This file wasn't kept: choose it again">Choose again</button>)}</td>
              </tr>
            ))}
            {rows?.map((row) => (
              <tr key={row.id ?? `upload-${row.upload_id}`}>
                <th scope="row">
                  <span className="doc-title">
                    <Icon name="file" size={15} />
                    {row.id !== null
                      ? <a href={documentFileUrl(matterId, row.id)} target="_blank" rel="noreferrer">{row.title}</a>
                      : row.title}
                  </span>
                </th>
                <td className="num">{row.pages ?? "—"}</td>
                <td><Status row={row} /></td>
                <td><Flags row={row} /></td>
                <td>{row.added_by ?? <span className="muted" title="Added on the server">Server</span>}</td>
                <td className="subtle">{addedText(row.uploaded_at)}</td>
                <td className="num">{row.status === "failed" && row.upload_id !== null && (
                  <button type="button" className="button-small" onClick={() => retry(row.upload_id!)}>Retry</button>)}</td>
              </tr>
            ))}
            {rows?.length === 0 && local.length === 0 && (
              <tr><td colSpan={7} className="empty-row">No documents yet. Drop PDFs above to add them.</td></tr>
            )}
          </tbody>
        </table>
      </div>
      <div className="legend">
        <span><span className="chip chip-blue">Text for AI removed</span> passages written to AI systems are kept out of answers.</span>
        <span><span className="chip chip-grey">Read by OCR</span> check names and numbers on these pages against the original.</span>
      </div>
    </div>
  );
}
