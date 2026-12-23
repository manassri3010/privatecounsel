import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, expect, test, vi } from "vitest";
import { App } from "./App";
import { HEALTH, ME, NOT_LOGGED_IN, stubFetch } from "./test-helpers";

beforeEach(() => window.history.pushState({}, "", "/app/"));
afterEach(() => vi.unstubAllGlobals());

test("without a session it shows the sign-in form", async () => {
  stubFetch({ "GET /me": NOT_LOGGED_IN });
  render(<App />);

  expect(await screen.findByRole("heading", { name: "Sign in" })).toBeInTheDocument();
});

test("with a session it skips sign-in, and signing out from the user menu sends the CSRF token", async () => {
  const calls = stubFetch({ "GET /me": { status: 200, body: ME }, "POST /logout": { status: 204 },
    "GET /matters": { status: 200, body: [] }, "GET /health": HEALTH });
  render(<App />);
  const user = userEvent.setup();

  await user.click(await screen.findByRole("button", { name: /A\. Iyer/ }));
  await user.click(screen.getByRole("menuitem", { name: "Sign out" }));

  expect(await screen.findByRole("heading", { name: "Sign in" })).toBeInTheDocument();
  expect(calls.find((c) => c.path === "/logout")?.headers["X-CSRF-Token"]).toBe("csrf-123");
});

test("a server error while checking the session is shown, not a blank page", async () => {
  stubFetch({ "GET /me": { status: 503, body: { error: { code: "unavailable", message: "The database can't be reached." } } } });
  render(<App />);

  expect(await screen.findByRole("alert")).toHaveTextContent("The database can't be reached.");
});

test("a session that ends mid-use goes back to sign-in and says why", async () => {
  stubFetch({ "GET /me": { status: 200, body: ME }, "GET /matters": NOT_LOGGED_IN, "GET /health": HEALTH });
  render(<App />);

  expect(await screen.findByText("Your session ended. Sign in again to carry on.")).toBeInTheDocument();
  expect(screen.getByRole("heading", { name: "Sign in" })).toBeInTheDocument();
});
