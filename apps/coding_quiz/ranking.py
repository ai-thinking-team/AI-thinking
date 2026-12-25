"""Accounts in order of the points their best submissions earned."""
from collections import defaultdict

from django.db.models import Max

from apps.accounts.learners import ACCOUNT_PREFIX, account_key

from . import problems
from .models import Submission
from .submissions import public_accounts


def standings():
    """[{'rank', 'user_id', 'username', 'points', 'solved'}]; equal points share a rank.

    Work done without an account has no name to show. Accounts that chose to stay
    out, or have no points yet, are left out as well.
    """
    best = defaultdict(list)
    rows = Submission.objects.filter(
        learner__startswith=ACCOUNT_PREFIX, points__gt=0,
    ).order_by().values_list('learner', 'problem').annotate(Max('points'))
    for learner, problem_id, points in rows:
        if problems.find(problem_id):
            best[learner].append(points)

    ranked = []
    for user_id, username in public_accounts().values_list('pk', 'username'):
        points = best[account_key(user_id)]
        if points:
            ranked.append({
                'user_id': user_id, 'username': username, 'solved': points.count(1),
                # Rounded as shown, so what looks equal is ranked equal.
                'points': round(sum(points), 2),
            })
    ranked.sort(key=lambda row: (-row['points'], -row['solved'], row['username'].casefold()))
    for position, row in enumerate(ranked, 1):
        above = ranked[position - 2] if position > 1 else None
        row['rank'] = above['rank'] if above and above['points'] == row['points'] else position
    return ranked
