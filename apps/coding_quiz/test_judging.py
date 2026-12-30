from django.test import SimpleTestCase, TestCase

from . import problems
from .demo import add_submission, result
from .exercise_list import acceptance_stats, best_results, next_order
from .judging import judge, same_output
from .models import Submission

Verdict = Submission.Verdict
SUM = problems.find('io02')


class ComparisonTests(SimpleTestCase):
    def test_only_the_words_of_every_line_count(self):
        for printed in ('1 2\n3', '1 2\n3\n', ' 1   2 \r\n3\n\n', '\n1\t2\n\n3'):
            with self.subTest(printed=printed):
                self.assertTrue(same_output(printed, '1 2\n3'))
        for printed in ('', '1 2 3', '1\n2\n3', '1 2\n3 4', '1 2\n3\n4', '12\n3', '1 2\n3.0'):
            with self.subTest(printed=printed):
                self.assertFalse(same_output(printed, '1 2\n3'))


class JudgeTests(SimpleTestCase):
    def judged(self, right, *endings, seconds=2):
        """The first `right` tests are solved, the next ones end as described."""
        answer = result(SUM, right)
        for case, ending in zip(answer['cases'][right:], endings):
            case |= ending
        return judge(SUM, answer, seconds)

    def test_every_test_earns_its_share_of_the_point(self):
        self.assertEqual(len(SUM.tests), 8)
        for right, points in ((0, 0), (2, .25), (8, 1)):
            fields = self.judged(right)
            self.assertEqual((fields['passed'], fields['total'], fields['points']), (right, 8, points))
        self.assertEqual((fields['verdict'], fields['time_ms'], fields['memory_kb']), (Verdict.ACCEPTED, 10, None))

    def test_the_most_severe_ending_names_the_submission(self):
        endings = {
            'timeout': Verdict.TIME_LIMIT, 'memory_limit': Verdict.MEMORY_LIMIT,
            'runtime_error': Verdict.RUNTIME_ERROR, 'output_limit': Verdict.OUTPUT_LIMIT, 'ok': Verdict.WRONG_ANSWER,
        }
        for status, verdict in endings.items():
            with self.subTest(status=status):
                self.assertEqual(self.judged(6, {}, {'status': status})['verdict'], verdict)
        fields = self.judged(5, {'status': 'timeout'}, {'status': 'runtime_error'}, {'status': 'skipped'})
        self.assertEqual(fields['verdict'], Verdict.RUNTIME_ERROR)
        self.assertEqual([case['verdict'] for case in fields['cases']], ['AC'] * 5 + ['TLE', 'RTE', 'SC'])

    def test_a_right_answer_after_the_time_limit_is_too_late(self):
        expected = SUM.tests[7][1]
        for time, verdict in ((2000, Verdict.ACCEPTED), (2001, Verdict.TIME_LIMIT)):
            fields = self.judged(7, {'output': expected, 'time': time, 'memory': 512})
            self.assertEqual((fields['verdict'], fields['time_ms'], fields['memory_kb']), (verdict, time, 512))

    def test_hidden_tests_only_tell_the_error(self):
        failure = {'status': 'runtime_error', 'output': 'secret', 'log': 'secret', 'error': 'secret 5\nZeroDivisionError'}
        cases = self.judged(1, failure, failure)['cases']
        self.assertEqual(
            cases[1], {'verdict': 'RTE', 'time': 10, 'memory': None} | {key: failure[key] for key in ('output', 'log', 'error')},
        )
        self.assertEqual(cases[2], {'verdict': 'RTE', 'time': 10, 'memory': None, 'error': 'ZeroDivisionError'})
        self.assertEqual(cases[0], {'verdict': 'AC', 'time': 10, 'memory': None})

    def test_a_program_that_cannot_be_compiled_ran_no_test(self):
        self.assertEqual(judge(SUM, {'errors': 'line 1: ...'}, 2), {
            'verdict': Verdict.COMPILE_ERROR, 'total': 8, 'message': 'line 1: ...',
        })


class StatisticsTests(TestCase):
    def test_a_learner_counts_once_and_unjudged_submissions_do_not(self):
        for learner, right in (('a', 0), ('a', 99), ('a', 99), ('b', 3)):
            add_submission(learner, 'io02', right)
        add_submission('c', 'io02', verdict=Verdict.INTERNAL_ERROR)
        add_submission('a', 'io03')

        stats = acceptance_stats()

        self.assertEqual(stats['io02'], {'problem': 'io02', 'attempts': 4, 'accepted': 2, 'solvers': 1, 'rate': 50})
        self.assertEqual(set(stats), {'io02', 'io03'})
        self.assertEqual(set(acceptance_stats(problem='io03')), {'io03'})

    def test_the_best_submission_of_a_learner_counts(self):
        add_submission('a', 'io02', 6)
        last = add_submission('a', 'io02', 2)
        add_submission('b', 'io03')

        self.assertEqual(
            best_results('a'), {'io02': {'problem': 'io02', 'points': .75, 'count': 2, 'last': last.pk, 'solved': False}},
        )
        add_submission('a', 'io02')
        add_submission('a', 'io02', 0)
        self.assertEqual([best_results('a')['io02'][key] for key in ('points', 'solved')], [1, True])
        self.assertEqual(best_results(None), {})


class NextOrderTests(SimpleTestCase):
    def test_a_second_click_turns_the_order_round(self):
        self.assertEqual([next_order('name', order) for order in ('', 'name', '-name')], ['name', '-name', 'name'])
        self.assertEqual([next_order('rate', order) for order in ('', '-rate', 'rate')], ['-rate', 'rate', '-rate'])
