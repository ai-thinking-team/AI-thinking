from django.shortcuts import render

from apps.accounts.learners import learner_key
from apps.progress.services import overall_progress_totals, subject_progress_summary


def _progress_context(request):
    """Per-subject badges plus the overall totals bar.

    core/home.html and core/subjects.html both include
    core/subject_selection.html, so both entry points need this context or
    the page silently renders "Not started yet" for
    every subject (Django swallows missing template variables).
    """
    progress_summary = subject_progress_summary(learner_key(request))
    return {
        'progress_summary': progress_summary,
        'overall_progress': overall_progress_totals(progress_summary),
    }


def home(request):
    return render(request, 'core/home.html', _progress_context(request))


def subject_selection(request):
    return render(request, 'core/subjects.html', _progress_context(request))
