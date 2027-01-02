"""Turns the TOML files of this folder into problems.json."""

import io
import json
import random
import re
import sys
import time
import tomllib
from contextlib import redirect_stdout

from . import BUILT, FOLDER, LANGUAGES, TYPES

GROUP_ORDER = (
    "io", "branch", "loop", "number", "array", "prefix", "matrix", "string",
    "recursion", "sorting", "stack", "map", "greedy", "dp", "graph", "applied1", "applied2",
)
TEXTS = ("title", "text", "input", "output", "hint", "idea")
MIN_TESTS = 8
# The page downloads every input, and programs may print 64 KB per test.
MAX_INPUTS = 40_000
MAX_OUTPUT = 30_000
# Python in the browser is slower, and learners are not expected to find the fastest program.
MAX_SECONDS = 0.6
# n, or a letter with an index such as aᵢ and a₁.
SYMBOL = re.compile(r"(?<![A-Za-zÀ-ỹ])([A-Za-z]+)([₀-₉ᵢⱼₙₘₜ]*)(?![A-Za-zÀ-ỹ])")


class ProblemError(ValueError):
    pass


def symbols(text):
    """The names in a text; a₁, aₙ and aᵢ are the same one."""
    return {name + "ᵢ" * bool(index) for name, index in SYMBOL.findall(text)}


def run(solution, text):
    """What the reference solution prints for this input."""
    output, stdin = io.StringIO(), sys.stdin
    sys.stdin = io.StringIO(text)
    try:
        with redirect_stdout(output):
            exec(solution, {"__name__": "__main__"})
    finally:
        sys.stdin = stdin
    return output.getvalue().strip("\n")


def generated_inputs(problem):
    """The inputs that the `generate` snippet adds: add(line, line, ...), where a list is one line."""
    inputs = []
    # The same numbers in every build.
    source = random.Random(problem["id"])

    def add(*lines):
        inputs.append("\n".join(
            " ".join(map(str, line)) if isinstance(line, (list, tuple)) else str(line) for line in lines
        ))

    exec(problem.get("generate", ""), {
        "add": add, "random": source,
        "numbers": lambda count, low, high: [source.randint(low, high) for _ in range(count)],
        "word": lambda length, letters="abcdefghijklmnopqrstuvwxyz": "".join(source.choices(letters, k=length)),
    })
    return inputs


def build_problem(problem):
    def check(condition, message):
        if not condition:
            raise ProblemError(f"{problem.get('id')}: {message}")

    check(problem["level"] in (1, 2, 3), "level must be 1, 2 or 3")
    check(problem["type"] in TYPES, "unknown type")
    texts = {}
    for language in LANGUAGES:
        texts[language] = {key: value.strip() for key, value in problem[language].items()}
        check(all(texts[language].get(key) for key in TEXTS), f"a text is missing in {language}")
        check(set(texts[language]) <= {*TEXTS, "note"}, f"unknown text in {language}")
        unexplained = symbols(problem["limits"]) - symbols(" ".join(texts[language].values()))
        check(not unexplained, f"{sorted(unexplained)} of the limits is not explained in {language}")
    check(len({frozenset(text) for text in texts.values()}) == 1, "a note is missing in some language")

    solution = problem["solution"].strip()
    tests = []
    for index, text in enumerate([sample[0] for sample in problem["samples"]] + problem["tests"] + generated_inputs(problem)):
        started = time.perf_counter()
        output = run(solution, text)
        check(time.perf_counter() - started < MAX_SECONDS, f"the solution is slow for test {index + 1}")
        check(output, f"the solution prints nothing for test {index + 1}")
        check(len(output) <= MAX_OUTPUT, f"the output of test {index + 1} is too long")
        if index < len(problem["samples"]):
            check(output == problem["samples"][index][1], f"sample {index + 1} gives {output!r}")
        tests.append([text, output])
    inputs = [text for text, _output in tests]
    # A few exercises have hardly more inputs than this.
    check(len(tests) >= problem.get("min_tests", MIN_TESTS), f"only {len(tests)} tests")
    check(len(set(inputs)) == len(inputs), "two tests have the same input")
    check(sum(map(len, inputs)) <= MAX_INPUTS, f"{sum(map(len, inputs))} characters of input")
    check(len({output for _text, output in tests}) > 1, "every test has the same answer")
    return {
        "id": problem["id"], "level": problem["level"], "type": problem["type"], "limits": problem["limits"],
        "samples": len(problem["samples"]), "solution": solution, "texts": texts, "tests": tests,
    }


def build_group(name):
    data = tomllib.loads((FOLDER / f"{name}.toml").read_text(encoding="utf-8"))
    return {
        "id": name,
        "names": {language: data["group"][language] for language in LANGUAGES},
        "problems": [build_problem(problem) for problem in data["problem"]],
    }


def build():
    """The content of problems.json: one exercise per line, so that changes are easy to review."""
    sources = {path.stem for path in FOLDER.glob("*.toml")}
    if sources != set(GROUP_ORDER):
        raise ProblemError(f"files and GROUP_ORDER differ: {sorted(sources ^ set(GROUP_ORDER))}")
    data = [build_group(name) for name in GROUP_ORDER]
    ids = [problem["id"] for group in data for problem in group["problems"]]
    if len(set(ids)) != len(ids):
        raise ProblemError("two exercises have the same id")

    def line(value):
        return json.dumps(value, ensure_ascii=False, separators=(",", ":"))

    return "[\n" + ",\n".join(
        f'{{"id":{line(group["id"])},"names":{line(group["names"])},"problems":[\n'
        + ",\n".join(line(problem) for problem in group["problems"]) + "\n]}"
        for group in data
    ) + "\n]\n"


def write():
    BUILT.write_text(build(), encoding="utf-8", newline="\n")
