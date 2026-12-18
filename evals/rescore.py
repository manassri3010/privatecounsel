"""Score saved eval results again against a version of the test set, without calling any model.

Usage: python -m evals.rescore results/A.json [results/B.json ...] [--questions OLD.toml]

A correction to the test set (a missing acceptable page, say) changes the scores of answers already
given. Rescoring the saved answers shows how much of a score change comes from the test set rather
than from the system: report the old and new scores side by side (decision 013).
Questions are matched by text, so a saved run must use the same questions; changed sources are fine.
"""

import argparse
import json
from pathlib import Path

from evals.dataset import QUESTIONS, load_questions
from evals.score import METRICS, score_question, summarise


def rescore(run, questions):
    """The summary of a saved run, scored against `questions`."""
    by_text = {q.question: q for q in questions}
    scores = [score_question(by_text[r["question"]], r["retrieved"], r["answer"]) for r in run["questions"]]
    return summarise(scores)


def _cell(value):
    return "n/a" if value is None else f"{value:.1%}"


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("results", nargs="+", type=Path)
    parser.add_argument("--questions", type=Path, default=QUESTIONS, help="the test set to score against")
    args = parser.parse_args(argv)

    questions = load_questions(args.questions)
    for path in args.results:
        run = json.loads(path.read_text())
        saved, new = run["summary"], rescore(run, questions)
        print(f"\n{path.name}  ({run['settings']['model']})")
        print(f"  {'metric':<28} {'saved':>7} {'rescored':>9}")
        for name in METRICS:
            mark = "" if _cell(saved.get(name)) == _cell(new[name]) else "  *"
            print(f"  {name:<28} {_cell(saved.get(name)):>7} {_cell(new[name]):>9}{mark}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
