"""What learners hand in, and the help they get.

The exercises are files (see `problems/`), so a submission names its exercise by id.
"""
from django.db import models
from django.utils.translation import gettext_lazy as _

from apps.learning_core.models import LearningActivity, LearningSession


class Submission(models.Model):
    class Verdict(models.TextChoices):
        """The codes that contest judges use."""
        ACCEPTED = 'AC', _('Accepted')
        WRONG_ANSWER = 'WA', _('Wrong answer')
        TIME_LIMIT = 'TLE', _('Time limit exceeded')
        MEMORY_LIMIT = 'MLE', _('Memory limit exceeded')
        OUTPUT_LIMIT = 'OLE', _('Output limit exceeded')
        RUNTIME_ERROR = 'RTE', _('Runtime error')
        COMPILE_ERROR = 'CE', _('Compile error')
        INTERNAL_ERROR = 'IE', _('Not judged')

    # Whose it is; see apps/accounts/learners.py.
    learner = models.CharField(max_length=40)
    problem = models.CharField(max_length=20)
    language = models.CharField(max_length=12)
    source = models.TextField()
    verdict = models.CharField(max_length=3, choices=Verdict.choices)
    passed = models.PositiveSmallIntegerField(default=0)
    total = models.PositiveSmallIntegerField(default=0)
    # Every exercise is worth one point, shared equally among its tests.
    points = models.FloatField(default=0)
    # Of the slowest and of the largest test.
    time_ms = models.PositiveIntegerField(null=True, blank=True)
    memory_kb = models.PositiveIntegerField(null=True, blank=True)
    # One {verdict, time, memory} per test; failed ones also say what went wrong. See judging.py.
    cases = models.JSONField(default=list, blank=True)
    # What the compiler said, or why nothing was judged.
    message = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ('-pk',)
        indexes = [
            models.Index(fields=('learner', 'problem')),
            models.Index(fields=('problem', 'verdict')),
        ]

    def __str__(self):
        return f'#{self.pk} {self.problem} {self.verdict}'


class CoachMessage(models.Model):
    """One step of help. Each further step needs a changed program; see coach.py."""
    class Step(models.IntegerChoices):
        QUESTION = 1, _('A question')
        HINT = 2, _('A hint')
        IDEA = 3, _('The idea')
        SOLUTION = 4, _('The solution')

    submission = models.ForeignKey(Submission, on_delete=models.CASCADE, related_name='coach_messages')
    step = models.PositiveSmallIntegerField(choices=Step.choices)
    # How the learner described their own program, if they did.
    note = models.TextField(blank=True)
    text = models.TextField(blank=True)
    from_ai = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ('pk',)
        constraints = [models.UniqueConstraint(fields=('submission', 'step'), name='unique_submission_step')]

    def __str__(self):
        return f'{self.get_step_display()} for #{self.submission_id}'


class Explanation(models.Model):
    """Why an accepted program works, in the learner's own words. Optional."""
    submission = models.ForeignKey(Submission, on_delete=models.CASCADE, related_name='explanations')
    text = models.TextField()
    # Empty when no AI could check it.
    understood = models.BooleanField(null=True, blank=True)
    feedback = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ('pk',)

    def __str__(self):
        return f'Explanation of #{self.submission_id}'


# The first version of Coding asked for Python functions and kept its work in the tables below and in
# learning_core. Nothing uses them any more; they stay because deleting them would delete that work.


class CodingPlanEvidence(models.Model):
    learning_session = models.OneToOneField(
        LearningSession,
        on_delete=models.CASCADE,
        related_name='coding_plan',
    )
    activity = models.ForeignKey(
        LearningActivity,
        on_delete=models.SET_NULL,
        null=True,
        related_name='coding_plans',
    )
    solution_plan = models.TextField()
    predicted_output = models.TextField()
    created_at = models.DateTimeField(auto_now_add=True)


class CodingExercise(models.Model):
    activity = models.OneToOneField(
        LearningActivity,
        on_delete=models.CASCADE,
        related_name='coding_exercise',
    )
    slug = models.SlugField(unique=True)
    language = models.CharField(max_length=20, default='python', editable=False)
    difficulty = models.CharField(max_length=20, default='beginner')
    display_order = models.PositiveIntegerField(default=0)
    starter_code = models.TextField(blank=True)
    public_test_description = models.TextField(blank=True)
    public_test_ids = models.JSONField(default=list, blank=True)
    hidden_test_ids = models.JSONField(default=list, blank=True)
    transfer_prompt = models.TextField(blank=True)
    transfer_test_ids = models.JSONField(default=list, blank=True)
    transfer_activity = models.ForeignKey(
        LearningActivity,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='source_coding_exercises',
    )
    active = models.BooleanField(default=True)

    class Meta:
        ordering = ('display_order', 'pk')
