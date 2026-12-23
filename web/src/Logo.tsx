/** The scales mark and the name, as in the design. */
export function Logo({ size = 19 }: { size?: number }) {
  return (
    <div className="logo">
      <svg width={size + 3} height={size + 3} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2"
        aria-hidden="true">
        <path d="M12 3v18M5 7h14M7 7l-3 7a3 3 0 0 0 6 0zM17 7l-3 7a3 3 0 0 0 6 0z" />
      </svg>
      <span style={{ fontSize: size }}>PrivateCounsel</span>
    </div>
  );
}
