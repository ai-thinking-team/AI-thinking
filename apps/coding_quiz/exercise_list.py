"""Query, filters, order and statistics behind the Coding exercise table."""
from collections import defaultdict

from django.db.models import Exists, OuterRef, Q

from apps.code_runner.runner import ExecutionStatus
from apps.learning_core.models import LearnerAttempt, LearningSession
from apps.learning_core.state_machine import WorkflowState

from .models import CodingExercise

PAGE_SIZE = 30
FEATURED_COUNT = 7

NOT_STARTED = 'not_started'
IN_PROGRESS = 'in_progress'
COMPLETED = 'completed'
STATUSES = (NOT_STARTED, IN_PROGRESS, COMPLETED)

# What each table column sorts by.
_SORT_KEYS = {
    'id': lambda row: row['exercise'].slug,
    'name': lambda row: row['exercise'].activity.title.casefold(),
    'group': lambda row: row['exercise'].activity.concept.topic.name.casefold(),
    'points': lambda row: row['points'],
    # Exercises nobody has submitted come after those nobody has passed.
    'rate': lambda row: row['stats']['rate'] if row['stats'] else -1,
    'solvers': lambda row: row['stats']['solvers'] if row['stats'] else -1,
    'status': lambda row: STATUSES.index(row['status']),
}
_TEXT_COLUMNS = {'id', 'name', 'group'}

# Solved and explained; what follows TRANSFER_TASK is an optional challenge.
FINISHED_STATES = {
    WorkflowState.TRANSFER_TASK, WorkflowState.MASTERED, WorkflowState.NEEDS_REVIEW,
}
# The learner's code never ran, so these say nothing about how hard an exercise is.
_NOT_JUDGED = {ExecutionStatus.NOT_EXECUTED.value, ExecutionStatus.RUNNER_ERROR.value}


def filtered_exercises(*, query='', group='', concept=''):
    exercises = CodingExercise.objects.filter(active=True).select_related(
        'activity__concept__topic',
    )
    if query:
        exercises = exercises.filter(
            Q(activity__title__icontains=query)
            | Q(activity__prompt__icontains=query)
            | Q(slug__icontains=query)
        )
    if group:
        exercises = exercises.filter(activity__concept__topic__slug=group)
    if concept:
        exercises = exercises.filter(activity__concept__slug=concept)
    return list(exercises)


def learner_statuses(browser_session_key):
    """{activity_id: status} for this browser, best result across its sessions."""
    if not browser_session_key:
        return {}
    statuses = {}
    sessions = LearningSession.objects.filter(
        browser_session_key=browser_session_key, activity__coding_exercise__isnull=False,
    ).annotate(
        submitted=Exists(LearnerAttempt.objects.filter(learning_session=OuterRef('pk'))),
    ).values_list('activity_id', 'current_state', 'submitted')
    for activity_id, state, submitted in sessions:
        if state in FINISHED_STATES:
            statuses[activity_id] = COMPLETED
        elif submitted:
            statuses.setdefault(activity_id, IN_PROGRESS)
    return statuses


def best_scores(browser_session_key):
    """{activity_id: (passed, total)} of this browser's best judged submission."""
    if not browser_session_key:
        return {}
    best = {}
    rows = LearnerAttempt.objects.filter(
        learning_session__browser_session_key=browser_session_key,
        learning_session__activity__coding_exercise__isnull=False,
        evaluation__has_key='total_tests',
    ).values_list('learning_session__activity_id', 'evaluation__passed_tests', 'evaluation__total_tests')
    for activity_id, passed, total in rows:
        best[activity_id] = max(best.get(activity_id, (0, total)), (passed, total))
    return best


def points(score):
    """Every exercise is worth one point, and each passed test earns its share of it."""
    return score[0] / score[1] if score else 0


def sort_rows(rows, order):
    """Sort in place by a column name, "-" in front for largest first. Returns the order used, or ''."""
    column = order.removeprefix('-')
    if column not in _SORT_KEYS:
        return ''
    # Python keeps the catalog order of equal rows in both directions.
    rows.sort(key=_SORT_KEYS[column], reverse=order.startswith('-'))
    return order


def next_order(column, order):
    """The order a click on this column's heading asks for."""
    first = column if column in _TEXT_COLUMNS else f'-{column}'
    other = f'-{column}' if first == column else column
    return other if order == first else first


def acceptance_stats(**filters):
    """{activity_id: {'attempts', 'solvers', 'rate'}} from submissions that really ran.

    `solvers` counts distinct browsers, so resubmitting does not inflate it.
    """
    judged, passed, solvers = defaultdict(int), defaultdict(int), defaultdict(set)
    rows = LearnerAttempt.objects.filter(
        learning_session__activity__coding_exercise__isnull=False, **filters,
    ).values_list(
        'learning_session__activity_id', 'learning_session__browser_session_key', 'evaluation__status',
    )
    for activity_id, browser, status in rows:
        if not status or status in _NOT_JUDGED:
            continue
        judged[activity_id] += 1
        if status == ExecutionStatus.PASSED.value:
            passed[activity_id] += 1
            solvers[activity_id].add(browser)
    return {
        activity_id: {
            'attempts': total,
            'solvers': len(solvers[activity_id]),
            'rate': 100 * passed[activity_id] / total,
        }
        for activity_id, total in judged.items()
    }


def featured_exercises(stats):
    """Most attempted first; catalog order until there is any activity."""
    exercises = CodingExercise.objects.filter(active=True).select_related('activity')
    return sorted(
        exercises, key=lambda item: -stats.get(item.activity_id, {}).get('attempts', 0),
    )[:FEATURED_COUNT]
