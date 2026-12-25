"""Accounts in order of the points their best submissions earned."""
from collections import defaultdict

from django.contrib.auth import get_user_model

from apps.accounts.learners import ACCOUNT_PREFIX, account_key
from apps.learning_core.models import LearnerAttempt, LearningSession

from .exercise_list import FINISHED_STATES, points


def standings():
    """[{'rank', 'user_id', 'username', 'points', 'solved'}]; equal points share a rank.

    Work done without an account has no name to show. Accounts that chose to stay
    out, or have no points yet, are left out as well.
    """
    names = dict(
        get_user_model().objects.filter(is_active=True).exclude(profile__in_ranking=False)
        .values_list('pk', 'username')
    )
    best = defaultdict(dict)
    judged = LearnerAttempt.objects.filter(
        learning_session__browser_session_key__startswith=ACCOUNT_PREFIX,
        learning_session__activity__coding_exercise__active=True,
        evaluation__has_key='total_tests',
    ).values_list(
        'learning_session__browser_session_key', 'learning_session__activity_id',
        'evaluation__passed_tests', 'evaluation__total_tests',
    )
    for key, activity_id, passed, total in judged:
        best[key][activity_id] = max(best[key].get(activity_id, 0), points((passed, total)))
    solved = defaultdict(set)
    finished = LearningSession.objects.filter(
        browser_session_key__startswith=ACCOUNT_PREFIX,
        activity__coding_exercise__active=True, current_state__in=FINISHED_STATES,
    ).values_list('browser_session_key', 'activity_id')
    for key, activity_id in finished:
        solved[key].add(activity_id)

    rows = []
    for user_id, username in names.items():
        key = account_key(user_id)
        # Rounded as shown, so what looks equal is ranked equal.
        total = round(sum(best[key].values()), 2)
        if total:
            rows.append({'user_id': user_id, 'username': username, 'points': total, 'solved': len(solved[key])})
    rows.sort(key=lambda row: (-row['points'], -row['solved'], row['username'].casefold()))
    for position, row in enumerate(rows, 1):
        above = rows[position - 2] if position > 1 else None
        row['rank'] = above['rank'] if above and above['points'] == row['points'] else position
    return rows
