import os
from datetime import timedelta
from unittest.mock import patch

from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.auth.hashers import check_password, identify_hasher, make_password
from django.core.cache import cache
from django.core.exceptions import ImproperlyConfigured
from django.test import Client, SimpleTestCase, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone, translation

from apps.coding_quiz.models import CodingExercise
from apps.learning_core.models import LearnerAttempt, LearningSession
from apps.learning_core.state_machine import WorkflowState
from apps.study_notes.models import StudyDocument
from config.environment import database_url

from .forms import MAX_FAILED_LOGINS
from .learners import account_key, adopt_browser_work


User = get_user_model()
PASSWORD = 'trellis-garden-42'


def cookie_of(client):
    return client.cookies['sessionid'].value


class AccountTestCase(TestCase):
    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)
        self.exercises = list(CodingExercise.objects.filter(active=True).select_related('activity__concept__topic')[:2])

    def sign_up(self, client=None, username='minh', **data):
        return (client or self.client).post(reverse('accounts:signup'), {
            'username': username, 'password1': PASSWORD, 'password2': PASSWORD, **data,
        })

    def log_in(self, client=None, username='minh', password=PASSWORD, **data):
        return (client or self.client).post(
            reverse('accounts:login'), {'username': username, 'password': password, **data},
        )

    def open_exercise(self, client, exercise):
        response = client.get(reverse('coding_quiz:exercise_detail', args=[exercise.slug]))
        self.assertEqual(response.status_code, 200)
        return response.context['learning_session']

    def session(self, key, exercise, *, attempted=True, state=WorkflowState.GUIDED_REVISION, age=0):
        session = LearningSession.objects.create(
            browser_session_key=key, topic=exercise.activity.concept.topic, activity=exercise.activity,
            current_state=state,
        )
        if attempted:
            LearnerAttempt.objects.create(
                learning_session=session, activity=exercise.activity, answer='x', reasoning='',
            )
        LearningSession.objects.filter(pk=session.pk).update(updated_at=timezone.now() - timedelta(hours=age))
        return session

    def document(self, key, title='Slides'):
        return StudyDocument.objects.create(browser_session_key=key, title=title, language='en')


class SignUpTests(AccountTestCase):
    def test_signing_up_logs_in_and_returns_to_the_page_the_learner_came_from(self):
        response = self.sign_up(next=reverse('study_notes:home'))

        self.assertRedirects(response, reverse('study_notes:home'))
        self.assertEqual(self.client.get(reverse('core:home')).context['user'].username, 'minh')

    def test_another_site_is_never_the_next_page(self):
        self.assertRedirects(self.sign_up(next='https://evil.example/'), reverse('core:home'))
        self.client.logout()
        self.assertRedirects(self.log_in(next='//evil.example/'), reverse('core:home'))

    def test_names_that_differ_only_in_case_are_the_same_name(self):
        User.objects.create_user('Minh', password=PASSWORD)

        response = self.sign_up(username='minh')

        self.assertContains(response, 'id="id_username_error"')
        self.assertEqual(User.objects.count(), 1)

    def test_refused_input_is_explained_next_to_its_field(self):
        for data, field in (
            ({'username': 'minh anh'}, 'username'), ({'username': 'a' * 31}, 'username'),
            ({'password1': '12345678', 'password2': '12345678'}, 'password2'),
            ({'password2': 'something-else-42'}, 'password2'),
        ):
            with self.subTest(data=data):
                response = self.sign_up(**data)
                self.assertContains(response, f'id="id_{field}_error"')
        self.assertFalse(User.objects.exists())

    def test_pages_for_visitors_send_a_logged_in_learner_on(self):
        self.sign_up()
        for name in ('login', 'signup'):
            self.assertRedirects(self.client.get(reverse(f'accounts:{name}')), reverse('core:home'))

    def test_the_forms_are_translated(self):
        # The page leaves its language active, and later tests expect English.
        self.addCleanup(translation.activate, settings.LANGUAGE_CODE)
        self.client.cookies.load({'django_language': 'vi'})
        self.assertContains(self.client.get(reverse('accounts:signup')), 'Nhập lại mật khẩu')
        self.assertContains(self.log_in(), 'Tên đăng nhập hoặc mật khẩu chưa đúng')


class KeepingWorkTests(AccountTestCase):
    def test_work_from_before_signing_up_is_in_the_account(self):
        exercise = self.exercises[0]
        learning_session = self.open_exercise(self.client, exercise)
        LearnerAttempt.objects.create(
            learning_session=learning_session, activity=exercise.activity, answer='x', reasoning='',
        )
        document = self.document(cookie_of(self.client))
        self.assertContains(self.client.get(reverse('accounts:signup')), 'will be saved in the new account')

        self.sign_up()

        self.assertEqual(self.open_exercise(self.client, exercise), learning_session)
        self.assertEqual(self.client.get(reverse('study_notes:document', args=[document.pk])).status_code, 200)
        self.assertContains(self.client.get(reverse('core:home')), '1 in progress')

    def test_the_account_opens_on_another_device(self):
        self.sign_up()
        learning_session = self.open_exercise(self.client, self.exercises[0])
        document = self.document(account_key(User.objects.get()))

        other = Client()
        self.log_in(other, username='MINH')

        self.assertEqual(self.open_exercise(other, self.exercises[0]), learning_session)
        self.assertEqual(other.get(reverse('study_notes:document', args=[document.pk])).status_code, 200)

    def test_nothing_is_visible_after_logging_out(self):
        self.sign_up()
        learning_session = self.open_exercise(self.client, self.exercises[0])
        document = self.document(account_key(User.objects.get()))

        self.assertRedirects(self.client.post(reverse('accounts:logout')), reverse('core:home'))

        self.assertEqual(self.client.get(reverse('study_notes:document', args=[document.pk])).status_code, 404)
        self.assertEqual(
            self.client.get(reverse('progress:coding_session_detail', args=[learning_session.pk])).status_code, 404,
        )
        self.assertNotEqual(self.open_exercise(self.client, self.exercises[0]), learning_session)

    def test_accounts_do_not_see_each_other(self):
        self.sign_up()
        document = self.document(account_key(User.objects.get()))
        other = Client()
        self.sign_up(other, username='lan')

        self.assertEqual(other.get(reverse('study_notes:document', args=[document.pk])).status_code, 404)

    def test_a_cookie_cannot_name_an_account(self):
        user = User.objects.create_user('victim', password=PASSWORD, id=1234567)
        document = self.document(account_key(user))
        forged = {'sessionid': account_key(user)}

        self.client.cookies.load(forged)
        self.assertEqual(self.client.get(reverse('study_notes:document', args=[document.pk])).status_code, 404)
        self.client.cookies.load(forged)
        self.sign_up()

        document.refresh_from_db()
        self.assertEqual(document.browser_session_key, account_key(user))


class AdoptionTests(AccountTestCase):
    def setUp(self):
        super().setUp()
        self.user = User.objects.create_user('minh', password=PASSWORD)
        self.key = account_key(self.user)
        self.browser = 'a' * 32

    def open_ids(self):
        return list(LearningSession.objects.filter(
            browser_session_key=self.key, active_slot=True,
        ).values_list('pk', flat=True))

    def test_the_latest_try_stays_open_and_the_other_is_kept(self):
        for browser_age, account_age in ((0, 5), (5, 0)):
            with self.subTest(browser_age=browser_age):
                LearningSession.objects.all().delete()
                in_browser = self.session(self.browser, self.exercises[0], age=browser_age)
                in_account = self.session(self.key, self.exercises[0], age=account_age)

                adopt_browser_work(self.browser, self.user)

                latest, earlier = (in_browser, in_account) if browser_age < account_age else (in_account, in_browser)
                self.assertEqual(self.open_ids(), [latest.pk])
                earlier.refresh_from_db()
                self.assertIsNotNone(earlier.ended_at)
                self.assertEqual(earlier.browser_session_key, self.key)

    def test_an_exercise_only_opened_in_the_browser_does_not_hide_a_finished_one(self):
        finished = self.session(self.key, self.exercises[0], state=WorkflowState.MASTERED, age=5)
        self.session(self.browser, self.exercises[0], attempted=False)

        adopt_browser_work(self.browser, self.user)

        self.assertEqual(list(LearningSession.objects.all()), [finished])

    def test_work_replaces_an_exercise_only_opened_in_the_account(self):
        self.session(self.key, self.exercises[0], attempted=False)
        tried = self.session(self.browser, self.exercises[0], age=5)
        other = self.session(self.browser, self.exercises[1], attempted=False)

        adopt_browser_work(self.browser, self.user)

        self.assertCountEqual(self.open_ids(), [tried.pk, other.pk])
        self.assertEqual(LearningSession.objects.count(), 2)

    def test_other_browsers_are_left_alone(self):
        self.document('b' * 32)
        for key in ('', None, 'user:99', 'B' * 32):
            adopt_browser_work(key, self.user)
        adopt_browser_work(self.browser, self.user)

        self.assertFalse(StudyDocument.objects.filter(browser_session_key=self.key).exists())


class LogInTests(AccountTestCase):
    def test_repeated_wrong_passwords_have_to_wait_and_others_do_not(self):
        User.objects.create_user('minh', password=PASSWORD)
        User.objects.create_user('lan', password=PASSWORD)
        for _attempt in range(MAX_FAILED_LOGINS):
            self.assertContains(self.log_in(password='wrong'), 'is not right')

        self.assertContains(self.log_in(username='Minh'), 'Wait 15 minutes')
        self.assertRedirects(self.log_in(username='lan'), reverse('core:home'))

    def test_a_right_password_clears_the_count(self):
        User.objects.create_user('minh', password=PASSWORD)
        for _round in range(2):
            for _attempt in range(MAX_FAILED_LOGINS - 1):
                self.log_in(password='wrong')
            self.assertRedirects(self.log_in(), reverse('core:home'))
            self.client.logout()

    def test_the_owner_can_set_a_new_password_in_the_admin(self):
        learner = User.objects.create_user('minh', password=PASSWORD)
        self.client.force_login(User.objects.create_superuser('owner', password=PASSWORD))

        self.client.post(reverse('admin:auth_user_password_change', args=[learner.pk]), {
            'password1': 'another-garden-42', 'password2': 'another-garden-42', 'usable_password': 'true',
        })

        self.assertRedirects(self.log_in(Client(), password='another-garden-42'), reverse('core:home'))


class AccountPageTests(AccountTestCase):
    def setUp(self):
        super().setUp()
        self.sign_up()
        self.user = User.objects.get()
        self.key = account_key(self.user)

    def test_it_is_only_for_the_logged_in(self):
        for name in ('account', 'password'):
            path = reverse(f'accounts:{name}')
            self.assertRedirects(Client().get(path), f'{reverse("accounts:login")}?next={path}')

    def test_it_counts_what_is_saved(self):
        self.session(self.key, self.exercises[0])
        self.document(self.key)
        self.document('b' * 32)

        response = self.client.get(reverse('accounts:account'))

        self.assertEqual(
            [response.context[name] for name in ('exercise_count', 'attempt_count', 'document_count')], [1, 1, 1],
        )

    def test_changing_the_password_keeps_the_learner_logged_in(self):
        response = self.client.post(reverse('accounts:password'), {
            'old_password': PASSWORD, 'new_password1': 'another-garden-42', 'new_password2': 'another-garden-42',
        })

        self.assertRedirects(response, reverse('accounts:account'))
        self.assertRedirects(self.log_in(Client(), password='another-garden-42'), reverse('core:home'))

    def test_deleting_the_account_needs_the_password_and_removes_its_work(self):
        self.session(self.key, self.exercises[0])
        self.document(self.key)
        kept = self.document('b' * 32)

        self.assertContains(self.client.post(reverse('accounts:account'), {'password': 'wrong'}), 'is not right')
        self.assertTrue(User.objects.exists())
        response = self.client.post(reverse('accounts:account'), {'password': PASSWORD})

        self.assertRedirects(response, reverse('accounts:login'))
        self.assertFalse(User.objects.exists())
        self.assertFalse(LearningSession.objects.exists())
        self.assertEqual(list(StudyDocument.objects.all()), [kept])


class PageTests(AccountTestCase):
    def test_every_page_leads_to_the_login_or_the_account(self):
        exercise = reverse('coding_quiz:exercise_detail', args=[self.exercises[0].slug])
        self.assertContains(self.client.get(reverse('core:home')), reverse('accounts:login'))
        self.assertContains(self.client.get(exercise), f'{reverse("accounts:login")}?next={exercise}')

        self.sign_up()

        for path in (reverse('core:home'), exercise, reverse('study_notes:home')):
            response = self.client.get(path)
            self.assertContains(response, reverse('accounts:account'))
            self.assertNotContains(response, reverse('accounts:login'))

    def test_only_unsaved_work_is_pointed_out(self):
        note = 'Saved only in this browser.'
        self.assertNotContains(self.client.get(reverse('core:home')), note)
        self.open_exercise(self.client, self.exercises[0])
        self.document(cookie_of(self.client))
        for name in ('core:home', 'study_notes:home'):
            self.assertContains(self.client.get(reverse(name)), note)

        self.sign_up()

        for name in ('core:home', 'study_notes:home'):
            self.assertNotContains(self.client.get(reverse(name)), note)

    def test_home_does_not_wake_the_database_for_a_visitor_without_a_session(self):
        """Health checks ask for Home all day; a free database has to sleep."""
        with self.assertNumQueries(0):
            self.client.get(reverse('core:home'))

    def test_a_temporary_database_is_admitted_before_signing_up(self):
        warning = 'trial database'
        for name in ('login', 'signup'):
            self.assertNotContains(self.client.get(reverse(f'accounts:{name}')), warning)
            with override_settings(DATA_IS_TEMPORARY=True):
                self.assertContains(self.client.get(reverse(f'accounts:{name}')), warning)


class ConfigurationTests(SimpleTestCase):
    def test_passwords_use_argon2_and_older_hashes_still_work(self):
        from config import settings as project_settings

        with override_settings(PASSWORD_HASHERS=project_settings.PASSWORD_HASHERS):
            encoded = make_password(PASSWORD)
            self.assertIn('m=19456,t=2,p=1', encoded)
            self.assertTrue(check_password(PASSWORD, encoded))
            self.assertFalse(identify_hasher(encoded).must_update(encoded))
            old = make_password(PASSWORD, hasher='pbkdf2_sha256')
            self.assertTrue(check_password(PASSWORD, old))

    def test_the_database_address_is_read_the_way_providers_show_it(self):
        address = 'postgresql://owner:p%40ss@db-pooler.example.com/app?sslmode=require'
        for value in (address, f"psql '{address}'", f'  "{address}" '):
            with self.subTest(value=value), patch.dict(os.environ, {'DATABASE_URL': value}):
                self.assertEqual(database_url(), address)
        with patch.dict(os.environ, {'DATABASE_URL': ' '}):
            self.assertIsNone(database_url())
        with patch.dict(os.environ, {'DATABASE_URL': 'secret'}), self.assertRaises(ImproperlyConfigured) as failure:
            database_url()
        self.assertNotIn('secret', str(failure.exception))
