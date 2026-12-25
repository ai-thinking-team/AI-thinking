from django.conf import settings
from django.http import Http404
from django.shortcuts import redirect, render
from django.views.decorators.http import require_POST

from apps.accounts.learners import learner_key
from apps.coding_quiz.statement import site_language, statement_language

from .dev_seed import clear_demo_progress, seed_demo_progress
from .services import coding_progress


def dashboard(request):
    titles = statement_language(request)
    return render(request, 'progress/dashboard.html', {
        'progress': coding_progress(learner_key(request), titles=titles, labels=site_language()),
        'statement_language': titles,
    })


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
