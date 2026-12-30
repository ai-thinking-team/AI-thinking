from django.db import migrations


class Migration(migrations.Migration):
    """Sorted the exercises of the first version of Coding into topics; those are gone from the code."""
    dependencies = [('coding_quiz', '0006_assign_specialized_coding_concepts')]
    operations = []
