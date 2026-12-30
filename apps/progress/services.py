"""What a learner has done so far, for the Progress page."""
from apps.coding_quiz import exercise_list, problems


def coding_progress(learner, *, titles, labels):
    """Totals, one row per exercise group, and the exercises the learner has tried.

    `titles` is the language of the exercise titles, `labels` that of the group names.
    """
    best = exercise_list.best_results(learner)
    groups, rows = [], []
    for group in problems.groups():
        tried = [(problem, best[problem.id]) for problem in group.problems if problem.id in best]
        groups.append({
            'id': group.id, 'name': group.names[labels], 'total': len(group.problems),
            'solved': sum(result['solved'] for _problem, result in tried),
        })
        rows += [
            {'id': problem.id, 'title': problem.texts[titles]['title'], 'group': group.names[labels], **result}
            for problem, result in tried
        ]
    # What still needs work comes first, then the latest.
    rows.sort(key=lambda row: (row['solved'], -row['last']))
    solved = sum(row['solved'] for row in rows)
    return {
        'groups': groups,
        'rows': rows,
        'points': sum(row['points'] for row in rows),
        'exercise_count': sum(group['total'] for group in groups),
        'solved_count': solved,
        'open_count': len(rows) - solved,
        'submission_count': sum(row['count'] for row in rows),
    }
