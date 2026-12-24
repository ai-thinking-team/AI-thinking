import os
import re
import time
import uuid
from datetime import timedelta

from django.core.cache import cache
from django.db import transaction
from django.db.models import Count, Q
from django.utils import timezone, translation
from django.utils.translation import gettext as _

from .extraction import clean_text, display_name, extract_files
from .generation import grade_short_answer, write_section_notes
from .models import StudyDocument, StudyQuestion, StudySection
from .splitting import document_title, split_units


MAX_DOCUMENTS = 20
MASTERED_PERCENT = 80
MAX_ANSWER_CHARS = 2000
# Longer than the slowest generation: two attempts, each waiting for every provider.
CLAIM_EXPIRES = timedelta(minutes=2)
SPEECH_TAGS = {'vi': 'vi-VN', 'en': 'en-US', 'ja': 'ja-JP'}

# (requests, seconds) per browser.
RATE_LIMITS = {'upload': (10, 600), 'generate': (60, 600), 'answer': (150, 600)}


class StudyError(ValueError):
    """The request cannot be done; the message is shown to the learner."""


def check_rate(browser_session_key, action):
    """Count one request in a fixed window; raise when there were too many."""
    limit, seconds = RATE_LIMITS[action]
    key = f'study-notes:{action}:{browser_session_key}:{int(time.time() // seconds)}'
    cache.add(key, 0, seconds)
    try:
        count = cache.incr(key)
    except ValueError:  # the window ended between the two calls
        return
    if count > limit:
        raise StudyError(_('That was a lot of requests in a short time. Wait a few minutes and try again.'))


def speech_tag(language):
    return SPEECH_TAGS.get(language, language)


# --- Documents --------------------------------------------------------------

def documents_for_browser(browser_session_key):
    """This browser's documents, newest first, with their progress counts."""
    if not browser_session_key:
        return StudyDocument.objects.none()
    questions = 'sections__questions'
    return StudyDocument.objects.filter(browser_session_key=browser_session_key).annotate(
        section_count=Count('sections', distinct=True),
        ready_count=Count('sections', filter=Q(sections__status=StudySection.Status.READY), distinct=True),
        question_count=Count(questions, distinct=True),
        answered=Count(questions, filter=~Q(**{f'{questions}__result': ''}), distinct=True),
        correct=Count(questions, filter=Q(**{f'{questions}__result': StudyQuestion.Result.CORRECT}), distinct=True),
    ).order_by('-created_at')


def check_document_limit(browser_session_key):
    if StudyDocument.objects.filter(browser_session_key=browser_session_key).count() >= MAX_DOCUMENTS:
        raise StudyError(_(
            'You already have %(count)s documents. Delete one you no longer need before adding another.'
        ) % {'count': MAX_DOCUMENTS})


def _title_from_name(name):
    stem = os.path.splitext(name)[0]
    return re.sub(r'\s+', ' ', re.sub(r'[_]+|(?<=\w)-(?=\w)', ' ', stem)).strip() or name


def create_document(*, browser_session_key, uploads, language, title=''):
    """Read the files and store their text as sections waiting for notes."""
    extraction = extract_files(uploads)
    drafts, shortened = split_units(extraction.units)
    names = [display_name(upload) for upload in uploads]
    # Several files have no common title, so the first file name has to do.
    own_title = document_title(extraction.units) if len(uploads) == 1 else ''
    with translation.override(language):
        titles = [
            draft.title or _('Part %(number)s') % {'number': number} for number, draft in enumerate(drafts, 1)
        ]
    with transaction.atomic():
        check_document_limit(browser_session_key)
        document = StudyDocument.objects.create(
            browser_session_key=browser_session_key,
            title=(clean_text(title) or own_title or _title_from_name(names[0]))[:200],
            source_names=names,
            language=language,
            truncated=extraction.truncated or shortened,
            skipped_pages=extraction.skipped_pages,
        )
        StudySection.objects.bulk_create([
            StudySection(document=document, number=number, title=titles[number - 1], source_text=draft.text)
            for number, draft in enumerate(drafts, 1)
        ])
    return document


# --- Notes ------------------------------------------------------------------

def _claim_next_section(document):
    """Reserve the next section without notes for this request, or None.

    The conditional update is what decides between simultaneous requests; no
    lock or transaction outlives it.
    """
    claim = uuid.uuid4()
    while True:
        now = timezone.now()
        free = Q(claimed_at=None) | Q(claimed_at__lt=now - CLAIM_EXPIRES)
        waiting = document.sections.filter(free, status=StudySection.Status.PENDING)
        section_id = waiting.values_list('pk', flat=True).first()
        if section_id is None:
            return None
        if waiting.filter(pk=section_id).update(claim=claim, claimed_at=now):
            return StudySection.objects.get(pk=section_id)


def _save_notes(section, notes, source):
    """Store the notes unless another request took the section over meanwhile."""
    with transaction.atomic():
        saved = StudySection.objects.filter(
            pk=section.pk, claim=section.claim, status=StudySection.Status.PENDING,
        ).update(
            status=StudySection.Status.READY,
            source=source,
            language=notes['language'],
            title=notes['title'][:200] or section.title,
            points=notes['points'],
            example=notes['example'],
            terms=notes['terms'],
            narration=notes['narration'],
            claim=None,
            claimed_at=None,
        )
        if saved:
            StudyQuestion.objects.bulk_create([
                StudyQuestion(section=section, number=number, **question)
                for number, question in enumerate(notes['questions'], 1)
            ])
    return bool(saved)


def generate_next_section(document, *, patient=False):
    """Write the notes of the next waiting section. Returns (section or None, sections left).

    A patient caller gets AIServiceUnavailable when the AI is back soon; the section keeps waiting.
    """
    section = _claim_next_section(document)
    if section is not None:
        try:
            texts = document.sections.values_list('source_text', flat=True)
            notes, source = write_section_notes(
                section.source_text,
                document_text='\n'.join(texts),
                title=section.title,
                language=document.language,
                patient=patient,
            )
            _save_notes(section, notes, source)
        except Exception:
            StudySection.objects.filter(pk=section.pk, claim=section.claim).update(claim=None, claimed_at=None)
            raise
        section = StudySection.objects.filter(pk=section.pk, status=StudySection.Status.READY).annotate(
            question_count=Count('questions'),
        ).first()
    return section, document.sections.filter(status=StudySection.Status.PENDING).count()


def section_data(section, document):
    """A section as the page receives it; `section` carries question_count."""
    return {
        'number': section.number,
        'title': section.title,
        'status': section.status,
        'source': section.source,
        'points': section.points,
        'example': section.example,
        'terms': section.terms,
        'narration': section.narration,
        'question_count': section.question_count,
        # Basic notes are in the document's language, which may not be the chosen one.
        'speechTag': speech_tag(section.language or document.language),
    }


def sections_data(document):
    return [
        section_data(section, document)
        for section in document.sections.annotate(question_count=Count('questions')).order_by('number')
    ]


# --- Questions --------------------------------------------------------------

def document_questions(document):
    return StudyQuestion.objects.filter(
        section__document=document, section__status=StudySection.Status.READY,
    ).select_related('section')


def quiz_data(document, *, section_number=None, retry=False):
    """(questions, sections) for the player. Never includes an answer."""
    questions = document_questions(document)
    if section_number is not None:
        questions = questions.filter(section__number=section_number)
    if retry:
        questions = questions.exclude(result=StudyQuestion.Result.CORRECT)
    questions = list(questions)
    titles = {question.section.number: question.section.title for question in questions}
    return [
        {
            'id': question.pk,
            'section': question.section.number,
            'type': question.type,
            'prompt': question.prompt,
            'choices': question.choices,
        }
        for question in questions
    ], [{'number': number, 'title': title} for number, title in titles.items()]


def quiz_summary(document):
    counts = document_questions(document).aggregate(
        total=Count('pk'),
        answered=Count('pk', filter=~Q(result='')),
        correct=Count('pk', filter=Q(result=StudyQuestion.Result.CORRECT)),
    )
    return {'answered': counts['answered'], 'correct': counts['correct'], 'total': counts['total']}


def _record(question, result, *, self_check=False):
    question.result = result
    question.self_check = self_check
    question.answered_at = timezone.now()
    question.save(update_fields=('result', 'self_check', 'answered_at'))


def answer_question(question, answer, *, language):
    """Grade an answer, remember the result and reveal the reference."""
    if not clean_text(answer):
        raise StudyError(_('Write or choose an answer first.'))
    if len(answer) > MAX_ANSWER_CHARS:
        raise StudyError(_('That answer is too long. Keep it to a few sentences.'))

    explanation = question.explanation
    if question.type == StudyQuestion.Type.CHOICE:
        if answer not in question.choices:
            raise StudyError(_('Choose one of the options.'))
        result = StudyQuestion.Result.CORRECT if answer == question.answer else StudyQuestion.Result.WRONG
        _record(question, result)
    else:
        grade = grade_short_answer(
            prompt=question.prompt, key_points=question.key_points, answer=clean_text(answer), language=language,
        )
        if grade is None:
            # Unanswered until the learner has compared it with the key points.
            result = 'self_check'
            _record(question, '', self_check=True)
        else:
            result, explanation = grade['result'], grade['explanation']
            _record(question, result)
    return {
        'result': str(result),
        'explanation': explanation,
        'reference': question.answer,
        'key_points': question.key_points,
    }


def rate_own_answer(question, rating):
    """Store the learner's own verdict on an answer that could not be graded."""
    if not question.self_check or rating not in (StudyQuestion.Result.CORRECT, StudyQuestion.Result.WRONG):
        raise StudyError(_('Answer the question before you rate it.'))
    _record(question, rating, self_check=True)
    return {'result': str(rating)}


# --- Progress page ----------------------------------------------------------

def progress_topics(browser_session_key):
    """One progress row per document; see apps.progress.services."""
    rows = []
    for document in documents_for_browser(browser_session_key):
        total, answered, correct = document.question_count, document.answered, document.correct
        # Until every section is written, the questions so far are not all of them.
        complete = total > 0 and document.ready_count == document.section_count
        is_mastered = complete and correct * 100 >= total * MASTERED_PERCENT
        rows.append({
            'name': document.title,
            'state_label': (
                _('%(correct)s/%(total)s correct') % {'correct': correct, 'total': total} if answered
                else _('No questions answered yet')
            ),
            'is_review_item': complete and answered == total and not is_mastered,
            'is_mastered': is_mastered,
            'detail_session_id': None,
        })
    return rows
