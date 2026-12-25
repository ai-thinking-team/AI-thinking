"""A learner's own submissions across all exercises, newest first."""
from collections import Counter

from apps.code_runner.runner import ExecutionStatus
from apps.learning_core.models import LearnerAttempt

from .exercise_list import points
from .services import EXECUTION_STATUS_FEEDBACK, execution_status_feedback

PAGE_SIZE = 30


def learner_submissions(learner):
    if not learner:
        return LearnerAttempt.objects.none()
    return LearnerAttempt.objects.filter(
        learning_session__browser_session_key=learner,
        learning_session__activity__coding_exercise__isnull=False,
    ).select_related(
        'learning_session__activity__coding_exercise', 'learning_session__activity__concept__topic',
    ).order_by('-created_at', '-pk')


def result_counts(submissions):
    """[{'status', 'label', 'count'}] for the results that occur, in the order of the feedback table."""
    counts = Counter(submissions.order_by().values_list('evaluation__status', flat=True))
    return [
        {'status': status, 'label': label, 'count': counts[status]}
        for status, (label, _guidance) in EXECUTION_STATUS_FEEDBACK.items() if counts[status]
    ]


def submission_row(attempt):
    evaluation = attempt.evaluation
    passed, total = evaluation.get('passed_tests'), evaluation.get('total_tests')
    return {
        'attempt': attempt,
        'exercise': attempt.learning_session.activity.coding_exercise,
        'label': execution_status_feedback(evaluation.get('status'))['label'],
        'passed': evaluation.get('status') == ExecutionStatus.PASSED.value,
        # Missing when the code was never judged.
        'score': (passed, total) if total else None,
        'points': points((passed, total)) if total else None,
    }
