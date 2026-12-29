from copy import deepcopy
import json

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.utils import timezone
from django.utils.translation import gettext_lazy as _

from apps.ai_engine.orchestrator import (
    orchestrate_diagnostic,
    orchestrate_hint,
    orchestrate_teach_back,
)
from apps.ai_engine.schemas import DiagnosticResponse
from apps.code_runner.runner import ExecutionStatus, get_code_execution_gateway
from apps.code_runner.test_service import build_python_request
from apps.learning_core.models import (
    CoachInteraction,
    HintUsage,
    LearnerAttempt,
    LearningSession,
    MisconceptionRecord,
    TeachBackAttempt,
    TransferAttempt,
)
from apps.learning_core.services import (
    get_or_create_demo_session,
    record_mastery_decision,
    transition_session,
)
from apps.learning_core.state_machine import WorkflowState, hints_allowed

from .ai_prompts import (
    DIAGNOSTIC_SYSTEM_PROMPT,
    REVISION_HINT_SYSTEM_PROMPT,
    TEACH_BACK_SYSTEM_PROMPT,
)
from .catalog_validation import validate_database_exercise
from .models import CodingExercise
from .misconception_rules import (
    LOOP_VALUE_MISCONCEPTION,
    transfer_repeats_misconception,
)
from .teach_back_rubric import evaluate_teach_back

CURATED_HINTS = (
    'Which value changes on each pass through the loop?',
    'A loop processes one item at a time; which variable represents that current item?',
    'In `for colour in colours`, `colour` is one current item; which variable has that role in your number loop?',
    'Complete only this partial operation: `result.append(____)`; what expression doubles the current number?',
)
CURATED_REVISION_SOLUTION = (
    '```python\n'
    'def double_numbers(numbers):\n'
    '    result = []\n'
    '    for number in numbers:\n'
    '        result.append(number * 2)\n'
    '    return result\n'
    '```\n'
    'The loop variable is one current number, so that number is doubled before it is appended.'
)

DIAGNOSTIC_QUESTION = (
    'Inside the loop, which single value should be doubled, and when should it be added '
    'to the result list?'
)
CURATED_DIAGNOSTIC_FALLBACK = DiagnosticResponse(
    possible_misconception=LOOP_VALUE_MISCONCEPTION,
    diagnostic_confidence=0.5,
    response_type='guiding_question',
    message=DIAGNOSTIC_QUESTION,
    hint_level=1,
    should_reveal_solution=False,
)
# The learner explains why the code works, so only these criteria of a rubric apply. The
# others ask about a first mistake that a learner who passed at once never made.
EXPLANATION_FIELDS = {'correction', 'concept'}
CURATED_TEACH_BACK_ANSWER = (
    'The original approach used the loop value incorrectly, so each iteration did not produce the '
    'required doubled result. During one iteration, the loop variable represents one current number. '
    'The correction doubles that current number and appends the transformed value to a new result '
    'list. A useful prevention check is to trace one small input item through a single iteration.'
)

# The code never ran, so these say nothing about whether it is right.
NOT_JUDGED = {ExecutionStatus.NOT_EXECUTED, ExecutionStatus.RUNNER_ERROR}

EXECUTION_STATUS_FEEDBACK = {
    ExecutionStatus.PASSED.value: (
        _('Passed'), _('Every test passed.'),
    ),
    ExecutionStatus.OUTPUT_MISMATCH.value: (
        _('Output mismatch'),
        _('The result is not what the test expects. Follow one small input through your code by hand.'),
    ),
    ExecutionStatus.LOGIC_ERROR.value: (
        _('Logic or boundary error'),
        _('The example works, but another case does not. Try an empty, zero or very small input.'),
    ),
    ExecutionStatus.FAILED.value: (
        _('Tests did not pass'), _('Compare the expected result with yours, then change one thing.'),
    ),
    ExecutionStatus.SYNTAX_ERROR.value: (
        _('Syntax error'),
        _('Python could not read the code. Check brackets, colons and indentation on that line.'),
    ),
    ExecutionStatus.RUNTIME_ERROR.value: (
        _('Runtime error'),
        _('The code stopped while running. Read the error name: it tells you what went wrong.'),
    ),
    ExecutionStatus.TIMEOUT.value: (
        _('Timed out'), _('The code did not finish. Look for a loop that never ends.'),
    ),
    ExecutionStatus.RUNNER_ERROR.value: (
        _('Runner error'), _('The code is saved, but the checking service did not answer. Submit it again.'),
    ),
    ExecutionStatus.NOT_EXECUTED.value: (
        _('Not executed'),
        _('The code is saved but was not checked. Check your connection, reload the page and submit again.'),
    ),
}


def _require_valid_exercise_configuration(exercise):
    if validate_database_exercise(exercise):
        raise ValidationError(
            'This Coding exercise is unavailable because its curated configuration is invalid.'
        )


def _exercise_for_activity(activity):
    exercise = CodingExercise.objects.select_related(
        'activity__concept__topic', 'transfer_activity'
    ).filter(activity=activity).first()
    if exercise is None:
        raise ValidationError('This Coding exercise has no curated configuration.')
    _require_valid_exercise_configuration(exercise)
    return exercise


def _execution_evidence(result, test_case_ids):
    evidence = {
        'status': result.status.value,
        'message': result.message,
        'tests': list(result.tests),
    }
    if result.status not in NOT_JUDGED:
        passed_ids = {test.get('id') for test in result.tests if test.get('passed') is True}
        evidence['total_tests'] = len(test_case_ids)
        evidence['passed_tests'] = (
            len(test_case_ids) if result.status == ExecutionStatus.PASSED
            else len(passed_ids.intersection(test_case_ids))
        )
    return evidence


def outcomes_by_test(evaluation, exercise):
    """One entry per test of the exercise, in order, for a stored evaluation."""
    results = {test.get('id'): test for test in evaluation.get('tests', ())}
    all_passed = evaluation.get('status') == ExecutionStatus.PASSED.value
    outcomes = []
    for number, test_id in enumerate(_original_test_case_ids(exercise), 1):
        result = results.get(test_id, {})
        state = 'not_run'
        if all_passed or result.get('passed') is True:
            state = 'passed'
        elif result:
            state = 'failed'
        outcomes.append({
            'number': number, 'state': state, 'error': result.get('error', ''),
            'hidden': test_id not in exercise.public_test_ids,
        })
    return outcomes


def submission_history(*, browser_session_key, exercise, limit=50):
    """(submissions, newest first; how many there are), including those from before "Start again"."""
    attempts = LearnerAttempt.objects.filter(
        learning_session__browser_session_key=browser_session_key,
        learning_session__activity=exercise.activity,
    ).order_by('-created_at', '-pk')
    total = attempts.count()
    return [
        {
            'number': total - index,
            'created_at': attempt.created_at,
            'label': execution_status_feedback(attempt.evaluation.get('status'))['label'],
            'passed': attempt.evaluation.get('status') == ExecutionStatus.PASSED.value,
            # Missing when the code was never judged.
            'passed_tests': attempt.evaluation.get('passed_tests'),
            'total_tests': attempt.evaluation.get('total_tests'),
            'code': attempt.answer,
            'note': attempt.reasoning,
        }
        for index, attempt in enumerate(attempts[:limit])
    ], total


def execution_status_feedback(status):
    """Return learner-facing status copy without changing stored runner evidence."""
    status_value = status.value if isinstance(status, ExecutionStatus) else str(status)
    label, guidance = EXECUTION_STATUS_FEEDBACK.get(
        status_value,
        (_('Not evaluated'), _('The runner returned an unrecognized result. Your work remains saved.')),
    )
    return {
        'status': status_value,
        'label': label,
        'guidance': guidance,
    }


def _original_test_case_ids(exercise):
    return tuple(exercise.public_test_ids) + tuple(exercise.hidden_test_ids)


def _latest_misconceptions_by_code(learning_session):
    latest = {}
    for record in learning_session.misconceptions.order_by('created_at', 'pk'):
        latest[record.code] = record
    return latest


def _allowed_misconception_codes(activity):
    return tuple(activity.rubric.get(
        'allowed_misconception_codes',
        (LOOP_VALUE_MISCONCEPTION,),
    ))


def _mastery_recommendations(exercise):
    """Build concept-specific recovery guidance from the curated exercise."""
    curated = exercise.activity.rubric.get('mastery_recommendations', {})
    if isinstance(curated, dict):
        recommendations = {
            code: recommendation.strip()
            for code, recommendation in curated.items()
            if isinstance(code, str) and isinstance(recommendation, str) and recommendation.strip()
        }
        if recommendations:
            return recommendations
    concept_name = exercise.activity.concept.name
    recommendation = (
        f'Review {concept_name}, then complete a corrective exercise before retrying.'
    )
    return {
        code: recommendation
        for code in _allowed_misconception_codes(exercise.activity)
    }


def _diagnosis_config(activity):
    return activity.rubric.get('diagnosis', {})


def _diagnostic_request_context(*, learning_session, exercise, attempt):
    normalized_source = attempt.answer.casefold()
    test_items = attempt.evaluation.get('tests', [])
    return {
        'exercise': {
            'title': exercise.activity.title,
            'target_concept': exercise.activity.rubric.get('concept'),
            'target_operation': exercise.activity.rubric.get('operation', ''),
            'allowed_misconception_codes': list(
                _allowed_misconception_codes(exercise.activity)
            ),
        },
        'attempt_signals': {
            'confidence': attempt.confidence,
            'execution_status': attempt.evaluation.get('status'),
            'test_count': len(test_items),
            'failed_test_count': sum(not item.get('passed', False) for item in test_items),
            'source_line_count': len(attempt.answer.splitlines()),
            'uses_for_loop': 'for ' in normalized_source,
            'uses_append': '.append(' in normalized_source,
            'uses_list_comprehension': '[' in normalized_source and ' for ' in normalized_source,
            'reasoning_was_provided': bool(attempt.reasoning.strip()),
        },
        'history_signals': {
            'formal_attempt_count': learning_session.attempts.count(),
            'highest_hint_level': (
                HintUsage.objects.filter(learner_attempt__learning_session=learning_session)
                .order_by('-level').values_list('level', flat=True).first() or 0
            ),
        },
        'data_minimized': True,
    }


def _ensure_diagnostic_interaction(*, learning_session, exercise, attempt, ai_provider=None):
    _require_valid_exercise_configuration(exercise)
    existing = CoachInteraction.objects.filter(
        learning_session=learning_session,
        learner_attempt=attempt,
        interaction_type=CoachInteraction.InteractionType.DIAGNOSTIC,
    ).order_by('created_at', 'pk').first()
    if existing:
        return existing

    context = _diagnostic_request_context(
        learning_session=learning_session,
        exercise=exercise,
        attempt=attempt,
    )
    allowed_codes = _allowed_misconception_codes(exercise.activity)
    diagnosis_config = _diagnosis_config(exercise.activity)
    curated_fallback = DiagnosticResponse(
        possible_misconception=allowed_codes[0],
        diagnostic_confidence=0.5,
        response_type='guiding_question',
        message=diagnosis_config.get('question', DIAGNOSTIC_QUESTION),
        hint_level=1,
        should_reveal_solution=False,
    )
    orchestration = orchestrate_diagnostic(
        system_prompt=DIAGNOSTIC_SYSTEM_PROMPT,
        user_prompt=(
            'Return one diagnostic response for these data-minimized learner signals:\n'
            f'{json.dumps(context, ensure_ascii=False)}'
        ),
        curated_fallback=curated_fallback,
        allowed_misconception_codes=allowed_codes,
        provider=ai_provider,
    )
    with transaction.atomic():
        interaction = CoachInteraction.objects.create(
            learning_session=learning_session,
            learner_attempt=attempt,
            interaction_type=CoachInteraction.InteractionType.DIAGNOSTIC,
            source=orchestration.source,
            request_context=context,
            response=orchestration.response.to_dict(),
            failure_code=orchestration.failure_code,
        )
        MisconceptionRecord.objects.create(
            learning_session=learning_session,
            concept=exercise.activity.concept,
            code=orchestration.response.possible_misconception,
            status=MisconceptionRecord.Status.HYPOTHESIS,
            evidence=(
                f'{orchestration.source} diagnostic hypothesis with confidence '
                f'{orchestration.response.diagnostic_confidence:.2f}.'
            ),
        )
    return interaction


@transaction.atomic
def ensure_transfer_activity(exercise):
    if exercise.transfer_activity is None:
        raise ValidationError('This exercise has no curated Transfer Check activity.')
    return exercise.transfer_activity


@transaction.atomic
def ensure_demo_exercise():
    return CodingExercise.objects.select_related(
        'activity__concept__topic', 'transfer_activity'
    ).get(slug='double-numbers', active=True)


def _require_code(source_code):
    if not str(source_code).strip():
        raise ValidationError('Write some code before submitting.')


def submit_code(*, learning_session, exercise, source_code, reasoning='', gateway=None, ai_provider=None):
    """Grade one submission and keep it as evidence.

    A pass opens the explanation step. The first failure opens the coached step, where
    the learner resubmits until the code passes. Code that could not be run is saved
    without moving the learner, because nothing is known about it.
    """
    was_first_step = learning_session.current_state == WorkflowState.FIRST_ATTEMPT
    attempt, result = _save_submission(
        learning_session=learning_session, exercise=exercise,
        source_code=source_code, reasoning=reasoning, gateway=gateway,
    )
    # Outside the transaction: a slow AI answer must not keep other learners from saving.
    if was_first_step and learning_session.current_state == WorkflowState.GUIDED_REVISION:
        _ensure_diagnostic_interaction(
            learning_session=learning_session, exercise=exercise, attempt=attempt, ai_provider=ai_provider,
        )
    return attempt, result


@transaction.atomic
def _save_submission(*, learning_session, exercise, source_code, reasoning, gateway):
    _require_valid_exercise_configuration(exercise)
    _require_code(source_code)
    locked_session = LearningSession.objects.select_for_update().get(pk=learning_session.pk)
    if locked_session.current_state not in {WorkflowState.FIRST_ATTEMPT, WorkflowState.GUIDED_REVISION}:
        raise ValidationError('This code was already accepted. Continue with the current step.')
    latest_number = locked_session.attempts.order_by('-revision_number').values_list(
        'revision_number', flat=True
    ).first()
    attempt = LearnerAttempt.objects.create(
        learning_session=locked_session,
        activity=exercise.activity,
        answer=source_code,
        reasoning=reasoning,
        revision_number=0 if latest_number is None else latest_number + 1,
    )
    test_case_ids = _original_test_case_ids(exercise)
    runner = gateway or get_code_execution_gateway()
    result = runner.run(build_python_request(source_code=source_code, test_case_ids=test_case_ids))
    attempt.evaluation = _execution_evidence(result, test_case_ids)
    attempt.save(update_fields=('evaluation',))

    if result.status in NOT_JUDGED:
        return attempt, result
    if locked_session.current_state == WorkflowState.FIRST_ATTEMPT:
        transition_session(locked_session, WorkflowState.RESPONSE_EVALUATION)
        if result.status != ExecutionStatus.PASSED:
            transition_session(locked_session, WorkflowState.DIAGNOSIS)
            transition_session(locked_session, WorkflowState.GUIDED_REVISION)
    if result.status == ExecutionStatus.PASSED:
        transition_session(locked_session, WorkflowState.TEACH_BACK)
    learning_session.current_state = locked_session.current_state
    return attempt, result


def _explanation_rubric(activity):
    rubric = deepcopy(activity.rubric.get('teach_back'))
    rubric['criteria'] = [
        criterion for criterion in rubric['criteria'] if criterion['field'] in EXPLANATION_FIELDS
    ]
    return rubric


def _curated_teach_back_payload(response, rubric):
    outcome = evaluate_teach_back(response, rubric)
    evaluations = outcome.rubric_evidence.get('field_evaluations', [])
    understood = {item['field'] for item in evaluations if item['understood']}
    unmet = next((item for item in rubric['criteria'] if item['field'] not in understood), None)
    return {
        'field_evaluations': evaluations,
        'misconception_code': outcome.misconception_code or 'none',
        'follow_up_question': (
            outcome.follow_up_question or (unmet['follow_up_question'] if unmet else '')
        ),
    }


def _teach_back_prompt_context(explanation, rubric, *, operation=''):
    return {
        'rubric': {
            'criteria': [{
                'id': criterion['id'],
                'field': criterion['field'],
                'meaning': criterion.get('meaning', criterion['feedback']),
            } for criterion in rubric['criteria']],
            'misconceptions': [{
                'code': misconception['code'],
                'meaning': misconception['feedback'],
            } for misconception in rubric.get('misconceptions', [])],
        },
        'explanation': explanation,
        'target_operation': operation,
        'data_minimized': True,
    }


def _require_teach_back_step(learning_session):
    if learning_session.current_state != WorkflowState.TEACH_BACK:
        raise ValidationError('Teach-Back is not available at this step.')


def submit_teach_back(*, learning_session, explanation, ai_provider=None):
    explanation = str(explanation).strip()
    if not explanation:
        raise ValidationError('Write your explanation before submitting.')
    current_session = LearningSession.objects.get(pk=learning_session.pk)
    _require_teach_back_step(current_session)
    verified_revision = current_session.attempts.order_by('-revision_number', '-created_at').first()
    if not verified_revision or verified_revision.evaluation.get('status') != ExecutionStatus.PASSED.value:
        raise ValidationError('Teach-Back requires a revision verified as PASSED by the isolated runner.')
    activity_rubric = verified_revision.activity.rubric
    _exercise_for_activity(verified_revision.activity)
    rubric = _explanation_rubric(verified_revision.activity)
    # The single explanation is judged against every criterion that applies.
    response = {criterion['field']: explanation for criterion in rubric['criteria']}
    # The local evaluator both validates the rubric and provides a deterministic fallback.
    curated_fallback = _curated_teach_back_payload(response, rubric)
    expected_fields = tuple(criterion['field'] for criterion in rubric['criteria'])
    allowed_misconceptions = tuple(item['code'] for item in rubric.get('misconceptions', []))
    prompt_context = _teach_back_prompt_context(
        explanation,
        rubric,
        operation=activity_rubric.get('operation', ''),
    )
    orchestration = orchestrate_teach_back(
        system_prompt=TEACH_BACK_SYSTEM_PROMPT,
        user_prompt=(
            'Evaluate this privacy-minimized Teach-Back explanation semantically:\n'
            f'{json.dumps(prompt_context, ensure_ascii=False)}'
        ),
        curated_fallback=curated_fallback,
        expected_fields=expected_fields,
        allowed_misconception_codes=allowed_misconceptions,
        provider=ai_provider,
    )
    # The lock is only taken now: a slow AI answer must not keep other learners from saving.
    return _save_teach_back(
        learning_session=learning_session, verified_revision=verified_revision,
        explanation=explanation, rubric=rubric, orchestration=orchestration,
    )


@transaction.atomic
def _save_teach_back(*, learning_session, verified_revision, explanation, rubric, orchestration):
    locked_session = LearningSession.objects.select_for_update().get(pk=learning_session.pk)
    _require_teach_back_step(locked_session)
    # One follow-up question, then the model explanation: this step must not become a wall.
    already_asked = locked_session.teach_back_attempts.exists()
    activity_rubric = verified_revision.activity.rubric
    evaluations = {item.field: item for item in orchestration.response.field_evaluations}
    unmet = [item for item in rubric['criteria'] if not evaluations[item['field']].understood]
    misconception_code = orchestration.response.misconception_code
    # Evidence of understanding, not a terminology exam: one clearly explained idea is enough.
    if misconception_code != 'none':
        result = 'MISCONCEPTION_REMAINS'
    elif len(unmet) == len(rubric['criteria']):
        result = 'PARTIAL_UNDERSTANDING'
    else:
        result = 'CLEAR_UNDERSTANDING'
    if result != 'CLEAR_UNDERSTANDING' and already_asked:
        result = 'ASSISTED_COMPLETION'

    follow_up_question = ''
    if result == 'CLEAR_UNDERSTANDING':
        feedback = (
            f'The Teach-Back shows understanding of the core {activity_rubric.get("concept", "concept")} concept.'
        )
    elif result == 'ASSISTED_COMPLETION':
        feedback = activity_rubric.get('teach_back_answer', CURATED_TEACH_BACK_ANSWER)
    else:
        first_unmet = unmet[0] if unmet else rubric['criteria'][0]
        feedback = evaluations[first_unmet['field']].feedback
        follow_up_question = (
            orchestration.response.follow_up_question or first_unmet['follow_up_question']
        )

    rubric_evidence = {
        'rubric_valid': True,
        'evaluation_source': orchestration.source,
        'failure_code': orchestration.failure_code,
        'data_minimized': True,
        'solution_revealed': result == 'ASSISTED_COMPLETION',
        'field_evaluations': [item.to_dict() for item in orchestration.response.field_evaluations],
        'passed_criteria': [
            item['id'] for item in rubric['criteria'] if evaluations[item['field']].understood
        ],
    }
    if unmet:
        rubric_evidence['unmet_criterion'] = unmet[0]['id']
    if misconception_code != 'none':
        rubric_evidence['misconception_code'] = misconception_code

    teach_back = TeachBackAttempt.objects.create(
        learning_session=locked_session,
        response=json.dumps({'explanation': explanation}, ensure_ascii=False),
        evaluation=result,
        feedback=feedback,
        follow_up_question=follow_up_question,
        rubric_evidence=rubric_evidence,
    )
    if misconception_code != 'none':
        previous = _latest_misconceptions_by_code(locked_session).get(misconception_code)
        MisconceptionRecord.objects.create(
            learning_session=locked_session,
            concept=verified_revision.activity.concept,
            code=misconception_code,
            evidence=(
                f'Teach-Back evidence: {feedback} '
                f'Focused follow-up: {follow_up_question}'
            ),
            status=MisconceptionRecord.Status.CONFIRMED,
            supersedes=previous,
        )
    if result in {'CLEAR_UNDERSTANDING', 'ASSISTED_COMPLETION'}:
        transition_session(locked_session, WorkflowState.TRANSFER_TASK)
        learning_session.current_state = locked_session.current_state
    return teach_back


@transaction.atomic
def submit_transfer_check(*, learning_session, exercise, source_code, reasoning='', gateway=None):
    """Grade the optional challenge: the same idea in a new task, without any help."""
    _require_valid_exercise_configuration(exercise)
    _require_code(source_code)
    locked_session = LearningSession.objects.select_for_update().get(pk=learning_session.pk)
    if locked_session.current_state != WorkflowState.TRANSFER_TASK:
        raise ValidationError('The Transfer Check is not available at this step.')
    latest_transfer = locked_session.transfer_attempts.order_by('-created_at', '-pk').first()
    if (
        latest_transfer
        and latest_transfer.evaluation.get('status') not in {
            ExecutionStatus.NOT_EXECUTED.value,
            ExecutionStatus.RUNNER_ERROR.value,
        }
    ):
        raise ValidationError('Your Transfer Check has already been evaluated.')
    original_attempt = locked_session.attempts.order_by('-revision_number', '-created_at').first()
    original_passed = bool(
        original_attempt and original_attempt.evaluation.get('status') == ExecutionStatus.PASSED.value
    )
    if not original_passed:
        raise ValidationError('Transfer Check requires a revision verified as PASSED by the isolated runner.')
    teach_back = locked_session.teach_back_attempts.order_by('-created_at').first()
    teach_back_clear = bool(teach_back and teach_back.evaluation == 'CLEAR_UNDERSTANDING')
    teach_back_assisted = bool(teach_back and teach_back.evaluation == 'ASSISTED_COMPLETION')
    if not (teach_back_clear or teach_back_assisted):
        raise ValidationError('Transfer Check requires a completed Teach-Back.')

    transfer_activity = ensure_transfer_activity(exercise)
    test_case_ids = exercise.transfer_test_ids
    runner = gateway or get_code_execution_gateway()
    result = runner.run(build_python_request(
        source_code=source_code,
        test_case_ids=test_case_ids,
    ))
    transfer = TransferAttempt.objects.create(
        learning_session=locked_session,
        activity=transfer_activity,
        response=source_code,
        reasoning=reasoning,
        used_assistance=False,
        passed=result.status == ExecutionStatus.PASSED,
        evaluation=_execution_evidence(result, test_case_ids),
    )
    if result.status in {ExecutionStatus.NOT_EXECUTED, ExecutionStatus.RUNNER_ERROR}:
        learning_session.current_state = locked_session.current_state
        return transfer, result

    repeated_records = []
    latest_misconceptions = _latest_misconceptions_by_code(locked_session)
    for code, misconception in latest_misconceptions.items():
        if misconception.status != MisconceptionRecord.Status.CONFIRMED:
            continue
        # The note is optional, so an empty one is no evidence of a repeated misconception.
        repeated = bool(reasoning.strip()) and transfer_repeats_misconception(
            source_code=source_code,
            reasoning=reasoning,
            misconception_code=code,
            action_terms=transfer_activity.rubric.get('action_terms'),
        )
        if not repeated and not transfer.passed:
            continue
        outcome = MisconceptionRecord.objects.create(
            learning_session=locked_session,
            concept=misconception.concept,
            code=code,
            evidence=(
                'Transfer Check repeated the confirmed misconception.'
                if repeated
                else 'Transfer Check demonstrated the concept without repeating the confirmed misconception.'
            ),
            status=(
                MisconceptionRecord.Status.REPEATED
                if repeated
                else MisconceptionRecord.Status.RESOLVED
            ),
            supersedes=misconception,
        )
        if repeated:
            repeated_records.append(outcome)

    mastery = record_mastery_decision(
        learning_session=locked_session,
        concept=exercise.activity.concept,
        original_passed=original_passed,
        teach_back_clear=teach_back_clear,
        transfer_passed=transfer.passed,
        transfer_unassisted=not transfer.used_assistance,
        repeated_misconception_codes=[record.code for record in repeated_records],
        repeated_misconception_recommendations=_mastery_recommendations(exercise),
        evidence={
            'original_attempt_id': original_attempt.pk,
            'teach_back_attempt_id': teach_back.pk,
            'transfer_attempt_id': transfer.pk,
            'misconception_record_ids': list(
                locked_session.misconceptions.order_by('created_at', 'pk').values_list('pk', flat=True)
            ),
        },
    )
    target = WorkflowState(mastery.status)
    transition_session(locked_session, target)
    learning_session.current_state = locked_session.current_state
    return transfer, result


def _attempt_and_last_hint(learning_session):
    """(latest attempt, latest hint or None), or PermissionDenied while no new hint is due."""
    if not hints_allowed(learning_session.current_state):
        raise PermissionDenied('Hints are available only during guided revision.')
    latest_attempt = learning_session.attempts.order_by(
        '-revision_number', '-created_at', '-pk'
    ).first()
    if latest_attempt is None:
        raise PermissionDenied('Submit an attempt before requesting a hint.')

    existing_reveal = learning_session.coach_interactions.filter(
        interaction_type=CoachInteraction.InteractionType.HINT,
        request_context__phase='revision',
        response__should_reveal_solution=True,
    ).order_by('-created_at', '-pk').first()
    if existing_reveal:
        raise PermissionDenied('The final Revision solution has already been unlocked.')
    latest_hint = HintUsage.objects.select_related('learner_attempt').filter(
        learner_attempt__learning_session=learning_session
    ).order_by('-created_at', '-pk').first()
    if latest_hint and latest_hint.learner_attempt_id == latest_attempt.pk:
        raise PermissionDenied('Try the last hint and submit again before asking for another one.')
    if latest_hint and latest_hint.learner_attempt.answer.strip() == latest_attempt.answer.strip():
        raise PermissionDenied('Change your code before asking for another hint.')
    return latest_attempt, latest_hint


def request_curated_hint(*, learning_session, ai_provider=None):
    latest_attempt, latest_hint = _attempt_and_last_hint(LearningSession.objects.get(pk=learning_session.pk))
    reveal_solution = bool(latest_hint and latest_hint.level == 4)
    next_level = 4 if reveal_solution else (1 if latest_hint is None else latest_hint.level + 1)
    response_type = (
        'solution_reveal'
        if reveal_solution
        else ('guiding_question', 'concept_reminder', 'related_example', 'partial_method')[next_level - 1]
    )
    activity_rubric = latest_attempt.activity.rubric
    _exercise_for_activity(latest_attempt.activity)
    revision_hints = activity_rubric.get('revision_hints', CURATED_HINTS)
    if not isinstance(revision_hints, list) or len(revision_hints) != 4:
        revision_hints = CURATED_HINTS
    allowed_codes = _allowed_misconception_codes(latest_attempt.activity)
    test_items = latest_attempt.evaluation.get('tests', [])
    context = {
        'exercise': {
            'title': latest_attempt.activity.title,
            'target_concept': latest_attempt.activity.rubric.get('concept'),
            'target_operation': latest_attempt.activity.rubric.get('operation', ''),
        },
        'attempt_signals': {
            'execution_status': latest_attempt.evaluation.get('status'),
            'failed_test_count': sum(not item.get('passed', False) for item in test_items),
            'confidence': latest_attempt.confidence,
            'revision_number': latest_attempt.revision_number,
        },
        'server_selected_hint_level': next_level,
        'server_selected_response_type': response_type,
        'server_allows_solution_reveal': reveal_solution,
        'data_minimized': True,
    }
    curated_fallback = {
        'possible_misconception': allowed_codes[0],
        'response_type': response_type,
        'message': (
            activity_rubric.get('revision_solution', CURATED_REVISION_SOLUTION)
            if reveal_solution
            else revision_hints[next_level - 1]
        ),
        'hint_level': next_level,
        'should_reveal_solution': reveal_solution,
    }
    orchestration = orchestrate_hint(
        system_prompt=REVISION_HINT_SYSTEM_PROMPT,
        user_prompt=(
            'Generate the server-selected Revision support from these privacy-minimized signals:\n'
            f'{json.dumps(context, ensure_ascii=False)}'
        ),
        curated_fallback=curated_fallback,
        allowed_misconception_codes=allowed_codes,
        response_type=response_type,
        hint_level=next_level,
        should_reveal_solution=reveal_solution,
        provider=ai_provider,
    )
    # The lock is only taken now: a slow AI answer must not keep other learners from saving.
    with transaction.atomic():
        locked_session = LearningSession.objects.select_for_update().get(pk=learning_session.pk)
        # A double click must not use up two hints.
        _attempt_and_last_hint(locked_session)
        CoachInteraction.objects.create(
            learning_session=locked_session,
            learner_attempt=latest_attempt,
            interaction_type=CoachInteraction.InteractionType.HINT,
            source=orchestration.source,
            request_context={**context, 'phase': 'revision'},
            response=orchestration.response.to_dict(),
            failure_code=orchestration.failure_code,
        )
        hint = HintUsage.objects.create(
            learner_attempt=latest_attempt,
            level=next_level,
            content=orchestration.response.message,
        )
    hint.solution_revealed = reveal_solution
    return hint


def begin_teach_back(*, learning_session, original_passed):
    if not original_passed:
        raise PermissionDenied('Teach-Back requires the original exercise to pass isolated tests.')
    return transition_session(learning_session, WorkflowState.TEACH_BACK)


def begin_transfer_check(*, learning_session, teach_back_evaluation):
    if teach_back_evaluation not in {'CLEAR_UNDERSTANDING', 'ASSISTED_COMPLETION'}:
        raise PermissionDenied('Transfer Check requires an acceptable Teach-Back.')
    return transition_session(learning_session, WorkflowState.TRANSFER_TASK)


def get_demo_session(*, browser_session_key, exercise):
    return get_or_create_demo_session(
        browser_session_key=browser_session_key,
        topic=exercise.activity.concept.topic,
        activity=exercise.activity,
    )


@transaction.atomic
def open_session(learning_session):
    """Put a new session, or one saved by the older seven-step flow, on a step that still exists."""
    locked_session = LearningSession.objects.select_for_update().get(pk=learning_session.pk)
    if locked_session.current_state == WorkflowState.TOPIC_SELECTED:
        transition_session(locked_session, WorkflowState.DIAGNOSTIC_QUIZ)
    if locked_session.current_state == WorkflowState.DIAGNOSTIC_QUIZ:
        transition_session(locked_session, WorkflowState.FIRST_ATTEMPT)
    if locked_session.current_state == WorkflowState.RESPONSE_EVALUATION:
        transition_session(locked_session, WorkflowState.DIAGNOSIS)
    if locked_session.current_state == WorkflowState.DIAGNOSIS:
        transition_session(locked_session, WorkflowState.GUIDED_REVISION)
    learning_session.current_state = locked_session.current_state
    return learning_session


@transaction.atomic
def reset_demo_session(*, browser_session_key, exercise):
    LearningSession.objects.filter(
        browser_session_key=browser_session_key,
        activity=exercise.activity,
        ended_at__isnull=True,
    ).update(ended_at=timezone.now(), active_slot=None)
