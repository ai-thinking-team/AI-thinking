import json
from datetime import UTC, date, datetime, timedelta
from unittest.mock import patch

from django.core.management import call_command
from django.test import Client, SimpleTestCase, TestCase
from django.urls import reverse
from django.utils import timezone

from apps.progress.services import subject_progress_detail

from .deck_views import MAX_NOTEBOOK_ENTRIES, MAX_PRACTICE_CARDS, MODES
from .decks import LANGUAGES, LESSONS, WORDS_PER_LESSON
from .models import NotebookEntry, StudyDay, WordProgress
from .srs import (
    DAILY_GOAL,
    DECK_SIZE,
    DUE_EARLY,
    MASTERED_INTERVAL_DAYS,
    MAX_INTERVAL_DAYS,
    MINIMUM_EASE,
    STARTING_EASE,
    Schedule,
    next_schedule,
    record_review,
    study_streak,
    vocabulary_overview,
)

NOW = datetime(2026, 3, 10, 12, 0, tzinfo=UTC)
ALL_CARD_KEYS = [
    f'{lesson}-{number:02d}' for lesson in LESSONS for number in range(1, WORDS_PER_LESSON + 1)
]


def make_deck(code):
    """A deck shaped like the real files, so these tests do not depend on their wording."""
    return {
        lesson: [
            {
                'term': f'{code}-{lesson}-{number}',
                'reading': f'reading-{lesson}-{number}',
                'roman': '',
                'pos': 'noun',
                'meaning': {'vi': f'nghĩa {lesson} {number}', 'en': f'meaning {lesson} {number}'},
                'example': {'text': 'Text.', 'reading': 'Reading.', 'vi': 'Ví dụ.', 'en': 'Example.'},
                'why': {'vi': 'Vì sao.', 'en': 'Why.'},
                'parts': [{'text': 'part', 'vi': 'phần', 'en': 'piece'}],
            }
            for number in range(1, WORDS_PER_LESSON + 1)
        ]
        for lesson in LESSONS
    }


class ScheduleTests(SimpleTestCase):
    def review(self, schedule, *ratings):
        """Answer each rating at the moment the card comes due."""
        for rating in ratings:
            schedule = next_schedule(schedule, rating, schedule.due_at)
        return schedule

    def setUp(self):
        self.new = Schedule(due_at=NOW)

    def test_good_answers_take_one_day_then_three_then_multiply(self):
        first = self.review(self.new, 'good')
        second = self.review(first, 'good')
        third = self.review(second, 'good')

        self.assertEqual([s.interval_days for s in (first, second, third)], [1, 3, 8])
        self.assertEqual(first.due_at, NOW + timedelta(days=1) - DUE_EARLY)
        self.assertEqual(second.due_at, first.due_at + timedelta(days=3) - DUE_EARLY)
        self.assertEqual(third.repetitions, 3)
        self.assertEqual(third.ease, STARTING_EASE)

    def test_again_resets_the_card_and_brings_it_back_in_ten_minutes(self):
        known = self.review(self.new, 'good', 'good', 'good')

        lapsed = next_schedule(known, 'again', known.due_at)

        self.assertEqual(lapsed.due_at, known.due_at + timedelta(minutes=10))
        self.assertEqual((lapsed.repetitions, lapsed.interval_days, lapsed.lapses), (0, 0, 1))
        self.assertLess(lapsed.ease, known.ease)
        self.assertEqual(self.review(lapsed, 'good').interval_days, 1)

    def test_ease_never_drops_below_the_floor(self):
        self.assertEqual(self.review(self.new, *['again'] * 20).ease, MINIMUM_EASE)
        self.assertEqual(self.review(self.new, *['hard'] * 20).ease, MINIMUM_EASE)

    def test_every_success_grows_the_interval_and_easier_ratings_grow_it_more(self):
        for interval in (0, 1, 2, 3, 10, 100):
            for ease in (MINIMUM_EASE, STARTING_EASE):
                with self.subTest(interval=interval, ease=ease):
                    card = Schedule(due_at=NOW, repetitions=1, interval_days=interval, ease=ease)
                    hard, good, easy = (
                        next_schedule(card, rating, NOW).interval_days
                        for rating in ('hard', 'good', 'easy')
                    )
                    self.assertLess(interval, hard)
                    self.assertLessEqual(hard, good)
                    self.assertLess(good, easy)

    def test_interval_is_capped(self):
        self.assertEqual(self.review(self.new, *['easy'] * 30).interval_days, MAX_INTERVAL_DAYS)

    def test_practice_before_the_due_date_only_counts_when_the_word_was_forgotten(self):
        learned = self.review(self.new, 'good')
        early = NOW + timedelta(hours=1)

        for rating in ('hard', 'good', 'easy'):
            self.assertEqual(next_schedule(learned, rating, early), learned)
        forgotten = next_schedule(learned, 'again', early)
        self.assertEqual(forgotten.due_at, early + timedelta(minutes=10))
        self.assertEqual(forgotten.repetitions, 0)

    def test_streak_counts_back_from_today_or_yesterday(self):
        today = date(2026, 3, 10)

        def days_ago(*offsets):
            return [today - timedelta(days=offset) for offset in offsets]

        self.assertEqual(study_streak([], today), 0)
        self.assertEqual(study_streak(days_ago(0), today), 1)
        self.assertEqual(study_streak(days_ago(0, 1, 2, 4), today), 3)
        self.assertEqual(study_streak(days_ago(1, 2), today), 2)
        self.assertEqual(study_streak(days_ago(2, 3), today), 0)


class DeckTestCase(TestCase):
    def setUp(self):
        self.now = NOW
        for target, replacement in (
            ('apps.lang_quiz.deck_views.load_deck', make_deck),
            ('django.utils.timezone.now', lambda: self.now),
        ):
            patcher = patch(target, replacement)
            patcher.start()
            self.addCleanup(patcher.stop)

    def url(self, name, *args, code='ja'):
        return reverse(f'lang_quiz:{name}', args=[code, *args])

    def review(self, card, rating='good', *, code='ja', client=None):
        return (client or self.client).post(
            self.url('review', code=code),
            json.dumps({'card': card, 'rating': rating}),
            content_type='application/json',
        )

    def stats(self, code='ja'):
        return self.client.get(self.url('language_hub', code=code)).context['stats']

    def practice(self, mode='flashcards', **query):
        response = self.client.get(self.url('practice', mode), query)
        self.assertEqual(response.status_code, 200)
        return response.context['practice_data']

    def add_entry(self, client=None, code='ja', **fields):
        return (client or self.client).post(
            self.url('notebook', code=code), {'term': '猫', 'meaning': 'con mèo', **fields},
        )


class DeckRouteTests(DeckTestCase):
    def test_picker_lists_every_language_with_its_progress(self):
        self.review('verbs-01', code='ko')
        self.review('verbs-02', 'again', code='ko')
        self.now += timedelta(minutes=11)

        rows = self.client.get(reverse('lang_quiz:home')).context['languages']

        self.assertEqual([row['language'].code for row in rows], list(LANGUAGES))
        by_code = {row['language'].code: row for row in rows}
        self.assertEqual((by_code['ko']['learned'], by_code['ko']['total'], by_code['ko']['due']), (1, 100, 1))
        self.assertEqual((by_code['fr']['learned'], by_code['fr']['due']), (0, 0))

    def test_studio_keeps_the_english_sections(self):
        response = self.client.get(reverse('lang_quiz:studio'))

        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, 'lang_quiz/home.html')
        self.assertIn('material_form', response.context)

    def test_empty_missing_list_returns_to_the_studio(self):
        response = self.client.get(reverse('lang_quiz:start_quiz', args=['missing']))

        self.assertRedirects(response, reverse('lang_quiz:studio'))

    def test_every_language_page_loads(self):
        for code in LANGUAGES:
            urls = [
                self.url('language_hub', code=code),
                self.url('lesson', 'verbs', code=code),
                self.url('notebook', code=code),
                *(self.url('practice', mode, code=code) for mode in MODES),
            ]
            for url in urls:
                with self.subTest(url=url):
                    self.assertEqual(self.client.get(url).status_code, 200)

    def test_only_english_links_to_the_studio(self):
        for code in LANGUAGES:
            with self.subTest(code=code):
                response = self.client.get(self.url('language_hub', code=code))
                self.assertEqual(response.context['has_studio'], code == 'en')

    def test_unknown_language_lesson_mode_or_source_is_not_found(self):
        for url in (
            self.url('language_hub', code='xx'),
            self.url('lesson', 'verbs', code='xx'),
            self.url('lesson', 'nope'),
            self.url('practice', 'quiz', code='xx'),
            self.url('practice', 'nope'),
            self.url('practice', 'quiz') + '?lesson=nope',
            self.url('practice', 'quiz') + '?source=nope',
            self.url('practice', 'quiz') + '?source=lesson',
            self.url('notebook', code='xx'),
        ):
            with self.subTest(url=url):
                self.assertEqual(self.client.get(url).status_code, 404)
        self.assertEqual(self.review('verbs-01', code='xx').status_code, 404)
        self.assertEqual(
            self.client.post(self.url('notebook_delete', 1, code='xx')).status_code, 404,
        )

    def test_writing_routes_reject_get(self):
        self.assertEqual(self.client.get(self.url('review')).status_code, 405)
        self.assertEqual(self.client.get(self.url('notebook_delete', 1)).status_code, 405)

    def test_lesson_shows_its_words_and_neighbours(self):
        self.review('greetings-01')
        self.review('greetings-02', 'again')

        first = self.client.get(self.url('lesson', 'greetings')).context
        last = self.client.get(self.url('lesson', 'study-work')).context

        self.assertEqual(first['lesson']['number'], 1)
        self.assertEqual(len(first['words']), WORDS_PER_LESSON)
        self.assertEqual([word['learned'] for word in first['words'][:3]], [True, False, False])
        self.assertEqual([word['is_new'] for word in first['words'][:3]], [False, False, True])
        self.assertIsNone(first['previous_lesson'])
        self.assertEqual(first['next_lesson'], {'slug': 'people', 'title': 'People and family'})
        self.assertEqual(last['previous_lesson']['slug'], 'adjectives')
        self.assertIsNone(last['next_lesson'])

    def test_hub_counts_learned_words_per_lesson(self):
        self.review('verbs-01')
        self.review('verbs-10')
        self.review('food-01')

        context = self.client.get(self.url('language_hub')).context

        lessons = {lesson['slug']: lesson for lesson in context['lessons']}
        self.assertEqual(lessons['verbs']['learned'], 2)
        self.assertEqual(lessons['food']['learned'], 1)
        self.assertEqual(lessons['time']['learned'], 0)
        self.assertEqual(lessons['verbs']['preview'], 'ja-verbs-1 · ja-verbs-2 · ja-verbs-3')
        self.assertEqual(context['stats']['learned'], 3)

    def test_vietnamese_learners_read_vietnamese_and_everyone_else_english(self):
        for ui_language, title, meaning, why, example, part in (
            ('vi', 'Hành động', 'nghĩa verbs 1', 'Vì sao.', 'Ví dụ.', 'phần'),
            ('en', 'Actions', 'meaning verbs 1', 'Why.', 'Example.', 'piece'),
            ('ja', 'Actions', 'meaning verbs 1', 'Why.', 'Example.', 'piece'),
        ):
            with self.subTest(ui_language=ui_language):
                self.client.cookies['django_language'] = ui_language
                context = self.client.get(self.url('lesson', 'verbs')).context
                word = context['words'][0]
                self.assertEqual(context['lesson']['title'], title)
                self.assertEqual((word['meaning'], word['why']), (meaning, why))
                self.assertEqual(word['example']['meaning'], example)
                self.assertEqual(word['parts'], [{'text': 'part', 'meaning': part}])


class PracticeTests(DeckTestCase):
    def test_first_session_offers_the_first_ten_words_in_path_order(self):
        data = self.practice()

        self.assertEqual(
            [card['key'] for card in data['cards']],
            [f'greetings-{number:02d}' for number in range(1, DAILY_GOAL + 1)],
        )
        self.assertTrue(all(card['is_new'] for card in data['cards']))
        self.assertEqual(data['source'], 'today')
        self.assertEqual(data['speechTag'], 'ja-JP')
        self.assertEqual(data['reviewUrl'], self.url('review'))
        self.assertEqual(data['backUrl'], self.url('language_hub'))
        self.assertEqual(len(data['pool']), DECK_SIZE)

    def test_today_starts_with_due_cards_then_the_new_words_left(self):
        self.review('verbs-02')
        self.now += timedelta(minutes=5)
        self.review('verbs-01', 'again')
        self.now += timedelta(days=1)

        today = [card['key'] for card in self.practice()['cards']]
        due = [card['key'] for card in self.practice(source='due')['cards']]

        self.assertEqual(due, ['verbs-01', 'verbs-02'])
        self.assertEqual(today[:3], ['verbs-01', 'verbs-02', 'greetings-01'])
        self.assertEqual(len(today), 2 + DAILY_GOAL)
        stats = self.stats()
        self.assertEqual(stats['due'] + stats['new_today'], len(today))

    def test_nothing_due_gives_an_empty_session(self):
        self.assertEqual(self.practice(source='due')['cards'], [])

    def test_session_length_is_capped(self):
        session_key = self.client.session.session_key
        WordProgress.objects.bulk_create(
            WordProgress(
                browser_session_key=session_key, language='ja', card_key=key, due_at=NOW,
            )
            for key in ALL_CARD_KEYS
        )

        self.assertEqual(len(self.practice()['cards']), MAX_PRACTICE_CARDS)

    def test_lesson_source_practises_that_lesson_and_returns_to_it(self):
        data = self.practice('quiz', lesson='food')

        self.assertEqual([card['key'] for card in data['cards']][:2], ['food-01', 'food-02'])
        self.assertEqual(len(data['cards']), WORDS_PER_LESSON)
        self.assertEqual(data['backUrl'], self.url('lesson', 'food'))

    def test_notebook_words_can_be_practised_against_the_whole_deck(self):
        self.add_entry(note='Kêu meo meo')
        entry = NotebookEntry.objects.get()

        data = self.practice('quiz', source='notebook')

        self.assertEqual(data['cards'], [{
            'key': f'note-{entry.pk}',
            'term': '猫',
            'reading': '',
            'roman': '',
            'pos': '',
            'meaning': 'con mèo',
            'example': {'text': '', 'reading': '', 'meaning': ''},
            'why': 'Kêu meo meo',
            'parts': [],
            'is_new': True,
        }])
        self.assertEqual(len(data['pool']), DECK_SIZE + 1)
        self.assertEqual(data['backUrl'], self.url('notebook'))

    def test_long_notebook_puts_due_then_new_words_first(self):
        for term in ('one', 'two', 'three'):
            self.add_entry(term=term)
        keys = {entry.term: f'note-{entry.pk}' for entry in NotebookEntry.objects.all()}
        self.review(keys['one'], 'again')
        self.review(keys['three'])
        self.now += timedelta(minutes=11)

        cards = self.practice(source='notebook')['cards']

        self.assertEqual([card['term'] for card in cards], ['one', 'two', 'three'])


class ReviewApiTests(DeckTestCase):
    def test_review_is_scheduled_and_counted(self):
        response = self.review('verbs-01')

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {'ok': True, 'intervalDays': 1, 'learned': True})
        progress = WordProgress.objects.get()
        self.assertEqual((progress.language, progress.card_key), ('ja', 'verbs-01'))
        self.assertEqual(progress.due_at, NOW + timedelta(days=1) - DUE_EARLY)
        day = StudyDay.objects.get()
        self.assertEqual((day.date, day.reviews, day.correct, day.new_words), (NOW.date(), 1, 1, 1))

    def test_wrong_answer_is_not_learned_and_comes_back(self):
        response = self.review('verbs-01', 'again')

        self.assertEqual(response.json(), {'ok': True, 'intervalDays': 0, 'learned': False})
        self.assertEqual(self.stats()['due'], 0)
        self.now += timedelta(minutes=10)
        self.assertEqual(self.stats()['due'], 1)

    def test_repeating_a_card_the_same_day_does_not_fake_progress(self):
        for _attempt in range(5):
            response = self.review('verbs-01', 'easy')

        self.assertEqual(response.json()['intervalDays'], 4)
        self.assertEqual(WordProgress.objects.get().repetitions, 1)
        day = StudyDay.objects.get()
        self.assertEqual((day.reviews, day.new_words), (5, 1))

    def test_bad_input_is_rejected_without_side_effects(self):
        for body in (
            '',
            'not json',
            b'\xff\xfe',
            '[' * 100_000,
            'null',
            '[]',
            '"verbs-01"',
            '{}',
            '{"card": "verbs-01"}',
            '{"rating": "good"}',
            '{"card": "verbs-01", "rating": "perfect"}',
            '{"card": "verbs-01", "rating": ["good"]}',
            '{"card": ["verbs-01"], "rating": "good"}',
            '{"card": "verbs-11", "rating": "good"}',
            '{"card": "verbs-1", "rating": "good"}',
            '{"card": "nope-01", "rating": "good"}',
            '{"card": "note-1", "rating": "good"}',
            '{"card": "note-", "rating": "good"}',
            '{"card": "note-²", "rating": "good"}',
            '{"card": "note-' + '9' * 5000 + '", "rating": "good"}',
        ):
            with self.subTest(body=body[:50]):
                response = self.client.post(
                    self.url('review'), body, content_type='application/json',
                )
                self.assertEqual(response.status_code, 400)
                self.assertEqual(response.json(), {'ok': False})
        self.assertFalse(WordProgress.objects.exists())
        self.assertFalse(StudyDay.objects.exists())

    def test_csrf_is_enforced(self):
        client = Client(enforce_csrf_checks=True)
        self.assertEqual(self.review('verbs-01', client=client).status_code, 403)

        client.cookies['csrftoken'] = token = 'a' * 32
        response = client.post(
            self.url('review'),
            '{"card": "verbs-01", "rating": "good"}',
            content_type='application/json',
            headers={'X-CSRFToken': token},
        )
        self.assertEqual(response.status_code, 200)

    def test_browsers_and_languages_do_not_share_progress(self):
        self.review('verbs-01')
        self.review('verbs-01', 'again', client=Client())
        self.review('verbs-01', code='ko')

        self.assertEqual(WordProgress.objects.count(), 3)
        self.assertEqual(self.stats()['learned'], 1)
        self.assertEqual(self.stats()['new_today'], DAILY_GOAL - 1)
        self.assertEqual(self.stats(code='fr')['learned'], 0)

    def test_deleted_notebook_card_does_not_get_progress(self):
        """The view checks first, but the entry can vanish before the review is stored."""
        with self.assertRaises(NotebookEntry.DoesNotExist):
            record_review(
                browser_session_key='browser', language='ja', card_key='note-1',
                rating='good', now=NOW, today=NOW.date(),
            )
        self.assertFalse(WordProgress.objects.exists())
        self.assertFalse(StudyDay.objects.filter(reviews__gt=0).exists())

    def test_reviewing_keeps_the_session_for_the_long_intervals(self):
        self.review('verbs-01')

        self.assertGreater(
            self.client.session.get_expiry_age(), MAX_INTERVAL_DAYS * 24 * 60 * 60 - 1,
        )


class DailyGoalTests(DeckTestCase):
    def study_ten_words(self, lesson):
        for number in range(1, DAILY_GOAL + 1):
            self.review(f'{lesson}-{number:02d}')

    def test_new_words_run_out_at_the_daily_goal(self):
        self.assertEqual(self.stats()['new_today'], DAILY_GOAL)
        self.review('greetings-01')
        self.assertEqual(self.stats()['new_today'], DAILY_GOAL - 1)
        self.study_ten_words('people')

        self.assertEqual(self.stats()['new_today'], 0)
        self.assertEqual(self.practice()['cards'], [])

    def test_the_day_changes_at_the_learners_own_midnight(self):
        before = datetime(2026, 3, 10, 16, 50, tzinfo=UTC)  # 23:50 in Vietnam
        after = datetime(2026, 3, 10, 17, 10, tzinfo=UTC)  # 00:10 the next day
        # The last one is what Chrome calls it, and what a cookie may look like once encoded.
        for zone in ('Asia/Ho_Chi_Minh', 'Asia/Saigon', 'Asia%2FSaigon'):
            with self.subTest(zone=zone):
                self.client = Client()
                self.client.cookies['trellis_tz'] = zone
                self.now = before
                self.study_ten_words('greetings')
                self.assertEqual(self.stats()['new_today'], 0)

                self.now = after
                self.assertEqual(self.stats()['new_today'], DAILY_GOAL)
                self.assertEqual(self.stats()['streak'], 1)
                self.review('people-01')
                self.assertEqual(self.stats()['streak'], 2)

    def test_a_missing_or_broken_zone_uses_the_site_time_zone(self):
        for zone in (None, '', 'Mars/Base', '../../etc/passwd', 'America', 'x' * 3000):
            with self.subTest(zone=zone):
                self.client = Client()
                if zone is not None:
                    self.client.cookies['trellis_tz'] = zone
                self.now = datetime(2026, 3, 10, 23, 50, tzinfo=UTC)
                self.study_ten_words('greetings')
                self.assertEqual(self.stats()['new_today'], 0)
                self.now += timedelta(minutes=20)
                self.assertEqual(self.stats()['new_today'], DAILY_GOAL)

    def test_new_words_cannot_exceed_what_is_left_to_learn(self):
        self.review('greetings-01')
        session_key = self.client.session.session_key
        WordProgress.objects.bulk_create(
            WordProgress(
                browser_session_key=session_key, language='ja', card_key=key,
                due_at=NOW + timedelta(days=30),
            )
            for key in ALL_CARD_KEYS if key not in {'greetings-01', 'verbs-05'}
        )

        self.assertEqual(self.stats()['new_today'], 1)
        self.assertEqual([card['key'] for card in self.practice()['cards']], ['verbs-05'])


class NotebookTests(DeckTestCase):
    def test_added_word_is_listed(self):
        response = self.add_entry(term='  猫 ', reading='ねこ', note='Kêu meo meo')

        self.assertRedirects(response, self.url('notebook'))
        entry = self.client.get(self.url('notebook')).context['entries'].get()
        self.assertEqual(
            (entry.language, entry.term, entry.reading, entry.meaning, entry.note),
            ('ja', '猫', 'ねこ', 'con mèo', 'Kêu meo meo'),
        )
        self.assertEqual(self.stats()['notebook'], 1)

    def test_blank_or_too_long_fields_are_rejected(self):
        for fields, field in (
            ({'term': ''}, 'term'),
            ({'term': ' \u3000 '}, 'term'),
            ({'meaning': '   '}, 'meaning'),
            ({'term': 'x' * 101}, 'term'),
            ({'reading': 'x' * 101}, 'reading'),
            ({'meaning': 'x' * 201}, 'meaning'),
            ({'note': 'x' * 501}, 'note'),
        ):
            with self.subTest(field=field, fields=str(fields)[:30]):
                response = self.add_entry(**fields)
                self.assertEqual(response.status_code, 400)
                self.assertIn(field, response.context['form'].errors)
        self.assertEqual(self.client.post(self.url('notebook')).status_code, 400)
        self.assertFalse(NotebookEntry.objects.exists())

    def test_notebook_has_a_size_limit_per_language(self):
        session_key = self.client.session.session_key
        NotebookEntry.objects.bulk_create(
            NotebookEntry(
                browser_session_key=session_key, language='ja', term=f'term {index}', meaning='meaning',
            )
            for index in range(MAX_NOTEBOOK_ENTRIES)
        )

        response = self.add_entry()

        self.assertEqual(response.status_code, 400)
        self.assertTrue(response.context['form'].non_field_errors())
        self.assertEqual(self.add_entry(code='ko').status_code, 302)
        self.assertEqual(self.add_entry(client=Client()).status_code, 302)

    def test_reviewed_words_count_as_due_but_not_as_deck_words(self):
        self.add_entry()
        key = f'note-{NotebookEntry.objects.get().pk}'

        self.assertEqual(self.review(key).status_code, 200)
        self.now += timedelta(days=1)

        stats = self.stats()
        self.assertEqual((stats['learned'], stats['due']), (0, 1))
        self.assertEqual([card['key'] for card in self.practice(source='due')['cards']], [key])

    def test_deleting_a_word_removes_its_progress_only(self):
        self.add_entry()
        entry = NotebookEntry.objects.get()
        self.review(f'note-{entry.pk}')
        self.review('verbs-01')

        response = self.client.post(self.url('notebook_delete', entry.pk))

        self.assertRedirects(response, self.url('notebook'))
        self.assertFalse(NotebookEntry.objects.exists())
        self.assertEqual(WordProgress.objects.get().card_key, 'verbs-01')
        self.assertEqual(
            self.client.post(self.url('notebook_delete', entry.pk)).status_code, 404,
        )

    def test_other_browsers_and_languages_cannot_reach_an_entry(self):
        self.add_entry()
        entry = NotebookEntry.objects.get()
        stranger = Client()

        self.assertFalse(stranger.get(self.url('notebook')).context['entries'].exists())
        self.assertEqual(
            stranger.get(self.url('practice', 'quiz'), {'source': 'notebook'})
            .context['practice_data']['cards'],
            [],
        )
        self.assertEqual(self.review(f'note-{entry.pk}', client=stranger).status_code, 400)
        self.assertEqual(self.review(f'note-{entry.pk}', code='ko').status_code, 400)
        self.assertEqual(
            stranger.post(self.url('notebook_delete', entry.pk)).status_code, 404,
        )
        self.assertEqual(
            self.client.post(self.url('notebook_delete', entry.pk, code='ko')).status_code, 404,
        )
        self.assertEqual(
            self.client.post(self.url('notebook_delete', 10 ** 30)).status_code, 404,
        )
        self.assertTrue(NotebookEntry.objects.filter(pk=entry.pk).exists())


class VocabularyProgressTests(TestCase):
    """The Progress page's rows for word decks, next to the quiz runs it already lists."""

    session_key = 'vocabulary-progress-browser'

    def topics(self):
        entry = next(
            entry for entry in subject_progress_detail(self.session_key)
            if entry['subject'].slug == 'languages'
        )
        return {topic['name']: topic for topic in entry['topics']}

    def add_progress(self, count, *, language='ja', due_in_days=5, interval_days=5, **fields):
        WordProgress.objects.bulk_create(
            WordProgress(
                browser_session_key=self.session_key,
                language=language,
                card_key=key,
                interval_days=interval_days,
                due_at=timezone.now() + timedelta(days=due_in_days),
                **{'repetitions': 2, **fields},
            )
            for key in ALL_CARD_KEYS[:count]
        )

    def test_each_studied_language_gets_a_row(self):
        self.add_progress(12)
        self.add_progress(3, language='ko', due_in_days=-1)

        topics = self.topics()

        self.assertEqual(sorted(topics), ['Japanese vocabulary', 'Korean vocabulary'])
        japanese = topics['Japanese vocabulary']
        self.assertEqual(japanese['state_label'], '12 of 100 words learned')
        self.assertFalse(japanese['is_review_item'])
        self.assertFalse(japanese['is_mastered'])
        self.assertTrue(topics['Korean vocabulary']['is_review_item'])

    def test_forgotten_words_are_not_counted_as_learned(self):
        self.add_progress(4, repetitions=0)

        self.assertEqual(
            self.topics()['Japanese vocabulary']['state_label'], '0 of 100 words learned',
        )

    def test_mastery_needs_every_word_on_a_long_interval(self):
        self.add_progress(DECK_SIZE, interval_days=MASTERED_INTERVAL_DAYS, due_in_days=-1)
        topic = self.topics()['Japanese vocabulary']
        self.assertTrue(topic['is_mastered'])
        self.assertFalse(topic['is_review_item'])

        WordProgress.objects.filter(card_key='verbs-01').update(
            interval_days=MASTERED_INTERVAL_DAYS - 1,
        )
        topic = self.topics()['Japanese vocabulary']
        self.assertFalse(topic['is_mastered'])
        self.assertTrue(topic['is_review_item'])

    def test_notebook_words_do_not_count_toward_the_deck(self):
        self.add_progress(DECK_SIZE - 1, interval_days=30)
        WordProgress.objects.create(
            browser_session_key=self.session_key, language='ja', card_key='note-1',
            repetitions=5, interval_days=30, due_at=timezone.now() + timedelta(days=30),
        )

        topic = self.topics()['Japanese vocabulary']
        self.assertEqual(topic['state_label'], '99 of 100 words learned')
        self.assertFalse(topic['is_mastered'])

    def test_one_query_covers_every_language_and_word(self):
        self.add_progress(DECK_SIZE)
        self.add_progress(DECK_SIZE, language='ko')

        with self.assertNumQueries(1):
            self.assertEqual(len(vocabulary_overview(self.session_key, timezone.now())), 2)

    def test_other_browsers_are_not_shown(self):
        WordProgress.objects.create(
            browser_session_key='someone-else', language='ja', card_key='verbs-01',
            due_at=timezone.now(),
        )

        self.assertEqual(self.topics(), {})


class DeckFileTests(SimpleTestCase):
    def test_every_deck_file_is_valid(self):
        call_command('validate_language_decks', verbosity=0)
