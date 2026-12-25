"""Filters, order and statistics of the exercise table."""
from django.db.models import Count, Max, Q

from . import problems
from .models import Submission

PAGE_SIZE = 30
FEATURED_COUNT = 7

NOT_TRIED, TRIED, SOLVED = STATUSES = ('not_tried', 'tried', 'solved')

# What each table column sorts by.
_SORT_KEYS = {
    'id': lambda row: row['problem'].id,
    'name': lambda row: row['title'].casefold(),
    'group': lambda row: row['group'].casefold(),
    'level': lambda row: row['problem'].level,
    'points': lambda row: row['points'],
    # Exercises nobody has handed in come after those nobody has solved.
    'rate': lambda row: row['stats']['rate'] if row['stats'] else -1,
    'solvers': lambda row: row['stats']['solvers'] if row['stats'] else -1,
    'status': lambda row: STATUSES.index(row['status']),
}
# These start with the smallest, the others with the largest.
_ASCENDING = {'id', 'name', 'group', 'level'}


def matching_problems(*, query='', group='', type_id='', level=''):
    """The exercises in teaching order. `query` finds titles in every language, and ids."""
    words = query.casefold()
    return [
        problem for item in problems.groups() if group in ('', item.id)
        for problem in item.problems
        if type_id in ('', problem.type) and level in ('', str(problem.level)) and (
            words in problem.id or any(words in texts['title'].casefold() for texts in problem.texts.values())
        )
    ]


def next_problem(problem):
    """The exercise after this one, or None after the last."""
    everything = matching_problems()
    following = everything.index(problem) + 1
    return everything[following] if following < len(everything) else None


def best_results(learner):
    """{exercise id: {'points', 'solved', 'count', 'last'}} of what this learner has handed in."""
    if not learner:
        return {}
    rows = Submission.objects.filter(learner=learner).order_by().values('problem').annotate(
        points=Max('points'), count=Count('pk'), last=Max('pk'),
        solved=Count('pk', filter=Q(verdict=Submission.Verdict.ACCEPTED)),
    )
    return {row['problem']: row | {'solved': bool(row['solved'])} for row in rows}


def status_of(result):
    if result is None:
        return NOT_TRIED
    return SOLVED if result['solved'] else TRIED


def sort_rows(rows, order):
    """Sort in place by a column name, "-" in front for largest first. Returns the order used, or ''."""
    column = order.removeprefix('-')
    if column not in _SORT_KEYS:
        return ''
    # Python keeps the teaching order of equal rows in both directions.
    rows.sort(key=_SORT_KEYS[column], reverse=order.startswith('-'))
    return order


def next_order(column, order):
    """The order a click on this column's heading asks for."""
    first = column if column in _ASCENDING else f'-{column}'
    other = f'-{column}' if first == column else column
    return other if order == first else first


def acceptance_stats(**filters):
    """{exercise id: {'attempts', 'solvers', 'rate'}} of the judged submissions.

    `solvers` counts learners, so handing in the same program again does not raise it.
    """
    accepted = Q(verdict=Submission.Verdict.ACCEPTED)
    rows = Submission.objects.filter(**filters).exclude(
        verdict=Submission.Verdict.INTERNAL_ERROR,
    ).order_by().values('problem').annotate(
        attempts=Count('pk'), accepted=Count('pk', filter=accepted),
        solvers=Count('learner', distinct=True, filter=accepted),
    )
    return {row['problem']: row | {'rate': 100 * row['accepted'] / row['attempts']} for row in rows}


def featured_problems(stats):
    """Most attempted first; teaching order until there is any activity."""
    return sorted(
        matching_problems(), key=lambda problem: -stats.get(problem.id, {}).get('attempts', 0),
    )[:FEATURED_COUNT]
