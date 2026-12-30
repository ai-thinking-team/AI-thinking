from django.db import migrations
from django.utils.text import slugify


def name_exercises(apps, schema_editor):
    """Every exercise needs a slug from the next migration on.

    This used to add the exercises of the first version of Coding as well. They are gone from the
    code; databases that already have them keep them.
    """
    CodingExercise = apps.get_model('coding_quiz', 'CodingExercise')
    used = set(CodingExercise.objects.exclude(slug__isnull=True).values_list('slug', flat=True))
    for exercise in CodingExercise.objects.filter(slug__isnull=True).select_related('activity'):
        base = slugify(exercise.activity.title) or f'exercise-{exercise.pk}'
        candidate = base
        suffix = 2
        while candidate in used:
            candidate = f'{base}-{suffix}'
            suffix += 1
        exercise.slug = candidate
        exercise.save(update_fields=('slug',))
        used.add(candidate)


class Migration(migrations.Migration):
    dependencies = [('coding_quiz', '0002_coding_catalog_schema')]
    operations = [migrations.RunPython(name_exercises, migrations.RunPython.noop)]
