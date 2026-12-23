import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router";
import { afterEach, expect, test, vi } from "vitest";
import { Screens } from "./App";
import { ADMIN, HEALTH, matter, ME, person, stubFetch } from "./test-helpers";

afterEach(() => { vi.unstubAllGlobals(); localStorage.clear(); });

const MEMBERS = [person(2, "Manas S.", "MS", true), person(1, "A. Iyer", "AI")];

function show(me = ME) {
  render(<MemoryRouter initialEntries={["/matters/mehta-lease/people"]}><Screens me={me} onSignOut={vi.fn()} /></MemoryRouter>);
}

test("every member sees who has access, but only admins can change it", async () => {
  stubFetch({ "GET /health": HEALTH, "GET /matters/mehta-lease": { status: 200, body: matter() },
    "GET /matters/mehta-lease/members": { status: 200, body: MEMBERS } });
  show();

  expect(await screen.findByText(/A\. Iyer/)).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Remove" })).not.toBeInTheDocument();
  expect(screen.getByText("Only your firm's admin can add or remove people.")).toBeInTheDocument();
});

test("an admin adds a person from the user list", async () => {
  const calls = stubFetch({ "GET /health": HEALTH, "GET /matters/mehta-lease": { status: 200, body: matter() },
    "GET /matters/mehta-lease/members": [{ status: 200, body: MEMBERS },
      { status: 200, body: [...MEMBERS, person(3, "P. Kulkarni", "PK")] }],
    "GET /admin/users": { status: 200, body: [...MEMBERS, person(3, "P. Kulkarni", "PK"), person(4, "Gone", "GO")]
      .map((u) => ({ ...u, disabled: u.user_id === 4 })) },
    "POST /matters/mehta-lease/members": { status: 201, body: [] } });
  show(ADMIN);
  const user = userEvent.setup();

  const select = await screen.findByLabelText("Person to add");
  await screen.findByRole("option", { name: /P\. Kulkarni/ });
  expect(screen.queryByRole("option", { name: /Gone/ })).not.toBeInTheDocument(); // disabled
  expect(screen.queryByRole("option", { name: /A\. Iyer/ })).not.toBeInTheDocument(); // already a member
  await user.selectOptions(select, "3");
  await user.click(screen.getByRole("button", { name: "+ Add person" }));

  expect(await screen.findByText(/P\. Kulkarni/, { selector: "li span" })).toBeInTheDocument();
  expect(calls.find((c) => c.method === "POST")?.body).toEqual({ user_id: 3 });
});

test("an admin removes a person after confirming", async () => {
  vi.stubGlobal("confirm", vi.fn(() => true));
  const calls = stubFetch({ "GET /health": HEALTH, "GET /matters/mehta-lease": { status: 200, body: matter() },
    "GET /matters/mehta-lease/members": [{ status: 200, body: MEMBERS }, { status: 200, body: [MEMBERS[0]] }],
    "GET /admin/users": { status: 200, body: MEMBERS.map((u) => ({ ...u, disabled: false })) },
    "DELETE /matters/mehta-lease/members/1": { status: 204 } });
  show(ADMIN);

  const buttons = await screen.findAllByRole("button", { name: "Remove" });
  await userEvent.setup().click(buttons[1]);

  expect(window.confirm).toHaveBeenCalledWith(expect.stringContaining("Remove A. Iyer"));
  expect(calls.some((c) => c.method === "DELETE")).toBe(true);
});
