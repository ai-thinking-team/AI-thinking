from django.contrib import admin

from .models import CoachMessage, Explanation, Submission


class ReadOnlyAdmin(admin.ModelAdmin):
    """Records of what happened: the owner can look at them and delete them."""
    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False


@admin.register(Submission)
class SubmissionAdmin(ReadOnlyAdmin):
    list_display = ('id', 'learner', 'problem', 'language', 'verdict', 'passed', 'total', 'created_at')
    list_filter = ('verdict', 'language')
    search_fields = ('learner', 'problem')


@admin.register(CoachMessage)
class CoachMessageAdmin(ReadOnlyAdmin):
    list_display = ('submission', 'step', 'from_ai', 'created_at')


@admin.register(Explanation)
class ExplanationAdmin(ReadOnlyAdmin):
    list_display = ('submission', 'understood', 'created_at')
