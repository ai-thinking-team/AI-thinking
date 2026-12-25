"""Lists of submissions. Everyone sees the results; only the author sees the program."""
from django.contrib.auth import get_user_model
from django.db.models import Count, F
from django.utils.translation import gettext as _

from apps.accounts.learners import ACCOUNT_PREFIX, account_key
from apps.code_runner.languages import LANGUAGES

from . import problems
from .models import Submission

PAGE_SIZE = 30
BEST_COUNT = 50


def public_accounts():
    """Accounts whose name everyone may see."""
    return get_user_model().objects.filter(is_active=True).exclude(profile__in_ranking=False)


def _names(learners):
    ids = [learner.removeprefix(ACCOUNT_PREFIX) for learner in learners if learner.startswith(ACCOUNT_PREFIX)]
    return {
        account_key(user_id): name
        for user_id, name in public_accounts().filter(pk__in=ids).values_list('pk', 'username')
    }


def submission_rows(submissions, *, learner, language):
    """What a table shows of these submissions; titles in the given language."""
    submissions = list(submissions)
    names = _names({submission.learner for submission in submissions})
    rows = []
    for submission in submissions:
        problem = problems.find(submission.problem)
        account = submission.learner.startswith(ACCOUNT_PREFIX)
        rows.append({
            'submission': submission,
            'own': submission.learner == learner,
            'who': names.get(submission.learner) or (_('Anonymous') if account else _('Guest')),
            # An exercise that has been taken out keeps its id.
            'title': problem.texts[language]['title'] if problem else submission.problem,
            'problem': problem,
            'language': language_name(submission.language),
        })
    return rows


def language_name(code):
    return LANGUAGES[code].name if code in LANGUAGES else code


def verdict_counts(submissions):
    """[{'code', 'label', 'count'}] of the verdicts that occur."""
    counts = dict(submissions.order_by().values_list('verdict').annotate(Count('pk')))
    return [
        {'code': code, 'label': label, 'count': counts[code]}
        for code, label in Submission.Verdict.choices if code in counts
    ]


def best_submissions(problem_id):
    """The fastest accepted submission of every learner, fastest first."""
    best = {}
    accepted = Submission.objects.filter(
        problem=problem_id, verdict=Submission.Verdict.ACCEPTED,
    ).defer('source', 'cases').order_by(F('time_ms').asc(nulls_last=True), 'pk')
    for submission in accepted.iterator():
        best.setdefault(submission.learner, submission)
        if len(best) == BEST_COUNT:
            break
    return list(best.values())
