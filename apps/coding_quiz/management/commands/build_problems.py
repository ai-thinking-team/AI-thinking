from django.core.management.base import BaseCommand, CommandError

from apps.coding_quiz import problems
from apps.coding_quiz.problems import build


class Command(BaseCommand):
    help = "Run the reference solutions of the exercises and write problems.json"
    requires_system_checks = []

    def handle(self, *args, **options):
        try:
            build.write()
        except build.ProblemError as error:
            raise CommandError(str(error)) from None
        problems.groups.cache_clear()
        count = sum(len(group.problems) for group in problems.groups())
        self.stdout.write(self.style.SUCCESS(f"{count} exercises written to {problems.BUILT}."))
