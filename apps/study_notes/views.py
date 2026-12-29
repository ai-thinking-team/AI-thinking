import json
import math
from functools import wraps

from django.http import Http404, JsonResponse
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils.translation import gettext as _
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from apps.accounts.learners import learner_key
from apps.ai_engine.client import is_ai_configured
from apps.ai_engine.exceptions import AIServiceUnavailable

from .extraction import ExtractionError
from .forms import ACCEPTED, UploadForm
from .models import StudyDocument
from .services import (
    StudyError,
    answer_question,
    check_document_limit,
    check_rate,
    create_document,
    document_questions,
    documents_for_browser,
    generate_next_section,
    quiz_data,
    quiz_summary,
    rate_own_answer,
    section_data,
    sections_data,
    speech_tag,
)


MAX_JSON_BYTES = 50_000


def _own_document(request, document_id):
    """The document if it belongs to this learner; anyone else gets a 404."""
    learner = learner_key(request)
    document = learner and StudyDocument.objects.filter(
        pk=document_id, browser_session_key=learner,
    ).first()
    if not document:
        raise Http404(_('This document does not exist, or it belongs to another account or browser.'))
    return document


def _json_errors(view):
    """Report expected failures the way the page scripts read them."""
    @wraps(view)
    def wrapped(request, *args, **kwargs):
        try:
            return JsonResponse({'ok': True, **view(request, *args, **kwargs)})
        except Http404 as exc:
            return JsonResponse({'ok': False, 'error': str(exc)}, status=404)
        except StudyError as exc:
            return JsonResponse({'ok': False, 'error': str(exc)}, status=400)
    return wrapped


def _json_body(request):
    error = StudyError(_('The request could not be read. Reload the page and try again.'))
    try:
        if int(request.META.get('CONTENT_LENGTH') or 0) > MAX_JSON_BYTES:
            raise error
        body = json.loads(request.body)
    except (ValueError, RecursionError) as exc:
        raise error from exc
    if not isinstance(body, dict):
        raise error
    return body


@never_cache
@require_http_methods(['GET', 'POST'])
def home(request):
    form = UploadForm(request.POST, request.FILES) if request.method == 'POST' else UploadForm()
    if request.method == 'POST' and form.is_valid():
        learner = learner_key(request, create=True)
        try:
            check_document_limit(learner)
            check_rate(learner, 'upload')
            document = create_document(
                browser_session_key=learner,
                uploads=form.cleaned_data['files'],
                language=form.cleaned_data['language'],
                title=form.cleaned_data['title'],
            )
        except (ExtractionError, StudyError) as exc:
            form.add_error('files', str(exc))
        else:
            return redirect('study_notes:document', document_id=document.pk)
    return render(request, 'study_notes/home.html', {
        'form': form,
        'documents': list(documents_for_browser(learner_key(request))),
        'ai_configured': is_ai_configured(),
        'accepted': ACCEPTED,
    })


@never_cache
@require_GET
def document(request, document_id):
    study_document = _own_document(request, document_id)
    sections = sections_data(study_document)
    return render(request, 'study_notes/document.html', {
        'document': study_document,
        'sections': sections,
        'study_data': {
            'language': study_document.language,
            'speechTag': speech_tag(study_document.language),
            'title': study_document.title,
            'sections': sections,
            'generateUrl': reverse('study_notes:generate', args=[study_document.pk]),
            'quizUrl': reverse('study_notes:quiz', args=[study_document.pk]),
        },
        'ai_configured': is_ai_configured(),
        'quiz_summary': quiz_summary(study_document),
    })


@require_POST
@_json_errors
def generate(request, document_id):
    study_document = _own_document(request, document_id)
    check_rate(learner_key(request), 'generate')
    try:
        section, remaining = generate_next_section(
            study_document, patient=_json_body(request).get('patient') is True,
        )
    except AIServiceUnavailable as exc:
        # The page asks again after `busy` seconds, or stops being patient.
        return {'section': None, 'busy': max(1, math.ceil(exc.retry_after))}
    return {
        'section': section_data(section, study_document) if section else None,
        'remaining': remaining,
    }


@never_cache
@require_GET
def quiz(request, document_id):
    study_document = _own_document(request, document_id)
    number = request.GET.get('section')
    if number is not None:
        if not number.isdecimal() or not study_document.sections.filter(number=int(number[:4])).exists():
            raise Http404(_('This section does not exist.'))
        number = int(number)
    questions, sections = quiz_data(study_document, section_number=number, retry='retry' in request.GET)
    quiz_url = reverse('study_notes:quiz', args=[study_document.pk])
    return render(request, 'study_notes/quiz.html', {
        'document': study_document,
        'quiz_data': {
            'questions': questions,
            'sections': sections,
            'answerUrl': reverse('study_notes:answer', args=[study_document.pk]),
            'documentUrl': reverse('study_notes:document', args=[study_document.pk]),
            'retryUrl': f'{quiz_url}?retry=1',
        },
    })


@require_POST
@_json_errors
def answer(request, document_id):
    study_document = _own_document(request, document_id)
    body = _json_body(request)
    question_id = body.get('question')
    question = type(question_id) is int and document_questions(study_document).filter(pk=question_id).first()
    if not question:
        raise Http404(_('This question does not exist.'))
    check_rate(learner_key(request), 'answer')
    if 'self_rating' in body:
        return rate_own_answer(question, body['self_rating'])
    given = body.get('answer')
    return answer_question(question, given if isinstance(given, str) else '', language=study_document.language)


@require_POST
def delete(request, document_id):
    _own_document(request, document_id).delete()
    return redirect('study_notes:home')
