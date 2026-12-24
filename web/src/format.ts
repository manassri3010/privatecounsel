// Text the screens show, worded as in docs/design.

/** "p. 7", "pp. 1 to 5", "pp. 1, 3 and 7", "pp. 1 to 3 and 7". */
export function pagesText(pages: number[]): string {
  const sorted = [...new Set(pages)].sort((a, b) => a - b);
  if (sorted.length === 0) return "";
  if (sorted.length === 1) return `p. ${sorted[0]}`;
  const runs: string[] = [];
  let start = sorted[0];
  let prev = sorted[0];
  for (const page of [...sorted.slice(1), Infinity]) {
    if (page === prev + 1) {
      prev = page;
      continue;
    }
    runs.push(start === prev ? `${start}` : prev === start + 1 ? `${start}, ${prev}` : `${start} to ${prev}`);
    start = prev = page;
  }
  const last = runs.pop()!;
  return `pp. ${runs.length ? `${runs.join(", ")} and ${last}` : last}`;
}

const MINUTE = 60_000;
const HOUR = 60 * MINUTE;
const DAY = 24 * HOUR;

export function dateText(iso: string): string {
  return new Date(iso).toLocaleDateString("en-GB", { day: "numeric", month: "short", year: "numeric" });
}

/** "Just now", "5 min ago", "2 hours ago", "Yesterday", "3 days ago", "1 week ago", then the date. */
export function ago(iso: string, now = Date.now()): string {
  const elapsed = Math.max(0, now - new Date(iso).getTime());
  if (elapsed < MINUTE) return "Just now";
  if (elapsed < HOUR) return `${Math.floor(elapsed / MINUTE)} min ago`;
  if (elapsed < DAY) return plural(Math.floor(elapsed / HOUR), "hour") + " ago";
  if (elapsed < 2 * DAY) return "Yesterday";
  if (elapsed < 7 * DAY) return `${Math.floor(elapsed / DAY)} days ago`;
  if (elapsed < 30 * DAY) return plural(Math.floor(elapsed / (7 * DAY)), "week") + " ago";
  return dateText(iso);
}

/** The documents table's "Added": recent ones relative, older ones as a date. */
export function addedText(iso: string, now = Date.now()): string {
  return now - new Date(iso).getTime() < HOUR ? ago(iso, now) : dateText(iso);
}

export function plural(n: number, word: string): string {
  return `${n} ${word}${n === 1 ? "" : "s"}`;
}

// Dark tints that keep white initials above 7:1, blue first as in docs/design/app-v3.
const AVATAR_COLOURS = ["#1e3a6e", "#14476b", "#3a3a3a", "#23462f", "#4a2f5e"];

/** The same colour for a person everywhere. */
export function avatarColour(userId: number): string {
  return AVATAR_COLOURS[Math.abs(userId - 1) % AVATAR_COLOURS.length]; // the first user, usually the admin, in blue
}

export const STATUS_TEXT = { active: "Active", on_hold: "On hold", closed: "Closed" } as const;
