"""Pages and the review API for the vocabulary decks (everything under /languages/learn/)."""
import json
import re
import zoneinfo
from urllib.parse import unquote

from django import forms
from django.db import transaction
from django.http import Http404, JsonResponse
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.translation import get_language, gettext
from django.views.decorators.http import require_POST

from .decks import LANGUAGES, LESSONS, WORDS_PER_LESSON, load_deck
from .models import NotebookEntry, StudyDay, WordProgress
from .srs import (
    DAILY_GOAL,
    DECK_SIZE,
    RATINGS,
    notebook_card_key,
    record_review,
    study_streak,
    vocabulary_overview,
)
from .views import _session_key

MODES = ('flashcards', 'quiz', 'cram', 'listen', 'speed')
MAX_PRACTICE_CARDS = 50
MAX_NOTEBOOK_ENTRIES = 200
DECK_CARD_KEYS = frozenset(
    f'{lesson}-{number:02d}' for lesson in LESSONS for number in range(1, WORDS_PER_LESSON + 1)
)
# Browsers may report a zone by an old name that newer system tzdata packages leave out. Chrome
# has long called Vietnam's zone Asia/Saigon, and those learners must not end up on UTC days.
RENAMED_TIME_ZONES = {
    'Asia/Saigon': 'Asia/Ho_Chi_Minh',
    'Asia/Calcutta': 'Asia/Kolkata',
    'Asia/Katmandu': 'Asia/Kathmandu',
    'Asia/Rangoon': 'Asia/Yangon',
    'Europe/Kiev': 'Europe/Kyiv',
    'America/Buenos_Aires': 'America/Argentina/Buenos_Aires',
}


class NotebookForm(forms.ModelForm):
    class Meta:
        model = NotebookEntry
        fields = ('term', 'reading', 'meaning', 'note')


def _language_or_404(code):
    if code not in LANGUAGES:
        raise Http404('Unknown language')
    return LANGUAGES[code]


def _text_language():
    """Decks are written in Vietnamese and English, so every other UI language reads English."""
    return 'vi' if (get_language() or '').startswith('vi') else 'en'


def _learner_date(request, now):
    name = unquote(request.COOKIES.get('trellis_tz', ''))
    for candidate in (name, RENAMED_TIME_ZONES.get(name)):
        try:
            return now.astimezone(zoneinfo.ZoneInfo(candidate)).date()
        except (KeyError, OSError, TypeError, ValueError):
            # What ZoneInfo raises depends on how the cookie is malformed.
            continue
    return now.astimezone(timezone.get_default_timezone()).date()


def _keep_session(request, today):
    """Progress is tied to the session. Touching it once a day restarts SESSION_COOKIE_AGE
    without rewriting the session on every review."""
    if request.session.get('vocabulary_studied_on') != today.isoformat():
        request.session['vocabulary_studied_on'] = today.isoformat()


def _progress_by_card(session_key, language):
    return {
        progress.card_key: progress
        for progress in WordProgress.objects.filter(
            browser_session_key=session_key, language=language.code,
        )
    }


def _is_learned(progress):
    return progress is not None and progress.repetitions > 0


def _lesson_cards(language, lesson, progress):
    text = _text_language()
    cards = []
    for number, word in enumerate(load_deck(language.code)[lesson], start=1):
        key = f'{lesson}-{number:02d}'
        cards.append({
            'key': key,
            'term': word['term'],
            'reading': word['reading'],
            'roman': word['roman'],
            'pos': word['pos'],
            'meaning': word['meaning'][text],
            'example': {
                'text': word['example']['text'],
                'reading': word['example']['reading'],
                'meaning': word['example'][text],
            },
            'why': word['why'][text],
            'parts': [{'text': part['text'], 'meaning': part[text]} for part in word['parts']],
            'is_new': key not in progress,
        })
    return cards


def _notebook_entries(session_key, language):
    return NotebookEntry.objects.filter(browser_session_key=session_key, language=language.code)


def _notebook_cards(entries, progress):
    return [
        {
            'key': notebook_card_key(entry.pk),
            'term': entry.term,
            'reading': entry.reading,
            'roman': '',
            'pos': '',
            'meaning': entry.meaning,
            'example': {'text': '', 'reading': '', 'meaning': ''},
            'why': entry.note,
            'parts': [],
            'is_new': notebook_card_key(entry.pk) not in progress,
        }
        for entry in entries
    ]


def _new_words_left(session_key, language, today):
    studied = StudyDay.objects.filter(
        browser_session_key=session_key, language=language.code, date=today,
    ).values_list('new_words', flat=True).first()
    return max(0, DAILY_GOAL - (studied or 0))


def language_picker(request):
    overview = vocabulary_overview(_session_key(request), timezone.now())
    return render(request, 'lang_quiz/language_picker.html', {
        'languages': [
            {
                'language': language,
                'learned': overview.get(code, {}).get('learned', 0),
                'total': DECK_SIZE,
                'due': overview.get(code, {}).get('due', 0),
            }
            for code, language in LANGUAGES.items()
        ],
    })


def language_hub(request, code):
    language = _language_or_404(code)
    session_key = _session_key(request)
    now = timezone.now()
    today = _learner_date(request, now)
    progress = _progress_by_card(session_key, language)
    deck = load_deck(code)
    notebook_count = _notebook_entries(session_key, language).count()
    study_dates = StudyDay.objects.filter(
        browser_session_key=session_key, language=code, reviews__gt=0,
    ).values_list('date', flat=True)

    lessons = []
    for slug, title in LESSONS.items():
        words = deck[slug]
        lessons.append({
            'slug': slug,
            'title': title[_text_language()],
            'learned': sum(
                _is_learned(progress.get(f'{slug}-{number:02d}'))
                for number in range(1, len(words) + 1)
            ),
            'total': len(words),
            'preview': ' · '.join(word['term'] for word in words[:3]),
        })
    unseen = DECK_SIZE + notebook_count - len(progress)
    return render(request, 'lang_quiz/language_hub.html', {
        'language': language,
        'stats': {
            'learned': sum(lesson['learned'] for lesson in lessons),
            'total': DECK_SIZE,
            'due': sum(card.due_at <= now for card in progress.values()),
            'new_today': min(unseen, _new_words_left(session_key, language, today)),
            'daily_goal': DAILY_GOAL,
            'streak': study_streak(study_dates, today),
            'notebook': notebook_count,
        },
        'lessons': lessons,
        'modes': MODES,
        'has_studio': code == 'en',
    })


def lesson(request, code, lesson):
    language = _language_or_404(code)
    if lesson not in LESSONS:
        raise Http404('Unknown lesson')
    progress = _progress_by_card(_session_key(request), language)
    text = _text_language()
    slugs = list(LESSONS)
    position = slugs.index(lesson)

    def neighbour(index):
        if not 0 <= index < len(slugs):
            return None
        return {'slug': slugs[index], 'title': LESSONS[slugs[index]][text]}

    return render(request, 'lang_quiz/lesson.html', {
        'language': language,
        'lesson': {'slug': lesson, 'title': LESSONS[lesson][text], 'number': position + 1},
        'words': [
            {**card, 'learned': _is_learned(progress.get(card['key']))}
            for card in _lesson_cards(language, lesson, progress)
        ],
        'previous_lesson': neighbour(position - 1),
        'next_lesson': neighbour(position + 1),
        'modes': MODES,
    })


def practice(request, code, mode):
    language = _language_or_404(code)
    if mode not in MODES:
        raise Http404('Unknown practice mode')
    lesson_slug = request.GET.get('lesson', '')
    if lesson_slug:
        if lesson_slug not in LESSONS:
            raise Http404('Unknown lesson')
        source = 'lesson'
    else:
        source = request.GET.get('source') or 'today'
        if source not in {'today', 'due', 'notebook'}:
            raise Http404('Unknown practice source')

    session_key = _session_key(request)
    now = timezone.now()
    progress = _progress_by_card(session_key, language)
    deck_cards = {slug: _lesson_cards(language, slug, progress) for slug in LESSONS}
    notebook_cards = _notebook_cards(_notebook_entries(session_key, language), progress)
    all_cards = [card for cards in deck_cards.values() for card in cards] + notebook_cards

    def due_first(cards):
        """Due cards, longest overdue first."""
        due = [
            card for card in cards
            if not card['is_new'] and progress[card['key']].due_at <= now
        ]
        return sorted(due, key=lambda card: progress[card['key']].due_at)

    back_url = reverse('lang_quiz:language_hub', args=[code])
    if source == 'lesson':
        source_title = LESSONS[lesson_slug][_text_language()]
        back_url = reverse('lang_quiz:lesson', args=[code, lesson_slug])
        cards = deck_cards[lesson_slug]
    elif source == 'notebook':
        source_title = gettext('My notebook')
        back_url = reverse('lang_quiz:notebook', args=[code])
        # A long notebook does not fit in one session, so the words that need it most go first.
        cards = due_first(notebook_cards) + [card for card in notebook_cards if card['is_new']]
        chosen = {card['key'] for card in cards}
        cards += sorted(
            (card for card in notebook_cards if card['key'] not in chosen),
            key=lambda card: progress[card['key']].due_at,
        )
    else:
        source_title = gettext('Due for review')
        cards = due_first(all_cards)
        if source == 'today':
            source_title = gettext("Today's words")
            new_words_left = _new_words_left(session_key, language, _learner_date(request, now))
            cards += [card for card in all_cards if card['is_new']][:new_words_left]

    return render(request, 'lang_quiz/practice.html', {
        'language': language,
        'mode': mode,
        'source_title': source_title,
        'back_url': back_url,
        'practice_data': {
            'code': code,
            'speechTag': language.speech_tag,
            'mode': mode,
            'source': source,
            'reviewUrl': reverse('lang_quiz:review', args=[code]),
            'backUrl': back_url,
            'cards': cards[:MAX_PRACTICE_CARDS],
            # The whole deck, so that even a one-word notebook has wrong answers to offer.
            'pool': [
                {'term': card['term'], 'reading': card['reading'], 'meaning': card['meaning']}
                for card in all_cards
            ],
        },
    })


def _is_reviewable(session_key, language, card_key):
    if card_key in DECK_CARD_KEYS:
        return True
    match = re.fullmatch(r'note-([1-9][0-9]{0,17})', card_key)
    return bool(match) and _notebook_entries(session_key, language).filter(pk=match[1]).exists()


@require_POST
def review(request, code):
    language = _language_or_404(code)
    session_key = _session_key(request)
    try:
        payload = json.loads(request.body)
        card_key, rating = payload['card'], payload['rating']
    except (KeyError, RecursionError, TypeError, ValueError):
        return JsonResponse({'ok': False}, status=400)
    if not isinstance(card_key, str) or not isinstance(rating, str) or rating not in RATINGS:
        return JsonResponse({'ok': False}, status=400)
    if not _is_reviewable(session_key, language, card_key):
        return JsonResponse({'ok': False}, status=400)

    now = timezone.now()
    today = _learner_date(request, now)
    try:
        progress = record_review(
            browser_session_key=session_key,
            language=code,
            card_key=card_key,
            rating=rating,
            now=now,
            today=today,
        )
    except NotebookEntry.DoesNotExist:
        return JsonResponse({'ok': False}, status=400)
    _keep_session(request, today)
    return JsonResponse({
        'ok': True,
        'intervalDays': progress.interval_days,
        'learned': _is_learned(progress),
    })


def notebook(request, code):
    language = _language_or_404(code)
    session_key = _session_key(request)
    entries = _notebook_entries(session_key, language)
    form = NotebookForm(request.POST if request.method == 'POST' else None)
    if request.method == 'POST':
        if form.is_valid():
            if entries.count() < MAX_NOTEBOOK_ENTRIES:
                form.instance.browser_session_key = session_key
                form.instance.language = code
                form.save()
                _keep_session(request, _learner_date(request, timezone.now()))
                return redirect('lang_quiz:notebook', code=code)
            form.add_error(None, gettext(
                'Your notebook is full (%(limit)s words). Delete a word to add another.'
            ) % {'limit': MAX_NOTEBOOK_ENTRIES})
    return render(request, 'lang_quiz/notebook.html', {
        'language': language,
        'entries': entries,
        'form': form,
        'modes': MODES,
    }, status=400 if request.method == 'POST' else 200)


@require_POST
def notebook_delete(request, code, entry_id):
    language = _language_or_404(code)
    session_key = _session_key(request)
    with transaction.atomic():
        # Entry first: that waits for a review of this word to finish, whose progress then goes too.
        deleted, _details = _notebook_entries(session_key, language).filter(pk=entry_id).delete()
        if not deleted:
            raise Http404('Unknown notebook entry')
        WordProgress.objects.filter(
            browser_session_key=session_key,
            language=code,
            card_key=notebook_card_key(entry_id),
        ).delete()
    return redirect('lang_quiz:notebook', code=code)
