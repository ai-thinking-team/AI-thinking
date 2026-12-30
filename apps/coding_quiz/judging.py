"""Turns what a program did with every test into a verdict, the way contest judges do."""
from .models import Submission

Verdict = Submission.Verdict

# Not run, because earlier tests had already taken too long.
SKIPPED = 'SC'
FAILURES = {
    'timeout': Verdict.TIME_LIMIT, 'runtime_error': Verdict.RUNTIME_ERROR,
    'memory_limit': Verdict.MEMORY_LIMIT, 'output_limit': Verdict.OUTPUT_LIMIT, 'skipped': SKIPPED,
}
# When tests end differently, the last of these that occurs is the verdict of the submission.
SEVERITY = (
    SKIPPED, Verdict.ACCEPTED, Verdict.WRONG_ANSWER, Verdict.MEMORY_LIMIT,
    Verdict.TIME_LIMIT, Verdict.RUNTIME_ERROR, Verdict.OUTPUT_LIMIT,
)
# What is kept of the texts of one test.
MAX_TEXT = 2_000


def _words(output):
    return [line.split() for line in output.split('\n') if line.strip()]


def same_output(actual, expected):
    """Every line needs the same words. Extra spaces and empty lines do not matter."""
    return _words(actual) == _words(expected)


def _judge_case(case, expected, seconds):
    if case['status'] in FAILURES:
        return FAILURES[case['status']]
    if case['time'] is not None and case['time'] > 1000 * seconds:
        return Verdict.TIME_LIMIT
    return Verdict.ACCEPTED if same_output(case['output'], expected) else Verdict.WRONG_ANSWER


def judge(problem, result, seconds):
    """The fields of the Submission. `result` is what code_runner.results describes."""
    total = len(problem.tests)
    if 'errors' in result:
        return {'verdict': Verdict.COMPILE_ERROR, 'total': total, 'message': result['errors']}
    cases = []
    for number, (case, (_input, expected)) in enumerate(zip(result['cases'], problem.tests, strict=True)):
        verdict = _judge_case(case, expected, seconds)
        kept = {'verdict': str(verdict), 'time': case['time'], 'memory': case['memory']}
        if verdict not in (Verdict.ACCEPTED, SKIPPED):
            if number < problem.samples:
                kept |= {name: case[name][:MAX_TEXT] for name in ('output', 'log', 'error')}
            else:
                # The input stays hidden, so only the last line, which names the error.
                kept['error'] = case['error'].strip().split('\n')[-1][:200]
        cases.append(kept)
    verdicts = [case['verdict'] for case in cases]
    passed = verdicts.count(Verdict.ACCEPTED)
    return {
        'verdict': max(verdicts, key=SEVERITY.index), 'passed': passed, 'total': total, 'points': passed / total,
        'time_ms': max((case['time'] for case in cases if case['time'] is not None), default=None),
        'memory_kb': max((case['memory'] for case in cases if case['memory']), default=None),
        'cases': cases,
    }
