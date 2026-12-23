import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, expect, test, vi } from "vitest";
import { Login, waitText } from "./Login";
import { ME, stubFetch } from "./test-helpers";

afterEach(() => vi.unstubAllGlobals());

async function signIn(email = "Advocate@firm.example ", password = "correct horse") {
  const user = userEvent.setup();
  await user.type(screen.getByLabelText("Email"), email);
  await user.type(screen.getByLabelText("Password"), password);
  await user.click(screen.getByRole("button", { name: "Sign in" }));
}

test("signs in with the email and password, then reads the session", async () => {
  const calls = stubFetch({ "POST /login": { status: 204 }, "GET /me": { status: 200, body: ME } });
  const onLoggedIn = vi.fn();
  render(<Login onLoggedIn={onLoggedIn} />);

  await signIn();

  await vi.waitFor(() => expect(onLoggedIn).toHaveBeenCalledWith(ME));
  expect(calls[0]).toMatchObject({ method: "POST", path: "/login",
    body: { email: "Advocate@firm.example", password: "correct horse" } });
  expect(calls[0].headers["Content-Type"]).toBe("application/json");
});

test("a wrong password shows the server's message and clears the password, keeping the email", async () => {
  stubFetch({ "POST /login": { status: 401,
    body: { error: { code: "invalid_credentials", message: "Wrong email or password." } } } });
  render(<Login onLoggedIn={vi.fn()} />);

  await signIn("advocate@firm.example", "wrong");

  expect(await screen.findByRole("alert")).toHaveTextContent("Wrong email or password.");
  expect(screen.getByLabelText("Password")).toHaveValue("");
  expect(screen.getByLabelText("Email")).toHaveValue("advocate@firm.example");
});

test("too many tries says how long to wait, from Retry-After", async () => {
  stubFetch({ "POST /login": { status: 429, headers: { "Retry-After": "120" },
    body: { error: { code: "rate_limited", message: "Too many failed logins." } } } });
  render(<Login onLoggedIn={vi.fn()} />);

  await signIn();

  expect(await screen.findByRole("alert")).toHaveTextContent("Too many failed logins. Try again in 2 minutes.");
});

test("dev mode from another machine shows the server's explanation", async () => {
  stubFetch({ "POST /login": { status: 403, body: { error: { code: "dev_mode_local_only",
    message: "Dev mode only accepts logins from this machine." } } } });
  render(<Login onLoggedIn={vi.fn()} />);

  await signIn();

  expect(await screen.findByRole("alert")).toHaveTextContent("Dev mode only accepts logins from this machine.");
});

test("an unreachable server is said plainly", async () => {
  vi.stubGlobal("fetch", vi.fn(async () => { throw new TypeError("Failed to fetch"); }));
  render(<Login onLoggedIn={vi.fn()} />);

  await signIn();

  expect(await screen.findByRole("alert")).toHaveTextContent("Can't reach the server.");
});

test("wait times read naturally", () => {
  expect([waitText(1), waitText(45), waitText(60), waitText(61), waitText(1800)])
    .toEqual(["1 second", "45 seconds", "1 minute", "2 minutes", "30 minutes"]);
});
