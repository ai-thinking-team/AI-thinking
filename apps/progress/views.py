from django.conf import settings
from django.http import Http404
from django.shortcuts import redirect, render
from django.views.decorators.http import require_POST

from apps.accounts.learners import learner_key

from .coding import coding_session_detail as coding_session_evidence
from .coding import coding_session_for_browser
from .dev_seed import clear_demo_progress, seed_demo_progress
from .services import coding_progress


def dashboard(request):
    return render(request, 'progress/dashboard.html', {'progress': coding_progress(learner_key(request))})


def coding_session_detail(request, session_id):
    """Everything the learner did in one try at an exercise, one level below dashboard()."""
    learning_session = coding_session_for_browser(learner_key(request), session_id)
    if learning_session is None:
        raise Http404('Learning session not found.')
    return render(
        request,
        'progress/session_detail.html',
        {
            'learning_session': learning_session,
            'evidence': coding_session_evidence(learning_session),
        },
    )


def dev_tools(request):
    if not settings.DEBUG:
        raise Http404
    return render(request, 'progress/dev_tools.html')


@require_POST
def dev_seed(request):
    if not settings.DEBUG:
        raise Http404
    seed_demo_progress(learner_key(request, create=True))
    return redirect('progress:dashboard')


@require_POST
def dev_clear(request):
    if not settings.DEBUG:
        raise Http404
    clear_demo_progress(learner_key(request))
    return redirect('progress:dashboard')
