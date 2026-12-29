"""Turns an uploaded school document into plain text units.

Uploads are hostile until proven otherwise: the type is checked against the
content, and every step is bounded by size, page count and time so that one
file cannot exhaust the small server this runs on. Nothing here is stored;
callers keep the returned text only.
"""

import logging
import os
import re
import threading
import time
import unicodedata
import zipfile
from collections import Counter
from contextlib import nullcontext
from dataclasses import dataclass, field
from xml.etree import ElementTree

import docx
import pypdf
from django.utils.translation import gettext as _
from docx.oxml.ns import qn


logger = logging.getLogger(__name__)

ACCEPTED_EXTENSIONS = ('.pdf', '.pptx', '.docx', '.txt', '.md')
MAX_FILE_BYTES = 10 * 1024 * 1024
MAX_PAGES = 300
# Reading stops here and the document is marked as truncated. Pages are read
# in an order that spreads over the file, so an early stop thins the coverage
# out instead of dropping the end.
MAX_READING_SECONDS = 30
# .docx and .pptx are zip files. Pictures only count for .docx, because
# python-docx loads every part of the file while the .pptx reader skips them.
MAX_UNPACKED_BYTES = 60 * 1024 * 1024
MAX_XML_PART_BYTES = 12 * 1024 * 1024
MAX_ZIP_ENTRIES = 5000
MAX_TEXT_CHARS = 600_000
MIN_TEXT_CHARS = 60
MAX_HEADING_CHARS = 100

PDF_LIMITS = {
    'zlib_maximum_output_length': 25_000_000,
    'lzw_maximum_output_length': 25_000_000,
    'run_length_maximum_output_length': 25_000_000,
    'array_based_stream_maximum_output_length': 25_000_000,
    'stream_decoding_work_maximum_length': 60_000_000,
    'stream_parsing_work_maximum_count': 500_000,
    'xform_maximum_invocations_per_extraction': 300,
}

# One document is parsed at a time: parsing is the memory peak of the app.
_reading_slot = threading.BoundedSemaphore(1)
READING_SLOT_WAIT_SECONDS = 20


class ExtractionError(ValueError):
    """The file cannot be used; the message tells the learner what to do."""


@dataclass
class Unit:
    """A slide, a page or the text under one heading."""
    lines: list = field(default_factory=list)
    heading: str = ''
    # 1 = chapter, 2 and up = smaller headings, 0 = continues what came before.
    level: int = 0
    starts_file: bool = False

    @property
    def text(self):
        head = [f'## {self.heading}'] if self.heading else []
        return '\n'.join(head + self.lines)


@dataclass
class Extraction:
    units: list
    # Text that exists in the file was left out.
    truncated: bool = False
    # Pages with pictures but no text, or that could not be read.
    skipped_pages: int = 0


# --- Cleaning ---------------------------------------------------------------

CJK = r'\u3005\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff\uff66-\uff9f'
_CJK_CHAR = re.compile(f'[{CJK}]')
_CJK_GAP = re.compile(f'(?<=[{CJK}])[ ]+(?=[{CJK}])')
# Lone surrogates cannot be stored, controls and private-use glyphs cannot be read.
_UNREADABLE = re.compile(
    r'[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f\u00ad\u200b-\u200f\u202a-\u202e\u2060-\u2069'
    r'\ud800-\udfff\ue000-\uf8ff\ufeff\ufffc-\uffff]'
)
# Ligatures and the radical look-alikes that Japanese PDFs contain. The rest of
# NFKC is avoided on purpose: it would turn x² into x2.
_COMPATIBILITY = re.compile('[\u2e80-\u2fdf\ufb00-\ufb06]')
_BULLET = re.compile(
    r'^\s*(?:[•●○◦▪▫■□◆◇►▶➢➤✓✔❖‣⁃∙⬥\uf000-\uf0ff]\s*|[・·]\s*|[*\-–—+o]\s+)(?=\S)'
)
_JA_NUMBER = re.compile(r'^第\s*([0-9０-９一二三四五六七八九十百]+)\s*([章部回課編節])\s*')
_TOC_LINE = re.compile(r'(?:\.\s?){4,}\s*\d*\s*$|…{2,}\s*\d*\s*$|・{4,}\s*\d*\s*$')
_SENTENCE_END = '.!?。！？…'
_CLAUSE_END = _SENTENCE_END + ':：;；'


def is_cjk(char):
    return bool(_CJK_CHAR.match(char))


def clean_text(value):
    """One line of readable, storable text."""
    value = unicodedata.normalize('NFC', str(value))
    value = _COMPATIBILITY.sub(lambda match: unicodedata.normalize('NFKC', match.group()), value)
    value = re.sub(r'[\t\r\n\v\f\u2028\u2029]', ' ', value)
    value = re.sub(r'\s+', ' ', _UNREADABLE.sub('', value)).strip()
    gaps = len(_CJK_GAP.findall(value))
    if gaps and gaps * 5 > len(_CJK_CHAR.findall(value)):
        value = _CJK_GAP.sub('', value)
    return value


def _clean_line(value):
    line = clean_text(_BULLET.sub('', value, count=1))
    return _JA_NUMBER.sub(lambda match: f'第{match.group(1)}{match.group(2)} ', line).strip()


# --- Headings ---------------------------------------------------------------

_CHAPTER_WORDS = ('chương', 'phần', 'bài', 'chapter', 'part', 'unit', 'lesson', 'lecture', 'module')
CHAPTER = re.compile(rf'^(?:{"|".join(_CHAPTER_WORDS)})\s+(?:\d{{1,3}}|[ivxlc]{{1,6}})\b', re.IGNORECASE)
_CHAPTER_LABEL = re.compile(CHAPTER.pattern + r'\W*$', re.IGNORECASE)
_SMALL_SECTION = re.compile(r'^(?:mục|section|tiết|§)\s*\d', re.IGNORECASE)
JA_HEADING = re.compile(r'^第\s*[0-9０-９一二三四五六七八九十百]+\s*([章部回課編節])')
_NUMBERED = re.compile(r'^(\d{1,2}(?:\.\d{1,2}){0,3})[.)．]?\s+(\S.*)$')
# The number in front of a heading.
NUMBERING = re.compile(r'^(?:\d{1,2}(?:\.\d{1,2})*[.)]?|[IVX]{1,5}\.)\s+(?=\S)')
INSTITUTION = re.compile(
    r'^(?:trường|đại học|học viện|bộ giáo dục|bộ môn|khoa|sở|university|faculty|department|school|college|institute)\b|'
    r'\b(?:university|college|institute)$|(?:大学|学部|学科|高校|高等学校)$', re.IGNORECASE)
_ROMAN = re.compile(r'^(?:[IVX]{1,5})\.\s+\S')


def heading_level(line, neighbours=()):
    """0 for body text, else the depth of the heading the line looks like."""
    if not line or len(line) > MAX_HEADING_CHARS or line[-1] in '.。,、;；!！…':
        return 0
    if CHAPTER.match(line):
        return 1
    japanese = JA_HEADING.match(line)
    if japanese:
        return 2 if japanese.group(1) == '節' else 1
    if _SMALL_SECTION.match(line):
        return 2
    if _ROMAN.match(line):
        return 2
    numbered = _NUMBERED.match(line)
    if numbered:
        number, title = numbered.groups()
        if not title[0].isalpha() or title[0].islower():
            return 0
        depth = number.count('.') + 1
        # "1. …" directly above or below "2. …" is a list, not two headings.
        if depth == 1 and any(
            other and (match := _NUMBERED.match(other)) and '.' not in match.group(1)
            for other in neighbours
        ):
            return 0
        return depth + 1
    if line.isupper() and len(line.split()) >= 2 and sum(char.isalpha() for char in line) >= 8:
        return 2
    return 0


def _stands_out(line, previous, following):
    """A short line on its own between finished text and a paragraph is a heading."""
    if len(line) > 60 or line[-1] in _CLAUSE_END.replace('?', '').replace('？', '') + ',、' or line[0].islower():
        return False
    if '|' in line or (previous and previous[-1] not in _SENTENCE_END):
        return False
    paragraph = 30 if following and is_cjk(following[0]) else 80
    return len(following) >= max(paragraph, len(line) * 1.5) and sum(map(str.isalpha, line)) >= len(line) * 0.6


def _units_from_lines(lines, *, first_level=0, levels=None):
    """Split running text into units at its headings."""
    units = [Unit(level=first_level)]
    for index, line in enumerate(lines):
        if levels is not None:
            level = levels[index]
        else:
            previous = lines[index - 1] if index and units[-1].lines else ''
            following = lines[index + 1] if index + 1 < len(lines) else ''
            level = heading_level(line, (previous, following)) or (
                3 if _stands_out(line, previous, following) else 0
            )
        current = units[-1]
        if (
            current.heading and not current.lines and _CHAPTER_LABEL.match(current.heading)
            and len(line) <= 80 and line[-1] not in _CLAUSE_END
        ):
            # "Chapter 1" on one line and its name on the next.
            current.heading = f'{current.heading.rstrip(" .:")}: {line}'
        elif level:
            units.append(Unit(heading=line, level=level))
        else:
            current.lines.append(line)
    return [unit for unit in units if unit.heading or unit.lines]


# --- Running headers, footers and page numbers ------------------------------

_PAGE_LABEL = r'(?:page|trang|slide|p\.|pg\.?)'
_PAGE_NUMBER_LINE = re.compile(
    rf'^\W*(?P<label>{_PAGE_LABEL})?\s*(?P<number>\d{{1,4}})\s*'
    r'(?:(?:/|of|trên)\s*(?P<total>\d{1,4})|(?P<suffix>ページ|頁))?\W*$',
    re.IGNORECASE,
)
_EDGE_NUMBERS = re.compile(r'^\W*(\d{1,4})\b|\b(\d{1,4})\W*$')
_EDGE_LINES = 2


def _edges(lines):
    return [
        index for index, line in enumerate(lines)
        if (index < _EDGE_LINES or index >= len(lines) - _EDGE_LINES) and len(line) <= 1000
    ]


def _drop_running_lines(pages, *, share):
    """Remove lines repeated at the edges of pages, and page numbers.

    `pages` maps page index to its lines; `share` is how much of the document a
    line must appear on to count as a running header.
    """
    offsets = Counter()
    for page, lines in pages.items():
        found = set()
        for index in _edges(lines):
            whole = _PAGE_NUMBER_LINE.match(lines[index])
            if whole:
                found.add(int(whole['number']) - page)
            else:
                for match in _EDGE_NUMBERS.finditer(lines[index]):
                    found.add(int(match.group(1) or match.group(2)) - page)
        offsets.update(found)
    offset, seen = offsets.most_common(1)[0] if offsets else (1, 0)
    if seen < 3 or seen * 2 < len(pages):
        offset = 1

    def running_key(page, line):
        """The line without its page number, or None when nothing else is left."""
        whole = _PAGE_NUMBER_LINE.match(line)
        if whole and int(whole['number']) == page + offset:
            certain = whole['label'] or whole['suffix'] or not whole['total'] or seen >= 3
            if certain or int(whole['total']) == len(pages):
                return None
        key = re.sub(rf'^\W*{page + offset}\b|\b{page + offset}\W*$', '', line)
        key = re.sub(rf'\W*\b{_PAGE_LABEL}\s*$', '', key, flags=re.IGNORECASE).strip(' |-–—').casefold()
        # "Chapter 1", "Chapter 2": the number is the point of the line.
        return line.casefold() if not key or key in _CHAPTER_WORDS else key

    counts = Counter()
    for page, lines in pages.items():
        counts.update({running_key(page, lines[index]) for index in _edges(lines)})
    needed = max(3, len(pages) * share)
    running = [key for key, count in counts.items() if count >= needed and key and len(key) >= 6]
    kept_once = set()
    cleaned = {}
    for page, lines in sorted(pages.items()):
        edges = set(_edges(lines))
        kept = []
        for index, line in enumerate(lines):
            if index in edges:
                key = running_key(page, line)
                if key is None:
                    continue
                if counts[key] >= needed:
                    # A chapter title used as running header still names the chapter once.
                    if not heading_level(line) or key in kept_once:
                        continue
                    kept_once.add(key)
                for text in running:
                    # A footer that the PDF reader glued to the last sentence.
                    start = line.casefold().rfind(text)
                    if start > 0 and line[start - 1] in _SENTENCE_END + ')）' and len(line) - start - len(text) <= 5:
                        line = line[:start]
            kept.append(line)
        cleaned[page] = kept
    return cleaned


# --- PDF --------------------------------------------------------------------

def _joins(previous, previous_length, line, longest):
    """How a wrapped line attaches to the one above: '' or ' ', or None if it does not."""
    if not previous or previous[-1] in _CLAUSE_END or heading_level(line):
        return None
    if previous[-1] == '、':
        return ''
    if previous[-1] == ',' and line[0].islower():
        return ' '
    if is_cjk(previous[-1]) and is_cjk(line[0]):
        return '' if longest >= 15 and previous_length >= longest * 0.85 else None
    if line[0].islower() and previous_length >= longest * 0.55:
        return ' '
    return ' ' if longest >= 50 and previous_length >= longest * 0.85 else None


def _join_wrapped_lines(raw_lines):
    """Undo the line wrapping of a PDF page, keeping bullets and headings apart."""
    cleaned = [(bool(_BULLET.match(raw)), _clean_line(raw)) for raw in raw_lines]
    cleaned = [(bullet, line) for bullet, line in cleaned if line]
    longest = max((len(line) for _bullet, line in cleaned), default=0)
    joined = []
    previous_length = 0
    for bullet, line in cleaned:
        glue = None
        if joined and not bullet and not heading_level(joined[-1]):
            glue = _joins(joined[-1], previous_length, line, longest)
        if glue is None:
            joined.append(line)
        elif joined[-1].endswith('-') and joined[-1][-2:-1].isalpha() and line[0].islower():
            joined[-1] = joined[-1][:-1] + line
        else:
            joined[-1] += glue + line
        previous_length = len(line)
    return joined


def spread_order(count):
    """0..count-1 ordered so that any prefix is spread over the whole range."""
    order = []
    seen = set()
    step = 1
    while step < count:
        step *= 2
    while step >= 1:
        for index in range(0, count, step):
            if index not in seen:
                seen.add(index)
                order.append(index)
        step //= 2
    return order


def _pdf_limits():
    try:
        from pypdf import apply_configuration
    except ImportError:  # pypdf 6 has its limits built in
        return nullcontext()
    return apply_configuration(**PDF_LIMITS)


def _has_picture(page):
    try:
        objects = page['/Resources'].get_object().get('/XObject', {}).get_object()
        return any(objects[name].get_object().get('/Subtype') == '/Image' for name in objects)
    except Exception:
        return False


def _read_pdf(stream, name, deadline):
    try:
        reader = pypdf.PdfReader(stream)
        if reader.is_encrypted and not reader.decrypt(''):
            raise ExtractionError(_protected_message(name))
        page_count = len(reader.pages)
    except pypdf.errors.DependencyError as exc:  # an encryption this server cannot open
        raise ExtractionError(_protected_message(name)) from exc
    _check_page_count(page_count, name)

    pages = {}
    slides = 0
    skipped = 0
    truncated = False
    for index in spread_order(page_count):
        if time.monotonic() > deadline:
            truncated = True
            break
        try:
            page = reader.pages[index]
            raw = page.extract_text() or ''
            slides += page.mediabox.width > page.mediabox.height
        except Exception as exc:  # a hostile or broken page must not lose the others
            logger.info('Skipped an unreadable PDF page (%s).', type(exc).__name__)
            skipped += 1
            continue
        lines = _join_wrapped_lines(raw.splitlines()[:2000])
        if lines:
            pages[index] = lines
        else:
            skipped += _has_picture(page)
    if not pages:
        if skipped or page_count:
            raise ExtractionError(_no_text_message(name))
        raise ExtractionError(_damaged_message(name))

    is_deck = slides * 2 > len(pages)
    units = []
    for _index, lines in _drop_running_lines(pages, share=0.5 if is_deck else 0.15).items():
        lines = [line for line in lines if len(line) > 300 or not _TOC_LINE.search(line)]
        if is_deck:
            units.extend(_slide_units(lines))
        else:
            units.extend(_units_from_lines(lines))
    return Extraction(units, truncated=truncated, skipped_pages=skipped)


def _slide_units(lines, title=''):
    if not title and lines and len(lines[0]) <= MAX_HEADING_CHARS and lines[0][-1] not in '.。;；,、':
        title, lines = lines[0], lines[1:]
        if title[-1] in '-–—,&/(' and lines and len(lines[0]) <= MAX_HEADING_CHARS - len(title):
            title, lines = f'{title} {lines[0]}', lines[1:]
    if not title and not lines:
        return []
    return [Unit(lines=list(lines), heading=title, level=(heading_level(title) or 2) if title else 0)]


# --- Office files -----------------------------------------------------------

_W = '{http://schemas.openxmlformats.org/wordprocessingml/2006/main}'
_A = '{http://schemas.openxmlformats.org/drawingml/2006/main}'
_P = '{http://schemas.openxmlformats.org/presentationml/2006/main}'
_M = '{http://schemas.openxmlformats.org/officeDocument/2006/math}'
_R = '{http://schemas.openxmlformats.org/officeDocument/2006/relationships}'
_MC = '{http://schemas.openxmlformats.org/markup-compatibility/2006}'
_PACKAGE = '{http://schemas.openxmlformats.org/package/2006/relationships}'


class _NoDoctypeBuilder(ElementTree.TreeBuilder):
    """Office files never declare a DTD; entity bombs always do."""

    def doctype(self, name, pubid, system):
        raise ElementTree.ParseError('A document type declaration is not allowed.')


def _is_xml(entry):
    return entry.filename.lower().endswith(('.xml', '.rels'))


def _open_package(stream, name, main_part, *, loads_everything=False):
    package = zipfile.ZipFile(stream)
    entries = package.infolist()
    if any(entry.flag_bits & 0x1 for entry in entries):
        raise ExtractionError(_protected_message(name))
    if (
        len(entries) > MAX_ZIP_ENTRIES
        or sum(entry.file_size for entry in entries if loads_everything or _is_xml(entry)) > MAX_UNPACKED_BYTES
        or any(entry.file_size > MAX_XML_PART_BYTES for entry in entries if _is_xml(entry))
    ):
        raise ExtractionError(_(
            '“%(name)s” is too large once unpacked. Split it into smaller files or export it as PDF.'
        ) % {'name': name})
    if main_part not in package.namelist():
        raise ExtractionError(_mismatch_message(name))
    return package


def _xml_text(element):
    """Visible text of a paragraph, equations included, without duplicated fallbacks."""
    pieces = []
    stack = [element]
    while stack:
        node = stack.pop()
        if node.tag in (f'{_MC}Fallback', f'{_W}instrText', f'{_W}del'):
            continue
        if node.tag in (f'{_W}t', f'{_A}t', f'{_M}t'):
            pieces.append(node.text or '')
        elif node.tag in (f'{_W}tab', f'{_W}br', f'{_W}cr', f'{_A}br'):
            pieces.append(' ')
        elif node.tag in (f'{_W}p', f'{_A}p') and pieces:
            pieces.append(' ')
        stack.extend(reversed(node))
    return ''.join(pieces)


def _table_lines(rows):
    lines = []
    for cells in rows:
        cells = [cell for cell in map(_clean_line, cells) if cell]
        if cells:
            lines.append(': '.join(cells) if len(cells) == 2 else ' | '.join(cells))
    return lines


def _read_pptx(stream, name, deadline):
    package = _open_package(stream, name, 'ppt/presentation.xml')
    names = set(package.namelist())

    def parse(part):
        with package.open(part) as handle:
            return ElementTree.parse(handle, parser=ElementTree.XMLParser(target=_NoDoctypeBuilder())).getroot()

    def relations(part):
        folder, _slash, filename = part.rpartition('/')
        rels = f'{folder}/_rels/{filename}.rels'
        if rels not in names:
            return []
        found = []
        for relation in parse(rels).iter(f'{_PACKAGE}Relationship'):
            target = relation.get('Target', '')
            path = target.lstrip('/') if target.startswith('/') else os.path.normpath(f'{folder}/{target}')
            if relation.get('TargetMode') != 'External' and path in names:
                found.append((relation.get('Id'), relation.get('Type', '').rpartition('/')[2], path))
        return found

    targets = {key: path for key, kind, path in relations('ppt/presentation.xml') if kind == 'slide'}
    slide_parts = [
        targets[slide.get(f'{_R}id')]
        for slide in parse('ppt/presentation.xml').iter(f'{_P}sldId')
        if slide.get(f'{_R}id') in targets
    ]
    _check_page_count(len(slide_parts), name)

    slides = {}
    titles = {}
    notes = {}
    skipped = 0
    truncated = False
    for index in spread_order(len(slide_parts)):
        if time.monotonic() > deadline:
            truncated = True
            break
        part = slide_parts[index]
        try:
            root = parse(part)
            title, lines = _slide_text(root)
            note_lines = []
            for _key, kind, path in relations(part):
                if kind == 'diagramData':  # SmartArt
                    lines.extend(filter(None, (_clean_line(_xml_text(p)) for p in parse(path).iter(f'{_A}p'))))
                elif kind == 'notesSlide':
                    note_lines = _slide_text(parse(path), notes=True)[1]
        except Exception as exc:  # one broken slide must not lose the others
            logger.info('Skipped an unreadable slide (%s).', type(exc).__name__)
            skipped += 1
            continue
        if not title and not lines and not note_lines:
            skipped += root.find(f'.//{_P}pic') is not None
            continue
        slides[index], titles[index], notes[index] = lines, title, note_lines
    if not slides:
        raise ExtractionError(_no_text_message(name))

    units = []
    for index, lines in _drop_running_lines(slides, share=0.5).items():
        # Notes stay behind the slide text, where they cannot be taken for a title.
        slide = _slide_units(lines, titles[index]) or ([Unit()] if notes[index] else [])
        for unit in slide:
            unit.lines.extend(notes[index])
        units.extend(slide)
    return Extraction(units, truncated=truncated, skipped_pages=skipped)


def _slide_text(root, *, notes=False):
    """(title, lines) of a slide, or of its speaker notes."""
    title = ''
    lines = []
    tree = root.find(f'{_P}cSld/{_P}spTree')
    stack = list(reversed(tree)) if tree is not None else []
    while stack:
        node = stack.pop()
        if node.tag == f'{_P}grpSp':
            stack.extend(reversed(node))
        elif node.tag == f'{_MC}AlternateContent':
            choice = node.find(f'{_MC}Choice')
            stack.extend(reversed(choice if choice is not None else []))
        elif node.tag == f'{_P}graphicFrame':
            for table in node.iter(f'{_A}tbl'):
                lines.extend(_table_lines(
                    [_xml_text(cell) for cell in row.iter(f'{_A}tc')] for row in table.iter(f'{_A}tr')
                ))
        elif node.tag == f'{_P}sp':
            placeholder = node.find(f'{_P}nvSpPr/{_P}nvPr/{_P}ph')
            kind = placeholder.get('type', 'body') if placeholder is not None else ''
            if kind in ('sldNum', 'dt', 'ftr', 'hdr', 'sldImg') or (notes and kind != 'body'):
                continue
            body = node.find(f'{_P}txBody')
            if body is None:
                continue
            paragraphs = [_clean_line(_xml_text(p)) for p in body.iter(f'{_A}p')]
            paragraphs = [paragraph for paragraph in paragraphs if paragraph]
            if kind in ('title', 'ctrTitle') and not title:
                title = ' '.join(paragraphs)[:MAX_HEADING_CHARS * 2]
            else:
                lines.extend(paragraphs)
    return title, lines


def _read_docx(stream, name, deadline):
    with _open_package(stream, name, 'word/document.xml', loads_everything=True) as package:
        if any(b'<!DOCTYPE' in package.read(entry) for entry in package.infolist() if _is_xml(entry)):
            raise ValueError('A document type declaration is not allowed.')
    stream.seek(0)
    document = docx.Document(stream)
    body = document.element.body
    style_names = {
        style.style_id: (style.name or '').casefold() for style in document.styles if style.style_id
    }

    lines = []
    levels = []
    truncated = False

    def add(line, level=0):
        if line:
            lines.append(line)
            levels.append(level)

    stack = list(reversed(body))
    while stack:
        if time.monotonic() > deadline:
            truncated = True
            break
        node = stack.pop()
        if node.tag == f'{_W}p':
            line = _clean_line(_xml_text(node))
            level = _docx_level(node, style_names, line)
            if level is not None:
                add(line, level)
        elif node.tag == f'{_W}tbl':
            for line in _table_lines(
                [_xml_text(cell) for cell in row.iterchildren(f'{_W}tc')]
                for row in node.iter(f'{_W}tr')
            ):
                add(line)
        elif node.tag == f'{_W}sdt':
            gallery = node.find(f'.//{_W}docPartGallery')
            if gallery is None or 'contents' not in gallery.get(qn('w:val'), '').casefold():
                content = node.find(f'{_W}sdtContent')
                stack.extend(reversed(content if content is not None else []))
    if not lines:
        raise ExtractionError(_no_text_message(name))
    if _WORD_TITLE in levels:
        # "Heading 1" is one step below the title of the document.
        levels = [1 if level == _WORD_TITLE else level and level + 1 for level in levels]
    if not any(levels):
        levels = None  # no styles were used, so go by how the lines read
    return Extraction(_units_from_lines(lines, levels=levels), truncated=truncated)


_WORD_TITLE = -1


def _docx_level(paragraph, style_names, line):
    """Heading depth of a Word paragraph; None when it belongs to the contents table."""
    style = ''
    properties = paragraph.pPr
    if properties is not None:
        if properties.pStyle is not None:
            style = style_names.get(properties.pStyle.val, '')
        if style.startswith('toc'):
            return None
        outline = properties.find(f'{_W}outlineLvl')
        if outline is not None and (outline.get(qn('w:val')) or '').isdigit():
            level = int(outline.get(qn('w:val'))) + 1
            if level <= 9 and len(line) <= MAX_HEADING_CHARS * 2:
                return level
    if len(line) > MAX_HEADING_CHARS * 2:
        return 0
    heading = re.match(r'heading (\d)', style)
    if heading:
        return int(heading.group(1))
    if style == 'title':
        return _WORD_TITLE
    # A short, fully bold paragraph is how most handouts mark a heading.
    if len(line) <= MAX_HEADING_CHARS and line and line[-1] not in '.。,、;；':
        runs = [run for run in paragraph.iter(f'{_W}r') if _xml_text(run).strip()]
        if runs and all(_is_bold(run) for run in runs):
            return heading_level(line) or 3
    return 0


def _is_bold(run):
    bold = run.find(f'{_W}rPr/{_W}b')
    return bold is not None and bold.get(qn('w:val'), '1') not in ('0', 'false', 'off')


# --- Plain text -------------------------------------------------------------

def _decode(data, name):
    if data.startswith((b'\xff\xfe', b'\xfe\xff')):
        encodings = ['utf-16']
    elif b'\x00' in data:
        raise ExtractionError(_mismatch_message(name))
    else:
        encodings = ['utf-8-sig', 'cp932', 'euc_jp', 'cp1258']
    for encoding in encodings:
        try:
            text = data.decode(encoding)
        except UnicodeDecodeError:
            continue
        if encoding in ('cp932', 'euc_jp') and not re.search('[\u3041-\u30fe]', text):
            continue
        controls = len(re.findall(r'[\x00-\x08\x0e-\x1f\x7f]', text))
        if controls * 100 <= len(text):
            return text
    raise ExtractionError(_(
        'The text in “%(name)s” could not be read. Save the file as UTF-8 and upload it again.'
    ) % {'name': name})


def _markdown_lines(text):
    lines = []
    levels = []
    in_code = False
    for raw in text.splitlines():
        if re.match(r'\s*(```|~~~)', raw):
            in_code = not in_code
            continue
        level = 0
        if not in_code and len(raw) <= 2000:
            heading = re.match(r'\s{0,3}(#{1,6})\s+(.*?)\s*#*\s*$', raw)
            if heading:
                level, raw = len(heading.group(1)), heading.group(2)
            elif lines and re.fullmatch(r'\s{0,3}(=+|-{3,})\s*', raw):
                if lines[-1] and not levels[-1] and '=' in raw:
                    levels[-1] = 1
                continue
            elif re.fullmatch(r'[\s|:\-]+', raw):
                raw = ''
            raw = re.sub(r'!\[[^\]]*\]\([^)]*\)', '', raw)
            raw = re.sub(r'\[([^\]]+)\]\([^)]*\)', r'\1', raw)
            raw = re.sub(r'(\*\*|__|`)(.+?)\1', r'\2', raw)
            raw = re.sub(r'^\s*(>\s*)+', '', raw)
            if raw.count('|') >= 2 and raw.strip().startswith('|'):
                raw = ' | '.join(cell.strip() for cell in raw.strip().strip('|').split('|') if cell.strip())
        line = _clean_line(raw)
        if line:
            lines.append(line)
            levels.append(level)
    return lines, levels


def _sampled(text):
    """Evenly spaced blocks of a text that is too long to read in full."""
    count = 40
    blocks = []
    for number in range(count):
        start = number * len(text) // count
        block = text[start:start + MAX_TEXT_CHARS // count]
        first, last = block.find('\n'), block.rfind('\n')
        # Drop the lines that were cut in half.
        blocks.append(block[first + 1 if number else 0:last] if first < last else block)
    return '\n'.join(blocks)


def _read_text(stream, name, deadline):
    text = _decode(stream.read(), name)
    truncated = len(text) > MAX_TEXT_CHARS
    if truncated:
        text = _sampled(text)
    if name.lower().endswith('.md'):
        lines, levels = _markdown_lines(text)
        units = _units_from_lines(lines, levels=levels if any(levels) else None)
    else:
        units = _units_from_lines(_join_wrapped_lines(text.splitlines()))
    return Extraction(units, truncated=truncated)


# --- Entry point ------------------------------------------------------------

_READERS = {
    '.pdf': _read_pdf, '.pptx': _read_pptx, '.docx': _read_docx, '.txt': _read_text, '.md': _read_text,
}


def _damaged_message(name):
    return _(
        '“%(name)s” is damaged and could not be read. Open it, save a new copy and upload that one.'
    ) % {'name': name}


def _protected_message(name):
    return _(
        '“%(name)s” is protected with a password. Save a copy without the password and upload that one.'
    ) % {'name': name}


def _mismatch_message(name):
    return _(
        'The content of “%(name)s” does not match its file type. Save it again as PDF, PowerPoint (.pptx) or '
        'Word (.docx).'
    ) % {'name': name}


def _no_text_message(name):
    return _(
        '“%(name)s” has no readable text; it looks like scanned pages or pictures. Upload the original slides or '
        'document, or run text recognition (OCR) on it first.'
    ) % {'name': name}


# Old Vietnamese fonts (.VnTime and friends) store accents as symbols, and some
# PDFs separate the accented letters from their words.
_LEGACY_FONT_WORD = re.compile(r'[A-Za-z][µ¸¶·¹©ªº»¼½¾¿®«¬¨]|[µ¸¶·¹©ªº»¼½¾¿®«¬¨][A-Za-z]|\(cid:\d+\)|\ufffd')
_STRAY_ACCENT = re.compile(r'[ạảấầẩẫậắằẳẵặẹẻẽếềểễệỉịọỏốồổỗộớờởỡợụủứừửữựỳỵỷỹ]')


def _is_garbled(units):
    words = [word for unit in units for line in (unit.heading, *unit.lines) for word in line.split()]
    legacy = sum(bool(_LEGACY_FONT_WORD.search(word)) for word in words)
    stray = sum(len(word) == 1 and word != 'ở' and bool(_STRAY_ACCENT.match(word)) for word in words)
    return legacy > len(words) * 0.15 or stray > len(words) * 0.05


def _check_page_count(count, name):
    if count > MAX_PAGES:
        raise ExtractionError(_(
            '“%(name)s” has more than %(limit)s pages. Upload only the chapters you are revising.'
        ) % {'name': name, 'limit': MAX_PAGES})


def _check_content(stream, extension, name):
    head = stream.read(1024)
    stream.seek(0)
    if extension in ('.pptx', '.docx') and head.startswith(b'\xd0\xcf\x11\xe0'):
        raise ExtractionError(_(
            '“%(name)s” is protected with a password or saved in an old Office format. Save it again as .pptx or '
            '.docx without a password.'
        ) % {'name': name})
    is_pdf = b'%PDF-' in head
    is_zip = head.startswith(b'PK\x03\x04')
    expected = {'.pdf': is_pdf, '.pptx': is_zip, '.docx': is_zip}.get(
        extension, not head.startswith((b'%PDF-', b'PK\x03\x04', b'\xd0\xcf\x11\xe0')),
    )
    if not expected:
        raise ExtractionError(_mismatch_message(name))


def _limit_text(units):
    """Keep memory bounded for absurdly dense files by thinning every unit evenly."""
    total = sum(len(unit.text) for unit in units)
    if total <= MAX_TEXT_CHARS:
        return False
    for unit in units:
        allowance = max(200, MAX_TEXT_CHARS * len(unit.text) // total)
        used = 0
        kept = []
        for line in unit.lines:
            if used + len(line) > allowance:
                kept.append(line[:allowance - used])
                break
            kept.append(line)
            used += len(line)
        unit.lines = [line for line in kept if line]
    return True


def display_name(upload):
    return clean_text(os.path.basename(upload.name or ''))[-120:] or 'file'


def check_upload(upload):
    """The checks that need no parsing, so that every file passes them first."""
    name = display_name(upload)
    if os.path.splitext(name)[1].lower() not in _READERS:
        raise ExtractionError(_(
            '“%(name)s” is not a supported file. Upload PDF, PowerPoint (.pptx), Word (.docx), .txt or .md files.'
        ) % {'name': name})
    if upload.size > MAX_FILE_BYTES:
        raise ExtractionError(_(
            '“%(name)s” is larger than %(limit)s MB. Remove large pictures or split it into parts.'
        ) % {'name': name, 'limit': MAX_FILE_BYTES // (1024 * 1024)})
    if not upload.size:
        raise ExtractionError(_('“%(name)s” is empty.') % {'name': name})


def _extract_file(upload, seconds):
    check_upload(upload)
    name = display_name(upload)
    extension = os.path.splitext(name)[1].lower()
    upload.seek(0)
    _check_content(upload, extension, name)
    try:
        with _pdf_limits():
            extraction = _READERS[extension](upload, name, time.monotonic() + seconds)
    except ExtractionError:
        raise
    except Exception as exc:  # broken files fail in every way the parsers can
        logger.info('Could not read an uploaded %s file (%s).', extension, type(exc).__name__)
        raise ExtractionError(_damaged_message(name)) from exc
    if not any(unit.heading or unit.lines for unit in extraction.units):
        raise ExtractionError(_no_text_message(name))
    if _is_garbled(extraction.units):
        raise ExtractionError(_(
            'The letters in “%(name)s” come out wrong because of its fonts. Upload the original PowerPoint or Word '
            'file, or convert the text to Unicode first.'
        ) % {'name': name})
    extraction.truncated |= _limit_text(extraction.units)
    extraction.units[0].starts_file = True
    return extraction


def extract_files(uploads):
    """Read the uploaded files as one document, or raise ExtractionError."""
    if not _reading_slot.acquire(timeout=READING_SLOT_WAIT_SECONDS):
        raise ExtractionError(_('The server is busy reading another document. Try again in a minute.'))
    try:
        combined = Extraction([])
        deadline = time.monotonic() + MAX_READING_SECONDS
        for position, upload in enumerate(uploads):
            # Files share the time allowance; what one does not use goes to the next.
            left = (deadline - time.monotonic()) / (len(uploads) - position)
            extraction = _extract_file(upload, max(2, left))
            combined.units.extend(extraction.units)
            combined.truncated |= extraction.truncated
            combined.skipped_pages += extraction.skipped_pages
    finally:
        _reading_slot.release()
    if sum(len(unit.text) for unit in combined.units) < MIN_TEXT_CHARS:
        raise ExtractionError(_(
            'There is too little text to summarise. Upload a document with at least a few sentences.'
        ))
    return combined
