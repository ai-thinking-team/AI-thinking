from copy import deepcopy
from io import StringIO

from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.db import IntegrityError, transaction
from django.test import Client, SimpleTestCase, TestCase, override_settings
from django.urls import reverse

from apps.ai_engine.client import ai_provider_status
from apps.code_runner.runner import ExecutionResult, ExecutionStatus
from apps.learning_core.models import (
    ConceptMastery,
    LearnerAttempt,
    LearningActivity,
    LearningSession,
    Topic,
)
from apps.learning_core.state_machine import WorkflowState

from .catalog import CODING_CATALOG
from .catalog_validation import validate_catalog
from .misconception_rules import (
    diagnosis_confirms_misconception,
    transfer_repeats_misconception,
)
from .models import CodingExercise
from .services import execution_status_feedback
from .statement import problem_statement
from .teach_back_rubric import LOOP_VALUES_TEACH_BACK_RUBRIC, evaluate_teach_back


class PassingCodeExecutionGateway:
    def run(self, request):
        return ExecutionResult(
            status=ExecutionStatus.PASSED,
            message='Passed by the isolated test gateway.',
            tests=({'name': 'curated-tests', 'passed': True},),
        )


PASSING_GATEWAY = 'apps.coding_quiz.tests.PassingCodeExecutionGateway'


class RunnerErrorCodeExecutionGateway:
    def run(self, request):
        return ExecutionResult(
            status=ExecutionStatus.RUNNER_ERROR,
            message='Docker is unavailable for the shared runner.',
        )


class TeachBackRubricTests(SimpleTestCase):
    def test_execution_status_feedback_gives_a_safe_next_action_for_each_runner_state(self):
        expected = {
            ExecutionStatus.PASSED: 'Passed',
            ExecutionStatus.OUTPUT_MISMATCH: 'Output mismatch',
            ExecutionStatus.LOGIC_ERROR: 'Logic or boundary error',
            ExecutionStatus.SYNTAX_ERROR: 'Syntax error',
            ExecutionStatus.RUNTIME_ERROR: 'Runtime error',
            ExecutionStatus.TIMEOUT: 'Timed out',
            ExecutionStatus.RUNNER_ERROR: 'Runner error',
            ExecutionStatus.NOT_EXECUTED: 'Not executed',
        }
        for status, label in expected.items():
            with self.subTest(status=status):
                feedback = execution_status_feedback(status)
                self.assertEqual(feedback['label'], label)
                self.assertTrue(feedback['guidance'])

    def test_unknown_runner_status_fails_closed_in_the_learner_message(self):
        feedback = execution_status_feedback('UNRECOGNIZED')
        self.assertEqual(feedback['label'], 'Not evaluated')
        self.assertIn('unrecognized', feedback['guidance'])

    def test_ai_status_explains_safe_fallback_without_external_api(self):
        with override_settings(AI_PROVIDER_CLASS=''):
            status = ai_provider_status(assistance_enabled=True)
        self.assertEqual(status['mode'], 'CURATED_FALLBACK')
        self.assertIn('No external API is required', status['detail'])

    @override_settings(AI_PROVIDER_CLASS='apps.ai_engine.providers.gemini.GeminiProvider')
    def test_ai_status_distinguishes_configured_and_workflow_locked(self):
        status = ai_provider_status(assistance_enabled=False)
        self.assertEqual(status['mode'], 'CONFIGURED_LOCKED')
    def test_semantic_rubric_evidence_replaces_minimum_length(self):
        outcome = evaluate_teach_back({
            'original_issue': 'Wrong current value.',
            'failure_reason': 'Each item stayed unchanged.',
            'correction': 'Double each value.',
            'concept': 'A for loop handles one item.',
            'prevention': 'Trace the loop with small input.',
        }, LOOP_VALUES_TEACH_BACK_RUBRIC)

        self.assertEqual(outcome.result, 'CLEAR_UNDERSTANDING')

    def test_approximate_answer_passes_when_most_core_ideas_are_present(self):
        outcome = evaluate_teach_back({
            'failure_reason': 'Each number was not changed.',
            'correction': 'I double the current value and put it in the result.',
            'concept': 'The loop handles one value at a time.',
        }, LOOP_VALUES_TEACH_BACK_RUBRIC)

        self.assertEqual(outcome.result, 'CLEAR_UNDERSTANDING')
        self.assertEqual(outcome.rubric_evidence['grading_mode'], 'core_ideas_majority')

    def test_invalid_rubric_fails_closed_with_one_question(self):
        outcome = evaluate_teach_back({'concept': 'Anything'}, {'criteria': [{}]})

        self.assertEqual(outcome.result, 'PARTIAL_UNDERSTANDING')
        self.assertFalse(outcome.rubric_evidence['rubric_valid'])
        self.assertTrue(outcome.follow_up_question)

    def test_concept_specific_misconception_rules_accept_correct_transfer_evidence(self):
        cases = (
            ('dictionary-key-misuse', 'dictionary_keys', 'The name is a key and get returns its value or fallback.', 'def lookup_price(p, name): return p.get(name, -1)', ['key', 'lookup', 'value', 'fallback']),
            ('function-parameter-misuse', 'function_parameters_and_return', 'The denominator parameter can be zero, so return 0 or the division.', 'def safe_percentage(part, total): return 0 if total == 0 else part / total * 100', ['parameter', 'zero', 'return', 'divide']),
            ('list-index-misuse', 'list_indexing', 'The first/last item uses an index, and empty lists return None.', 'def last_item(items): return items[-1] if items else None', ['index', 'position', 'last', 'empty', 'return']),
        )
        for code, concept, answer, source, terms in cases:
            with self.subTest(code=code):
                self.assertFalse(diagnosis_confirms_misconception(
                    answer, misconception_code=code, concept=concept, action_terms=terms,
                ))
                self.assertFalse(transfer_repeats_misconception(
                    source_code=source, reasoning=answer,
                    misconception_code=code, action_terms=terms,
                ))

    def test_dictionary_fallback_accepts_a_vietnamese_semantic_answer(self):
        self.assertFalse(diagnosis_confirms_misconception(
            'Tên học sinh xác định điểm tương ứng; nếu không có tên thì dùng 0.',
            misconception_code='dictionary-key-misuse',
            concept='dictionary_keys',
            action_terms=('key', 'lookup', 'get', 'dictionary', 'value'),
        ))


@override_settings(AI_PROVIDER_CLASS='')
class CodingWorkflowBrowserTests(TestCase):
    url = None

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.url = reverse('coding_quiz:exercise')

    def submit(self, client=None, url=None):
        return (client or self.client).post(url or self.url, {
            'action': 'submit', 'source_code': 'def double_numbers(values):\n    return values',
        })


    def list_slugs(self, **params):
        response = self.client.get(reverse('coding_quiz:home'), params)
        return [row['exercise'].slug for row in response.context['rows']]

    def test_exercise_table_is_paginated_and_keeps_filters_in_page_links(self):
        first, second = self.list_slugs(), self.list_slugs(page=2)
        self.assertEqual(len(first), 30)
        self.assertFalse(set(first) & set(second))

        response = self.client.get(reverse('coding_quiz:home'), {'q': 'practice'})
        self.assertContains(response, 'href="?q=practice&amp;page=2"')

    def test_exercise_table_filters_by_text_group_and_type(self):
        self.assertIn('double-numbers', self.list_slugs(q='DOUBLE every'))
        self.assertEqual(self.list_slugs(q='no such exercise'), [])
        self.assertEqual(len(self.list_slugs(group='dsa-graphs')), 10)
        self.assertEqual(self.list_slugs(group='dsa-graphs', q='double every'), [])
        concept = CodingExercise.objects.get(slug='double-numbers').activity.concept
        self.assertIn('double-numbers', self.list_slugs(type=concept.slug))

    def test_random_opens_an_exercise_that_matches_the_filters(self):
        response = self.client.get(
            reverse('coding_quiz:home'), {'random': '1', 'q': 'Double every number'},
        )
        self.assertRedirects(response, reverse('coding_quiz:exercise_detail', args=('double-numbers',)))

    def test_status_tracks_this_browser_and_ignores_merely_opening_an_exercise(self):
        self.client.get(self.url)
        self.assertEqual(self.list_slugs(status='in_progress'), [])

        self.submit()
        self.assertEqual(self.list_slugs(status='in_progress'), ['double-numbers'])
        self.assertNotIn('double-numbers', self.list_slugs(status='not_started'))
        self.assertEqual(
            [row['status'] for row in Client().get(reverse('coding_quiz:home')).context['rows'][:1]],
            ['not_started'],
        )

    def test_acceptance_counts_only_submissions_that_were_judged(self):
        def stats():
            response = self.client.get(reverse('coding_quiz:home'), {'q': 'Double every number'})
            return response.context['rows'][0]['stats']

        self.submit()  # No runner in this test, so nothing is judged.
        self.assertIsNone(stats())

        other = Client()
        with override_settings(CODE_RUNNER_GATEWAY_CLASS=PASSING_GATEWAY):
            self.submit(client=other)
        self.assertEqual(stats(), {'attempts': 1, 'solvers': 1, 'rate': 100.0})


    def test_exercise_table_can_be_narrowed_to_one_topic(self):
        response = self.client.get(reverse('coding_quiz:home'))

        self.assertContains(response, 'Curated fallback ready')
        self.assertContains(response, 'Exercise list')
        self.assertContains(response, 'Python loops')
        self.assertContains(response, 'DSA: Graphs')
        self.assertContains(response, 'Double every number')
        self.assertContains(response, 'Look up a dictionary value')
        loops_url = reverse('coding_quiz:topic_exercises', args=('python-loops',))

        topic_page = self.client.get(loops_url)
        self.assertEqual(topic_page.status_code, 200)
        self.assertContains(topic_page, 'Double every number')
        self.assertContains(topic_page, 'Square every number')
        self.assertContains(topic_page, 'Increment every number')
        self.assertContains(topic_page, 'Triple every number')
        self.assertEqual(
            {row['exercise'].activity.concept.topic.slug for row in topic_page.context['rows']},
            {'python-loops'},
        )
        square_url = reverse('coding_quiz:exercise_detail', args=('square-numbers',))
        self.assertContains(topic_page, square_url)
        square_page = self.client.get(square_url)
        self.assertContains(square_page, 'numbers = [2, -3]')

    def test_unknown_coding_topic_returns_not_found(self):
        response = self.client.get(
            reverse('coding_quiz:topic_exercises', args=('unknown-topic',))
        )
        self.assertEqual(response.status_code, 404)

    def test_every_coding_topic_has_at_least_ten_active_exercises(self):
        topics = Topic.objects.filter(subject__slug='coding')

        self.assertEqual(topics.count(), 21)
        for topic in topics:
            with self.subTest(topic=topic.slug):
                self.assertGreaterEqual(
                    CodingExercise.objects.filter(
                        active=True,
                        activity__concept__topic=topic,
                    ).count(),
                    10,
                )

    def test_local_demo_check_can_skip_runner_for_offline_django_setup(self):
        output = StringIO()
        call_command('check_local_demo', '--skip-runner', stdout=output)
        self.assertIn('Django checks: OK', output.getvalue())
        self.assertIn('Runner check: skipped', output.getvalue())

    def test_each_new_concept_uses_its_specialized_rubric(self):
        expected = {
            'lookup-dictionary-grade': ('dictionary_keys', 'dictionary-key-misuse', 'dictionary-keys', 'dictionary price'),
            'safe-divide-function': ('function_parameters_and_return', 'function-parameter-misuse', 'function-parameters-and-return', 'safe percentage'),
            'first-list-item': ('list_indexing', 'list-index-misuse', 'list-indexing', 'last-item'),
        }
        for slug, (concept, misconception, concept_slug, recommendation_phrase) in expected.items():
            with self.subTest(slug=slug):
                exercise = CodingExercise.objects.select_related('activity__concept').get(slug=slug)
                rubric = exercise.activity.rubric
                self.assertEqual(rubric['concept'], concept)
                self.assertEqual(rubric['allowed_misconception_codes'], [misconception])
                self.assertIn(
                    recommendation_phrase,
                    rubric['mastery_recommendations'][misconception],
                )
                self.assertEqual(exercise.activity.concept.slug, concept_slug)

    def test_all_catalog_exercises_have_complete_revision_and_transfer_evidence_contract(self):
        self.assertEqual(len(CODING_CATALOG), 210)
        for entry in CODING_CATALOG:
            with self.subTest(slug=entry['slug']):
                self.assertTrue(entry['starter_code'])
                self.assertTrue(entry['transfer']['test_ids'])
                original_ids = set(entry['public_test_ids']) | set(entry['hidden_test_ids'])
                transfer_ids = set(entry['transfer']['test_ids'])
                self.assertTrue(original_ids)
                self.assertTrue(transfer_ids.isdisjoint(original_ids))
                rubric = entry['rubric']
                self.assertTrue(rubric['revision_solution'])
                self.assertTrue(rubric['teach_back_answer'])
                self.assertTrue(rubric['diagnosis']['question'])
                self.assertTrue(rubric['diagnosis']['answer'])
                self.assertTrue(rubric['teach_back']['criteria'])
                self.assertTrue(rubric['mastery_recommendations'])


    def test_same_browser_has_independent_active_session_per_exercise(self):
        double_url = reverse('coding_quiz:exercise_detail', args=('double-numbers',))
        square_url = reverse('coding_quiz:exercise_detail', args=('square-numbers',))
        self.submit(url=double_url)

        square_page = self.client.get(square_url)

        sessions = LearningSession.objects.filter(
            browser_session_key=self.client.session.session_key,
            ended_at__isnull=True,
        ).select_related('activity')
        self.assertEqual(sessions.count(), 2)
        self.assertEqual(
            set(sessions.values_list('activity__coding_exercise__slug', flat=True)),
            {'double-numbers', 'square-numbers'},
        )
        self.assertContains(square_page, 'Write code')
        self.assertContains(square_page, 'numbers = [2, -3]')

    def test_database_rejects_two_active_sessions_for_same_exercise(self):
        self.client.get(self.url)
        existing = LearningSession.objects.get()

        with self.assertRaises(IntegrityError), transaction.atomic():
            LearningSession.objects.create(
                browser_session_key=existing.browser_session_key,
                topic=existing.topic,
                activity=existing.activity,
                active_slot=True,
            )

    def test_every_exercise_shows_its_parameters_with_the_example(self):
        for item in CodingExercise.objects.filter(active=True):
            with self.subTest(exercise=item.slug):
                statement = problem_statement(item.public_test_ids, item.starter_code)
                self.assertIn('(', statement['function'])
                for sample in statement['samples']:
                    self.assertTrue(all(' = ' in line for line in sample['input'].splitlines()))
                    self.assertTrue(sample['output'])

    def test_catalog_validation_command_accepts_the_versioned_catalog(self):
        output = StringIO()
        call_command('validate_coding_catalog', stdout=output)
        self.assertIn('Catalog valid: 210 exercise(s).', output.getvalue())

    def test_every_catalog_exercise_has_recovery_guidance_for_its_allowed_misconception(self):
        self.assertEqual(len(CODING_CATALOG), 210)
        for item in CODING_CATALOG:
            with self.subTest(slug=item['slug']):
                rubric = item['rubric']
                recommendations = rubric['mastery_recommendations']
                self.assertEqual(
                    set(recommendations),
                    set(rubric['allowed_misconception_codes']),
                )
                self.assertTrue(all(text.strip() for text in recommendations.values()))

    def test_catalog_validation_rejects_unknown_runner_test_id(self):
        invalid_catalog = deepcopy(CODING_CATALOG)
        invalid_catalog[0]['hidden_test_ids'].append('unknown-hidden-case')

        errors = validate_catalog(invalid_catalog)

        self.assertTrue(any('unknown runner test IDs' in error for error in errors))

    def test_catalog_validation_rejects_incomplete_mastery_recommendations(self):
        invalid_catalog = deepcopy(CODING_CATALOG)
        invalid_catalog[0]['rubric']['mastery_recommendations'] = {}

        errors = validate_catalog(invalid_catalog)

        self.assertTrue(any('mastery_recommendations is missing codes' in error for error in errors))

    def test_catalog_sync_dry_run_does_not_write_database(self):
        before_exercises = CodingExercise.objects.count()
        before_activities = LearningActivity.objects.count()
        output = StringIO()

        call_command('sync_coding_catalog', '--dry-run', stdout=output)

        self.assertEqual(CodingExercise.objects.count(), before_exercises)
        self.assertEqual(LearningActivity.objects.count(), before_activities)
        self.assertIn('Dry run:', output.getvalue())

    def test_active_exercise_model_validation_rejects_unknown_test_id(self):
        exercise = CodingExercise.objects.get(slug='double-numbers')
        exercise.public_test_ids = ['unknown-public-case']

        with self.assertRaises(ValidationError):
            exercise.full_clean()


    def test_reset_preserves_old_evidence_and_starts_a_new_session(self):
        self.submit()
        old_session = LearningSession.objects.get()
        old_attempt = old_session.attempts.get()

        response = self.client.post(self.url, {'action': 'reset'}, follow=True)

        old_session.refresh_from_db()
        self.assertIsNotNone(old_session.ended_at)
        self.assertIsNone(old_session.active_slot)
        self.assertTrue(LearnerAttempt.objects.filter(pk=old_attempt.pk).exists())
        new_session = LearningSession.objects.exclude(pk=old_session.pk).get()
        self.assertIsNone(new_session.ended_at)
        self.assertEqual(new_session.activity_id, old_session.activity_id)
        self.assertContains(response, 'Write code')


    def test_client_cannot_directly_set_mastery(self):
        self.client.get(self.url)
        response = self.client.post(self.url, {
            'action': 'set_mastery',
            'current_state': WorkflowState.MASTERED,
        })

        self.assertEqual(response.status_code, 400)
        self.assertEqual(LearningSession.objects.get().current_state, WorkflowState.FIRST_ATTEMPT)
        self.assertFalse(ConceptMastery.objects.exists())


    def test_browser_sessions_have_independent_progress_and_reset_is_scoped(self):
        other = Client()
        self.submit()
        other.get(self.url)
        sessions = LearningSession.objects.order_by('id')
        self.assertEqual(sessions.count(), 2)
        self.assertNotEqual(sessions[0].browser_session_key, sessions[1].browser_session_key)
        self.assertEqual([item.attempts.count() for item in sessions], [1, 0])

        self.client.post(self.url, {'action': 'reset'})
        self.assertEqual(LearningSession.objects.count(), 2)
        ended = LearningSession.objects.get(browser_session_key=self.client.session.session_key)
        self.assertIsNotNone(ended.ended_at)
        remaining = LearningSession.objects.get(browser_session_key=other.session.session_key)
        self.assertIsNone(remaining.ended_at)


class CatalogValidationEdgeCaseTests(SimpleTestCase):
    def test_validate_catalog_rejects_empty_allowed_misconception_codes(self):
        catalog = deepcopy(CODING_CATALOG)
        catalog[0]['rubric']['allowed_misconception_codes'] = []
        errors = validate_catalog(catalog)
        self.assertTrue(any('allowed_misconception_codes' in err for err in errors))

    def test_validate_catalog_rejects_non_string_allowed_misconception_codes(self):
        catalog = deepcopy(CODING_CATALOG)
        catalog[0]['rubric']['allowed_misconception_codes'] = [123, '']
        errors = validate_catalog(catalog)
        self.assertTrue(any('allowed_misconception_codes' in err for err in errors))

    def test_validate_catalog_rejects_malformed_service_consumed_fields(self):
        cases = (
            (
                'unhashable slug',
                lambda item: item.__setitem__('slug', []),
                '.slug must be a non-empty string',
            ),
            (
                'diagnosis object',
                lambda item: item['rubric'].__setitem__('diagnosis', []),
                '.rubric.diagnosis must be an object',
            ),
            (
                'non-object activity rubric',
                lambda item: item.__setitem__('rubric', []),
                '.rubric must be an object',
            ),
            (
                'unhashable public test ID',
                lambda item: item.__setitem__('public_test_ids', [[]]),
                '.public_test_ids',
            ),
            (
                'diagnosis hint',
                lambda item: item['rubric']['diagnosis']['hints'].__setitem__('3', ''),
                '.rubric.diagnosis.hints.3',
            ),
            (
                'revision hint count',
                lambda item: item['rubric'].__setitem__('revision_hints', ['One?']),
                '.rubric.revision_hints must contain exactly 4 items',
            ),
            (
                'teach-back marker group',
                lambda item: item['rubric']['teach_back']['criteria'][0].__setitem__(
                    'required_groups', [[]]
                ),
                '.required_groups[0]',
            ),
            (
                'uncurated teach-back misconception',
                lambda item: item['rubric']['teach_back']['misconceptions'][0].__setitem__(
                    'code', 'uncurated-code'
                ),
                'must appear in allowed_misconception_codes',
            ),
            (
                'transfer action terms',
                lambda item: item['transfer'].__setitem__('action_terms', [123]),
                '.transfer.action_terms',
            ),
        )

        for label, mutate, expected_error in cases:
            with self.subTest(label=label):
                catalog = deepcopy(CODING_CATALOG)
                mutate(catalog[0])

                errors = validate_catalog(catalog)

                self.assertTrue(
                    any(expected_error in error for error in errors),
                    errors,
                )
