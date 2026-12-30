# How Coding works

This file describes what the application does and which rules a change must keep. "AI coach" means the help
inside the web application; it does not limit how developers use AI.

## 1. Why it is built this way

The project theme (gPBL 2026) is:

> Design a learning method that helps students continue to think, judge, and grow independently in an era where AI use is normal.

Students can ask a general AI for a finished program and pass an exercise without understanding it. So
the site judges programs like a contest judge does, and the AI coach only ever helps with the next step.

## 2. What a learner does

1. **Choose an exercise.** Each is written in Vietnamese, English and Japanese and has the language chosen in
   Settings, like the rest of the site.
2. **Write a program** in C++, C, Java, Python or JavaScript. It reads standard input and prints its answer.
   "Run the examples" and "Try your own input" save nothing.
3. **Submit.** Every test runs and the submission is saved with its verdict:

   | Code | Meaning |
   |---|---|
   | AC | every output is right |
   | WA | an output is wrong |
   | TLE, MLE, OLE | too much time, memory or output |
   | RTE | the program stopped with an error |
   | CE | the program could not be compiled |
   | IE | nothing could run the program; it does not count |

   Extra spaces and empty lines do not matter. After two endless tests the remaining ones are skipped (SC).
4. **Improve it.** Failed examples show input, expected and printed output. Hidden tests show only their
   verdict and the kind of error. The history of the exercise is beside its text.
5. **Explain it.** After AC, the learner says in one to three sentences why the program works.

Every exercise is worth one point, shared equally among its tests; the best submission counts. Verdicts,
points and names are public (an account can hide its name), programs are visible only to their author.

## 3. The AI coach

| Step | What the learner gets | Written by |
|---|---|---|
| 1 | a question about the first failure | AI, or a prepared question |
| 2 | a hint | AI from the prepared hint, or the prepared hint |
| 3 | the idea in words | prepared |
| 4 | the reference solution | prepared |

Rules that must not be weakened:

1. There is no help before a submission that was judged and is not right yet.
2. The next step opens only after the learner has changed the program and submitted it again.
3. The coach asks before it tells, and says one thing at a time.
4. The application decides which step is next, not the AI. Answers of the AI are checked before they are shown;
   if they are unusable or no AI is available, prepared texts take their place.
5. The AI never receives the program, only the verdict, a failed example, one line of the error message and what
   the learner chose to write about the program.
6. An unclear explanation leads to one question back, not to a lower score.

## 4. Running programs

- Programs never run inside the Django process.
- By default they run in the learner's own browser: Clang, a Java compiler and Python are downloaded once from a
  CDN (`BROWSER_TOOLS` in `config/settings.py`), JavaScript needs nothing. The server compares the outputs, so the page never
  contains an expected output of a hidden test. A learner who knows how can still forge a result.
- For results that must be trusted, set `CODE_RUNNER_URL` to an isolated runner (`runner_service/README.md`).
  It answers in the same format (`apps/code_runner/results.py`), and the page then no longer gets the hidden inputs.

## 5. Where things are

| Path | What it does |
|---|---|
| `apps/coding_quiz/problems/` | the exercises (see `CODING_CATALOG.md`) |
| `apps/coding_quiz/judging.py` | outputs → verdict and points |
| `apps/coding_quiz/coach.py` | steps of the coach, explanation |
| `apps/coding_quiz/submissions.py`, `ranking.py`, `exercise_list.py` | the public lists |
| `apps/code_runner/languages.py` | languages, time limits, templates |
| `static/js/judge.js`, `static/js/judge/` | runs programs in the browser |
| `runner_service/` | the optional isolated runner |
| `apps/progress/`, `apps/accounts/` | progress page, accounts |

The models of the first version (plans, attempts, Teach-Back, mastery) are kept in `apps/learning_core/models.py` only
so that no saved data is lost. Nothing reads or writes them, except that deleting an account deletes its rows.

## 6. Before a change is finished

```bash
python manage.py check
python manage.py makemigrations --check --dry-run
python manage.py test
```

Never commit `.env`, API keys or other secrets. Every text on a page needs its Vietnamese and Japanese
translation in `locale/`; compile a changed file with
`python scripts/compile_po.py locale/vi/LC_MESSAGES/django.po`.
