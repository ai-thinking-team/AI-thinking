from django.conf import settings
from django.test import TestCase
from django.urls import reverse
from django.utils import translation

from apps.ai_engine.languages import LANGUAGE_INSTRUCTIONS
from apps.learning_core.models import LearningSession, Subject, Topic
from apps.learning_core.state_machine import WorkflowState


class CoreRouteTests(TestCase):
    def test_home_lists_all_subjects(self):
        response = self.client.get(reverse('core:home'))

        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, '<nav class="navbar"')
        for label in ('Coding', 'Study notes'):
            self.assertContains(response, label)

    def test_no_subject_card_is_stuck_on_a_hardcoded_label(self):
        """Every card reads its badge from progress_summary. Three of them used
        to print "Coming soon" no matter what the learner had done."""
        response = self.client.get(reverse('core:home'))

        self.assertNotContains(response, 'Coming soon')
        self.assertContains(response, 'Not started yet', count=2)

    def _master_one_topic(self):
        session = self.client.session
        session.save()
        subject, _ = Subject.objects.get_or_create(slug='coding', defaults={'name': 'Coding'})
        LearningSession.objects.create(
            browser_session_key=session.session_key,
            topic=Topic.objects.create(subject=subject, name='Home card', slug='home-card'),
            current_state=WorkflowState.MASTERED,
        )

    def test_a_card_reflects_real_progress(self):
        self._master_one_topic()

        response = self.client.get(reverse('core:home'))

        self.assertContains(response, '1 mastered')

    def test_the_standalone_subject_page_shows_the_same_badges(self):
        """/subjects/ shows the same cards as Home; a context missing there
        fails silently in the template."""
        self._master_one_topic()

        response = self.client.get(reverse('core:subject_selection'))

        self.assertContains(response, '1 mastered')
        self.assertContains(response, 'css/base.css')


class SettingsTests(TestCase):
    def setUp(self):
        # A request leaves its language active for the thread, which would leak
        # into whichever test runs next in the same process.
        self.addCleanup(translation.activate, settings.LANGUAGE_CODE)

    def test_home_offers_theme_text_size_motion_and_every_language(self):
        response = self.client.get(reverse('core:home'))

        self.assertContains(response, 'id="settings-dialog"')
        for theme in ('light', 'dark', 'system'):
            self.assertContains(response, f'name="theme" value="{theme}"')
        self.assertContains(response, 'data-pref="text-size"', count=3)
        self.assertContains(response, 'data-pref="reduce-motion"', count=1)
        for code, name in settings.LANGUAGES:
            self.assertContains(response, f'value="{code}"')
            self.assertContains(response, name)

    def test_choosing_a_language_translates_home_and_the_shared_navbar(self):
        home = reverse('core:home')
        for code, not_started, nav_home in (
            ('vi', 'Chưa bắt đầu', 'Trang chủ'),
            ('ja', '未着手', 'ホーム'),
        ):
            with self.subTest(code=code):
                response = self.client.post(
                    reverse('set_language'), {'language': code, 'next': home}, follow=True,
                )
                self.assertRedirects(response, home)
                self.assertContains(response, f'<html lang="{code}">')
                self.assertContains(response, not_started, count=2)
                self.assertContains(self.client.get(reverse('coding_quiz:home')), nav_home)

    def test_saved_theme_is_applied_before_stylesheets_on_every_page(self):
        for name in ('core:home', 'coding_quiz:home', 'progress:dashboard'):
            with self.subTest(page=name):
                html = self.client.get(reverse(name)).content.decode()
                self.assertLess(html.index('window.trellisPrefs ='), html.index('rel="stylesheet"'))

    def test_every_language_has_an_ai_output_instruction(self):
        self.assertEqual(set(LANGUAGE_INSTRUCTIONS), {code for code, _ in settings.LANGUAGES})
