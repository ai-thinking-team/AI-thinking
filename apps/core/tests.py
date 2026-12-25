from django.conf import settings
from django.test import TestCase
from django.urls import reverse
from django.utils import translation

from apps.ai_engine.languages import LANGUAGE_INSTRUCTIONS


class HomeTests(TestCase):
    def test_home_opens_the_exercise_list(self):
        self.assertRedirects(self.client.get(reverse('core:home')), reverse('coding_quiz:home'))

    def test_home_does_not_wake_the_database(self):
        """Health checks ask for Home all day; a free database has to sleep."""
        with self.assertNumQueries(0):
            self.client.get(reverse('core:home'))

    def test_the_menu_marks_the_current_page_and_offers_nothing_but_coding(self):
        for name in ('coding_quiz:home', 'progress:dashboard'):
            with self.subTest(page=name):
                html = self.client.get(reverse(name)).content.decode()
                self.assertIn(f'<a href="{reverse(name)}" aria-current="page">', html)
                self.assertNotIn('Study notes', html)


class SettingsTests(TestCase):
    def setUp(self):
        # A request leaves its language active for the thread, which would leak
        # into whichever test runs next in the same process.
        self.addCleanup(translation.activate, settings.LANGUAGE_CODE)

    def test_every_page_offers_theme_text_size_motion_and_every_language(self):
        for name in ('coding_quiz:home', 'progress:dashboard', 'accounts:login'):
            with self.subTest(page=name):
                self.assert_offers_every_setting(self.client.get(reverse(name)))

    def assert_offers_every_setting(self, response):
        self.assertContains(response, 'id="settings-dialog"')
        for theme in ('light', 'dark', 'system'):
            self.assertContains(response, f'name="theme" value="{theme}"')
        self.assertContains(response, 'data-pref="text-size"', count=3)
        self.assertContains(response, 'data-pref="reduce-motion"', count=1)
        for code, name in settings.LANGUAGES:
            self.assertContains(response, f'value="{code}"')
            self.assertContains(response, name)

    def test_choosing_a_language_translates_the_page_and_returns_to_it(self):
        exercises = reverse('coding_quiz:home')
        for code, not_started, nav_progress in (
            ('vi', 'Chưa bắt đầu', 'Tiến độ'),
            ('ja', '未着手', '進捗'),
        ):
            with self.subTest(code=code):
                response = self.client.post(
                    reverse('set_language'), {'language': code, 'next': exercises}, follow=True,
                )
                self.assertRedirects(response, exercises)
                self.assertContains(response, f'<html lang="{code}">')
                self.assertContains(response, not_started)
                self.assertContains(response, nav_progress)

    def test_saved_theme_is_applied_before_stylesheets_on_every_page(self):
        for name in ('coding_quiz:home', 'progress:dashboard'):
            with self.subTest(page=name):
                html = self.client.get(reverse(name)).content.decode()
                self.assertLess(html.index('window.trellisPrefs ='), html.index('rel="stylesheet"'))

    def test_every_language_has_an_ai_output_instruction(self):
        self.assertEqual(set(LANGUAGE_INSTRUCTIONS), {code for code, _ in settings.LANGUAGES})
