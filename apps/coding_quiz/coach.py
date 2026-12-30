"""Help in small steps: a question, a hint, the idea and only then the solution.

Every further step needs a changed program first, so that the learner keeps trying in between.
AI words the question and the hint to fit the learner's result, and checks the explanation of a
solved exercise. Without AI the learner gets the texts prepared for the exercise. The program itself
is never sent to an AI provider.
"""
import json

from django.db import IntegrityError, transaction
from django.utils import translation
from django.utils.translation import gettext as _

from apps.ai_engine.client import generate_ai_response
from apps.ai_engine.exceptions import AIEngineError, InvalidAIResponse

from .models import CoachMessage, Explanation, Submission
from .statement import written_in
from .submissions import language_name

Step = CoachMessage.Step
Verdict = Submission.Verdict

MAX_ANSWER = 600
AI_LANGUAGES = {'vi': 'Vietnamese', 'en': 'English', 'ja': 'Japanese'}

RULES = """You help a learner who is solving a programming exercise. You see the exercise and what the judge
answered, but not the program, so never pretend to know it. Write in {language}, in plain and kind words.
Never give code, pseudo-code, a complete method or the answer of a test.
"""
QUESTION_PROMPT = RULES + """Ask exactly one short question that leads the learner to find the mistake on their
own: about one concrete value, step or special case that fits this result. Write nothing else.
"""
HINT_PROMPT = RULES + """Give one hint of at most two sentences that fits this result. Reveal no more than the
"prepared_hint" does.
"""
EXPLANATION_PROMPT = """A learner solved a programming exercise and explains why their program works. Judge the
meaning, not the wording or the length. Every correct approach counts, also one that differs from the
reference idea. Write in {language}, in plain and kind words, and never write code.
"feedback": one or two sentences about what the explanation shows well or what it lacks.
"question": empty if the explanation shows the main idea, otherwise one short question about the most
important gap.
"""
MESSAGE_SCHEMA = {
    'type': 'object',
    'properties': {'message': {'type': 'string'}},
    'required': ['message'],
    'additionalProperties': False,
}
EXPLANATION_SCHEMA = {
    'type': 'object',
    'properties': {
        'understood': {'type': 'boolean'}, 'feedback': {'type': 'string'}, 'question': {'type': 'string'},
    },
    'required': ['understood', 'feedback', 'question'],
    'additionalProperties': False,
}


class NotAvailable(Exception):
    """The learner asked for something that is not open yet."""


def messages_for(learner, problem):
    return list(CoachMessage.objects.filter(
        submission__learner=learner, submission__problem=problem.id,
    ).select_related('submission'))


def _changed(submission, helped):
    return submission.pk > helped.pk and submission.source.split() != helped.source.split()


def next_step(submission, messages):
    """(step, whether it is open) after the latest submission; (None, False) when there is no more help."""
    if submission is None or submission.verdict in (Verdict.ACCEPTED, Verdict.INTERNAL_ERROR):
        return None, False
    if not messages:
        return Step.QUESTION, True
    last = max(messages, key=lambda message: message.step)
    if last.step == Step.SOLUTION:
        return None, False
    return Step(last.step + 1), _changed(submission, last.submission)


def _situation(problem, submission, language, note):
    """What the AI may know: the exercise and the result, but not the program."""
    texts = problem.texts[language]
    situation = {
        'exercise': {key: texts[key] for key in ('title', 'text', 'input', 'output')} | {'limits': problem.limits},
        'programming_language': language_name(submission.language),
        'verdict': Verdict(submission.verdict).name,
        'tests_passed': f'{submission.passed} of {submission.total}',
    }
    if submission.message:
        # Later lines of a compiler show the program.
        situation['compiler'] = submission.message.split('\n')[0][:200]
    failed = next((
        (number, case) for number, case in enumerate(submission.cases) if case['verdict'] not in ('AC', 'SC')
    ), None)
    if failed:
        number, case = failed
        if number < problem.samples:
            given, expected = problem.tests[number]
            situation['failed_example'] = {
                'input': given[:300], 'expected': expected[:300], 'printed': case.get('output', '')[:300],
            }
        else:
            situation['examples'] = 'All examples pass; a hidden test fails.'
        if case.get('error'):
            situation['error'] = case['error'].strip().split('\n')[-1][:200]
    if note:
        situation['learner_describes_the_program'] = note[:1000]
    return situation


def _ask(prompt, language, content, schema, read):
    """What `read` makes of the answer, or None when no AI gives a usable one."""
    for _attempt in range(2):
        try:
            return read(generate_ai_response(
                system_prompt=prompt.format(language=AI_LANGUAGES[language]),
                user_prompt=json.dumps(content, ensure_ascii=False),
                response_schema=schema,
            ))
        except InvalidAIResponse:
            continue
        except AIEngineError:
            return None
    return None


def _plain(answer, key, *, required=True):
    text = answer.get(key) if isinstance(answer, dict) else None
    if not isinstance(text, str) or len(text) > MAX_ANSWER or '```' in text or (required and not text.strip()):
        raise InvalidAIResponse(f'"{key}" is not a short text.')
    return text.strip()


def _read_question(answer):
    text = _plain(answer, 'message')
    if not text.endswith(('?', '？')):
        raise InvalidAIResponse('Not a question.')
    return text


def _prepared_question(problem, submission):
    if submission.verdict == Verdict.COMPILE_ERROR:
        return _('Read the first message of the compiler: which line does it name, and what does it expect there?')
    if submission.verdict == Verdict.TIME_LIMIT:
        return _('How many steps does your program take for the largest input that is allowed? Which of its loops could be shorter, or left out?')
    if submission.verdict == Verdict.RUNTIME_ERROR:
        return _('Which line can fail: a place outside the list, a division by zero, or input that arrives in another form than you read it?')
    if submission.verdict == Verdict.MEMORY_LIMIT:
        return _('Which values does your program keep although it does not need them any more?')
    if submission.verdict == Verdict.OUTPUT_LIMIT:
        return _('Which loop prints something, and when does it stop?')
    if all(case['verdict'] == 'AC' for case in submission.cases[:problem.samples]):
        return _('Your program is right for the examples. Which other inputs are allowed: the smallest, the largest, equal values, negative numbers? What does it print for them?')
    return _('Follow your program by hand with the first example it gets wrong: after which line does a value differ from what you expect?')


def _prepared(step, problem, submission, language):
    with translation.override(language):
        return {
            Step.QUESTION: lambda: _prepared_question(problem, submission),
            Step.HINT: lambda: problem.texts[language]['hint'],
            Step.IDEA: lambda: problem.texts[language]['idea'],
            # The page shows the program itself.
            Step.SOLUTION: str,
        }[step]()


def in_language(messages, problem, language):
    """The messages as the page shows them. What AI wrote in another language gives way to the prepared text."""
    shown = []
    for message in messages:
        from_ai = message.from_ai and written_in(message.text) == language
        shown.append({
            'step': message.get_step_display(), 'from_ai': from_ai,
            'text': message.text if from_ai else _prepared(message.step, problem, message.submission, language),
        })
    return shown


def give_help(*, learner, problem, submission, language, note=''):
    """Save and return the next step. Raises NotAvailable when the program has not changed since the last one."""
    messages = messages_for(learner, problem)
    step, is_open = next_step(submission, messages)
    if not is_open:
        raise NotAvailable
    text = None
    if step in (Step.QUESTION, Step.HINT):
        content = _situation(problem, submission, language, note)
        if step == Step.QUESTION:
            text = _ask(QUESTION_PROMPT, language, content, MESSAGE_SCHEMA, _read_question)
        else:
            content['prepared_hint'] = problem.texts[language]['hint']
            text = _ask(HINT_PROMPT, language, content, MESSAGE_SCHEMA, lambda answer: _plain(answer, 'message'))
    from_ai = text is not None
    if text is None:
        text = _prepared(step, problem, submission, language)
    try:
        with transaction.atomic():
            return CoachMessage.objects.create(
                submission=submission, step=step, note=note, text=text, from_ai=from_ai,
            )
    except IntegrityError:
        # A second click while the first one was waiting for the AI.
        return CoachMessage.objects.get(submission=submission, step=step)


def _read_explanation(answer):
    feedback, question = _plain(answer, 'feedback'), _plain(answer, 'question', required=False)
    if not isinstance(answer.get('understood'), bool):
        raise InvalidAIResponse('"understood" is not a yes or no.')
    if answer['understood']:
        return True, feedback
    return False, f'{feedback} {question}'.strip()


def check_explanation(*, problem, submission, language, text):
    """Save the learner's explanation of an accepted program, with what the AI thinks of it."""
    if submission is None or submission.verdict != Verdict.ACCEPTED:
        raise NotAvailable
    texts = problem.texts[language]
    understood, feedback = _ask(EXPLANATION_PROMPT, language, {
        'exercise': texts['text'], 'reference_idea': texts['idea'], 'explanation': text,
    }, EXPLANATION_SCHEMA, _read_explanation) or (None, '')
    return Explanation.objects.create(
        submission=submission, text=text, understood=understood, feedback=feedback,
    )
