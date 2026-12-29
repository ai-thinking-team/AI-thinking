from dataclasses import dataclass

from django.db.models import Prefetch
from django.utils.translation import gettext

from apps.learning_core.models import LearningSession, MisconceptionRecord, Subject
from apps.learning_core.state_machine import WorkflowState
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
# learning_core.Subject row only exists for Coding, and older databases still
# hold rows of sections that have been removed. Building the grid from this
# list means neither changes which cards are shown.
KNOWN_SUBJECTS = (
    ('coding', 'Coding'),
    ('study', 'Study notes'),
)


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
    # Nothing is saved for a browser without a session, so it is answered without
    # the database: a sleeping free database then stays asleep through health checks.
    rows = {subject.slug: subject for subject in Subject.objects.all()} if browser_session_key else {}
    by_subject = {
        slug: {'subject': rows.get(slug) or _SubjectStandIn(slug=slug, name=name), 'topics': [], 'mastered': 0}
        for slug, name in KNOWN_SUBJECTS
    }
    for session in sessions_for_browser(browser_session_key):
        entry = by_subject.get(session.topic.subject.slug)
        if entry is None:
            continue
        is_mastered = session.current_state == WorkflowState.MASTERED
        if is_mastered:
            entry['mastered'] += 1
        entry['topics'].append({
            # Several exercises share one topic, so the topic name alone would repeat.
            'name': session.activity.title if has_detail_page(session) else session.topic.name,
            'state_label': session.get_current_state_display(),
            'is_review_item': _is_review_item(session),
            'is_mastered': is_mastered,
            # None unless a drill-down page exists for this row. Coding is the
            # only subject with one so far; when another subject grows one,
            # widen this rather than adding a second key.
            'detail_session_id': session.pk if has_detail_page(session) else None,
        })

    # Study notes keeps its progress in its own app and never writes
    # learning_core sessions, so the loop above cannot see it.
    _merge_adapted_topics(by_subject, 'study', study_notes_topics(browser_session_key))

    for entry in by_subject.values():
        entry['topics'].sort(key=lambda topic: not topic['is_review_item'])
        entry['total'] = len(entry['topics'])
    return sorted(by_subject.values(), key=lambda entry: entry['subject'].name)
