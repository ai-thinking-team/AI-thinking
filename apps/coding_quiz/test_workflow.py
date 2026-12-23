"""The three-step exercise flow: write code, fix it with the coach, explain it."""
import json
import os
from copy import deepcopy
from unittest import skipUnless
from unittest.mock import Mock

from django.core.exceptions import PermissionDenied, ValidationError
from django.test import SimpleTestCase, TestCase, override_settings
from django.urls import reverse

from apps.code_runner.browser import BrowserExecutionGateway, browser_cases
from apps.code_runner.runner import ExecutionResult, ExecutionStatus
from apps.code_runner.test_service import build_python_request
from apps.learning_core.models import (
    CoachInteraction,
    ConceptMastery,
    HintUsage,
    LearnerAttempt,
    LearningActivity,
    LearningSession,
    MisconceptionRecord,
    TeachBackAttempt,
)
from apps.learning_core.services import transition_session
from apps.learning_core.state_machine import InvalidWorkflowTransition, WorkflowState

from .models import CodingExercise
from .services import (
    ensure_demo_exercise,
    get_demo_session,
    open_session,
    request_curated_hint,
    submit_code,
    submit_teach_back,
    submit_transfer_check,
)

TEST_IDS = ('double-public', 'empty-list', 'negative-values')
WRONG = 'def double_numbers(numbers):\n    return numbers'
RIGHT = 'def double_numbers(numbers):\n    return [number * 2 for number in numbers]'
CLEAR = 'The loop takes each value, doubles it and collects it in a new list.'


def browser_results(*values):
    """What the page posts after running the three double-numbers tests."""
    return json.dumps({
        test_id: {'kind': 'ok', 'value': value} for test_id, value in zip(TEST_IDS, values)
    })


PASSED = browser_results([2, 6], [], [-4, 0, 10])
MISMATCH = browser_results([1, 3], [], [-2, 0, 5])


class BrowserGradingTests(SimpleTestCase):
    def grade(self, results):
        request = build_python_request(source_code=RIGHT, test_case_ids=TEST_IDS)
        return BrowserExecutionGateway(results).run(request)

    def test_hidden_expectations_never_reach_the_page(self):
        cases = {case['id']: case for case in browser_cases(TEST_IDS)}
        self.assertEqual(cases['double-public']['expected'], [2, 6])
        self.assertNotIn('expected', cases['empty-list'])
        self.assertNotIn('expected', cases['negative-values'])

    def test_values_are_judged_by_the_server(self):
        self.assertEqual(self.grade(PASSED).status, ExecutionStatus.PASSED)
        mismatch = self.grade(MISMATCH)
        self.assertEqual(mismatch.status, ExecutionStatus.OUTPUT_MISMATCH)
        self.assertEqual(mismatch.tests[0]['expected'], [2, 6])
        hidden = self.grade(browser_results([2, 6], None, [-4, 0, 10]))
        self.assertEqual(hidden.status, ExecutionStatus.LOGIC_ERROR)
        self.assertNotIn('expected', hidden.tests[-1])

    def test_errors_from_the_learners_code_are_reported(self):
        for outcome, status in (
            ({'kind': 'syntax_error', 'message': 'line 1: expected \':\''}, ExecutionStatus.SYNTAX_ERROR),
            ({'kind': 'runtime_error', 'error_type': 'KeyError', 'message': 'x'}, ExecutionStatus.RUNTIME_ERROR),
            ({'kind': 'missing_function'}, ExecutionStatus.LOGIC_ERROR),
            ({'kind': 'timeout'}, ExecutionStatus.TIMEOUT),
        ):
            with self.subTest(outcome=outcome['kind']):
                self.assertEqual(self.grade(json.dumps({TEST_IDS[0]: outcome})).status, status)

    def test_unusable_results_mean_not_checked_rather_than_wrong(self):
        for raw in ('', None, 'nope', '[]', '{"double-public": 1}', '{}', browser_results([2, 6]),
                    '[' * 100_000, '{"double-public": {"kind": "ok", "value": ' + '9' * 5000 + '}}'):
            with self.subTest(raw=str(raw)[:30]):
                self.assertEqual(self.grade(raw).status, ExecutionStatus.NOT_EXECUTED)


@override_settings(AI_PROVIDER_CLASS='')
class ExerciseFlowTests(TestCase):
    def setUp(self):
        self.url = reverse('coding_quiz:exercise')

    def post(self, action, **data):
        return self.client.post(self.url, {'action': action, **data}, follow=True)

    def submit(self, code=WRONG, results=MISMATCH, action='submit'):
        return self.post(action, source_code=code, browser_results=results)

    def state(self):
        return LearningSession.objects.get().current_state

    def test_opening_an_exercise_goes_straight_to_the_code_editor(self):
        page = self.client.get(self.url)
        self.assertEqual(page.context['stage'], 'code')
        self.assertEqual(
            [str(step['label']) for step in page.context['progress_steps']],
            ['Write code', 'Fix it with the AI coach', 'Explain it'],
        )
        problem, work = page.content.decode().split('class="ide-splitter"')
        self.assertIn('should return [2, 6]', problem)
        self.assertNotIn('name="source_code"', problem)
        self.assertIn('name="source_code"', work)
        self.assertIn('class="skip-link"', problem)

    def test_correct_code_skips_the_fixing_step_and_an_explanation_finishes(self):
        page = self.submit(RIGHT, PASSED)
        self.assertEqual(page.context['stage'], 'explain')
        self.assertFalse(CoachInteraction.objects.exists())

        page = self.post('explain', explanation=CLEAR)
        self.assertEqual(page.context['stage'], 'done')
        self.assertContains(page, 'Take the challenge')
        self.assertEqual(self.client.get(reverse('coding_quiz:home'), {'status': 'completed'}).context['rows'][0]['exercise'].slug, 'double-numbers')

    def test_wrong_code_opens_the_coach_without_an_extra_form(self):
        page = self.submit()
        self.assertEqual(page.context['stage'], 'fix')
        self.assertContains(page, 'Inside the loop, which single value should be doubled')
        self.assertContains(page, '[2, 6]')
        self.assertEqual(page.context['code_form'].initial['source_code'], WRONG)
        self.assertEqual(self.submit(RIGHT, PASSED).context['stage'], 'explain')
        self.assertEqual(list(LearnerAttempt.objects.order_by('pk').values_list('revision_number', 'answer')), [(0, WRONG), (1, RIGHT)])

    def test_code_that_could_not_run_is_saved_without_being_called_wrong(self):
        page = self.submit(RIGHT, '')
        self.assertEqual(page.context['stage'], 'code')
        self.assertContains(page, 'was not checked')
        self.assertFalse(CoachInteraction.objects.exists())
        self.assertEqual(self.submit(RIGHT, PASSED).context['stage'], 'explain')

    def test_browser_results_are_ignored_when_an_isolated_runner_is_configured(self):
        gateway = 'apps.coding_quiz.tests.RunnerErrorCodeExecutionGateway'
        with override_settings(CODE_RUNNER_GATEWAY_CLASS=gateway):
            page = self.submit(RIGHT, PASSED)
            self.assertEqual(page.context['stage'], 'code')
            self.assertFalse(page.context['run_config']['gradeInBrowser'])
            self.assertTrue(all(case['public'] for case in page.context['run_config']['cases']))

    def test_empty_code_shows_an_inline_error(self):
        page = self.submit('', '')
        self.assertContains(page, 'This field is required.')
        self.assertContains(page, 'data-error-summary')
        self.assertFalse(LearnerAttempt.objects.exists())

    def test_each_hint_needs_a_new_and_different_try(self):
        self.submit()
        self.post('hint')
        self.assertContains(self.post('hint'), 'Try the last hint and submit again')
        self.submit()
        self.assertContains(self.post('hint'), 'Change your code before asking')
        self.submit(WRONG + '  # changed')
        self.post('hint')
        self.assertEqual(list(HintUsage.objects.order_by('pk').values_list('level', flat=True)), [1, 2])

    def test_after_the_solution_the_editor_starts_over(self):
        self.submit()
        for number in range(5):
            page = self.post('hint')
            self.assertEqual(bool(page.context['solution']), number == 4)
            if number < 4:
                self.submit(f'{WRONG}  # {number}')
        self.assertContains(page, 'result.append(number * 2)')
        self.assertEqual(
            page.context['code_form'].initial['source_code'],
            CodingExercise.objects.get(slug='double-numbers').starter_code,
        )
        self.assertEqual(self.submit(RIGHT, PASSED).context['stage'], 'explain')

    def test_unclear_explanation_gets_one_question_then_a_model_answer(self):
        self.submit(RIGHT, PASSED)
        page = self.post('explain', explanation='because')
        self.assertEqual(page.context['stage'], 'explain')
        self.assertTrue(page.context['teach_back'].follow_up_question)
        self.assertContains(page, 'because</textarea>')

        page = self.post('explain', explanation='it works')
        self.assertEqual(page.context['stage'], 'done')
        self.assertContains(page, 'Compare your explanation with this one')
        self.assertEqual(TeachBackAttempt.objects.latest('pk').evaluation, 'ASSISTED_COMPLETION')

    def test_challenge_is_optional_unaided_and_leads_to_mastery(self):
        self.submit(RIGHT, PASSED)
        self.post('explain', explanation=CLEAR)
        page = self.client.get(self.url, {'challenge': 1})
        self.assertEqual(page.context['stage'], 'challenge')
        self.assertNotContains(page, 'id="coach"')
        self.assertContains(self.post('hint'), 'Hints are available only during guided revision')

        code = 'def word_lengths(words):\n    return [len(word) for word in words]'
        page = self.submit(code, '', action='challenge')
        self.assertEqual(page.context['stage'], 'challenge')
        self.assertContains(page, 'could not be checked')

        results = json.dumps({
            case['id']: {'kind': 'ok', 'value': [len(word) for word in case['args'][0]]}
            for case in page.context['run_config']['cases']
        })
        page = self.submit(code, results, action='challenge')
        self.assertEqual(self.state(), WorkflowState.MASTERED)
        self.assertContains(page, 'Challenge passed')

    def test_steps_cannot_be_skipped(self):
        self.client.get(self.url)
        self.assertContains(self.post('explain', explanation=CLEAR), 'not available at this step')
        self.assertContains(self.submit(RIGHT, PASSED, action='challenge'), 'not available at this step')
        self.assertContains(self.post('hint'), 'only during guided revision')
        self.assertEqual(self.state(), WorkflowState.FIRST_ATTEMPT)

    def test_accepted_code_cannot_be_submitted_again(self):
        self.submit(RIGHT, PASSED)
        self.assertContains(self.submit(RIGHT, PASSED), 'already accepted')
        self.assertEqual(LearnerAttempt.objects.count(), 1)

    def test_sessions_from_the_older_seven_step_flow_can_continue(self):
        self.client.get(self.url)
        session = LearningSession.objects.get()
        LearnerAttempt.objects.create(
            learning_session=session, activity=session.activity, answer=WRONG,
            reasoning='Saved earlier.', confidence=2, evaluation={'status': 'FAILED', 'message': ''},
        )
        for old_state, stage in (
            (WorkflowState.DIAGNOSTIC_QUIZ, 'code'),
            (WorkflowState.RESPONSE_EVALUATION, 'fix'),
            (WorkflowState.DIAGNOSIS, 'fix'),
        ):
            with self.subTest(state=old_state):
                LearningSession.objects.update(current_state=old_state)
                self.assertEqual(self.client.get(self.url).context['stage'], stage)

    def test_invalid_exercise_configuration_stops_before_saving_or_calling_ai(self):
        self.client.get(self.url)
        exercise = CodingExercise.objects.select_related('activity').get(slug='double-numbers')
        rubric = deepcopy(exercise.activity.rubric)
        rubric['allowed_misconception_codes'] = []
        LearningActivity.objects.filter(pk=exercise.activity_id).update(rubric=rubric)
        self.assertContains(self.submit(), 'curated configuration is invalid')
        self.assertFalse(LearnerAttempt.objects.exists())
        self.assertFalse(CoachInteraction.objects.exists())


@override_settings(AI_PROVIDER_CLASS='')
class ExerciseServiceTests(TestCase):
    def setUp(self):
        self.exercise = ensure_demo_exercise()
        self.session, _ = get_demo_session(browser_session_key='service-browser', exercise=self.exercise)
        open_session(self.session)
        self.gateway = Mock()
        self.gateway.run.return_value = ExecutionResult(ExecutionStatus.PASSED, 'Passed')

    def submit(self, code=RIGHT, **kwargs):
        return submit_code(
            learning_session=self.session, exercise=self.exercise, source_code=code,
            reasoning='A private note.', **{'gateway': self.gateway, **kwargs},
        )

    def explain(self, text=CLEAR, provider=None):
        return submit_teach_back(learning_session=self.session, explanation=text, ai_provider=provider)

    def challenge(self, reasoning=''):
        return submit_transfer_check(
            learning_session=self.session, exercise=self.exercise,
            source_code='def word_lengths(words):\n    return [len(word) for word in words]',
            reasoning=reasoning, gateway=self.gateway,
        )

    def test_the_gateway_gets_the_exercises_own_tests(self):
        self.submit()
        self.assertEqual(self.gateway.run.call_args.args[0].test_case_ids, TEST_IDS)
        self.explain()
        transfer, _ = self.challenge()
        self.assertEqual(self.gateway.run.call_args.args[0].test_case_ids, ('empty-words', 'mixed-word-lengths'))
        self.assertEqual(transfer.activity.activity_type, 'coding_transfer')

    @override_settings(CODE_RUNNER_URL='', CODE_RUNNER_GATEWAY_CLASS='')
    def test_default_gateway_never_executes_code(self):
        attempt, result = self.submit(gateway=None)
        self.assertEqual(result.status, ExecutionStatus.NOT_EXECUTED)
        self.assertEqual(attempt.evaluation['status'], 'NOT_EXECUTED')

    def test_coach_receives_only_privacy_minimized_signals(self):
        self.gateway.run.return_value = ExecutionResult(ExecutionStatus.FAILED, 'Wrong')
        provider = Mock()
        provider.generate.return_value = {
            'possible_misconception': 'loop-value-misuse', 'diagnostic_confidence': 0.8,
            'response_type': 'guiding_question', 'hint_level': 1, 'should_reveal_solution': False,
            'message': 'What does the loop variable hold on the first pass?',
        }
        self.submit(WRONG, ai_provider=provider)
        prompt = provider.generate.call_args.kwargs['user_prompt']
        self.assertNotIn('def double_numbers', prompt)
        self.assertNotIn('A private note', prompt)
        self.assertEqual(CoachInteraction.objects.get().source, CoachInteraction.Source.AI)

    def test_unsafe_ai_question_is_replaced_by_the_curated_one(self):
        self.gateway.run.return_value = ExecutionResult(ExecutionStatus.FAILED, 'Wrong')
        provider = Mock()
        provider.generate.return_value = {'message': 'The complete solution is forbidden', 'mastery': 'MASTERED'}
        self.submit(WRONG, ai_provider=provider)
        question = CoachInteraction.objects.get()
        self.assertEqual(question.source, CoachInteraction.Source.CURATED_FALLBACK)
        self.assertIn('which single value', question.response['message'])

    def test_ai_judges_the_explanation_by_meaning(self):
        self.submit()
        provider = Mock()
        provider.generate.return_value = {
            'field_evaluations': [
                {'field': 'correction', 'understood': True, 'feedback': ''},
                {'field': 'concept', 'understood': False, 'feedback': 'Name the idea.'},
            ],
            'misconception_code': 'none', 'follow_up_question': 'What is the idea called?',
        }
        result = self.explain('Mỗi lượt lấy ra một phần tử rồi nhân lên.', provider)
        self.assertEqual(result.evaluation, 'CLEAR_UNDERSTANDING')
        self.assertEqual(result.rubric_evidence['evaluation_source'], 'AI')
        prompt = provider.generate.call_args.kwargs['user_prompt']
        self.assertNotIn('def double_numbers', prompt)
        self.assertNotIn('service-browser', prompt)

    def test_every_exercise_accepts_an_explanation_with_its_own_ideas(self):
        for slug, text in (
            ('lookup-dictionary-grade', 'The name is a dictionary key and get returns its value or the fallback.'),
            ('safe-divide-function', 'I check zero and return zero, otherwise divide the parameters.'),
            ('first-list-item', 'An empty list has no index zero, so I check empty and return items[0] otherwise.'),
        ):
            with self.subTest(slug=slug):
                self.exercise = CodingExercise.objects.get(slug=slug)
                self.session, _ = get_demo_session(browser_session_key=slug, exercise=self.exercise)
                open_session(self.session)
                self.submit()
                self.assertEqual(self.explain(text).evaluation, 'CLEAR_UNDERSTANDING')

    def confirm_misconception(self):
        self.submit()
        first = self.explain('I double the whole list after the loop.')
        self.assertEqual(first.evaluation, 'MISCONCEPTION_REMAINS')
        self.explain()

    def test_challenge_resolves_a_confirmed_misconception(self):
        self.confirm_misconception()
        self.challenge()
        latest = self.session.misconceptions.order_by('-pk').first()
        self.assertEqual(latest.status, MisconceptionRecord.Status.RESOLVED)
        self.assertEqual(self.session.mastery_records.get().status, ConceptMastery.Status.MASTERED)

    def test_repeating_the_misconception_blocks_mastery_even_when_tests_pass(self):
        self.confirm_misconception()
        self.challenge(reasoning='I handled the whole list at once.')
        repeated = self.session.misconceptions.get(status=MisconceptionRecord.Status.REPEATED)
        mastery = self.session.mastery_records.get()
        self.assertEqual(mastery.status, ConceptMastery.Status.NEEDS_REVIEW)
        self.assertEqual(
            mastery.recommendation, self.exercise.activity.rubric['mastery_recommendations'][repeated.code],
        )

    def test_a_model_answer_blocks_mastery(self):
        self.submit()
        self.explain('because')
        self.explain('it works')
        self.challenge()
        self.assertEqual(self.session.mastery_records.get().status, ConceptMastery.Status.NEEDS_REVIEW)

    def test_mastery_needs_a_stored_decision(self):
        self.submit()
        self.explain()
        with self.assertRaisesMessage(InvalidWorkflowTransition, 'stored mastery decision'):
            transition_session(self.session, WorkflowState.MASTERED)

    def test_explanation_needs_code_that_really_passed(self):
        self.gateway.run.return_value = ExecutionResult(ExecutionStatus.FAILED, 'Wrong')
        self.submit(WRONG)
        transition_session(self.session, WorkflowState.TEACH_BACK)
        with self.assertRaisesMessage(ValidationError, 'verified as PASSED'):
            self.explain()

    def test_no_hints_during_the_challenge(self):
        self.submit()
        self.explain()
        with self.assertRaises(PermissionDenied):
            request_curated_hint(learning_session=self.session)


@skipUnless(
    os.environ.get('RUN_LIVE_CODING_INTEGRATION') == '1',
    'Set RUN_LIVE_CODING_INTEGRATION=1 to call the real runner and AI provider.',
)
@override_settings(CODE_RUNNER_AUTOSTART=False)
class LiveCodingIntegrationTests(TestCase):
    def test_dictionary_exercise_with_the_real_runner_and_provider(self):
        url = reverse('coding_quiz:exercise_detail', args=('lookup-dictionary-grade',))
        self.client.post(url, {
            'action': 'submit',
            'source_code': 'def lookup_grade(grades, student_name):\n    return grades.get(student_name, 0)',
        })
        self.client.post(url, {
            'action': 'explain',
            'explanation': 'Tên học sinh là khóa để tìm điểm; nếu không có tên thì trả về 0.',
        })
        self.assertEqual(TeachBackAttempt.objects.get().evaluation, 'CLEAR_UNDERSTANDING')
        self.client.post(url, {
            'action': 'challenge',
            'source_code': 'def lookup_price(prices, product):\n    return prices.get(product, -1)',
        })
        self.assertEqual(ConceptMastery.objects.get().status, ConceptMastery.Status.MASTERED)
