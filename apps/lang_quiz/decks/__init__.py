"""Word decks for the languages Trellis teaches: metadata, loading, validation.

Each language is one JSON file next to this module, `<code>.json`. Check them with
`python manage.py validate_language_decks`.
"""
import json
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

DECK_DIR = Path(__file__).resolve().parent


@dataclass(frozen=True)
class Language:
    code: str
    native_name: str
    name_en: str  # Also the msgid used to translate the name in templates.
    level: str
    speech_tag: str  # BCP 47 tag for the browser's speech synthesis.
    glyph: str
    reading_label: str  # msgid: what the `reading` field holds.


LANGUAGES = {
    language.code: language for language in (
        Language('en', 'English', 'English', 'CEFR A1–A2', 'en-US', 'Aa', 'IPA'),
        Language('ja', '日本語', 'Japanese', 'JLPT N5', 'ja-JP', 'あ', 'Kana'),
        Language('zh', '中文', 'Chinese', 'HSK 1–2', 'zh-CN', '中', 'Pinyin'),
        Language('ko', '한국어', 'Korean', 'TOPIK I', 'ko-KR', '한', 'Romanization'),
        Language('fr', 'Français', 'French', 'CEFR A1', 'fr-FR', 'Ç', 'IPA'),
        Language('de', 'Deutsch', 'German', 'CEFR A1', 'de-DE', 'ß', 'IPA'),
        Language('es', 'Español', 'Spanish', 'CEFR A1', 'es-ES', 'Ñ', 'IPA'),
    )
}

# Every deck has the same ten lessons, in this order, with ten words each.
LESSONS = {
    'greetings': {'vi': 'Chào hỏi', 'en': 'Greetings'},
    'people': {'vi': 'Con người và gia đình', 'en': 'People and family'},
    'numbers': {'vi': 'Số đếm', 'en': 'Numbers'},
    'time': {'vi': 'Thời gian', 'en': 'Time'},
    'food': {'vi': 'Đồ ăn và thức uống', 'en': 'Food and drink'},
    'things': {'vi': 'Đồ vật quanh ta', 'en': 'Everyday things'},
    'places': {'vi': 'Địa điểm và đi lại', 'en': 'Places and transport'},
    'verbs': {'vi': 'Hành động', 'en': 'Actions'},
    'adjectives': {'vi': 'Tính chất', 'en': 'Descriptions'},
    'study-work': {'vi': 'Học tập và công việc', 'en': 'Study and work'},
}
WORDS_PER_LESSON = 10
PARTS_OF_SPEECH = {
    'noun', 'verb', 'adjective', 'adverb', 'phrase', 'number', 'pronoun', 'interjection',
}
TEXT_LANGUAGES = ('vi', 'en')


@lru_cache(maxsize=None)
def load_deck(code):
    """{lesson_slug: [word, ...]} in lesson order."""
    data = json.loads((DECK_DIR / f'{code}.json').read_text(encoding='utf-8'))
    return {slug: data['lessons'][slug] for slug in LESSONS}


def _bilingual_errors(value, where):
    if not isinstance(value, dict) or set(value) != set(TEXT_LANGUAGES):
        return [f'{where}: expected exactly the keys vi and en']
    return [f'{where}.{key}: empty' for key in TEXT_LANGUAGES if not str(value[key]).strip()]


def validate_deck(code, data):
    """Every problem found in one parsed deck file, as readable strings."""
    errors = []
    lessons = data.get('lessons', {})
    if list(lessons) != list(LESSONS):
        errors.append(f'{code}: lessons must be exactly {list(LESSONS)}, in order')
    seen = {'term': {}, 'vi': {}, 'en': {}}
    for slug, words in lessons.items():
        if len(words) != WORDS_PER_LESSON:
            errors.append(f'{code}/{slug}: {len(words)} words, expected {WORDS_PER_LESSON}')
        for index, word in enumerate(words, start=1):
            where = f'{code}/{slug}-{index:02d}'
            expected = {'term', 'reading', 'roman', 'pos', 'meaning', 'example', 'why', 'parts'}
            if set(word) != expected:
                errors.append(f'{where}: keys differ from the schema: {sorted(set(word) ^ expected)}')
                continue
            if not word['term'].strip() or not word['reading'].strip():
                errors.append(f'{where}: term and reading are required')
            if word['pos'] not in PARTS_OF_SPEECH:
                errors.append(f'{where}: unknown pos {word["pos"]!r}')
            if code == 'ja' and not word['roman'].strip():
                errors.append(f'{where}: Japanese words need romaji in roman')
            errors += _bilingual_errors(word['meaning'], f'{where}.meaning')
            errors += _bilingual_errors(word['why'], f'{where}.why')
            example = word['example']
            if set(example) != {'text', 'reading', 'vi', 'en'}:
                errors.append(f'{where}.example: needs text, reading, vi and en')
            elif not all(example[key].strip() for key in ('text', 'vi', 'en')):
                errors.append(f'{where}.example: text, vi and en are required')
            elif code in {'ja', 'zh', 'ko'} and not example['reading'].strip():
                errors.append(f'{where}.example.reading: required for {code}')
            for part in word['parts']:
                if set(part) != {'text', 'vi', 'en'} or not all(str(v).strip() for v in part.values()):
                    errors.append(f'{where}.parts: each part needs text, vi and en')
            # Duplicates would make a multiple-choice question ambiguous.
            for kind, value in (
                ('term', word['term']), ('vi', word['meaning'].get('vi', '')),
                ('en', word['meaning'].get('en', '')),
            ):
                key = value.strip().casefold()
                if key in seen[kind]:
                    errors.append(f'{where}: {kind} {value!r} already used by {seen[kind][key]}')
                seen[kind][key] = where
    return errors
