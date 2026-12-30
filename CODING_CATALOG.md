# Writing exercises

An exercise is a program that reads standard input and prints its answer. Every group is one TOML file in
`apps/coding_quiz/problems/`; `problems.json` beside them is built from these files and is all that the
website reads. Nothing about exercises is stored in the database.

## Add or change an exercise

1. Edit the TOML file of its group (or add a file and its name to `GROUP_ORDER` in `build.py`):

   ```toml
   [[problem]]
   id = "io02"              # letters of the group and two digits; stays the same for ever
   level = 1                # 1 easy, 2 medium, 3 hard
   type = "math"            # one of TYPES in __init__.py
   limits = "−10⁹ ≤ a, b ≤ 10⁹"
   samples = [["3 5", "8"], ["-4 1", "-3"]]       # shown to the learner: input and output
   tests = ["0 0", "1000000000 1000000000"]       # hidden: only the input
   generate = 'add(numbers(2, -10**9, 10**9))'    # optional: more hidden inputs
   solution = '''
   a, b = map(int, input().split())
   print(a + b)
   '''
   vi.title = "Tổng hai số"
   vi.text = "Cho hai số nguyên a và b. Hãy tính tổng của chúng."
   vi.input = "…"
   vi.output = "…"
   vi.hint = "…"            # step 2 of the AI coach: a question or a small example
   vi.idea = "…"            # step 3: the method in words, without code
   vi.note = "…"            # optional: explains the samples
   en.title = "…"           # the same texts in English (en) and Japanese (ja)
   ```

2. Build and test:

   ```bash
   python manage.py build_problems
   python manage.py test apps.coding_quiz
   ```

The build runs the reference solution to get every expected output. It refuses an exercise with a missing
translation, a symbol in the limits that a text does not explain, a sample that does not match the solution,
fewer than 8 tests, two equal inputs, the same answer for every test, or a slow solution. A test fails when `problems.json` was not built after a change.

## Good to know

- Learners write C++, C, Java, Python or JavaScript, so numbers must fit into 64 bits and the text must not
  mention the features of one language.
- Accept only one right output. If several are possible, ask for the smallest, the first, or a count.
- Submissions keep the id of their exercise. When an exercise is removed, they stay visible but no longer
  count.
