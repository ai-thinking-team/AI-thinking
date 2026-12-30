from django.test import Client, TestCase, override_settings
from django.urls import reverse

from apps.coding_quiz import problems
from apps.coding_quiz.demo import add_submission
from apps.coding_quiz.models import Submission


class DashboardTests(TestCase):
    url = reverse('progress:dashboard')

    def setUp(self):
        self.client.session.save()
        self.learner = self.client.session.session_key

    def progress(self):
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 200)
        return response.context['progress']

    def test_a_new_visitor_is_led_to_the_exercises(self):
        response = Client().get(self.url)

        self.assertContains(response, 'Nothing submitted yet')
        everything = sum(len(group.problems) for group in problems.groups())
        self.assertEqual(response.context['progress']['exercise_count'], everything)

    def test_the_best_submission_of_every_exercise_counts(self):
        add_submission(self.learner, 'io02', 6)
        add_submission(self.learner, 'io02', 2)
        add_submission(self.learner, 'if01')
        add_submission(self.learner, 'if01', 0)
        add_submission('b' * 32, 'io03')

        progress = self.progress()

        self.assertEqual(
            {key: progress[key] for key in ('points', 'solved_count', 'open_count', 'submission_count')},
            {'points': 1.75, 'solved_count': 1, 'open_count': 1, 'submission_count': 4},
        )
        self.assertEqual({group['id']: group['solved'] for group in progress['groups'] if group['solved']}, {'branch': 1})

    def test_what_is_not_solved_yet_comes_first(self):
        for problem_id, right in (('io01', 99), ('io02', 1), ('io03', 99), ('io04', 0)):
            add_submission(self.learner, problem_id, right)

        self.assertEqual([row['id'] for row in self.progress()['rows']], ['io04', 'io02', 'io03', 'io01'])
        page = self.client.get(self.url)
        self.assertContains(page, f'{reverse("coding_quiz:submissions")}?mine=1&amp;problem=io04')

    def test_an_exercise_that_was_taken_out_is_not_counted(self):
        add_submission(self.learner, 'io02')
        Submission.objects.update(problem='gone01')

        self.assertEqual(self.progress()['rows'], [])

    def test_template_comments_are_not_shown(self):
        """Django's {# #} only works on one line; split over several it is sent to the page."""
        self.assertNotContains(self.client.get(self.url), '{#')
        add_submission(self.learner, 'io02', 1)
        page = self.client.get(self.url)
        # Proves that the table rendered.
        self.assertContains(page, 'problem=io02')
        self.assertNotContains(page, '{#')

    def test_query_count_does_not_grow_with_the_exercises(self):
        for problem in problems.groups()[0].problems:
            add_submission(self.learner, problem.id)
        # Browser session and submissions.
        with self.assertNumQueries(2):
            self.client.get(self.url)


class DevToolsTests(TestCase):
    """manage.py test always runs with DEBUG=False (Django forces this), so tests
    that need the DEBUG-only code paths must opt in with @override_settings(DEBUG=True)."""

    def test_dev_seed_rejects_get(self):
        self.assertEqual(self.client.get(reverse('progress:dev_seed')).status_code, 405)

    @override_settings(DEBUG=True)
    def test_example_submissions_come_and_go(self):
        self.client.post(reverse('progress:dev_seed'))
        self.assertEqual(len(self.client.get(reverse('progress:dashboard')).context['progress']['rows']), 5)
        self.client.post(reverse('progress:dev_clear'))
        self.assertFalse(Submission.objects.exists())

    def test_nothing_of_it_exists_when_debug_is_off(self):
        self.assertEqual(self.client.get(reverse('progress:dev_tools')).status_code, 404)
        for name in ('dev_seed', 'dev_clear'):
            self.assertEqual(self.client.post(reverse(f'progress:{name}')).status_code, 404)
