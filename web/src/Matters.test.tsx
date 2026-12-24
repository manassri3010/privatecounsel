import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router";
import { afterEach, expect, test, vi } from "vitest";
import { Screens } from "./App";
import { ADMIN, HEALTH, matter, ME, stubFetch } from "./test-helpers";

afterEach(() => { vi.unstubAllGlobals(); localStorage.clear(); });

const MATTERS = [
  matter(),
  matter({ id: "rao-arb", name: "Rao Constructions: arbitration", client: "Rao Constructions", description: "Delay claims.",
    document_count: 23 }),
  matter({ id: "iyer-emp", name: "Iyer employment claim", client: "R. Iyer", status: "on_hold", document_count: 1 }),
  matter({ id: "godown", name: "Godown 9 lease renewal", client: "Patel Logistics", status: "closed" }),
];

function show(me = ME, path = "/matters") {
  render(<MemoryRouter initialEntries={[path]}><Screens me={me} onSignOut={vi.fn()} /></MemoryRouter>);
}

test("lists the user's matters with their details and status counts", async () => {
  stubFetch({ "GET /matters": { status: 200, body: MATTERS }, "GET /health": HEALTH });
  show();

  expect(await screen.findByText("4 matters you have access to")).toBeInTheDocument();
  const card = screen.getByRole("link", { name: /Mehta Traders: lease dispute/ });
  expect(card).toHaveAttribute("href", "/matters/mehta-lease");
  expect(within(card).getByText("Active")).toBeInTheDocument();
  expect(within(card).getByText("4 documents")).toBeInTheDocument();
  expect(within(card).getByText("Mehta Traders")).toBeInTheDocument();
  expect(within(card).getByText("Last activity Just now")).toBeInTheDocument();
  expect(within(card).getByTitle("A. Iyer")).toHaveTextContent("AI");
  const pills = screen.getByRole("group", { name: "Filter by status" });
  expect(within(pills).getAllByRole("button").map((b) => b.textContent))
    .toEqual(["All · 4", "Active · 2", "On hold · 1", "Closed · 1"]);
  expect(await screen.findByText("Private server online")).toBeInTheDocument();
  expect(screen.getByText("Qwen3-8B-AWQ · runs on your hardware")).toBeInTheDocument();
});

test("filters by status and searches names, clients and descriptions", async () => {
  stubFetch({ "GET /matters": { status: 200, body: MATTERS }, "GET /health": HEALTH });
  show();
  const user = userEvent.setup();
  await screen.findByText("4 matters you have access to");

  await user.click(screen.getByRole("button", { name: "On hold · 1" }));
  expect(screen.getAllByRole("link", { name: /claim|dispute|arbitration|renewal/ }).map((l) => l.textContent))
    .toEqual([expect.stringContaining("Iyer employment claim")]);

  await user.click(screen.getByRole("button", { name: "All · 4" }));
  await user.type(screen.getByRole("searchbox", { name: "Search matters" }), "delay");
  expect(screen.getByRole("link", { name: /Rao Constructions/ })).toBeInTheDocument();
  expect(screen.queryByRole("link", { name: /Mehta/ })).not.toBeInTheDocument();
});

test("the status filters work from the keyboard: Tab reaches them, Enter and Space toggle them", async () => {
  stubFetch({ "GET /matters": { status: 200, body: MATTERS }, "GET /health": HEALTH });
  show();
  const user = userEvent.setup();
  await screen.findByText("4 matters you have access to");
  const closed = screen.getByRole("button", { name: "Closed · 1" });

  for (let i = 0; i < 20 && document.activeElement !== closed; i++) await user.tab();
  expect(closed).toHaveFocus();
  await user.keyboard("{Enter}");
  expect(closed).toHaveAttribute("aria-pressed", "true");
  expect(screen.getAllByRole("link", { name: /claim|dispute|arbitration|renewal/ }).map((l) => l.textContent))
    .toEqual([expect.stringContaining("Godown 9 lease renewal")]);

  await user.tab({ shift: true });
  await user.keyboard(" ");
  expect(screen.getByRole("button", { name: "On hold · 1" })).toHaveAttribute("aria-pressed", "true");
  expect(closed).toHaveAttribute("aria-pressed", "false");
});

test("only admins see + New matter, which creates one and opens its documents", async () => {
  const calls = stubFetch({
    "GET /matters": { status: 200, body: MATTERS }, "GET /health": HEALTH,
    "POST /matters": { status: 201, body: matter({ id: "new-one", name: "New one" }) },
    "GET /matters/new-one": { status: 200, body: matter({ id: "new-one", name: "New one" }) },
    "GET /matters/new-one/documents": { status: 200, body: [] },
  });
  show(ADMIN);
  const user = userEvent.setup();

  await user.click(await screen.findByRole("button", { name: "+ New matter" }));
  await user.type(screen.getByLabelText("Name"), "New one");
  await user.click(screen.getByRole("button", { name: "Create matter" }));

  expect(await screen.findByRole("heading", { name: "New one" })).toBeInTheDocument();
  expect(await screen.findByText("No documents yet. Drop PDFs above to add them.")).toBeInTheDocument();
  expect(calls.find((c) => c.method === "POST")?.body).toEqual({ name: "New one", client: "", description: "" });
});

test("a non-admin has no + New matter, and an empty list says who can add them", async () => {
  stubFetch({ "GET /matters": { status: 200, body: [] }, "GET /health": HEALTH });
  show();

  expect(await screen.findByText(/Ask your firm's admin to add you/)).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "+ New matter" })).not.toBeInTheDocument();
});

test("an unreachable server shows in the status card", async () => {
  stubFetch({ "GET /matters": { status: 200, body: [] } });
  show();

  expect(await screen.findByText("Server not reachable")).toBeInTheDocument();
});
