from django.db import transaction

from apps.coding_quiz.models import CodingExercise
from apps.learning_core.models import LearnerAttempt, LearningSession
from apps.learning_core.state_machine import WorkflowState

# State and tests passed out of ten, one exercise each, in catalog order.
DEMO_RESULTS = (
    (WorkflowState.MASTERED, 10),
    (WorkflowState.NEEDS_REVIEW, 10),
    (WorkflowState.TRANSFER_TASK, 10),
    (WorkflowState.TEACH_BACK, 10),
    (WorkflowState.GUIDED_REVISION, 4),
)


@transaction.atomic
def seed_demo_progress(browser_session_key):
    exercises = CodingExercise.objects.filter(active=True).select_related('activity__concept__topic')
    for exercise, (state, passed) in zip(exercises, DEMO_RESULTS):
        session, _created = LearningSession.objects.update_or_create(
            browser_session_key=browser_session_key,
            topic=exercise.activity.concept.topic,
            activity=exercise.activity,
            active_slot=True,
            defaults={'current_state': state},
        )
        LearnerAttempt.objects.create(
            learning_session=session, activity=exercise.activity, answer=exercise.starter_code, reasoning='',
            evaluation={
                'status': 'PASSED' if passed == 10 else 'LOGIC_ERROR', 'passed_tests': passed, 'total_tests': 10,
            },
        )


def clear_demo_progress(browser_session_key):
    LearningSession.objects.filter(browser_session_key=browser_session_key).delete()
