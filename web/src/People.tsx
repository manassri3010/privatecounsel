import { useCallback, useEffect, useState } from "react";
import { useNavigate } from "react-router";
import { addMember, ApiError, listMembers, listUsers, removeMember, type AdminUser, type Me, type Person } from "./api";
import { avatarColour } from "./format";

export function People({ matterId, me, onChange }: { matterId: string; me: Me; onChange?: () => void }) {
  const navigate = useNavigate();
  const [members, setMembers] = useState<Person[] | null>(null);
  const [users, setUsers] = useState<AdminUser[]>([]);
  const [chosen, setChosen] = useState("");
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(() => listMembers(matterId).then(setMembers).catch((e: Error) => setError(e.message)),
    [matterId]);
  useEffect(() => { load(); }, [load]);
  useEffect(() => { if (me.is_admin) listUsers().then(setUsers).catch(() => setUsers([])); }, [me.is_admin]);

  const memberIds = new Set(members?.map((p) => p.user_id));
  const addable = users.filter((u) => !u.disabled && !memberIds.has(u.user_id));

  async function change(action: () => Promise<unknown>) {
    setError(null);
    try {
      await action();
      await load();
      onChange?.();
    } catch (e) {
      setError(e instanceof ApiError ? e.message : "That didn't work. Try again.");
    }
  }

  async function remove(person: Person) {
    const self = person.user_id === me.user_id;
    const question = self
      ? "Remove yourself from this matter? You won't see it any more until an admin adds you back."
      : `Remove ${person.name} from this matter? They lose access at once.`;
    if (!window.confirm(question)) return;
    await change(() => removeMember(matterId, person.user_id));
    if (self) navigate("/matters");
  }

  return (
    <div className="people">
      {members && members.length > 0 && <ul className="people-list">
        {members.map((p) => (
          <li key={p.user_id}>
            <span className="avatar" style={{ background: avatarColour(p.user_id) }} aria-hidden="true">{p.initials}</span>
            <span className="grow">
              {p.name}{p.title ? ` · ${p.title}` : ""}{p.is_admin ? " · admin" : ""}
              {p.name !== p.email && <span className="subtle"> {p.email}</span>}
            </span>
            {me.is_admin && (
              <button type="button" className="button-small" onClick={() => remove(p)}>Remove</button>
            )}
          </li>
        ))}
      </ul>}
      {error && <p role="alert" className="form-error">{error}</p>}
      {me.is_admin ? (
        <form className="add-person" onSubmit={(e) => {
          e.preventDefault();
          if (chosen) change(() => addMember(matterId, Number(chosen))).then(() => setChosen(""));
        }}>
          <label>
            <span className="visually-hidden">Person to add</span>
            <select value={chosen} onChange={(e) => setChosen(e.target.value)} disabled={!addable.length}>
              <option value="">{addable.length ? "Choose a person…" : "Everyone already has access"}</option>
              {addable.map((u) => <option key={u.user_id} value={u.user_id}>{u.name}{u.name !== u.email ? ` (${u.email})` : ""}</option>)}
            </select>
          </label>
          <button type="submit" className="button button-primary" disabled={!chosen}>+ Add person</button>
        </form>
      ) : (
        <p className="footnote">Only your firm's admin can add or remove people.</p>
      )}
    </div>
  );
}
