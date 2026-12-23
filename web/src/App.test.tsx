import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, expect, test, vi } from "vitest";
import { App } from "./App";
import { ME, NOT_LOGGED_IN, stubFetch } from "./test-helpers";

afterEach(() => vi.unstubAllGlobals());

test("without a session it shows the sign-in form", async () => {
  stubFetch({ "GET /me": NOT_LOGGED_IN });
  render(<App />);

  expect(await screen.findByRole("heading", { name: "Sign in" })).toBeInTheDocument();
});

test("with a session it skips sign-in, and signing out sends the CSRF token", async () => {
  const calls = stubFetch({ "GET /me": { status: 200, body: ME }, "POST /logout": { status: 204 } });
  render(<App />);

  expect(await screen.findByText(/Signed in as advocate@firm.example/)).toBeInTheDocument();
  await userEvent.setup().click(screen.getByRole("button", { name: "Sign out" }));

  expect(await screen.findByRole("heading", { name: "Sign in" })).toBeInTheDocument();
  expect(calls.find((c) => c.path === "/logout")?.headers["X-CSRF-Token"]).toBe("csrf-123");
});

test("a server error while checking the session is shown, not a blank page", async () => {
  stubFetch({ "GET /me": { status: 503, body: { error: { code: "unavailable", message: "The database can't be reached." } } } });
  render(<App />);

  expect(await screen.findByRole("alert")).toHaveTextContent("The database can't be reached.");
});
