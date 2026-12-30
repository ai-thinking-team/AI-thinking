import json
from unittest.mock import patch

from django.conf import settings
from django.test import TestCase
from django.urls import reverse
from django.utils import translation

from apps.ai_engine.exceptions import AIServiceUnavailable

from . import coach, problems
from .demo import add_submission
from .models import CoachMessage, Explanation, Submission
from .statement import markup, written_in

SUM = problems.find('io02')
HINT, IDEA = SUM.texts['en']['hint'], SUM.texts['en']['idea']


class CoachTestCase(TestCase):
    coach_url = reverse('coding_quiz:coach', args=['io02'])
    explain_url = reverse('coding_quiz:explain', args=['io02'])

    def setUp(self):
        # Starts the browser session that owns the submissions.
        self.client.session.save()
        self.learner = self.client.session.session_key
        self.addCleanup(translation.activate, settings.LANGUAGE_CODE)

    def speak(self, language):
        self.client.cookies[settings.LANGUAGE_COOKIE_NAME] = language

    def add(self, right=0, source='print(1)', **fields):
        return add_submission(self.learner, 'io02', right, source=source, **fields)

    def ask(self, answer=None, **data):
        """The page after asking for help. `answer` is what the AI says; without it there is no AI."""
        effect = answer if isinstance(answer, list) else [answer or AIServiceUnavailable('off')]
        with patch.object(coach, 'generate_ai_response', side_effect=effect) as self.ai:
            return self.client.post(self.coach_url, data)

    def explain(self, *answers, text='It adds both numbers.'):
        with patch.object(coach, 'generate_ai_response', side_effect=answers or [AIServiceUnavailable('off')]) as self.ai:
            return self.client.post(self.explain_url, {'text': text})

    def sent(self):
        """What the AI was told besides its instructions."""
        return json.loads(self.ai.call_args.kwargs['user_prompt'])

    def steps(self):
        return list(CoachMessage.objects.values_list('step', flat=True))


class StepTests(CoachTestCase):
    def test_every_further_step_needs_a_changed_program(self):
        self.add()
        self.assertContains(self.ask(), 'Follow your program by hand')
        # Asking again, or submitting the same program again, brings nothing new.
        self.ask()
        self.add(source='  print(1)\n')
        self.assertContains(self.ask(), 'It opens after you change your program')
        self.assertEqual(self.steps(), [1])

        for number, shown in ((2, '<code>35</code>'), (3, IDEA), (4, SUM.solution.splitlines()[-1])):
            self.assertNotContains(self.client.get(reverse('coding_quiz:exercise', args=['io02'])), shown)
            self.add(source=f'print({number})')
            self.assertContains(self.ask(), shown)
        self.assertEqual(self.steps(), [1, 2, 3, 4])
        self.add(source='print(5)')
        self.ask()
        self.assertEqual(self.steps(), [1, 2, 3, 4])

    def test_help_is_only_for_judged_submissions_that_are_not_right_yet(self):
        self.ask()
        self.add(99)
        self.ask()
        self.add(verdict=Submission.Verdict.INTERNAL_ERROR)
        self.ask()
        self.assertEqual(self.steps(), [])

    def test_the_prepared_question_fits_the_result(self):
        for fields, question in (
            ({'verdict': 'CE', 'message': 'main.py:1: SyntaxError'}, 'Read the first message of the compiler'),
            ({'verdict': 'TLE'}, 'How many steps'), ({'verdict': 'RTE'}, 'Which line can fail'),
            ({'verdict': 'MLE'}, 'Which values'), ({'verdict': 'OLE'}, 'Which loop prints'),
            ({'right': 5}, 'right for the examples'), ({'right': 1}, 'Follow your program by hand'),
        ):
            with self.subTest(question=question):
                Submission.objects.all().delete()
                self.add(**fields)
                self.assertContains(self.ask(), question)

    def test_others_do_not_see_it(self):
        self.add()
        self.ask()
        other = self.client_class()
        self.assertNotContains(other.get(reverse('coding_quiz:exercise', args=['io02'])), 'Follow your program by hand')


class AITests(CoachTestCase):
    def test_the_program_is_never_sent(self):
        self.add(1, source='print("my program")')
        response = self.ask({'message': 'Which value does the second line print?'}, note='It prints a text.')

        self.assertContains(response, 'Which value does the second line print?')
        self.assertTrue(CoachMessage.objects.get().from_ai)
        self.assertNotIn('my program', str(self.ai.call_args))
        sent = self.sent()
        self.assertEqual((sent['verdict'], sent['tests_passed']), ('WRONG_ANSWER', '1 of 8'))
        self.assertEqual(sent['failed_example'], {'input': '-4 1', 'expected': '-3', 'printed': '?'})
        self.assertEqual(sent['learner_describes_the_program'], 'It prints a text.')

    def test_hidden_tests_are_not_given_away(self):
        self.add(4, verdict='RTE')
        self.ask({'message': 'Which numbers are allowed?'})
        self.assertNotIn('failed_example', self.sent())
        self.assertNotIn(SUM.tests[4][0], self.ai.call_args.kwargs['user_prompt'])

    def test_only_the_first_line_of_a_compiler_is_sent(self):
        self.add(verdict='CE', cases=[], message='main.cpp:1:5: error: x\n    1 | my program\n')
        self.ask({'message': 'What is missing in line 1?'})
        self.assertEqual(self.sent()['compiler'], 'main.cpp:1:5: error: x')

    def test_the_hint_never_says_more_than_the_prepared_one(self):
        self.add()
        self.ask()
        self.add(source='print(2)')
        self.assertContains(self.ask({'message': 'Text or number: check it with one value.'}), 'check it with one value')
        self.assertEqual(self.sent()['prepared_hint'], HINT)
        # The idea and the solution need no AI.
        for number in (3, 4):
            self.add(source=f'print({number})')
            self.ask({'message': 'unused'})
            self.ai.assert_not_called()

    def test_an_unusable_question_is_asked_for_once_more_and_then_replaced(self):
        unusable = (
            {'message': 'Add the numbers.'}, {'message': '```print(a + b)```?'}, {'message': 'x' * 700 + '?'},
            {'message': ' '}, {'message': None}, {}, ['?'],
        )
        for answer in unusable:
            with self.subTest(answer=str(answer)[:40]):
                Submission.objects.all().delete()
                self.add()
                self.assertContains(self.ask([answer, answer]), 'Follow your program by hand')
                self.assertEqual(self.ai.call_count, 2)
                self.assertFalse(CoachMessage.objects.get().from_ai)
        Submission.objects.all().delete()
        self.add()
        self.speak('ja')
        self.assertContains(self.ask([{}, {'message': '何を出力しますか？'}]), '何を出力しますか？')

    def test_the_coach_speaks_the_language_of_the_site(self):
        self.speak('ja')
        self.add()
        self.ask({'message': '何を出力しますか？'})
        self.assertIn('Japanese', self.ai.call_args.kwargs['system_prompt'])
        self.assertEqual(self.sent()['exercise']['title'], SUM.texts['ja']['title'])
        self.add(source='print(2)')
        self.assertContains(self.ask(), SUM.texts['ja']['hint'].split('`')[0])

    def test_help_from_before_a_change_of_language_is_shown_in_the_new_one(self):
        self.add()
        self.ask({'message': 'What does `a` hold?'})
        self.add(source='print(2)')
        self.ask()
        page_url = reverse('coding_quiz:exercise', args=['io02'])
        self.assertContains(self.client.get(page_url), 'What does <code>a</code> hold?')
        self.speak('vi')
        page = self.client.get(page_url)
        self.assertNotContains(page, 'hold?')
        self.assertContains(page, 'chạy tay chương trình')
        self.assertContains(page, markup(SUM.texts['vi']['hint']))
        self.assertNotContains(page, '<small>AI</small>', html=True)

    def test_the_language_of_a_sentence_is_told_by_its_letters(self):
        for text, language in (
            ('What does `a` hold after a café visit?', 'en'), ('', 'en'), ('Biến `a` giữ gì?', 'vi'),
            ('Bie\u0302\u0301n a', 'vi'), ('`a` は何ですか？', 'ja'),
        ):
            with self.subTest(text=text):
                self.assertEqual(written_in(text), language)

    def test_what_the_ai_says_is_shown_as_text(self):
        self.add()
        self.assertContains(self.ask({'message': 'Is `a` <b>text</b>?'}), 'Is <code>a</code> &lt;b&gt;text&lt;/b&gt;?')


class ExplanationTests(CoachTestCase):
    def test_a_clear_explanation_is_confirmed(self):
        self.add(99)
        response = self.explain({'understood': True, 'feedback': 'You name both steps.', 'question': ''})

        self.assertContains(response, '✓ You name both steps.')
        self.assertContains(response, 'It adds both numbers.')
        self.assertNotContains(response, 'Check my explanation')
        self.assertEqual(self.sent()['reference_idea'], IDEA)

    def test_a_gap_becomes_a_question_and_a_new_try(self):
        self.add(99)
        response = self.explain({'understood': False, 'feedback': 'Adding is right.', 'question': 'What does reading give you?'})

        self.assertContains(response, 'Adding is right. What does reading give you?')
        self.assertContains(response, 'Check my explanation')
        self.explain({'understood': True, 'feedback': 'Now it is complete.', 'question': ''})
        self.assertEqual(Explanation.objects.count(), 2)

    def test_without_ai_the_learner_compares_it_with_the_idea(self):
        self.add(99)
        for answers in ((), ({'feedback': 'x', 'question': ''}, {'understood': 'yes', 'feedback': 'x', 'question': ''})):
            with self.subTest(answers=answers):
                response = self.explain(*answers)
                self.assertContains(response, 'compare your explanation with the idea')
                self.assertContains(response, IDEA)
                self.assertIsNone(Explanation.objects.last().understood)

    def test_feedback_in_another_language_gives_way_to_the_idea(self):
        self.add(99)
        page_url = reverse('coding_quiz:exercise', args=['io02'])
        for understood, said in ((False, 'Vẫn còn thiếu'), (True, '✓ Lời giải thích của bạn')):
            with self.subTest(understood=understood):
                self.speak('en')
                question = '' if understood else 'Why?'
                self.assertContains(self.explain(
                    {'understood': understood, 'feedback': 'You add them.', 'question': question}, text='`a` + b',
                ), 'You add them.')
                self.speak('vi')
                page = self.client.get(page_url)
                self.assertNotContains(page, 'You add them.')
                self.assertContains(page, said)
                self.assertContains(page, '<blockquote><code>a</code> + b</blockquote>', html=True)

    def test_only_a_solved_exercise_is_explained(self):
        self.add(3)
        self.explain()
        self.assertFalse(Explanation.objects.exists())
        self.add(99)
        self.assertEqual(self.client.post(self.explain_url, {'text': ' '}).status_code, 400)

    def test_a_solved_exercise_shows_the_solution_and_the_next_one(self):
        self.add(99)
        page = self.client.get(reverse('coding_quiz:exercise', args=['io02']))
        self.assertContains(page, IDEA)
        self.assertContains(page, SUM.solution.splitlines()[-1])
        self.assertContains(page, reverse('coding_quiz:exercise', args=['io03']))
