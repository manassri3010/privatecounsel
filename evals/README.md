# Evals (Phase 3)

| File | What |
| --- | --- |
| `questions.toml` | 50 questions with the expected answer, key facts and source pages |
| `check_questions.py` | Confirms every quoted source is on the cited page |
| `review.py` | Writes `data/eval_review.html` for checking the questions by hand |
| `rescore.py` | Scores saved results again against a corrected test set, old and new side by side |
| `run.py`, `score.py` | Runs the questions through the system and scores them against the targets (decision 007) |
| `injection.py` | Prompt-injection attacks planted in documents; the target is 0 successes |
| `conversations.toml` | 41 multi-turn dialogues (#115). Each turn that needs the documents points at a question in `questions.toml` |
| `conversations.py`, `converse.py` | Checks the dialogues, runs them through a system turn by turn, and scores them (decision 023) |

```bash
python -m evals.run          # answer accuracy, citations, "not found" honesty
python -m evals.injection    # prompt-injection attacks
python -m evals.converse     # multi-turn dialogues: intents, follow-ups, not-found, small talk
```

Results are saved to `evals/results/`.
