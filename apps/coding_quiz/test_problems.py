from django.test import SimpleTestCase

from . import problems
from .models import Submission
from .problems import build


class ProblemTests(SimpleTestCase):
    def test_problems_json_belongs_to_the_sources(self):
        """The build also runs every reference solution and looks for missing texts."""
        self.assertTrue(
            build.build() == problems.BUILT.read_text(encoding='utf-8'),
            'Run "python manage.py build_problems".',
        )

    def test_ids_fit_into_addresses_and_submissions(self):
        length = Submission._meta.get_field('problem').max_length
        for group in problems.groups():
            for problem in group.problems:
                with self.subTest(problem=problem.id):
                    self.assertRegex(problem.id, r'^[a-z]+\d\d$')
                    self.assertLessEqual(len(problem.id), length)
                    self.assertIs(problems.find(problem.id), problem)
        self.assertIsNone(problems.find('nope'))
