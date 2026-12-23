import json

from django.core.management.base import BaseCommand, CommandError

from apps.lang_quiz.decks import DECK_DIR, LANGUAGES, validate_deck


class Command(BaseCommand):
    help = 'Check the language deck files. Pass codes to check only some of them.'

    def add_arguments(self, parser):
        parser.add_argument('codes', nargs='*')

    def handle(self, *args, codes, **options):
        errors = []
        for code in codes or LANGUAGES:
            path = DECK_DIR / f'{code}.json'
            if not path.exists():
                errors.append(f'{code}: {path.name} is missing')
                continue
            try:
                errors += validate_deck(code, json.loads(path.read_text(encoding='utf-8')))
            except json.JSONDecodeError as exc:
                errors.append(f'{code}: invalid JSON: {exc}')
        if errors:
            raise CommandError('\n'.join(errors))
        self.stdout.write(self.style.SUCCESS('All decks are valid.'))
