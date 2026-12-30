import json
import random
from urllib.parse import urlencode

from django.conf import settings
from django.core.paginator import Paginator
from django.http import Http404, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.templatetags.static import static
from django.utils.translation import gettext as _t
from django.utils.translation import gettext_lazy as _
from django.views.decorators.http import require_POST

from apps.accounts.learners import learner_key
from apps.code_runner.isolated import RunnerUnavailable, isolated_runner_configured, run_isolated
from apps.code_runner.languages import LANGUAGES, MEMORY_MB, NOTE
from apps.code_runner.results import InvalidResult, read_result

from . import coach, exercise_list, problems, ranking, submissions
from .forms import ExplanationForm, NoteForm, SubmitForm
from .judging import judge
from .models import Explanation, Submission
from .statement import site_language, statement_language

RANKING_PAGE_SIZE = 50
HISTORY_SIZE = 50
LEVELS = {1: _('Easy'), 2: _('Medium'), 3: _('Hard')}
TABLE_COLUMNS = (
    ('id', 'ID', '', 'oj-id'),
    ('name', _('Exercise'), '', ''),
    ('group', _('Group'), '', 'oj-group'),
    ('level', _('Level'), '', 'oj-num oj-wide'),
    ('points', _('Points'), _('What your best submission earned. Each exercise is worth one point.'), 'oj-num'),
    ('rate', '% AC', _('Share of judged submissions that were accepted'), 'oj-num'),
    ('solvers', '# AC', _('Learners who solved it'), 'oj-num oj-wide'),
    ('status', _('Status'), '', 'oj-num'),
)
BROWSER_LIMITS = {'stack': 64 * 2**20, 'memory': MEMORY_MB * 2**20, 'output': 64 * 2**10}


def _pages(page):
    return page.paginator.get_elided_page_range(page.number, on_each_side=2, on_ends=1)


def _query(**values):
    return urlencode({key: value for key, value in values.items() if value})


def _choice(request, name, allowed):
    value = request.GET.get(name, '')
    return value if value in allowed else ''


def _find(problem_id):
    problem = problems.find(problem_id)
    if problem is None:
        raise Http404('No such exercise.')
    return problem


def _groups():
    """[(id, name)] in the language of the site."""
    return [(group.id, group.names[site_language()]) for group in problems.groups()]


def _exercise_list(request, group=''):
    """The exercise table. `group` is set on a group's own page; elsewhere it comes from the filter."""
    names = dict(_groups())
    filters = {
        'q': request.GET.get('q', '').strip()[:100],
        'group': group or _choice(request, 'group', names),
        'type': _choice(request, 'type', problems.TYPES),
        'level': _choice(request, 'level', {str(level) for level in LEVELS}),
        'status': _choice(request, 'status', exercise_list.STATUSES),
        'show_type': '1' if request.GET.get('show_type') else '',
    }
    best = exercise_list.best_results(learner_key(request))
    found = [
        problem for problem in exercise_list.matching_problems(
            query=filters['q'], group=filters['group'], type_id=filters['type'], level=filters['level'],
        )
        if filters['status'] in ('', exercise_list.status_of(best.get(problem.id)))
    ]
    if 'random' in request.GET and found:
        return redirect('coding_quiz:exercise', random.choice(found).id)

    stats = exercise_list.acceptance_stats()
    language = statement_language(request)
    rows = [
        {
            'problem': problem,
            'title': problem.texts[language]['title'],
            'group': names[problem.group],
            'type': problems.TYPES[problem.type][site_language()],
            'level': LEVELS[problem.level],
            'stats': stats.get(problem.id),
            'status': exercise_list.status_of(best.get(problem.id)),
            'points': best[problem.id]['points'] if problem.id in best else 0,
        }
        for problem in found
    ]
    order = exercise_list.sort_rows(rows, request.GET.get('order', ''))
    page = Paginator(rows, exercise_list.PAGE_SIZE).get_page(request.GET.get('page'))
    return render(request, 'coding_quiz/exercise_list.html', {
        'group': names.get(group),
        'groups': _groups(),
        'types': [(type_id, labels[site_language()]) for type_id, labels in problems.TYPES.items()],
        'levels': [(str(level), label) for level, label in LEVELS.items()],
        'page': page,
        'page_numbers': _pages(page),
        'columns': [
            {
                'label': label, 'title': title, 'css': css,
                'query': _query(**filters, order=exercise_list.next_order(column, order)),
                'sorted': {column: 'ascending', f'-{column}': 'descending'}.get(order, ''),
            }
            for column, label, title, css in TABLE_COLUMNS
        ],
        'filters': filters,
        'order': order,
        'statement_language': language,
        'has_work': bool(best),
        'filter_query': _query(**filters, order=order),
        'featured': [
            {'id': problem.id, 'title': problem.texts[language]['title']}
            for problem in exercise_list.featured_problems(stats)
        ],
    })


def home(request):
    return _exercise_list(request)


def group(request, group_id):
    if group_id not in dict(_groups()):
        raise Http404('No such group.')
    return _exercise_list(request, group=group_id)


# ---- One exercise ----

def _own(request, problem):
    # Without a session there is no key, and nothing was handed in without a key.
    return Submission.objects.filter(learner=learner_key(request) or '', problem=problem.id)


def _work(request, problem):
    """What the exercise page shows of the learner's own work: result, help and history."""
    learner = learner_key(request)
    language = statement_language(request)
    own = list(_own(request, problem)[:HISTORY_SIZE])
    latest = own[0] if own else None
    messages = coach.messages_for(learner, problem) if own else []
    step, step_is_open = coach.next_step(latest, messages)
    solved = bool(own) and _own(request, problem).filter(verdict=Submission.Verdict.ACCEPTED).exists()
    return {
        'problem': problem,
        **_judged(latest, problem),
        'coach_messages': messages,
        'coach_step': step,
        'coach_step_is_open': step_is_open,
        'solved': solved,
        'show_solution': solved or any(message.step == coach.Step.SOLUTION for message in messages),
        'texts': problem.texts[language],
        'explanation': Explanation.objects.filter(
            submission__learner=learner, submission__problem=problem.id,
        ).last() if solved else None,
        'next_problem': exercise_list.next_problem(problem),
        'history': submissions.submission_rows(own, learner=learner, language=language),
        'history_is_cut': len(own) == HISTORY_SIZE,
    }


def _judged(submission, problem):
    """What _result.html shows of a submission. `problem` is None for an exercise that has been taken out."""
    if submission is None:
        return {'submission': None}
    samples = problem.tests[:problem.samples] if problem else ()
    cases = [
        case | {'number': number, 'sample': number <= len(samples)}
        | (dict(zip(('input', 'expected'), samples[number - 1])) if number <= len(samples) else {})
        for number, case in enumerate(submission.cases, 1)
    ]
    return {
        'submission': submission, 'cases': cases, 'language_name': submissions.language_name(submission.language),
        'failed_samples': [case for case in cases if case['sample'] and 'output' in case],
    }


def _page_config(request, problem, own):
    """What coding.js needs."""
    in_browser = not isolated_runner_configured()
    programs = {}
    for submission in own:
        programs.setdefault(submission.language, submission.source)
    config = {
        'id': problem.id,
        'account': request.user.pk,
        'languages': {
            code: {
                'name': language.name, 'mode': language.mode, 'seconds': language.seconds,
                'download': language.download, 'template': language.template.replace('{note}', str(NOTE)),
            }
            for code, language in LANGUAGES.items()
        },
        'programs': programs,
        'latest': own[0].language if own else '',
        'samples': problem.tests[:problem.samples],
        # Only needed where this browser runs the hidden tests as well. Their answers stay here.
        'hidden': [given for given, _expected in problem.tests[problem.samples:]] if in_browser else None,
        'judge': {
            'workers': {
                name: static(f'js/judge/{name}.js')
                for name in ('c', 'java', 'wasm', 'python', 'javascript')
            },
            'tools': settings.BROWSER_TOOLS,
            'limits': BROWSER_LIMITS,
        },
        'text': {
            'loading': _t('Downloading what {language} needs, about {size} MB. Only the first time takes long.'),
            'compiling': _t('Compiling…'),
            'running': _t('Test {number} of {total}…'),
            'saving': _t('Saving…'),
            'waiting': _t('One moment…'),
            'noTool': _t('{language} could not start in this browser. Check your connection and try again. Your program is kept here.'),
            'notSaved': _t('That did not work. Check your connection, reload the page and try again. Your program is kept here.'),
            'empty': _t('Write your program first.'),
            'samplesPass': _t('Right for every example. Submit to run all tests.'),
            'samplesFail': _t('Not right for every example yet.'),
            'compileError': _t('The program could not be compiled.'),
            'ownInput': _t('Your own input'),
            'example': _t('Example'),
            'input': _t('Input'), 'expected': _t('Expected'), 'printed': _t('Your output'),
            'nothing': _t('(nothing)'),
            'log': _t('Printed as an error'),
            'copied': _t('Copied'),
            'verdicts': {
                'ok': _t('Finished'), 'wrong': _t('Wrong answer'), 'timeout': _t('Time limit exceeded'),
                'runtime_error': _t('Runtime error'), 'memory_limit': _t('Memory limit exceeded'),
                'output_limit': _t('Output limit exceeded'), 'skipped': _t('not run'),
            },
        },
    }
    if request.GET.get('from', '').isdecimal():
        chosen = next((item for item in own if item.pk == int(request.GET['from'])), None)
        if chosen:
            config['open'] = {'language': chosen.language, 'source': chosen.source}
    return config


def exercise(request, problem_id):
    problem = _find(problem_id)
    work = _work(request, problem)
    chosen = statement_language(request)
    names = dict(settings.LANGUAGES)
    return render(request, 'coding_quiz/exercise.html', {
        **work,
        'title': problem.texts[chosen]['title'],
        'group_name': dict(_groups())[problem.group],
        'type_name': problems.TYPES[problem.type][site_language()],
        'level': LEVELS[problem.level],
        'statements': [
            {
                'language': language, 'name': names[language], 'shown': language == chosen,
                'texts': problem.texts[language],
            }
            for language in problems.LANGUAGES
        ],
        'samples': [
            {'number': number, 'input': given, 'output': expected}
            for number, (given, expected) in enumerate(problem.tests[:problem.samples], 1)
        ],
        'languages': LANGUAGES,
        'memory_mb': MEMORY_MB,
        'in_browser': not isolated_runner_configured(),
        'stats': exercise_list.acceptance_stats(problem=problem.id).get(problem.id),
        'config': _page_config(request, problem, [row['submission'] for row in work['history']]),
    })


def _judge_submission(problem, data):
    """The verdict fields for a valid SubmitForm, or None when the page sent no usable results."""
    seconds = LANGUAGES[data['language']].seconds
    inputs = [given for given, _expected in problem.tests]
    if isolated_runner_configured():
        try:
            result = run_isolated(
                language=data['language'], source=data['source'], inputs=inputs, seconds=seconds,
            )
        except RunnerUnavailable:
            return {'verdict': Submission.Verdict.INTERNAL_ERROR}
    else:
        try:
            result = read_result(json.loads(data['results']), len(inputs))
        except (InvalidResult, ValueError, RecursionError):
            return None
    return judge(problem, result, seconds)


@require_POST
def submit(request, problem_id):
    """Judge and save a program. Answers with the parts of the exercise page that change."""
    problem = _find(problem_id)
    form = SubmitForm(request.POST)
    fields = _judge_submission(problem, form.cleaned_data) if form.is_valid() else None
    if fields is None:
        return HttpResponse(status=400)
    Submission.objects.create(
        learner=learner_key(request, create=True), problem=problem.id,
        language=form.cleaned_data['language'], source=form.cleaned_data['source'], **fields,
    )
    return render(request, 'coding_quiz/_work.html', _work(request, problem))


@require_POST
def ask_coach(request, problem_id):
    problem = _find(problem_id)
    form = NoteForm(request.POST)
    if not form.is_valid():
        return HttpResponse(status=400)
    try:
        coach.give_help(
            learner=learner_key(request), problem=problem, submission=_own(request, problem).first(),
            language=statement_language(request), note=form.cleaned_data['note'],
        )
    except coach.NotAvailable:
        # The page was out of date; the answer brings it up to date.
        pass
    return render(request, 'coding_quiz/_help.html', _work(request, problem))


@require_POST
def explain(request, problem_id):
    problem = _find(problem_id)
    form = ExplanationForm(request.POST)
    if not form.is_valid():
        return HttpResponse(status=400)
    try:
        coach.check_explanation(
            problem=problem, language=statement_language(request), text=form.cleaned_data['text'],
            submission=_own(request, problem).filter(verdict=Submission.Verdict.ACCEPTED).first(),
        )
    except coach.NotAvailable:
        pass
    return render(request, 'coding_quiz/_help.html', _work(request, problem))


# ---- Submissions and ranking ----

def submission_list(request):
    learner = learner_key(request)
    mine = bool(request.GET.get('mine'))
    problem = problems.find(request.GET.get('problem', ''))
    language = _choice(request, 'language', LANGUAGES)
    listed = Submission.objects.all()
    if mine:
        listed = listed.filter(learner=learner) if learner else listed.none()
    if problem:
        listed = listed.filter(problem=problem.id)
    if language:
        listed = listed.filter(language=language)
    counts = submissions.verdict_counts(listed)
    verdict = _choice(request, 'verdict', Submission.Verdict.values)
    page = Paginator(
        (listed.filter(verdict=verdict) if verdict else listed).defer('source', 'cases'), submissions.PAGE_SIZE,
    ).get_page(request.GET.get('page'))
    filters = {
        'mine': '1' if mine else '', 'problem': problem.id if problem else '',
        'language': language, 'verdict': verdict,
    }
    shown_in = statement_language(request)
    return render(request, 'coding_quiz/submissions.html', {
        'page': page,
        'page_numbers': _pages(page),
        'rows': submissions.submission_rows(page, learner=learner, language=shown_in),
        # On top of the ones that every table has.
        'columns': [name for name, wanted in (('exercise', not problem), ('who', not mine)) if wanted],
        'filters': filters,
        'filter_query': _query(**filters),
        'all_query': _query(**filters | {'mine': ''}),
        'mine_query': _query(**filters | {'mine': '1'}),
        'problem': problem,
        'title': problem.texts[shown_in]['title'] if problem else '',
        'languages': LANGUAGES,
        'verdicts': [
            item | {'query': _query(**filters | {'verdict': item['code']})} for item in counts
        ],
        'every_verdict_query': _query(**filters | {'verdict': ''}),
        'total': sum(item['count'] for item in counts),
    })


def submission_detail(request, submission_id):
    """One submission with its program. Only its author can open it."""
    submission = get_object_or_404(Submission, pk=submission_id, learner=learner_key(request) or '')
    problem = problems.find(submission.problem)
    return render(request, 'coding_quiz/submission.html', {
        **_judged(submission, problem),
        'problem': problem,
        'title': problem.texts[statement_language(request)]['title'] if problem else submission.problem,
    })


def best_submissions(request, problem_id):
    problem = _find(problem_id)
    language = statement_language(request)
    return render(request, 'coding_quiz/best.html', {
        'problem': problem,
        'title': problem.texts[language]['title'],
        'rows': submissions.submission_rows(
            submissions.best_submissions(problem.id), learner=learner_key(request), language=language,
        ),
    })


def ranking_list(request):
    everyone = ranking.standings()
    name = request.GET.get('q', '').strip()
    page = Paginator(
        [row for row in everyone if name.casefold() in row['username'].casefold()], RANKING_PAGE_SIZE,
    ).get_page(request.GET.get('page'))
    return render(request, 'coding_quiz/ranking.html', {
        'page': page,
        'page_numbers': _pages(page),
        'filter_query': _query(q=name),
        'name': name,
        'has_accounts': bool(everyone),
        'own': next((row for row in everyone if row['user_id'] == request.user.pk), None),
    })
