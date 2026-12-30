"""Example submissions for whoever develops the site."""
from django.db import transaction

from apps.coding_quiz.demo import add_submission
from apps.coding_quiz.models import Submission

# How many tests of an exercise pass, oldest submission first.
DEMO_RESULTS = {'io01': (99,), 'io02': (0, 99), 'if01': (3, 5), 'loop01': (99,), 'arr01': (2,)}


@transaction.atomic
def seed_demo_progress(learner):
    for problem_id, results in DEMO_RESULTS.items():
        for right in results:
            add_submission(learner, problem_id, right)


def clear_demo_progress(learner):
    Submission.objects.filter(learner=learner).delete()
