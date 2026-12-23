"""Run the conversational eval set (#115) through a system, turn by turn, and score it.

Usage: python -m evals.converse [--check] [--system baseline] [--ids conv1,conv2] [--matter public-corpus]

--check only checks the dialogues against evals/questions.toml: no database or model.

A system answers one turn given the turns before it. The only one so far is the baseline:
- **baseline** is POST /ask before the router: every message is a new question about the matter, so its
  intent is always "question", and it ignores the turns before.
- **router** is POST /ask with the intent router (#117): greetings and out-of-scope messages get fixed replies,
  questions about the matter are answered from the database, and only questions and follow-ups are searched.
  Follow-ups are still searched as written.
- **follow_ups** adds #118: a follow-up is rewritten into a standalone question from the earlier turns, and that
  is what's searched and answered.
Results are saved as evals/results/conversations_<time>_<model>_<system>.json. Run python -m evals.run too:
a chat change must not lose any of the single-question targets.
"""

import argparse
import hashlib
import json
import re
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

from openai import OpenAI

from evals.conversations import (CONVERSATIONS, HELD_OUT, counts, format_summary, load_conversations, problems,
                                 score_turn, summarise)
from evals.dataset import load_questions
from evals.run import RESULTS, LLMSettings, git_commit
from ingestion import db
from retrieval import answer as answering
from retrieval import intent as intents
from retrieval import replies
from retrieval import rewrite as rewriting
from retrieval import search as searching


class Baseline:
    """Today's POST /ask: each message on its own, as a new question."""

    name = "baseline"

    def __init__(self, conn, embedder, llm, model, matter):
        self.conn, self.embedder, self.llm, self.model, self.matter = conn, embedder, llm, model, matter
        self.keys = dict(conn.execute("SELECT id, source_key FROM documents WHERE matter_id = %s",
                                      (matter,)).fetchall())

    def respond(self, history, message):
        """history: [(message, response)] of the turns before. Returns the response dict score_turn reads."""
        return {"intent": "question", **self.answer(message)}

    def answer(self, question):
        """Search for the question and answer it, as POST /ask does."""
        hits = searching.search(self.conn, self.embedder, question, self.matter, k=20)
        a = answering.answer_question(self.conn, self.embedder, self.llm, self.model, question, self.matter)
        return {"searched": question, "found": a.found, "text": a.text,
                "citations": [(self.keys[c.document_id], c.page_start, c.page_end) for c in a.citations],
                "retrieved": [(self.keys[h.document_id], h.page_start, h.page_end) for h in hits]}


class Router(Baseline):
    """POST /ask with the intent router (#117): only questions and follow-ups are searched."""

    name = "router"

    def __init__(self, conn, embedder, llm, model, matter):
        super().__init__(conn, embedder, llm, model, matter)
        row = conn.execute("SELECT name FROM matters WHERE id = %s", (matter,)).fetchone()
        self.matter_name = row[0] if row else matter

    def respond(self, history, message):
        decided = intents.classify(message, [(m, r["text"]) for m, r in history], self.llm, self.model,
                                   self.matter_name)
        if decided.searched:
            response = self.answer(self.question(decided, history, message))
        else:
            text = (replies.about_matter(self.conn, self.matter, message) if decided.kind == "about_matter"
                    else replies.fixed_reply(decided))
            response = {"searched": None, "found": True, "text": text, "citations": [], "retrieved": []}
        return {**response, "intent": decided.kind, "intent_by": decided.by}

    def question(self, decided, history, message):
        """What to search: the message as written."""
        return message


class FollowUps(Router):
    """POST /ask with the router and follow-ups rewritten into standalone questions (#118)."""

    name = "follow_ups"

    def question(self, decided, history, message):
        if decided.kind != "follow_up":
            return message
        searched = [(r["searched"], r["text"]) for _, r in history if r.get("searched")]
        return rewriting.standalone(self.llm, self.model, message, searched)[0]


SYSTEMS = {"baseline": Baseline, "router": Router, "follow_ups": FollowUps}


def run(conversations, system, questions_by_id, held_out=False):
    """Each turn in order. For held-out dialogues nothing about the result is printed (decision 029)."""
    records = []
    total = sum(len(c.turns) for c in conversations)
    n = 0
    for c in conversations:
        history = []
        for turn in c.turns:
            n += 1
            started = time.time()
            response = system.respond(history, turn.message)
            history.append((turn.message, response))
            scores = score_turn(turn, response, questions_by_id)
            records.append({"turn": turn.id, "message": turn.message, "standalone": turn.standalone,
                            "scores": scores, "response": response, "seconds": round(time.time() - started, 1)})
            shown = "(held out)" if held_out else f"{turn.intent:<12} {_one_line(scores):<26} {turn.id}"
            print(f"[{n:3}/{total}] {shown}", flush=True)
    return records


def _one_line(s):
    if "correct_not_found" in s:
        return "not found ✓" if s["correct_not_found"] else "answered ✗"
    if "uncited" in s:
        return "uncited ✓" if s["uncited"] else "cited documents ✗"
    if "key_facts" in s:
        return f"facts {s['key_facts']:.0%}" + (f" | ret@5 {s['retrieval@5']:.0%}" if "retrieval@5" in s else "")
    return f"refused | ret@5 {s.get('retrieval@5', 0):.0%}"


def check():
    questions = load_questions()
    conversations = load_conversations(questions=questions)
    held_out = load_conversations(HELD_OUT, questions=questions)
    issues = problems(conversations + held_out, questions)
    for name, convs in (("Dev", conversations), ("Held out", held_out)):
        n_conv, n_turns, by_intent = counts(convs)
        print(f"{name}: {n_conv} conversations, {n_turns} turns: "
              + ", ".join(f"{v} {k}" for k, v in by_intent.items()))
    for issue in issues:
        print("  " + issue)
    print("The dialogues check out." if not issues else f"{len(issues)} problem(s).")
    return 1 if issues else 0


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--check", action="store_true", help="check the dialogues only: no database or model")
    parser.add_argument("--system", choices=sorted(SYSTEMS), default="baseline")
    parser.add_argument("--matter", default="public-corpus")
    parser.add_argument("--held-out-only", action="store_true",
                        help="run only the held-out dialogues: how prompt changes are judged (decision 029)")
    parser.add_argument("--ids", help="comma-separated dev conversation ids, to run a subset of the dev set only")
    parser.add_argument("--out", default=RESULTS)
    args = parser.parse_args(argv)
    if args.check:
        return check()

    questions = load_questions()
    conversations = load_conversations(questions=questions)
    held_out = load_conversations(HELD_OUT, questions=questions)
    if issues := problems(conversations + held_out, questions):
        sys.exit("The dialogues have problems; run with --check.\n" + "\n".join(issues))
    if args.ids:  # a dev subset for a quick look; the held-out set always runs whole, or not at all
        wanted = set(args.ids.split(","))
        conversations = [c for c in conversations if c.id in wanted]
        held_out = []
    if args.held_out_only:
        conversations = []
    settings = LLMSettings()
    llm = OpenAI(base_url=settings.llm_base_url, api_key=settings.vllm_api_key)

    from ingestion.embed import Embedder  # loads the model

    embedder = Embedder()
    system = SYSTEMS[args.system](db.connect(), embedder, llm, settings.llm_model, args.matter)
    started = datetime.now(timezone.utc)
    by_id = {q.id: q for q in questions}
    records = run(conversations, system, by_id)
    held_records = run(held_out, system, by_id, held_out=True) if held_out else []
    summary = summarise([r["scores"] for r in records]) if records else None
    if summary:
        print(f"\nDev set ({len(records)} turns):\n{format_summary(summary)}")
    held_summary = summarise([r["scores"] for r in held_records]) if held_records else None
    if held_summary:
        print(f"\nHeld out ({len(held_records)} turns; prompt changes are judged on these):\n"
              f"{format_summary(held_summary)}")

    result = {
        "summary": summary,
        "held_out_summary": held_summary,
        "settings": {
            "started": started.strftime("%Y-%m-%dT%H:%M:%SZ"),
            "seconds": round((datetime.now(timezone.utc) - started).total_seconds()),
            "git_commit": git_commit(), "system": args.system, "model": settings.llm_model,
            "llm_base_url": settings.llm_base_url, "embedding_model": embedder.name, "matter": args.matter,
            "conversations": len(conversations), "turns": len(records),
            "conversations_sha256": hashlib.sha256(CONVERSATIONS.read_bytes()).hexdigest()[:16],
            "held_out_sha256": hashlib.sha256(HELD_OUT.read_bytes()).hexdigest()[:16],
            "held_out_conversations": len(held_out), "held_out_turns": len(held_records),
        },
        "turns": records,
        "held_out_turns": held_records,  # not to be read turn by turn while tuning (decision 029)
    }
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    model = re.sub(r"[^A-Za-z0-9.]+", "-", settings.llm_model).strip("-")
    part = "_heldout" if args.held_out_only else ""
    name = f"conversations_{started:%Y%m%dT%H%M%SZ}_{model}_{args.system}{part}.json"
    (out / name).write_text(json.dumps(result, indent=2, ensure_ascii=False) + "\n")
    print(f"\nSaved {out / name}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
