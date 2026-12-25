import json
from datetime import timedelta

from django.db import connection
from django.test import Client, TestCase, override_settings
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from apps.coding_quiz.models import CodingExercise, CodingPlanEvidence
from apps.learning_core.models import (
    CoachInteraction,
    ConceptMastery,
    HintUsage,
    LearnerAttempt,
    LearningSession,
    MisconceptionRecord,
    Subject,
    TeachBackAttempt,
    Topic,
    TransferAttempt,
)
from apps.learning_core.state_machine import WorkflowState


class DashboardTests(TestCase):
    def setUp(self):
        session = self.client.session
        session.save()
        self.key = session.session_key
        self.exercises = list(
            CodingExercise.objects.filter(active=True).select_related('activity__concept__topic')[:6]
        )

    def submitted(self, exercise, state, passed, total=4, key=None):
        session = LearningSession.objects.create(
            browser_session_key=key or self.key, topic=exercise.activity.concept.topic,
            activity=exercise.activity, current_state=state,
        )
        LearnerAttempt.objects.create(
            learning_session=session, activity=exercise.activity, answer='x', reasoning='',
            evaluation={'status': 'PASSED' if passed == total else 'LOGIC_ERROR',
                        'passed_tests': passed, 'total_tests': total},
        )
        return session

    def progress(self):
        response = self.client.get(reverse('progress:dashboard'))
        self.assertEqual(response.status_code, 200)
        return response.context['progress']

    def test_a_new_visitor_is_led_to_the_exercises(self):
        response = Client().get(reverse('progress:dashboard'))

        self.assertContains(response, 'Nothing submitted yet')
        self.assertEqual(response.context['progress']['exercise_count'], 210)

    def test_each_passed_test_earns_its_share_of_a_point(self):
        solved, half, *_rest = self.exercises
        self.submitted(solved, WorkflowState.TRANSFER_TASK, 4)
        self.submitted(half, WorkflowState.GUIDED_REVISION, 2)

        progress = self.progress()

        self.assertEqual((progress['points'], progress['solved_count'], progress['submission_count']), (1.5, 1, 2))
        self.assertEqual({row['exercise'].slug: row['points'] for row in progress['rows']}, {solved.slug: 1, half.slug: .5})
        groups = {group['topic']: group for group in progress['groups']}
        self.assertEqual(groups[solved.activity.concept.topic]['solved'], 1)
        self.assertEqual(sum(group['points'] for group in progress['groups']), 1.5)

    def test_an_exercise_that_was_only_opened_is_not_listed(self):
        self.client.get(reverse('coding_quiz:exercise_detail', args=(self.exercises[0].slug,)))

        self.assertEqual(self.progress()['rows'], [])

    def test_a_failed_challenge_or_an_open_misconception_is_worth_another_look(self):
        def misconception(session, *statuses):
            for status in statuses:
                MisconceptionRecord.objects.create(
                    learning_session=session, concept=session.activity.concept, code='off-by-one', evidence='...',
                    status=status,
                )

        failed, confirmed, resolved, guessed, mastered = self.exercises[:5]
        status = MisconceptionRecord.Status
        self.submitted(failed, WorkflowState.NEEDS_REVIEW, 4)
        misconception(self.submitted(confirmed, WorkflowState.GUIDED_REVISION, 1), status.CONFIRMED)
        misconception(self.submitted(resolved, WorkflowState.TEACH_BACK, 4), status.CONFIRMED, status.RESOLVED)
        misconception(self.submitted(guessed, WorkflowState.GUIDED_REVISION, 1), status.HYPOTHESIS)
        misconception(self.submitted(mastered, WorkflowState.MASTERED, 4), status.CONFIRMED)

        rows = self.progress()['rows']

        self.assertEqual({row['exercise'] for row in rows if row['needs_review']}, {failed, confirmed})
        self.assertEqual({row['exercise'] for row in rows[:2]}, {failed, confirmed})

    def test_only_the_newest_try_decides_but_a_solved_exercise_stays_solved(self):
        exercise = self.exercises[0]
        first = self.submitted(exercise, WorkflowState.NEEDS_REVIEW, 4)
        LearningSession.objects.filter(pk=first.pk).update(active_slot=None, started_at=first.started_at - timedelta(days=1))
        second = self.submitted(exercise, WorkflowState.GUIDED_REVISION, 1)

        [row] = self.progress()['rows']

        self.assertEqual((row['session'], row['needs_review'], row['status'], row['points']), (second, False, 'completed', 1))

    def test_work_of_others_and_of_removed_sections_is_not_shown(self):
        self.submitted(self.exercises[0], WorkflowState.MASTERED, 4, key='someone-elses-session')
        LearningSession.objects.create(
            browser_session_key=self.key, current_state=WorkflowState.MASTERED,
            topic=Topic.objects.create(
                subject=Subject.objects.create(slug='languages', name='Languages'), name='Greetings', slug='greetings',
            ),
        )

        self.assertEqual(self.progress()['rows'], [])

    def test_query_count_does_not_grow_with_the_exercises(self):
        for exercise in self.exercises:
            self.submitted(exercise, WorkflowState.GUIDED_REVISION, 1)
        # Browser session, statuses, scores, sessions, their misconceptions, exercises, submissions.
        with self.assertNumQueries(7):
            self.client.get(reverse('progress:dashboard'))


class DevToolsTests(TestCase):
    """manage.py test always runs with DEBUG=False (Django forces this), so tests
    that need the DEBUG-only code paths must opt in with @override_settings(DEBUG=True)."""

    def test_dev_seed_rejects_get(self):
        self.assertEqual(self.client.get(reverse('progress:dev_seed')).status_code, 405)

    @override_settings(DEBUG=True)
    def test_dev_seed_creates_sessions_on_post(self):
        self.assertEqual(LearningSession.objects.count(), 0)
        self.client.post(reverse('progress:dev_seed'))
        self.assertGreater(LearningSession.objects.count(), 0)
        self.assertEqual(len(self.client.get(reverse('progress:dashboard')).context['progress']['rows']), 5)

    @override_settings(DEBUG=True)
    def test_dev_clear_removes_sessions_on_post(self):
        self.client.post(reverse('progress:dev_seed'))
        self.assertGreater(LearningSession.objects.count(), 0)
        self.client.post(reverse('progress:dev_clear'))
        self.assertEqual(LearningSession.objects.count(), 0)

    def test_dev_tools_page_404s_when_debug_is_off(self):
        self.assertEqual(self.client.get(reverse('progress:dev_tools')).status_code, 404)

    def test_dev_seed_404s_when_debug_is_off(self):
        self.assertEqual(self.client.post(reverse('progress:dev_seed')).status_code, 404)


class CodingSessionEvidenceTests(TestCase):
    """The page of one session at progress:coding_session_detail."""

    def test_detail_shows_exercise_history(self):
        self.client.get(reverse('coding_quiz:exercise_detail', args=('double-numbers',)))
        browser_key = self.client.session.session_key
        exercise = CodingExercise.objects.get(slug='double-numbers')
        learning_session = LearningSession.objects.get(
            browser_session_key=browser_key,
            activity=exercise.activity,
        )
        LearnerAttempt.objects.create(
            learning_session=learning_session,
            activity=exercise.activity,
            answer='def double_numbers(values):\n    return values',
            reasoning='My preserved reasoning',
            confidence=2,
            evaluation={'status': 'FAILED'},
        )

        detail = self.client.get(reverse('progress:coding_session_detail', args=(learning_session.pk,)))

        self.assertContains(detail, 'def double_numbers(values)')
        self.assertContains(detail, 'My preserved reasoning')

    def test_session_detail_cannot_read_another_browser_history(self):
        exercise = CodingExercise.objects.get(slug='double-numbers')
        other = LearningSession.objects.create(
            browser_session_key='another-browser',
            topic=exercise.activity.concept.topic,
            activity=exercise.activity,
            current_state=WorkflowState.FIRST_ATTEMPT,
        )

        response = self.client.get(reverse('progress:coding_session_detail', args=(other.pk,)))

        self.assertEqual(response.status_code, 404)

    def test_planning_evidence_is_shown_only_to_its_browser_session(self):
        self.client.get(reverse('coding_quiz:exercise_detail', args=('double-numbers',)))
        learning_session = LearningSession.objects.get(
            browser_session_key=self.client.session.session_key,
        )
        # Coding no longer asks for a separate plan, but older sessions still have one.
        CodingPlanEvidence.objects.create(
            learning_session=learning_session,
            activity=learning_session.activity,
            solution_plan='Use a unique per-item transformation plan.',
            predicted_output='unique-output-[2, 6]',
        )

        detail = self.client.get(
            reverse('progress:coding_session_detail', args=(learning_session.pk,))
        )
        another_browser = Client()
        other_dashboard = another_browser.get(reverse('progress:dashboard'))
        other_detail = another_browser.get(
            reverse('progress:coding_session_detail', args=(learning_session.pk,))
        )

        self.assertContains(detail, 'Use a unique per-item transformation plan.')
        self.assertContains(detail, 'unique-output-[2, 6]')
        self.assertNotContains(other_dashboard, 'unique-output-[2, 6]')
        self.assertEqual(other_detail.status_code, 404)

    def test_session_detail_renders_coach_interactions_hint_usage_and_mastery(self):
        from apps.learning_core.models import CoachLearnerResponse
        self.client.get(reverse('coding_quiz:exercise_detail', args=('double-numbers',)))
        browser_key = self.client.session.session_key
        exercise = CodingExercise.objects.get(slug='double-numbers')
        learning_session = LearningSession.objects.get(
            browser_session_key=browser_key,
            activity=exercise.activity,
        )
        attempt = LearnerAttempt.objects.create(
            learning_session=learning_session,
            activity=exercise.activity,
            answer='def double_numbers(values):\n    return values',
            reasoning='Original approach',
            confidence=3,
            evaluation={'status': 'FAILED', 'message': 'Public test failed'},
        )
        HintUsage.objects.create(
            learner_attempt=attempt,
            level=1,
            content='Think about the loop variable value.',
        )
        interaction = CoachInteraction.objects.create(
            learning_session=learning_session,
            learner_attempt=attempt,
            interaction_type=CoachInteraction.InteractionType.DIAGNOSTIC,
            source=CoachInteraction.Source.CURATED_FALLBACK,
            response={'message': 'Which value changes during iteration?'},
            failure_code='AI_UNAVAILABLE',
        )
        CoachLearnerResponse.objects.create(
            interaction=interaction,
            response='The current loop element changes.',
        )
        ConceptMastery.objects.create(
            learning_session=learning_session,
            concept=exercise.activity.concept,
            status=ConceptMastery.Status.NEEDS_REVIEW,
            reason='Transfer test failed.',
            recommendation='Review loop value binding.',
        )

        response = self.client.get(reverse('progress:coding_session_detail', args=(learning_session.pk,)))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Coach interactions')
        self.assertContains(response, 'Which value changes during iteration?')
        self.assertContains(response, 'The current loop element changes.')
        self.assertContains(response, 'Fallback code: AI_UNAVAILABLE')
        self.assertContains(response, 'Think about the loop variable value.')
        self.assertContains(response, 'Transfer test failed.')
        self.assertContains(response, 'Review loop value binding.')

    def test_detail_summarizes_coding_evidence_and_uses_fixed_query_count(self):
        self.client.get(reverse('coding_quiz:exercise_detail', args=('double-numbers',)))
        browser_key = self.client.session.session_key
        exercises = CodingExercise.objects.select_related('activity__concept').filter(
            slug__in=('double-numbers', 'square-numbers', 'increment-numbers')
        )
        for exercise in exercises:
            session, _ = LearningSession.objects.get_or_create(
                browser_session_key=browser_key,
                topic=exercise.activity.concept.topic,
                activity=exercise.activity,
            )
            attempt = LearnerAttempt.objects.create(
                learning_session=session,
                activity=exercise.activity,
                answer='def attempt():\n    return []',
                reasoning='A recorded approach.',
                confidence=2,
                revision_number=0,
                evaluation={'status': 'FAILED'},
            )
            LearnerAttempt.objects.create(
                learning_session=session,
                activity=exercise.activity,
                answer='def attempt():\n    return [1]',
                reasoning='A revised approach.',
                confidence=4,
                revision_number=1,
                evaluation={'status': 'PASSED'},
            )
            HintUsage.objects.create(learner_attempt=attempt, level=2, content='A stored hint.')
        double = exercises.get(slug='double-numbers')
        double_session = LearningSession.objects.get(
            browser_session_key=browser_key, activity=double.activity
        )
        MisconceptionRecord.objects.create(
            learning_session=double_session,
            concept=double.activity.concept,
            code='loop-value-misuse',
            evidence='The learner still applies the operation to the whole list.',
            status=MisconceptionRecord.Status.CONFIRMED,
        )
        ConceptMastery.objects.create(
            learning_session=double_session,
            concept=double.activity.concept,
            status=ConceptMastery.Status.NEEDS_REVIEW,
            reason='The Transfer Check did not pass.',
            recommendation='Review one current loop value at a time.',
        )

        with CaptureQueriesContext(connection) as queries:
            response = self.client.get(
                reverse('progress:coding_session_detail', args=(double_session.pk,))
            )

        self.assertEqual(response.status_code, 200)
        # The evidence above spans several related tables; coding.py prefetches
        # them all up front, so the count must not grow with attempts/hints.
        self.assertLessEqual(len(queries), 12)
        self.assertContains(response, '2/5 → 4/5')
        self.assertContains(response, 'Level 2')
        self.assertContains(response, 'loop-value-misuse')
        self.assertContains(response, 'Review one current loop value at a time.')

    def test_detail_labels_teach_back_fields_and_keeps_resolved_misconceptions_out_of_attention(self):
        self.client.get(reverse('coding_quiz:exercise_detail', args=('double-numbers',)))
        browser_key = self.client.session.session_key
        exercise = CodingExercise.objects.select_related('activity__concept').get(slug='double-numbers')
        learning_session = LearningSession.objects.get(
            browser_session_key=browser_key,
            activity=exercise.activity,
        )
        TeachBackAttempt.objects.create(
            learning_session=learning_session,
            response=json.dumps({
                'original_issue': 'I returned values without doubling them.',
                'failure_reason': 'Each current item was unchanged.',
                'correction': 'I double the current item first.',
                'concept': 'A loop works with one current item.',
                'prevention': 'I will trace one item.',
            }),
            evaluation='CLEAR_UNDERSTANDING',
        )
        confirmed = MisconceptionRecord.objects.create(
            learning_session=learning_session,
            concept=exercise.activity.concept,
            code='loop-value-misuse',
            evidence='Initially confirmed.',
            status=MisconceptionRecord.Status.CONFIRMED,
        )
        MisconceptionRecord.objects.create(
            learning_session=learning_session,
            concept=exercise.activity.concept,
            code='loop-value-misuse',
            evidence='Later resolved.',
            status=MisconceptionRecord.Status.RESOLVED,
            supersedes=confirmed,
        )
        TransferAttempt.objects.create(
            learning_session=learning_session,
            activity=exercise.transfer_activity,
            response='def word_lengths(words):\n    return [len(word) for word in words]',
            reasoning='I transform each word.',
            confidence=5,
            passed=True,
            evaluation={'status': 'PASSED'},
        )

        response = self.client.get(reverse('progress:coding_session_detail', args=(learning_session.pk,)))

        self.assertContains(response, 'Why the original approach failed')
        self.assertContains(response, 'Each current item was unchanged.')
        self.assertNotContains(response, 'Current attention:')
        self.assertContains(response, 'Runner status:</strong> PASSED')
