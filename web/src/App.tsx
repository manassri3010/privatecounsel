import { useEffect, useState } from "react";
import { getMe, logOut, type Me } from "./api";
import { Login } from "./Login";
import { Logo } from "./Logo";

type State = { kind: "checking" } | { kind: "error"; message: string } | { kind: "out" } | { kind: "in"; me: Me };

export function App() {
  const [state, setState] = useState<State>({ kind: "checking" });

  useEffect(() => {
    getMe()
      .then((me) => setState(me ? { kind: "in", me } : { kind: "out" }))
      .catch((e: Error) => setState({ kind: "error", message: e.message }));
  }, []);

  if (state.kind === "checking") return null;
  if (state.kind === "error") return <p role="alert" className="app-error">{state.message}</p>;
  if (state.kind === "out") return <Login onLoggedIn={(me) => setState({ kind: "in", me })} />;
  // The matters screen (#88) replaces this placeholder.
  return (
    <div className="app-placeholder">
      <Logo />
      <p>Signed in as {state.me.email}.</p>
      <button type="button" onClick={() => logOut().finally(() => setState({ kind: "out" }))}>Sign out</button>
    </div>
  );
}
