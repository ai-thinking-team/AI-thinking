"""What a learner has done in Coding, for the Progress page."""
from django.db.models import Prefetch

from apps.coding_quiz import exercise_list
from apps.coding_quiz.models import CodingExercise
from apps.learning_core.models import LearnerAttempt, MisconceptionRecord
from apps.learning_core.state_machine import WorkflowState

from .coding import sessions_for_browser


def needs_review(session):
    """Whether the final challenge failed, or a confirmed misconception is still open.

    MisconceptionRecord is append-only: diagnosing the same `code` again writes a
    new row, so only the newest row per code describes the learner's current state.
    """
    if session.current_state == WorkflowState.NEEDS_REVIEW:
        return True
    if session.current_state == WorkflowState.MASTERED:
        return False
    # Reads the prefetch of _latest_sessions() instead of one query per session.
    latest_by_code = {record.code: record for record in session.misconceptions.all()}
    return any(
        record.status in {MisconceptionRecord.Status.CONFIRMED, MisconceptionRecord.Status.REPEATED}
        for record in latest_by_code.values()
    )


def _latest_sessions(learner):
    """{activity_id: the learner's newest session for that exercise}."""
    latest = {}
    for session in sessions_for_browser(learner).prefetch_related(
        # Ordered, because needs_review() keeps the last row per code.
        Prefetch('misconceptions', queryset=MisconceptionRecord.objects.order_by('created_at', 'pk')),
    ):
        latest.setdefault(session.activity_id, session)
    return latest


def coding_progress(learner):
    """Totals, one row per exercise group, and the exercises the learner has submitted."""
    statuses = exercise_list.learner_statuses(learner)
    scores = exercise_list.best_scores(learner)
    sessions = _latest_sessions(learner)
    groups, rows = {}, []
    for exercise in CodingExercise.objects.filter(active=True).select_related('activity__concept__topic'):
        topic = exercise.activity.concept.topic
        group = groups.setdefault(topic.pk, {'topic': topic, 'total': 0, 'solved': 0, 'points': 0})
        group['total'] += 1
        status = statuses.get(exercise.activity_id)
        if status is None:
            continue
        score = scores.get(exercise.activity_id)
        points = exercise_list.points(score)
        group['points'] += points
        group['solved'] += status == exercise_list.COMPLETED
        session = sessions[exercise.activity_id]
        rows.append({
            'exercise': exercise, 'status': status, 'score': score, 'points': points,
            'session': session, 'needs_review': needs_review(session),
        })
    rows.sort(key=lambda row: row['session'].updated_at, reverse=True)
    rows.sort(key=lambda row: not row['needs_review'])
    return {
        'groups': list(groups.values()),
        'rows': rows,
        'points': sum(row['points'] for row in rows),
        'exercise_count': sum(group['total'] for group in groups.values()),
        'solved_count': sum(row['status'] == exercise_list.COMPLETED for row in rows),
        'review_count': sum(row['needs_review'] for row in rows),
        'submission_count': LearnerAttempt.objects.filter(
            learning_session__browser_session_key=learner,
            learning_session__activity__coding_exercise__isnull=False,
        ).count() if rows else 0,
    }
