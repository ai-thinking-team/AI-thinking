"""The order of the exercise table, a learner's submissions and the ranking."""
from django.contrib.auth import get_user_model
from django.test import Client, SimpleTestCase, TestCase
from django.urls import reverse

from apps.accounts.learners import account_key
from apps.accounts.models import Profile
from apps.learning_core.models import LearnerAttempt, LearningSession
from apps.learning_core.state_machine import WorkflowState

from .exercise_list import next_order
from .models import CodingExercise
from .ranking import standings


User = get_user_model()


class JudgePagesTestCase(TestCase):
    def setUp(self):
        self.exercises = list(CodingExercise.objects.filter(active=True).select_related('activity__concept__topic')[:3])

    def account(self, name, **options):
        return User.objects.create_user(name, password='trellis-garden-42', **options)

    def attempt(self, key, exercise, passed=None, total=10, status='', state=WorkflowState.GUIDED_REVISION, code='x'):
        session, _ = LearningSession.objects.get_or_create(
            browser_session_key=key, activity=exercise.activity, active_slot=True,
            defaults={'topic': exercise.activity.concept.topic, 'current_state': state},
        )
        status = status or ('PASSED' if passed == total else 'OUTPUT_MISMATCH')
        evaluation = {'status': status, 'message': '', 'tests': []}
        if passed is not None:
            evaluation |= {'passed_tests': passed, 'total_tests': total}
        return LearnerAttempt.objects.create(
            learning_session=session, activity=exercise.activity, answer=code, reasoning='', evaluation=evaluation,
            revision_number=session.attempts.count(),
        )

    def rows(self, **params):
        return self.client.get(reverse('coding_quiz:home'), params).context['rows']


class OrderTests(JudgePagesTestCase):
    def test_names_sort_both_ways_across_all_pages(self):
        titles = sorted((item.activity.title for item in CodingExercise.objects.filter(active=True)), key=str.casefold)
        self.assertEqual([row['exercise'].activity.title for row in self.rows(order='name')], titles[:30])
        self.assertEqual(self.rows(order='-name')[0]['exercise'].activity.title, titles[-1])

    def test_numbers_put_the_best_first_and_untried_exercises_last(self):
        first, second, third = self.exercises
        self.attempt('b' * 32, second, 10)
        self.attempt('b' * 32, third, 0)
        self.client.force_login(self.account('minh'))
        self.attempt(account_key(User.objects.get().pk), first, 4)

        def order(column):
            return [row['exercise'] for row in self.rows(order=column)[:3]]

        self.assertEqual(order('-points')[0], first)
        self.assertEqual(order('-rate'), [second, first, third])
        self.assertEqual(order('-solvers')[0], second)
        self.assertEqual(order('-status')[0], first)

    def test_an_unknown_order_keeps_the_catalog_order(self):
        for order in ('', 'nope', '-', '--name'):
            with self.subTest(order=order):
                self.assertEqual([row['exercise'] for row in self.rows(order=order)[:3]], self.exercises)

    def test_headings_pages_and_filters_keep_each_other(self):
        page = self.client.get(reverse('coding_quiz:home'), {'q': 'practice', 'order': 'name'})
        self.assertContains(page, 'aria-sort="ascending"', count=1)
        self.assertContains(page, 'href="?q=practice&amp;order=-name"')
        self.assertContains(page, 'href="?q=practice&amp;order=name&amp;page=2"')
        self.assertContains(page, '<input type="hidden" name="order" value="name">', html=True)


class NextOrderTests(SimpleTestCase):
    def test_a_second_click_turns_the_order_round(self):
        self.assertEqual([next_order('name', order) for order in ('', 'name', '-name')], ['name', '-name', 'name'])
        self.assertEqual([next_order('rate', order) for order in ('', '-rate', 'rate')], ['-rate', 'rate', '-rate'])


class SubmissionTests(JudgePagesTestCase):
    def setUp(self):
        super().setUp()
        self.user = self.account('minh')
        self.key = account_key(self.user.pk)
        self.client.force_login(self.user)
        self.url = reverse('coding_quiz:submissions')

    def test_a_learner_sees_only_their_own_newest_first(self):
        first = self.attempt(self.key, self.exercises[0], 4)
        second = self.attempt(self.key, self.exercises[1], 10)
        unjudged = self.attempt(self.key, self.exercises[1], status='NOT_EXECUTED')
        self.attempt('b' * 32, self.exercises[2], 10)

        page = self.client.get(self.url)

        self.assertEqual([row['attempt'] for row in page.context['rows']], [unjudged, second, first])
        self.assertEqual([row['points'] for row in page.context['rows']], [None, 1, .4])
        self.assertEqual(
            [(item['status'], item['count']) for item in page.context['result_counts']],
            [('PASSED', 1), ('OUTPUT_MISMATCH', 1), ('NOT_EXECUTED', 1)],
        )
        passed = self.client.get(self.url, {'result': 'PASSED'})
        self.assertEqual([row['attempt'] for row in passed.context['rows']], [second])
        self.assertEqual(passed.context['total'], 3)
        self.assertEqual(len(self.client.get(self.url, {'result': 'nope'}).context['rows']), 3)

    def test_nothing_submitted_yet(self):
        for client in (self.client, Client()):
            self.assertContains(client.get(self.url), 'Nothing submitted yet.')

    def test_the_code_opens_only_for_its_author(self):
        attempt = self.attempt(self.key, self.exercises[0], 4, code='if 1 < 2: pass')
        url = reverse('coding_quiz:submission_detail', args=[attempt.pk])

        page = self.client.get(url)

        self.assertContains(page, 'if 1 &lt; 2: pass')
        self.assertContains(page, '4/10 tests passed')
        self.assertContains(page, '0.40 points')
        other = Client()
        self.assertEqual(other.get(url).status_code, 404)
        other.force_login(self.account('lan'))
        self.assertEqual(other.get(url).status_code, 404)


class RankingTests(JudgePagesTestCase):
    def setUp(self):
        super().setUp()
        self.url = reverse('coding_quiz:ranking')
        self.minh, self.lan, self.an = (self.account(name) for name in ('minh', 'Lan', 'an'))

    def ranks(self):
        return [(row['rank'], row['username'], row['points'], row['solved']) for row in standings()]

    def test_the_best_submission_of_each_exercise_counts(self):
        done = {'state': WorkflowState.TRANSFER_TASK}
        self.attempt(account_key(self.minh.pk), self.exercises[0], 10, **done)
        self.attempt(account_key(self.minh.pk), self.exercises[0], 2)
        self.attempt(account_key(self.minh.pk), self.exercises[1], 4)
        self.attempt(account_key(self.lan.pk), self.exercises[0], 10, **done)
        self.attempt(account_key(self.lan.pk), self.exercises[1], 4)
        self.attempt(account_key(self.an.pk), self.exercises[0], 10)
        self.attempt('b' * 32, self.exercises[0], 10)

        self.assertEqual(self.ranks(), [(1, 'Lan', 1.4, 1), (1, 'minh', 1.4, 1), (3, 'an', 1, 0)])

    def test_no_points_no_place(self):
        self.attempt(account_key(self.minh.pk), self.exercises[0], 0)
        self.attempt(account_key(self.lan.pk), self.exercises[0], status='NOT_EXECUTED')
        self.assertEqual(self.ranks(), [])
        self.assertContains(self.client.get(self.url), 'Nobody has earned points')

    def test_a_learner_can_leave_and_come_back(self):
        self.attempt(account_key(self.minh.pk), self.exercises[0], 10)
        self.client.force_login(self.minh)
        choice = reverse('accounts:ranking')
        self.assertContains(self.client.get(self.url), '<strong>#1</strong>', html=True)

        self.assertRedirects(self.client.post(choice, {'show': '0'}), reverse('accounts:account'))
        self.assertEqual(self.ranks(), [])
        self.assertContains(self.client.get(self.url), 'You chose not to appear here.')
        self.assertContains(self.client.get(reverse('accounts:account')), 'You are not in the ranking.')

        self.client.post(choice, {'show': '1'})
        self.assertEqual(len(self.ranks()), 1)
        self.assertEqual(Profile.objects.count(), 1)

    def test_only_the_account_itself_can_choose(self):
        choice = reverse('accounts:ranking')
        self.client.post(choice, {'show': '0'})
        self.assertFalse(Profile.objects.exists())
        self.client.force_login(self.minh)
        self.assertEqual(self.client.get(choice).status_code, 405)

    def test_searching_keeps_the_real_rank(self):
        self.attempt(account_key(self.minh.pk), self.exercises[0], 10)
        self.attempt(account_key(self.lan.pk), self.exercises[0], 4)
        page = self.client.get(self.url, {'q': 'LA'})
        self.assertEqual([(row['rank'], row['username']) for row in page.context['page']], [(2, 'Lan')])
        self.assertContains(self.client.get(self.url, {'q': 'zzz'}), 'No username matches.')

    def test_signing_up_says_the_name_is_public(self):
        self.assertContains(self.client.get(reverse('accounts:signup')), 'shows your username to everyone')
