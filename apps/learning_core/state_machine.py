from django.db import models
from django.utils.translation import gettext_lazy as _


class WorkflowState(models.TextChoices):
    TOPIC_SELECTED = 'TOPIC_SELECTED', _('Topic selected')
    DIAGNOSTIC_QUIZ = 'DIAGNOSTIC_QUIZ', _('Diagnostic quiz')
    FIRST_ATTEMPT = 'FIRST_ATTEMPT', _('First attempt')
    RESPONSE_EVALUATION = 'RESPONSE_EVALUATION', _('Response evaluation')
    DIAGNOSIS = 'DIAGNOSIS', _('Diagnosis')
    GUIDED_REVISION = 'GUIDED_REVISION', _('Guided revision')
    TEACH_BACK = 'TEACH_BACK', _('Teach-Back')
    TRANSFER_TASK = 'TRANSFER_TASK', _('Transfer task')
    MASTERED = 'MASTERED', _('Mastered')
    NEEDS_REVIEW = 'NEEDS_REVIEW', _('Needs review')


ALLOWED_TRANSITIONS = {
    WorkflowState.TOPIC_SELECTED: {WorkflowState.DIAGNOSTIC_QUIZ},
    WorkflowState.DIAGNOSTIC_QUIZ: {WorkflowState.FIRST_ATTEMPT},
    WorkflowState.FIRST_ATTEMPT: {WorkflowState.RESPONSE_EVALUATION},
    WorkflowState.RESPONSE_EVALUATION: {WorkflowState.DIAGNOSIS, WorkflowState.TEACH_BACK},
    WorkflowState.DIAGNOSIS: {WorkflowState.GUIDED_REVISION},
    WorkflowState.GUIDED_REVISION: {WorkflowState.RESPONSE_EVALUATION, WorkflowState.TEACH_BACK},
    WorkflowState.TEACH_BACK: {WorkflowState.GUIDED_REVISION, WorkflowState.TRANSFER_TASK},
    WorkflowState.TRANSFER_TASK: {WorkflowState.MASTERED, WorkflowState.NEEDS_REVIEW},
    WorkflowState.MASTERED: set(),
    WorkflowState.NEEDS_REVIEW: {WorkflowState.TOPIC_SELECTED},
}


class InvalidWorkflowTransition(ValueError):
    pass


def validate_transition(current_state, target_state):
    current = WorkflowState(current_state)
    target = WorkflowState(target_state)
    if target not in ALLOWED_TRANSITIONS[current]:
        raise InvalidWorkflowTransition(f'Cannot transition from {current} to {target}.')


def ai_assistance_allowed(state):
    return WorkflowState(state) in {WorkflowState.DIAGNOSIS, WorkflowState.GUIDED_REVISION}


def hints_allowed(state):
    return WorkflowState(state) == WorkflowState.GUIDED_REVISION
