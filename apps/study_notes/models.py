import uuid

from django.db import models


class StudyDocument(models.Model):
    """The text of one upload. The uploaded files themselves are never kept."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    browser_session_key = models.CharField(max_length=40, db_index=True)
    title = models.CharField(max_length=200)
    source_names = models.JSONField(default=list)
    # Language the notes are written in, not necessarily that of the document.
    language = models.CharField(max_length=10)
    # The document was too long: every section keeps only part of its text.
    truncated = models.BooleanField(default=False)
    # Pages without selectable text (scans, pictures) or too damaged to read.
    skipped_pages = models.PositiveIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ('-created_at',)

    def __str__(self):
        return self.title


class StudySection(models.Model):
    class Status(models.TextChoices):
        PENDING = 'pending', 'Pending'
        READY = 'ready', 'Ready'

    class Source(models.TextChoices):
        AI = 'ai', 'AI'
        BASIC = 'basic', 'Basic'

    document = models.ForeignKey(StudyDocument, on_delete=models.CASCADE, related_name='sections')
    number = models.PositiveSmallIntegerField()
    title = models.CharField(max_length=200)
    source_text = models.TextField()
    status = models.CharField(max_length=10, choices=Status, default=Status.PENDING)
    source = models.CharField(max_length=10, choices=Source, blank=True)
    # Language the finished notes are in; basic notes keep the document's own.
    language = models.CharField(max_length=10, blank=True)
    points = models.JSONField(default=list)
    example = models.TextField(blank=True)
    terms = models.JSONField(default=list)
    narration = models.TextField(blank=True)
    # Set while a request writes the notes. A claim that was never finished
    # expires, so a request that died does not block the section.
    claim = models.UUIDField(null=True, blank=True)
    claimed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ('number',)
        constraints = [
            models.UniqueConstraint(fields=('document', 'number'), name='study_section_number_once'),
        ]

    def __str__(self):
        return f'{self.number}. {self.title}'


class StudyQuestion(models.Model):
    class Type(models.TextChoices):
        CHOICE = 'choice', 'Choice'
        SHORT = 'short', 'Short answer'

    class Result(models.TextChoices):
        CORRECT = 'correct', 'Correct'
        PARTLY = 'partly', 'Partly correct'
        WRONG = 'wrong', 'Wrong'

    section = models.ForeignKey(StudySection, on_delete=models.CASCADE, related_name='questions')
    number = models.PositiveSmallIntegerField()
    type = models.CharField(max_length=10, choices=Type)
    prompt = models.TextField()
    choices = models.JSONField(default=list)
    # The right choice, or a model answer; empty when the key points say it all.
    answer = models.TextField(blank=True)
    key_points = models.JSONField(default=list)
    explanation = models.TextField(blank=True)
    # The learner's latest answer; a document belongs to one browser only.
    result = models.CharField(max_length=10, choices=Result, blank=True)
    # The learner compares their answer with the key points themselves.
    self_check = models.BooleanField(default=False)
    answered_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ('section__number', 'number')
        constraints = [
            models.UniqueConstraint(fields=('section', 'number'), name='study_question_number_once'),
        ]

    def __str__(self):
        return self.prompt[:80]
