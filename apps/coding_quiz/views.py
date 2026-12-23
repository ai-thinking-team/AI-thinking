import random
from urllib.parse import urlencode

from django.conf import settings
from django.contrib import messages
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.paginator import Paginator
from django.http import HttpResponseBadRequest
from django.shortcuts import get_object_or_404, redirect, render
from django.templatetags.static import static
from django.utils.translation import gettext as _t
from django.utils.translation import gettext_lazy as _

from apps.ai_engine.client import ai_provider_status
from apps.code_runner.browser import BrowserExecutionGateway, browser_cases
from apps.code_runner.runner import isolated_runner_configured
from apps.learning_core.models import Concept, Topic
from apps.learning_core.state_machine import WorkflowState

from . import exercise_list
from .forms import CodeForm, ExplainForm
from .models import CodingExercise
from .services import (
    execution_status_feedback,
    get_demo_session,
    open_session,
    request_curated_hint,
    reset_demo_session,
    submit_code,
    submit_teach_back,
    submit_transfer_check,
)


STEPS = (
    ('code', _('Write code')),
    ('fix', _('Fix it with the AI coach')),
    ('explain', _('Explain it')),
)
STATE_TO_STAGE = {
    WorkflowState.FIRST_ATTEMPT: 'code',
    WorkflowState.GUIDED_REVISION: 'fix',
    WorkflowState.TEACH_BACK: 'explain',
    WorkflowState.TRANSFER_TASK: 'done',
    WorkflowState.MASTERED: 'done',
    WorkflowState.NEEDS_REVIEW: 'done',
}

CODING_SESSION_TRACKING_KEY = 'coding_demo_learning_session_id'


def _exercise_list(request, group=None):
    """The exercise table. `group` is set on a topic's own page; elsewhere it
    comes from the sidebar filter."""
    group_slug = group.slug if group else request.GET.get('group', '')
    query = request.GET.get('q', '').strip()
    concept_slug = request.GET.get('type', '')
    status = request.GET.get('status', '')
    if status not in exercise_list.STATUSES:
        status = ''

    statuses = exercise_list.learner_statuses(request.session.session_key)
    exercises = [
        item for item in exercise_list.filtered_exercises(
            query=query, group=group_slug, concept=concept_slug,
        )
        if not status or statuses.get(item.activity_id, exercise_list.NOT_STARTED) == status
    ]
    if 'random' in request.GET and exercises:
        return redirect('coding_quiz:exercise_detail', slug=random.choice(exercises).slug)

    stats = exercise_list.acceptance_stats()
    page = Paginator(exercises, exercise_list.PAGE_SIZE).get_page(request.GET.get('page'))
    rows = [
        {
            'exercise': item,
            'stats': stats.get(item.activity_id),
            'status': statuses.get(item.activity_id, exercise_list.NOT_STARTED),
        }
        for item in page
    ]
    filters = {
        'q': query, 'group': group_slug, 'type': concept_slug, 'status': status,
        'show_type': '1' if request.GET.get('show_type') else '',
    }
    topics = Topic.objects.filter(
        subject__slug='coding', concepts__activities__coding_exercise__active=True,
    ).distinct().order_by('name')
    concepts = Concept.objects.filter(
        topic__in=topics, activities__coding_exercise__active=True,
    ).distinct().order_by('name')
    return render(request, 'coding_quiz/exercise_list.html', {
        'topic': group,
        'topics': topics,
        'concepts': concepts,
        'page': page,
        'page_numbers': page.paginator.get_elided_page_range(page.number, on_each_side=2, on_ends=1),
        'rows': rows,
        'filters': filters,
        'filter_query': urlencode({key: value for key, value in filters.items() if value}),
        'featured': exercise_list.featured_exercises(stats),
        'ai_status': ai_provider_status(),
    })


def home(request):
    return _exercise_list(request)


def topic_exercises(request, topic_slug):
    return _exercise_list(request, group=get_object_or_404(
        Topic.objects.filter(subject__slug='coding'), slug=topic_slug,
    ))


def _session_tracking_key(exercise):
    if exercise.slug == 'double-numbers':
        return CODING_SESSION_TRACKING_KEY
    return f'{CODING_SESSION_TRACKING_KEY}:{exercise.slug}'


def _browser_learning_session(request, exercise):
    if request.session.session_key is None:
        request.session.create()
    learning_session, _ = get_demo_session(
        browser_session_key=request.session.session_key,
        exercise=exercise,
    )
    request.session[_session_tracking_key(exercise)] = learning_session.pk
    return open_session(learning_session)


def _gateway(form):
    """None means the configured isolated runner; otherwise judge what the browser computed."""
    if isolated_runner_configured():
        return None
    return BrowserExecutionGateway(form.cleaned_data['browser_results'])


def _handle_action(request, learning_session, exercise, forms):
    action = request.POST.get('action', '')
    form = forms.get(action)
    if form is not None and not form.is_valid():
        return None

    if action == 'submit':
        _attempt, result = submit_code(
            learning_session=learning_session,
            exercise=exercise,
            source_code=form.cleaned_data['source_code'],
            reasoning=form.cleaned_data['reasoning'],
            gateway=_gateway(form),
        )
        if result.status.value == 'PASSED':
            messages.success(request, _t('All tests passed. One last step: explain why it works.'))
    elif action == 'hint':
        request_curated_hint(learning_session=learning_session)
    elif action == 'explain':
        submit_teach_back(
            learning_session=learning_session,
            explanation=form.cleaned_data['explanation'],
        )
        if learning_session.current_state == WorkflowState.TEACH_BACK:
            # Keep the text on screen so the learner can improve it.
            return None
    elif action == 'challenge':
        _attempt, result = submit_transfer_check(
            learning_session=learning_session,
            exercise=exercise,
            source_code=form.cleaned_data['source_code'],
            reasoning=form.cleaned_data['reasoning'],
            gateway=_gateway(form),
        )
        if learning_session.current_state == WorkflowState.TRANSFER_TASK:
            messages.warning(request, _t('Your code is saved but could not be checked. You can submit it again.'))
            return redirect(f'{request.path}?challenge=1')
    elif action == 'reset':
        reset_demo_session(
            browser_session_key=request.session.session_key,
            exercise=exercise,
        )
        request.session.pop(_session_tracking_key(exercise), None)
    else:
        return HttpResponseBadRequest('This action is not available. Return to the current step and try again.')
    return redirect(request.path)


def _run_config(exercise, *, challenge):
    test_ids = exercise.transfer_test_ids if challenge else [
        *exercise.public_test_ids, *exercise.hidden_test_ids,
    ]
    cases = browser_cases(test_ids)
    in_browser = not isolated_runner_configured()
    return {
        'workerUrl': static('js/python-worker.js'),
        'pythonUrl': settings.BROWSER_PYTHON_URL,
        'gradeInBrowser': in_browser,
        # Hidden inputs are only sent when this browser has to run them.
        'cases': cases if in_browser else [case for case in cases if case['public']],
    }


def exercise(request, slug='double-numbers'):
    selected_exercise = get_object_or_404(
        CodingExercise.objects.select_related(
            'activity__concept__topic', 'transfer_activity'
        ),
        slug=slug,
        active=True,
    )
    learning_session = _browser_learning_session(request, selected_exercise)
    attempts = list(learning_session.attempts.order_by('revision_number', 'created_at'))
    for attempt in attempts:
        attempt.result_label = execution_status_feedback(attempt.evaluation.get('status'))['label']
    latest_attempt = attempts[-1] if attempts else None
    solution = learning_session.coach_interactions.filter(
        interaction_type='HINT',
        request_context__phase='revision',
        response__should_reveal_solution=True,
    ).order_by('-created_at', '-pk').first()
    latest_challenge = learning_session.transfer_attempts.order_by('-created_at', '-pk').first()
    # After seeing the solution the learner writes it again instead of patching old code.
    rewrite = bool(solution and latest_attempt and latest_attempt.pk == solution.learner_attempt_id)

    def bound(form_class, action, initial=None):
        is_action = request.method == 'POST' and request.POST.get('action') == action
        return form_class(request.POST if is_action else None, initial=initial)

    forms = {
        'submit': bound(CodeForm, 'submit', {
            'source_code': (
                latest_attempt.answer if latest_attempt and not rewrite
                else selected_exercise.starter_code
            ),
            'reasoning': latest_attempt.reasoning if latest_attempt else '',
        }),
        'explain': bound(ExplainForm, 'explain'),
        'challenge': bound(CodeForm, 'challenge', {
            'source_code': latest_challenge.response if latest_challenge else '',
            'reasoning': latest_challenge.reasoning if latest_challenge else '',
        }),
    }

    if request.method == 'POST':
        try:
            response = _handle_action(request, learning_session, selected_exercise, forms)
        except (ValidationError, PermissionDenied) as exc:
            error_text = '; '.join(exc.messages) if isinstance(exc, ValidationError) else str(exc)
            messages.error(request, error_text)
            response = None
        if response is not None:
            return response

    learning_session.refresh_from_db()
    state = WorkflowState(learning_session.current_state)
    stage = STATE_TO_STAGE[state]
    if stage == 'done' and state == WorkflowState.TRANSFER_TASK and (
        'challenge' in request.GET or request.POST.get('action') == 'challenge'
    ):
        stage = 'challenge'
    step_keys = [key for key, _label in STEPS]
    current_index = step_keys.index(stage) if stage in step_keys else len(STEPS)
    evaluation = latest_attempt.evaluation if latest_attempt else None
    question = learning_session.coach_interactions.filter(
        interaction_type='DIAGNOSTIC',
    ).order_by('-created_at', '-pk').first()

    return render(request, 'coding_quiz/exercise.html', {
        'exercise': selected_exercise,
        'learning_session': learning_session,
        'stage': stage,
        'progress_steps': [
            {'label': label, 'current': index == current_index, 'complete': index < current_index}
            for index, (_key, label) in enumerate(STEPS)
        ],
        'code_form': forms['submit'],
        'explain_form': forms['explain'],
        'challenge_form': forms['challenge'],
        'attempts': attempts,
        'evaluation': evaluation,
        'execution_feedback': execution_status_feedback(evaluation['status']) if evaluation else None,
        'failed_public_tests': [
            test for test in (evaluation or {}).get('tests', ()) if 'expected' in test
        ],
        'coach_question': question.response.get('message') if question else '',
        'hints': [
            hint for attempt in learning_session.attempts.order_by('created_at').prefetch_related('hint_usage')
            for hint in attempt.hint_usage.all()
        ],
        'solution': solution,
        'rewrite': rewrite,
        'teach_back': learning_session.teach_back_attempts.order_by('-created_at', '-pk').first(),
        'challenge_attempt': latest_challenge,
        'mastery_record': learning_session.mastery_records.order_by('-created_at').first(),
        'run_config': _run_config(selected_exercise, challenge=stage == 'challenge'),
        'ai_status': ai_provider_status(),
    })
