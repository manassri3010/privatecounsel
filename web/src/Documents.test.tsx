import { act, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router";
import { afterEach, expect, test, vi } from "vitest";
import { Screens } from "./App";
import { HEALTH, doc, matter, ME, stubFetch } from "./test-helpers";

afterEach(() => { vi.useRealTimers(); vi.unstubAllGlobals(); localStorage.clear(); });

function show(path = "/matters/mehta-lease/documents") {
  render(<MemoryRouter initialEntries={[path]}><Screens me={ME} onSignOut={vi.fn()} /></MemoryRouter>);
}

const BASE = { "GET /matters/mehta-lease": { status: 200, body: matter() }, "GET /health": HEALTH };

function row(title: string) {
  return screen.getByRole("rowheader", { name: title }).closest("tr")!;
}

test("each document shows its status, flags, who added it and when", async () => {
  stubFetch({ ...BASE, "GET /matters/mehta-lease/documents": { status: 200, body: [
    doc(),
    doc({ id: 13, upload_id: null, title: "Reply from licensor", pages: 5, added_by: null,
      flags: { ocr_pages: [1, 2, 3, 4, 5], ai_text_pages: [] } }),
    doc({ id: 14, title: "Notice of termination", pages: 2, flags: { ocr_pages: [], ai_text_pages: [] } }),
    doc({ id: null, upload_id: 40, title: "Rent receipts 2025", pages: 14, status: "ocr", pages_done: 9, flags: null }),
    doc({ id: null, upload_id: 41, title: "Site photos scan", pages: null, status: "failed", flags: null,
      error: "not a valid PDF" }),
  ] } });
  show();

  await screen.findByRole("rowheader", { name: "Leave and Licence Agreement" });
  expect(within(row("Leave and Licence Agreement")).getByText("Ready")).toBeInTheDocument();
  expect(within(row("Leave and Licence Agreement")).getByText("Text for AI removed · p. 7")).toBeInTheDocument();
  expect(within(row("Leave and Licence Agreement")).getByRole("link"))
    .toHaveAttribute("href", "/matters/mehta-lease/documents/12/file");
  expect(within(row("Reply from licensor")).getByText("Read by OCR · pp. 1 to 5")).toBeInTheDocument();
  expect(within(row("Reply from licensor")).getByText("Server")).toBeInTheDocument();
  expect(within(row("Notice of termination")).getByText("None")).toBeInTheDocument();
  expect(within(row("Rent receipts 2025")).getByText("Processing · page 9 of 14")).toBeInTheDocument();
  expect(within(row("Rent receipts 2025")).getByText("Checking")).toBeInTheDocument();
  expect(within(row("Site photos scan")).getByText("Failed · not a valid PDF")).toBeInTheDocument();
  expect(screen.getByRole("link", { name: "Documents · 4" })).toBeInTheDocument();
});

test("an upload is sent as a file, and a running one is asked about every 2 seconds until done", async () => {
  vi.useFakeTimers({ shouldAdvanceTime: true });
  const calls = stubFetch({ ...BASE,
    "POST /matters/mehta-lease/documents": { status: 202, body: { upload_id: 50, state: "queued" } },
    "GET /matters/mehta-lease/documents": [
      { status: 200, body: [] },
      { status: 200, body: [doc({ id: null, upload_id: 50, title: "lease.pdf", status: "queued", flags: null })] },
      { status: 200, body: [doc({ id: null, upload_id: 50, title: "lease.pdf", status: "parsing", pages: 4, pages_done: 2, flags: null })] },
      { status: 200, body: [doc({ id: 60, upload_id: 50, title: "lease.pdf", pages: 4, flags: { ocr_pages: [], ai_text_pages: [] } })] },
    ] });
  show();
  const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime });
  await screen.findByText("No documents yet. Drop PDFs above to add them.");

  await user.upload(screen.getByLabelText("Choose PDF files"), new File(["%PDF-1.7"], "lease.pdf", { type: "application/pdf" }));

  expect(await screen.findByText("Queued")).toBeInTheDocument();
  const upload = calls.find((c) => c.method === "POST")!;
  expect((upload.body as FormData).get("file")).toBeInstanceOf(File);
  expect(upload.headers["X-CSRF-Token"]).toBeUndefined(); // no session token in this test: getMe wasn't called
  await act(() => vi.advanceTimersByTimeAsync(2000));
  expect(await screen.findByText("Processing · page 2 of 4")).toBeInTheDocument();
  await act(() => vi.advanceTimersByTimeAsync(2000));
  expect(await screen.findByText("Ready")).toBeInTheDocument();
  const polls = calls.filter((c) => c.path === "/matters/mehta-lease/documents").length;
  await act(() => vi.advanceTimersByTimeAsync(6000));
  expect(calls.filter((c) => c.path === "/matters/mehta-lease/documents").length).toBe(polls);
});

test("a file the server refuses stays listed with the reason, and can be chosen again", async () => {
  stubFetch({ ...BASE, "GET /matters/mehta-lease/documents": { status: 200, body: [] },
    "POST /matters/mehta-lease/documents": { status: 413, body: { error: { code: "too_large",
      message: "The file is larger than 50 MB." } } } });
  show();
  const user = userEvent.setup();
  await screen.findByText("No documents yet. Drop PDFs above to add them.");

  await user.upload(screen.getByLabelText("Choose PDF files"), new File(["x"], "huge.pdf", { type: "application/pdf" }));

  expect(await screen.findByText("Failed · The file is larger than 50 MB.")).toBeInTheDocument();
  expect(within(row("huge.pdf")).getByRole("button", { name: "Choose again" })).toBeInTheDocument();
});

test("a duplicate is refused with the server's reason and can be dismissed", async () => {
  stubFetch({ ...BASE, "GET /matters/mehta-lease/documents": { status: 200, body: [] },
    "POST /matters/mehta-lease/documents": { status: 409, body: { error: { code: "duplicate",
      message: "This file is already in the matter." } } } });
  show();
  const user = userEvent.setup();
  await screen.findByText("No documents yet. Drop PDFs above to add them.");

  await user.upload(screen.getByLabelText("Choose PDF files"), new File(["x"], "lease.pdf", { type: "application/pdf" }));
  await user.click(await screen.findByRole("button", { name: "Dismiss" }));

  expect(screen.queryByText(/already in the matter/)).not.toBeInTheDocument();
});

test("a failed upload can be retried", async () => {
  const calls = stubFetch({ ...BASE,
    "GET /matters/mehta-lease/documents": [
      { status: 200, body: [doc({ id: null, upload_id: 41, title: "Scan", status: "failed", error: "OCR failed", flags: null })] },
      { status: 200, body: [doc({ id: null, upload_id: 41, title: "Scan", status: "queued", flags: null })] },
    ],
    "POST /matters/mehta-lease/uploads/41/retry": { status: 202, body: { upload_id: 41, state: "queued" } } });
  show();

  await userEvent.setup().click(await screen.findByRole("button", { name: "Retry" }));

  expect(await screen.findByText("Queued")).toBeInTheDocument();
  expect(calls.some((c) => c.method === "POST" && c.path.endsWith("/retry"))).toBe(true);
});

test("a matter the user can't see says so", async () => {
  stubFetch({ "GET /health": HEALTH, "GET /matters/secret": { status: 404,
    body: { error: { code: "not_found", message: "Matter not found" } } } });
  show("/matters/secret/documents");

  expect(await screen.findByRole("alert")).toHaveTextContent("doesn't exist, or you're not a member of it");
});
