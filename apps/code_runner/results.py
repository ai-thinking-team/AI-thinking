"""What running a program gives back, from the learner's browser or from the isolated runner.

`{'errors': text}` when the program cannot be compiled, otherwise `{'cases': [...]}` with one
`{'status', 'time', 'memory', 'output', 'log', 'error'}` per input: milliseconds, kilobytes and texts.
"""
import math

STATUSES = {'ok', 'timeout', 'runtime_error', 'memory_limit', 'output_limit', 'skipped'}
MAX_ERRORS = 4_000
# The columns behind them hold no more.
MAX_NUMBER = 2**31 - 1


class InvalidResult(ValueError):
    pass


def _number(value):
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value < 0:
        raise InvalidResult('A measurement is not a number.')
    return min(round(value), MAX_NUMBER)


def _text(value):
    if not isinstance(value, str):
        raise InvalidResult('A text is missing.')
    # PostgreSQL stores neither this character nor half a character, which JavaScript can print.
    return value.replace('\0', '\N{REPLACEMENT CHARACTER}').encode('utf-8', 'replace').decode('utf-8')


def _case(case):
    if not isinstance(case, dict) or case.get('status') not in STATUSES:
        raise InvalidResult('A test has no result.')
    return {
        'status': case['status'],
        'time': _number(case.get('time')),
        'memory': _number(case.get('memory')),
        **{name: _text(case.get(name, '')) for name in ('output', 'log', 'error')},
    }


def read_result(data, count):
    """The checked result for `count` inputs. Raises InvalidResult for anything else."""
    if not isinstance(data, dict):
        raise InvalidResult('Not a result.')
    if data.get('errors'):
        return {'errors': _text(data['errors'])[:MAX_ERRORS]}
    cases = data.get('cases')
    if not isinstance(cases, list) or len(cases) != count:
        raise InvalidResult('Some tests are missing.')
    return {'cases': [_case(case) for case in cases]}
