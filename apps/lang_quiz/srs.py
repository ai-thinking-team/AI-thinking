"""Spaced repetition for the language decks: when a word comes back and what counts as known.

The scheduling rules are pure functions so they can be tested without a database; the few
functions that store or count reviews are at the bottom.
"""
from dataclasses import dataclass, replace
from datetime import datetime, timedelta

from django.db import transaction
from django.db.models import Count, F, Q

from .decks import LESSONS, WORDS_PER_LESSON
from .models import NotebookEntry, StudyDay, WordProgress

RATINGS = ('again', 'hard', 'good', 'easy')
DAILY_GOAL = 10
DECK_SIZE = len(LESSONS) * WORDS_PER_LESSON
# An interval this long means the word survived several spaced reviews.
MASTERED_INTERVAL_DAYS = 21
MAX_INTERVAL_DAYS = 365
RELEARN_DELAY = timedelta(minutes=10)
# Someone who studies at 8 pm and opens the app at noon the next day should find yesterday's
# words waiting, so a word comes back a little before its full number of days has passed.
DUE_EARLY = timedelta(hours=8)
STARTING_EASE = 2.5
MINIMUM_EASE = 1.3
NOTEBOOK_KEY_PREFIX = 'note-'


@dataclass(frozen=True)
class Schedule:
    due_at: datetime
    repetitions: int = 0
    interval_days: int = 0
    ease: float = STARTING_EASE
    lapses: int = 0


def _good_interval(schedule):
    if schedule.interval_days < 1:
        return 1
    if schedule.interval_days < 3:
        return 3
    return round(schedule.interval_days * schedule.ease)


def next_schedule(schedule, rating, now):
    """The schedule after one answer. `rating` must be one of RATINGS."""
    if rating == 'again':
        return replace(
            schedule,
            due_at=now + RELEARN_DELAY,
            repetitions=0,
            interval_days=0,
            ease=max(MINIMUM_EASE, schedule.ease - 0.2),
            lapses=schedule.lapses + 1,
        )
    # Remembering a word minutes after seeing it says nothing about next week, so extra
    # practice leaves the schedule alone. Otherwise repeating one lesson all evening would
    # push its words months away.
    if schedule.due_at > now:
        return schedule

    if rating == 'hard':
        interval = max(schedule.interval_days + 1, round(schedule.interval_days * 1.2))
        ease = max(MINIMUM_EASE, schedule.ease - 0.15)
    elif rating == 'good':
        interval = _good_interval(schedule)
        ease = schedule.ease
    else:
        interval = max(4, round(_good_interval(schedule) * 1.3))
        ease = schedule.ease + 0.15
    interval = min(interval, MAX_INTERVAL_DAYS)
    return replace(
        schedule,
        due_at=now + timedelta(days=interval) - DUE_EARLY,
        repetitions=schedule.repetitions + 1,
        interval_days=interval,
        ease=ease,
    )


def study_streak(dates, today):
    """Consecutive study days up to today, or up to yesterday while today is still open."""
    dates = set(dates)
    day = today if today in dates else today - timedelta(days=1)
    streak = 0
    while day in dates:
        streak += 1
        day -= timedelta(days=1)
    return streak


def notebook_card_key(entry_id):
    return f'{NOTEBOOK_KEY_PREFIX}{entry_id}'


def record_review(*, browser_session_key, language, card_key, rating, now, today):
    """Store one answer and return the card's updated WordProgress.

    `today` is the learner's own date, which is what the daily goal and streak count by.
    Raises NotebookEntry.DoesNotExist when a notebook card was deleted in the meantime.
    """
    day = {'browser_session_key': browser_session_key, 'language': language, 'date': today}
    # Created before the transaction so that racing first reviews of the day do not hold the
    # row's duplicate-key lock while waiting for each other.
    StudyDay.objects.get_or_create(**day)
    with transaction.atomic():
        # This update comes first on purpose: it makes concurrent reviews queue up. SQLite has
        # no row locks, and there a transaction that reads before it writes fails outright
        # ("database is locked") instead of waiting when another one commits in between.
        StudyDay.objects.filter(**day).update(
            reviews=F('reviews') + 1,
            correct=F('correct') + (rating != 'again'),
        )
        if card_key.startswith(NOTEBOOK_KEY_PREFIX):
            # Locked until commit, so deleting the entry cannot leave its progress behind.
            NotebookEntry.objects.select_for_update().get(
                pk=card_key.removeprefix(NOTEBOOK_KEY_PREFIX),
                browser_session_key=browser_session_key,
                language=language,
            )
        progress, created = WordProgress.objects.select_for_update().get_or_create(
            browser_session_key=browser_session_key,
            language=language,
            card_key=card_key,
            defaults={'due_at': now},
        )
        if created:
            StudyDay.objects.filter(**day).update(new_words=F('new_words') + 1)
        schedule = next_schedule(
            Schedule(
                due_at=progress.due_at,
                repetitions=progress.repetitions,
                interval_days=progress.interval_days,
                ease=progress.ease,
                lapses=progress.lapses,
            ),
            rating,
            now,
        )
        progress.due_at = schedule.due_at
        progress.repetitions = schedule.repetitions
        progress.interval_days = schedule.interval_days
        progress.ease = schedule.ease
        progress.lapses = schedule.lapses
        progress.save()
    return progress


def vocabulary_overview(browser_session_key, now):
    """{language code: {'learned', 'due', 'is_mastered'}} for the languages this browser reviewed.

    Notebook words can be due, but only deck words count as learned, because the count is
    shown out of the deck's size.
    """
    if not browser_session_key:
        return {}
    in_deck = ~Q(card_key__startswith=NOTEBOOK_KEY_PREFIX)
    rows = WordProgress.objects.filter(
        browser_session_key=browser_session_key,
    ).values('language').annotate(
        learned=Count('pk', filter=in_deck & Q(repetitions__gt=0)),
        long_term=Count('pk', filter=in_deck & Q(interval_days__gte=MASTERED_INTERVAL_DAYS)),
        due=Count('pk', filter=Q(due_at__lte=now)),
    ).order_by()
    return {
        row['language']: {
            'learned': row['learned'],
            'due': row['due'],
            'is_mastered': row['long_term'] == DECK_SIZE,
        }
        for row in rows
    }
