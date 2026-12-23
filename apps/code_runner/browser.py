"""Grading for sites without an isolated runner: Python runs in the learner's browser.

Learner code never runs in this process; only the values it produced are sent here
and compared with the expected ones. A learner could forge those values, which is
acceptable for self-study because only their own practice record depends on them.
"""
import json

from runner_service.harness import TEST_CATALOG, grade

from .runner import ExecutionResult, ExecutionStatus

MAX_RESULT_CHARS = 64_000


def browser_cases(test_case_ids):
    """What the page needs to run the tests. Hidden tests keep their expected value here."""
    cases = []
    for test_id in test_case_ids:
        test = TEST_CATALOG[test_id]
        case = {
            'id': test_id, 'function': test['function'],
            'args': list(test['args']), 'public': test['public'],
        }
        if test['public']:
            case['expected'] = test['expected']
        cases.append(case)
    return cases


class BrowserExecutionGateway:
    def __init__(self, raw_results):
        self.raw_results = raw_results or ''

    def run(self, request):
        outcomes = self._outcomes()
        if outcomes is None:
            return self._not_checked()
        try:
            result = grade(request.test_case_ids, lambda test_id: outcomes[test_id])
        except KeyError:
            return self._not_checked()
        return ExecutionResult(
            status=ExecutionStatus(result['status']),
            message=result['message'],
            tests=tuple(result['tests']),
        )

    def _outcomes(self):
        if not self.raw_results or len(self.raw_results) > MAX_RESULT_CHARS:
            return None
        try:
            data = json.loads(self.raw_results)
        except (ValueError, RecursionError):
            return None
        if not isinstance(data, dict) or not all(isinstance(item, dict) for item in data.values()):
            return None
        for item in data.values():
            for key in ('error_type', 'message'):
                if key in item:
                    item[key] = str(item[key]).replace('\n', ' ')[:160]
        return data

    @staticmethod
    def _not_checked():
        return ExecutionResult(
            status=ExecutionStatus.NOT_EXECUTED,
            message='Python could not run in this browser, so the code was saved but not checked.',
        )
