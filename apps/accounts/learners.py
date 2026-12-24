"""Whose work is whose.

Learning records carry one text key, `browser_session_key`. Without an account
it is the browser's session key; with one it is `user:<id>`, so the same work
opens on every device. A session key never contains a colon.
"""
import re

from django.db import transaction
from django.db.models import Exists, OuterRef
from django.utils import timezone

from apps.learning_core.models import LearnerAttempt, LearningSession
from apps.study_notes.models import StudyDocument


OWNED_MODELS = (LearningSession, StudyDocument)
_SESSION_KEY = re.compile(r'[a-z0-9]{32}')


def account_key(user):
    return f'user:{user.pk}'


def learner_key(request, *, create=False):
    """The key of whoever sends this request, or None for a browser without a session.

    `create` starts a session when there is none, for requests that save something.
    """
    # Asking for the user first also loads the session, which discards a cookie
    # that names no real session. Its raw value must never be used as a key.
    if request.user.is_authenticated:
        return account_key(request.user)
    if create and request.session.session_key is None:
        request.session.create()
    return request.session.session_key


def has_work(key):
    return bool(key) and any(
        model.objects.filter(browser_session_key=key).exists() for model in OWNED_MODELS
    )


def _open_sessions(key):
    return LearningSession.objects.filter(browser_session_key=key, active_slot=True).annotate(
        attempted=Exists(LearnerAttempt.objects.filter(learning_session=OuterRef('pk'))),
    )


@transaction.atomic
def adopt_browser_work(session_key, user):
    """Move what a browser saved before logging in to the account.

    An exercise can only be open once per learner. When both sides have it open,
    one that was never answered gives way; otherwise the latest stays open and
    the other is kept as an earlier try.
    """
    if not _SESSION_KEY.fullmatch(session_key or ''):
        return
    key = account_key(user)
    in_account = {session.activity_id: session for session in _open_sessions(key)}
    for session in _open_sessions(session_key):
        other = in_account.get(session.activity_id)
        if other is None or session.activity_id is None:
            continue
        if not session.attempted:
            session.delete()
        elif not other.attempted:
            other.delete()
        else:
            earlier = min(session, other, key=lambda item: item.updated_at)
            LearningSession.objects.filter(pk=earlier.pk).update(
                ended_at=timezone.now(), active_slot=None,
            )
    for model in OWNED_MODELS:
        model.objects.filter(browser_session_key=session_key).update(browser_session_key=key)


@transaction.atomic
def forget_learner(key):
    for model in OWNED_MODELS:
        model.objects.filter(browser_session_key=key).delete()
