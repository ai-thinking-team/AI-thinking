from dataclasses import dataclass

from django.db.models import Prefetch
from django.utils import timezone
from django.utils.translation import gettext

from apps.learning_core.models import LearningSession, MisconceptionRecord, Subject
from apps.learning_core.state_machine import WorkflowState
from apps.lang_quiz.decks import LANGUAGES as DECK_LANGUAGES
from apps.lang_quiz.models import LanguageQuizRun
# Imported rather than repeated so the Progress page cannot drift from the
# mark the Languages app itself treats as a pass.
from apps.lang_quiz.quiz_engine import ALL_STAGES as LANGUAGE_STAGES
from apps.lang_quiz.quiz_engine import COURSES as LANGUAGE_COURSES
from apps.lang_quiz.quiz_engine import STAGE_CLEAR_PERCENT as LANGUAGE_PASS_PERCENT
from apps.lang_quiz.srs import DECK_SIZE, vocabulary_overview
from apps.study_notes.services import progress_topics as study_notes_topics

# This module stays subject-neutral; the one exception is asking coding.py
# whether a row has a drill-down page, so subject_progress_detail() can link
# to it. coding.py does not import back, so there is no import cycle.
from .coding import has_detail_page


def sessions_for_browser(browser_session_key):
    if not browser_session_key:
        return LearningSession.objects.none()
    return LearningSession.objects.filter(
        browser_session_key=browser_session_key
    ).select_related(
        'topic__subject',
        # Lets has_detail_page() answer from this one query instead of firing
        # a lookup per session.
        'activity__coding_exercise',
    ).prefetch_related(
        # Ordered explicitly because _is_review_item() keeps the last row per
        # code as the current one; an unordered prefetch would make which
        # record wins depend on the database's arbitrary row order.
        Prefetch(
            'misconceptions',
            queryset=MisconceptionRecord.objects.order_by('created_at', 'pk'),
        ),
    ).order_by('-updated_at')


def _is_review_item(session):
    """A topic needs review if the final Transfer Check failed, or a confirmed
    misconception is still open.

    MisconceptionRecord is append-only: re-diagnosing the same `code` writes a
    new row rather than editing the old one, so only the newest row per code
    describes the learner's current state. CONFIRMED/REPEATED mean still open;
    DISMISSED/RESOLVED mean closed. This mirrors coding.py's
    _unresolved_misconceptions(), which does the same grouping for the
    per-session drill-down.
    """
    if session.current_state == WorkflowState.NEEDS_REVIEW:
        return True
    if session.current_state == WorkflowState.MASTERED:
        return False
    # session.misconceptions.all() reuses the prefetch_related() cache above
    # instead of firing one extra query per session (an N+1 query pattern).
    latest_by_code = {}
    for record in session.misconceptions.all():
        latest_by_code[record.code] = record
    return any(
        record.status in {
            MisconceptionRecord.Status.CONFIRMED,
            MisconceptionRecord.Status.REPEATED,
        }
        for record in latest_by_code.values()
    )


def _badge_text(bucket):
    parts = []
    if bucket['mastered']:
        parts.append(gettext('%(count)s mastered') % {'count': bucket['mastered']})
    if bucket['needs_review']:
        parts.append(gettext('%(count)s to review') % {'count': bucket['needs_review']})
    if bucket['in_progress']:
        parts.append(gettext('%(count)s in progress') % {'count': bucket['in_progress']})
    return ' · '.join(parts) if parts else gettext('Not started yet')


def subject_progress_summary(browser_session_key):
    """Per-subject counts for the Home page's brief overview badges.

    Delegates so Home and the Progress page can never disagree: both now
    have to account for the subjects that keep progress outside
    learning_core (see _adapted_subject_topics), and duplicating that here
    is how the two would drift apart.
    """
    return summary_from_detail(subject_progress_detail(browser_session_key))


def summary_from_detail(subjects_detail):
    """Same shape as subject_progress_summary(), built from an already-fetched
    subject_progress_detail() result instead of querying the database again."""
    summary = {}
    for entry in subjects_detail:
        bucket = summary.setdefault(entry['subject'].slug, {'mastered': 0, 'needs_review': 0, 'in_progress': 0})
        for topic in entry['topics']:
            if topic['is_mastered']:
                bucket['mastered'] += 1
            elif topic['is_review_item']:
                bucket['needs_review'] += 1
            else:
                bucket['in_progress'] += 1
    for bucket in summary.values():
        bucket['badge'] = _badge_text(bucket)
    return summary


def overall_progress_totals(summary):
    """Grand totals across all subjects, for the Home page's overall summary widget."""
    totals = {'mastered': 0, 'needs_review': 0, 'in_progress': 0}
    for bucket in summary.values():
        totals['mastered'] += bucket['mastered']
        totals['needs_review'] += bucket['needs_review']
        totals['in_progress'] += bucket['in_progress']
    return totals


@dataclass(frozen=True)
class _SubjectStandIn:
    """Stands in for a learning_core.Subject row that does not exist.

    The templates only ever read .slug and .name, and creating real rows as
    a side effect of loading a page would be a write on a GET, so missing
    subjects get this instead.
    """
    slug: str
    name: str


# The learning areas Home offers (core/subject_selection.html). A
# learning_core.Subject row only appears once something writes one — Coding
# at migration time, Languages on a learner's first visit. Seeding the grid
# from this list instead means the card set does not change depending on
# which subjects happen to have been used already.
KNOWN_SUBJECTS = (
    ('coding', 'Coding'),
    ('languages', 'Languages'),
    ('study', 'Study notes'),
)


def _language_run_label(run):
    """What to call one quiz run's group on the Progress page.

    A course or stage run carries the section it drew questions from, so
    labelling by section alone would file "World 1 Stage 1" under plain
    "Vocabulary". Prefer the course's own title, then the uploaded material's
    name, then the slug, and only fall back to the section for the plain
    section quizzes that have no course at all.
    """
    if not run.course_slug:
        return run.get_section_display()
    catalogued = LANGUAGE_COURSES.get(run.course_slug) or LANGUAGE_STAGES.get(run.course_slug)
    if catalogued and catalogued.get('title'):
        return catalogued['title']
    return run.source_name or run.course_slug


def _vocabulary_topics(browser_session_key):
    """One row per language whose word deck this browser has reviewed.

    A mastered deck always has a few words due, because that is how it stays
    mastered, so mastery outranks review here like it does for quiz runs.
    """
    overview = vocabulary_overview(browser_session_key, timezone.now())
    return [
        {
            'name': gettext('%(language)s vocabulary') % {'language': gettext(language.name_en)},
            'state_label': gettext('%(learned)s of %(total)s words learned') % {
                'learned': overview[code]['learned'], 'total': DECK_SIZE,
            },
            'is_review_item': overview[code]['due'] > 0 and not overview[code]['is_mastered'],
            'is_mastered': overview[code]['is_mastered'],
            'detail_session_id': None,
        }
        for code, language in DECK_LANGUAGES.items() if code in overview
    ]


def _language_topics(browser_session_key):
    """Language quizzes this browser has run, then the word decks it has studied.

    Quizzes are read from LanguageQuizRun because every way into a language quiz goes
    through it (views._create_run), while the two records that might look
    like better sources do not: LearningSession is only written by the older
    exercise page, and LanguageCourseProgress is skipped entirely for a plain
    section quiz, which passes no course_slug.

    Grouped by (section, course) rather than section alone so a course's
    stages stay separate from the plain quiz they share a section with.
    Within a group, the best finished run wins, so a weak early attempt is
    not held against a later good one.
    """
    if not browser_session_key:
        return []
    # Every run's full question payload (~10KB) is loaded just to read
    # len(questions) as the score denominator, and runs are never pruned, so
    # this grows with a learner's history. Left as is because the alternatives
    # are worse: a JSON-length annotation would be per-database, and
    # LanguageCourseProgress — which stores a ready-made score_percent — is
    # never written for the plain section quizzes that have no course_slug.
    runs = LanguageQuizRun.objects.filter(
        browser_session_key=browser_session_key,
    ).order_by('section', 'course_slug', 'created_at')

    per_group = {}
    for run in runs:
        bucket = per_group.setdefault(
            (run.section, run.course_slug),
            {'label': _language_run_label(run), 'best': None, 'finished': False},
        )
        if not run.finished:
            continue
        bucket['finished'] = True
        total = len(run.questions)
        score = round(run.correct_count / total * 100) if total else 0
        if bucket['best'] is None or score > bucket['best']:
            bucket['best'] = score

    topics = []
    for bucket in per_group.values():
        best = bucket['best']
        is_mastered = best is not None and best >= LANGUAGE_PASS_PERCENT
        topics.append({
            'name': bucket['label'],
            'state_label': 'In progress' if best is None else f'{best}% best score',
            'is_review_item': bucket['finished'] and not is_mastered,
            'is_mastered': is_mastered,
            'detail_session_id': None,
        })
    return topics + _vocabulary_topics(browser_session_key)


def _merge_adapted_topics(by_subject, slug, topics):
    """Fold topics sourced outside learning_core into the same grid.

    Merges rather than replaces: in DEBUG, dev_seed.py fabricates
    learning_core sessions under these same slugs, and dropping either side
    would silently hide real work or make the dev tools look broken.
    """
    entry = by_subject[slug]
    entry['topics'].extend(topics)
    entry['mastered'] += sum(1 for topic in topics if topic['is_mastered'])


def subject_progress_detail(browser_session_key):
    """Per-subject, per-topic breakdown for the Progress page. Subjects with
    no sessions yet are still included, as an empty 'not started' entry."""
    by_subject = {
        subject.slug: {'subject': subject, 'topics': [], 'mastered': 0}
        for subject in Subject.objects.order_by('name')
    }
    for slug, name in KNOWN_SUBJECTS:
        by_subject.setdefault(
            slug, {'subject': _SubjectStandIn(slug=slug, name=name), 'topics': [], 'mastered': 0},
        )
    for session in sessions_for_browser(browser_session_key):
        subject = session.topic.subject
        entry = by_subject.setdefault(subject.slug, {'subject': subject, 'topics': [], 'mastered': 0})
        is_mastered = session.current_state == WorkflowState.MASTERED
        if is_mastered:
            entry['mastered'] += 1
        entry['topics'].append({
            'name': session.topic.name,
            'state_label': session.get_current_state_display(),
            'is_review_item': _is_review_item(session),
            'is_mastered': is_mastered,
            # None unless a drill-down page exists for this row. Coding is the
            # only subject with one so far; when another subject grows one,
            # widen this rather than adding a second key.
            'detail_session_id': session.pk if has_detail_page(session) else None,
        })

    # Languages records progress in its own app, so the loop above cannot see
    # it. (It does write learning_core sessions, but only from its older
    # exercise page — never from the quiz runs the app actually leads you to.)
    _merge_adapted_topics(by_subject, 'languages', _language_topics(browser_session_key))
    # Study notes never writes learning_core sessions at all.
    _merge_adapted_topics(by_subject, 'study', study_notes_topics(browser_session_key))

    for entry in by_subject.values():
        entry['topics'].sort(key=lambda topic: not topic['is_review_item'])
        entry['total'] = len(entry['topics'])
    # Sorted by name because the adapted subjects are appended after the
    # learning_core ones, which would otherwise leave the grid half-ordered.
    return sorted(by_subject.values(), key=lambda entry: entry['subject'].name)
