import { useEffect, useState } from "react";
import { BrowserRouter, Navigate, Route, Routes } from "react-router";
import { getMe, logOut, whenLoggedOut, type Me } from "./api";
import { Login } from "./Login";
import { MatterPage } from "./MatterPage";
import { Matters } from "./Matters";
import { Shell } from "./Shell";

type State = { kind: "checking" } | { kind: "error"; message: string } | { kind: "out"; expired?: boolean }
  | { kind: "in"; me: Me };

export function Screens({ me, onSignOut }: { me: Me; onSignOut: () => void }) {
  return (
    <Shell me={me} onSignOut={onSignOut}>
      <Routes>
        <Route path="/" element={<Navigate to="/matters" replace />} />
        <Route path="/matters" element={<Matters me={me} />} />
        <Route path="/matters/:matterId/*" element={<MatterPage me={me} />} />
        <Route path="*" element={<Navigate to="/matters" replace />} />
      </Routes>
    </Shell>
  );
}

export function App() {
  const [state, setState] = useState<State>({ kind: "checking" });

  useEffect(() => {
    whenLoggedOut(() => setState({ kind: "out", expired: true }));
    getMe()
      .then((me) => setState(me ? { kind: "in", me } : { kind: "out" }))
      .catch((e: Error) => setState({ kind: "error", message: e.message }));
    return () => whenLoggedOut(null);
  }, []);

  if (state.kind === "checking") return null;
  if (state.kind === "error") return <p role="alert" className="app-error">{state.message}</p>;
  if (state.kind === "out") {
    return <Login expired={state.expired} onLoggedIn={(me) => setState({ kind: "in", me })} />;
  }
  return (
    <BrowserRouter basename="/app">
      <Screens me={state.me} onSignOut={() => logOut().finally(() => setState({ kind: "out" }))} />
    </BrowserRouter>
  );
}
