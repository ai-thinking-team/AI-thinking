"""Whose work is whose.

Submissions carry one text key, `learner`. Without an account it is the browser's session key;
with one it is `user:<id>`, so the same work opens on every device. A session key never contains
a colon.
"""
import re

from apps.coding_quiz.models import Submission
from apps.learning_core.models import LearningSession


ACCOUNT_PREFIX = 'user:'
_SESSION_KEY = re.compile(r'[a-z0-9]{32}')


def account_key(user_id):
    return f'{ACCOUNT_PREFIX}{user_id}'


def learner_key(request, *, create=False):
    """The key of whoever sends this request, or None for a browser without a session.

    `create` starts a session when there is none, for requests that save something.
    """
    # Asking for the user first also loads the session, which discards a cookie
    # that names no real session. Its raw value must never be used as a key.
    if request.user.is_authenticated:
        return account_key(request.user.pk)
    if create and request.session.session_key is None:
        request.session.create()
    return request.session.session_key


def has_work(key):
    return bool(key) and Submission.objects.filter(learner=key).exists()


def adopt_browser_work(session_key, user):
    """Move what a browser saved before logging in to the account."""
    if _SESSION_KEY.fullmatch(session_key or ''):
        Submission.objects.filter(learner=session_key).update(learner=account_key(user.pk))


def forget_learner(key):
    Submission.objects.filter(learner=key).delete()
    # What the first version of Coding saved.
    LearningSession.objects.filter(browser_session_key=key).delete()
