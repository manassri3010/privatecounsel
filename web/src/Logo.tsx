/** The mark and the name, as in docs/design/app-v3: a small blue gradient square, then "Pagemark". */
export function Logo({ size = 17 }: { size?: number }) {
  return (
    <div className="logo" style={{ fontSize: size }}>
      <i className="logo-mark" aria-hidden="true" />
      <span>Pagemark</span>
    </div>
  );
}
