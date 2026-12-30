"""The exercises: programs that read standard input and print their result.

Every group is a TOML file in this folder. After changing one, run `python manage.py build_problems`:
it runs the reference solutions and writes problems.json, which is all that the website reads.
"""

import json
from dataclasses import dataclass
from functools import cache
from pathlib import Path

FOLDER = Path(__file__).parent
BUILT = FOLDER / "problems.json"
LANGUAGES = ("vi", "en", "ja")
# What an exercise is about, across the groups.
TYPES = {
    "format": {"vi": "Định dạng kết quả", "en": "Formatting output", "ja": "出力の形式"},
    "math": {"vi": "Toán học", "en": "Maths", "ja": "数学"},
    "simulation": {"vi": "Mô phỏng", "en": "Simulation", "ja": "シミュレーション"},
    "counting": {"vi": "Đếm", "en": "Counting", "ja": "数え上げ"},
    "search": {"vi": "Tìm kiếm", "en": "Searching", "ja": "探索"},
    "sorting": {"vi": "Sắp xếp", "en": "Sorting", "ja": "並べ替え"},
    "optimum": {"vi": "Tìm tối ưu", "en": "Finding the best", "ja": "最適化"},
    "structure": {"vi": "Cấu trúc dữ liệu", "en": "Data structures", "ja": "データ構造"},
    "generate": {"vi": "Liệt kê", "en": "Listing all cases", "ja": "全列挙"},
}


@dataclass(frozen=True)
class Problem:
    id: str
    group: str
    # 1 is easy, 3 is hard.
    level: int
    type: str
    # Mathematical notation, so the same in every language.
    limits: str
    # Pairs of input and expected output. The learner sees the first `samples` of them.
    tests: tuple
    samples: int
    # In Python.
    solution: str
    # {language: {title, text, input, output, note, hint, idea}}
    texts: dict


@dataclass(frozen=True)
class Group:
    id: str
    names: dict
    problems: tuple


@cache
def groups():
    """Every group with its exercises, in teaching order."""
    data = json.loads(BUILT.read_text(encoding="utf-8"))
    return tuple(
        Group(group["id"], group["names"], tuple(
            Problem(**{**problem, "group": group["id"], "tests": tuple(map(tuple, problem["tests"]))})
            for problem in group["problems"]
        ))
        for group in data
    )


@cache
def _by_id():
    return {problem.id: problem for group in groups() for problem in group.problems}


def find(problem_id):
    return _by_id().get(problem_id)
