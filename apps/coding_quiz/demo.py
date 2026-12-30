"""Submissions without running a program, for tests and for the dev tools of the Progress page."""
from . import problems
from .judging import judge
from .models import Submission


def result(problem, right, **case):
    """What a program gives back that solves the first `right` tests; `case` describes the others."""
    done = {'status': 'ok', 'time': 10, 'memory': None, 'output': '?', 'log': '', 'error': ''}
    return {'cases': [
        done | {'output': expected} if number < right else done | case
        for number, (_input, expected) in enumerate(problem.tests)
    ]}


def add_submission(learner, problem_id, right=99, *, language='python', source='print(1)', **fields):
    problem = problems.find(problem_id)
    judged = judge(problem, result(problem, right), seconds=5)
    return Submission.objects.create(
        learner=learner, problem=problem.id, language=language, source=source, **judged | fields,
    )
