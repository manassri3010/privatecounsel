import { expect, test } from "vitest";
import { addedText, ago, pagesText } from "./format";

test("page lists read as in the design", () => {
  expect([pagesText([7]), pagesText([1, 2, 3, 4, 5]), pagesText([7, 1, 3]), pagesText([1, 2, 3, 7]),
    pagesText([4, 5]), pagesText([])]).toEqual(["p. 7", "pp. 1 to 5", "pp. 1, 3 and 7", "pp. 1 to 3 and 7",
    "pp. 4, 5", ""]);
});

test("times read naturally, then as dates", () => {
  const now = Date.parse("2026-12-23T12:00:00Z");
  const at = (minutes: number) => new Date(now - minutes * 60_000).toISOString();
  expect([ago(at(0.5), now), ago(at(5), now), ago(at(60), now), ago(at(150), now), ago(at(60 * 30), now),
    ago(at(60 * 24 * 3), now), ago(at(60 * 24 * 8), now), ago(at(60 * 24 * 60), now)])
    .toEqual(["Just now", "5 min ago", "1 hour ago", "2 hours ago", "Yesterday", "3 days ago", "1 week ago",
      "24 Oct 2026"]);
  expect([addedText(at(0.5), now), addedText(at(90), now)]).toEqual(["Just now", "23 Dec 2026"]);
});
