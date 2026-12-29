"""Splits a document's units into 1-8 sections of related content."""

import re
from dataclasses import dataclass, replace

from .extraction import CHAPTER, CJK, INSTITUTION, JA_HEADING, NUMBERING


MAX_SECTIONS = 8
# Dense slides say this much in about five points. Measured by _weight(), not characters.
TARGET_WEIGHT = 1000
# A topic with less than this, or a single statement, is too thin for a section of its own.
THIN_WEIGHT = 130
# What one AI call receives at most.
MAX_SECTION_CHARS = 5000
MIN_UNIT_CHARS = 240
MAX_TITLE_CHARS = 80

_CJK = re.compile(f'[{CJK}]')
_SENTENCES = re.compile(r'(?<=[.!?…])\s+|(?<=[。！？])')
_STATEMENT_ENDS = re.compile(r'[.!?…。！？](?=\s|$)|(?<=[。！？])(?=.)')
# Slides that carry no theory.
_CLOSING = re.compile(r'^(?:xin )?(?:chân thành )?cảm ơn|^thanks?\b(?! to)|^ご清聴|^ありがとうございま', re.IGNORECASE)
_FILLER_HEADINGS = {
    'nội dung', 'nội dung chính', 'mục lục', 'nội dung bài học', 'tài liệu tham khảo', 'cảm ơn', 'xin cảm ơn',
    'hỏi đáp', 'hỏi và đáp', 'câu hỏi?', 'outline', 'agenda', 'contents', 'table of contents', 'overview of topics',
    'references', 'bibliography', 'thank you', 'thanks', 'questions?', 'q&a', '目次', 'アジェンダ', '参考文献', '質疑応答',
    'ご清聴ありがとうございました', '本日の内容', 'もくじ',
}
# Headings that open many documents without naming their subject.
_GENERIC_TITLES = _FILLER_HEADINGS | {
    'giới thiệu', 'mở đầu', 'lời mở đầu', 'lời nói đầu', 'đặt vấn đề', 'tổng quan', 'khái niệm', 'bài giảng', 'đề cương',
    'introduction', 'preface', 'foreword', 'abstract', 'overview', 'summary', 'lecture notes', 'untitled',
    'はじめに', '序論', '概要', 'まえがき',
}
# "Trees (cont.)", "Trees (2)" and "Trees 2/3" go on about Trees; "Chapter 2" does not.
_CONTINUED = re.compile(
    r'\s*[(\[（]\s*(?:tiếp theo|tiếp|tt\.?|cont\.?|continued|続き|つづき|\d+(?:\s*/\s*\d+)?)\s*[)\]）]\s*$|'
    r'\s+(?:tiếp theo|cont\.|continued|\d+\s*/\s*\d+)\s*$',
    re.IGNORECASE,
)


@dataclass
class SectionDraft:
    title: str
    text: str


@dataclass
class _Piece:
    lines: list
    heading: str     # printed above the lines
    topic: str       # heading the lines belong to, even when printed earlier
    level: int       # of the topic
    penalty: float   # cost of starting a section here
    starts_file: bool = False
    opens_topic: bool = False
    weight: int = 0

    def __post_init__(self):
        self.weight = _weight(self.heading) + sum(map(_weight, self.lines)) + 1

    @property
    def substance(self):
        """0 for a bare heading up to 1 for a topic that can fill a section."""
        said = sum(map(_weight, self.lines))
        statements = sum(max(1, len(_STATEMENT_ENDS.findall(line))) for line in self.lines)
        return min(1, said / THIN_WEIGHT, statements / 2)

    @property
    def text(self):
        return '\n'.join(([f'## {self.heading}'] if self.heading else []) + self.lines)


def _weight(text):
    """Length in Latin characters; one Japanese character says about as much as two."""
    return len(text) + len(_CJK.findall(text))


def _base_title(heading):
    return _CONTINUED.sub('', heading).casefold().strip(' .:!！')


def _is_subtitle(line):
    return line[-1] not in '.。!！?？;；' and _weight(line) <= 80


def _without_filler(units):
    """Drop what is not theory: contents and closing slides, names under the title."""
    files = []
    for unit in units:
        if unit.starts_file or not files:
            files.append([])
        files[-1].append(unit)
    cleaned = []
    for first, *others in files:
        # The only heading of its level, over a few loose lines: a title slide.
        if others and first.level == 1 and all(unit.level != 1 for unit in others) and (
            len(first.lines) <= 8 and all(map(_is_subtitle, first.lines))
        ):
            first = replace(first, lines=[])
        cleaned += [first, *others]
    kept = []
    starts_file = False
    for unit in cleaned:
        starts_file |= unit.starts_file
        heading = unit.heading.casefold().strip(' .:!！')
        closing = _CLOSING.match(heading) and _weight(unit.text) < 300
        if heading not in _FILLER_HEADINGS and not closing:
            kept.append(replace(unit, starts_file=starts_file))
            starts_file = False
    return kept if sum(len(unit.text) for unit in kept) >= 60 else units


def _short_lines(lines, limit):
    """Lines no heavier than the limit; long ones break at sentences."""
    for line in lines:
        if _weight(line) <= limit:
            yield line
            continue
        current = ''
        for sentence in _SENTENCES.split(line):
            for start in range(0, len(sentence), 1000):
                part = sentence[start:start + 1000]
                if current and _weight(current) + _weight(part) > limit:
                    yield current.strip()
                    current = ''
                current += (' ' if current and not _CJK.match(part[:1]) else '') + part
        if current.strip():
            yield current.strip()


def _pieces(units, target):
    limit = max(TARGET_WEIGHT * 0.6, target * 0.5)
    levels = sorted({unit.level for unit in units if unit.level})
    pieces = []
    topic, level = '', 0
    for unit in units:
        starts_file = unit.starts_file
        opens_topic = False
        if starts_file:
            penalty = 0
        elif not unit.heading:
            penalty = 0.5
        elif _base_title(unit.heading) == _base_title(topic):
            penalty = 0.7
        else:
            penalty = 0.15 * min(levels.index(unit.level) if unit.level in levels else 2, 2)
            opens_topic = True
        heading = unit.heading
        if heading or unit.starts_file:
            topic, level = heading, unit.level
        group, size = [], 0
        for line in _short_lines(unit.lines, limit):
            if group and size + _weight(line) > limit:
                pieces.append(_Piece(group, heading, topic, level, penalty, starts_file, opens_topic))
                heading, penalty, starts_file, opens_topic, group, size = '', 0.6, False, False, [], 0
            group.append(line)
            size += _weight(line)
        if group or heading:
            pieces.append(_Piece(group, heading, topic, level, penalty, starts_file, opens_topic))
    return pieces


def _groups(pieces):
    """Glue small neighbours together so that choosing boundaries stays cheap."""
    smallest = sum(piece.weight for piece in pieces) / 80
    groups = []
    weight = 0
    for piece in pieces:
        may_join = piece.penalty > 0 or len(groups) > 200
        if groups and weight < smallest and may_join and not piece.starts_file:
            groups[-1].append(piece)
            weight += piece.weight
        else:
            groups.append([piece])
            weight = piece.weight
    return groups


def _choose_boundaries(groups, target):
    """Start indexes of the sections that best balance size against headings.

    Every topic gets a section of its own while there is room. Sections cost
    something when they are thin, when they are long, when they mix topics and
    when they start in the middle of one.
    """
    # A long document loses the least when it uses all the sections there are.
    strictness = 1 if target == TARGET_WEIGHT else 3
    count = len(groups)
    totals = [0]
    substances = [0]
    for group in groups:
        totals.append(totals[-1] + sum(piece.weight for piece in group))
        substances.append(substances[-1] + sum(piece.substance for piece in group if piece.opens_topic))
    opened = [group[0].substance if group[0].opens_topic else 0 for group in groups]

    def section_cost(start, end):
        weight = totals[end] - totals[start]
        ratio = weight / target
        size = 0.15 * (1 - ratio) ** 2 if ratio < 1 else (ratio - 1) ** 2
        thin = 1.2 * max(0, 1 - weight / THIN_WEIGHT)
        mixed = 0.6 * (substances[end] - substances[start] - opened[start])
        return strictness * size + thin + mixed

    # Text from different files never shares a section, unless there are more files than sections.
    file_starts = {index for index, group in enumerate(groups) if group[0].starts_file}
    if len(file_starts) > MAX_SECTIONS:
        file_starts = set()
    # best[end] = (cost, starts) for the groups before `end`, one round per section.
    best = {0: (0.0, ())}
    winner = None
    for _round in range(min(MAX_SECTIONS, count)):
        following = {}
        for start, (cost, starts) in best.items():
            opening = cost + (groups[start][0].penalty if start else 0)
            for end in range(start + 1, count + 1):
                if end - 1 > start and end - 1 in file_starts:
                    break
                total = opening + section_cost(start, end)
                if end not in following or total < following[end][0]:
                    following[end] = (total, starts + (start,))
        if count in following and (winner is None or following[count][0] < winner[0]):
            winner = following[count]
        best = {end: value for end, value in following.items() if end < count}
    return winner[1]


def _condense(pieces):
    """Fit a long section into MAX_SECTION_CHARS, keeping some of every part of it."""
    total = sum(len(piece.text) for piece in pieces)
    if total <= MAX_SECTION_CHARS:
        return '\n'.join(piece.text for piece in pieces), False
    room = max(1, MAX_SECTION_CHARS // MIN_UNIT_CHARS)
    if len(pieces) > room:
        pieces = [pieces[position * len(pieces) // room] for position in range(room)]
        total = sum(len(piece.text) for piece in pieces)
    kept = []
    for piece in pieces:
        text = piece.text
        allowance = max(MIN_UNIT_CHARS, MAX_SECTION_CHARS * len(text) // max(total, 1)) - 1
        if len(text) > allowance:
            text = _cut(text, allowance)
        kept.append(text)
    return '\n'.join(kept)[:MAX_SECTION_CHARS], True


def _cut(text, limit):
    """The start of the text, ending at a line or sentence when one is near."""
    text = text[:limit]
    ends = [match.end() for match in re.finditer(r'\n|(?<=[.!?…])\s|[。！？]', text)]
    if ends and ends[-1] >= limit * 0.5:
        return text[:ends[-1]].strip()
    shortened, space, _rest = text.rpartition(' ')
    return shortened if space and len(shortened) >= limit * 0.5 else text


def _section_title(pieces, following=None):
    """The heading that covers the section, or the first few when none does."""
    topics = {}
    for piece in pieces:
        if piece.topic:
            name, level, said = topics.get(_base_title(piece.topic), (piece.topic, piece.level, 0))
            topics[_base_title(piece.topic)] = name, level, said + sum(map(_weight, piece.lines))
    names = list(topics.values())
    if not names:
        return ''
    widest = names[0][1]
    if following and following.level > widest and len(names) > 1:
        # The chapter goes on in the next section, so its name alone would promise too much.
        if names[0][2] < 60:
            names = names[1:]
        widest = max(level for _name, level, _said in names)
    title = NUMBERING.sub('', names[0][0])
    for topic, level, _said in names[1:]:
        topic = NUMBERING.sub('', topic)
        if level <= widest and len(title) + len(topic) <= MAX_TITLE_CHARS:
            title = f'{title} · {topic}'
    return title[:150]


def _is_numbered(heading):
    return any(pattern.match(heading) for pattern in (NUMBERING, CHAPTER, JA_HEADING))


def document_title(units):
    """What the document calls itself on its title slide or in its opening heading, or ''."""
    first = units[0]
    title = first.heading.strip()
    folded = title.casefold().strip(' .:!！')
    if first.level != 1 or len(folded) < 3 or folded in _GENERIC_TITLES or INSTITUTION.search(folded):
        return ''
    chapters = [unit.heading for unit in units[1:] if unit.level == 1 and _base_title(unit.heading) != _base_title(title)]
    if _is_numbered(title):
        # The first of several chapters does not name the whole.
        return '' if any(map(_is_numbered, chapters)) else title
    if chapters and sum(map(_weight, first.lines)) > THIN_WEIGHT:
        return ''
    return title


def split_units(units):
    """Return (section drafts, whether text was left out)."""
    units = _without_filler(units)
    total = sum(_weight(unit.text) for unit in units)
    target = max(TARGET_WEIGHT, total / MAX_SECTIONS)
    groups = _groups(_pieces(units, target))
    starts = _choose_boundaries(groups, target)

    drafts = []
    truncated = False
    used = {}
    for start, end in zip(starts, (*starts[1:], len(groups))):
        pieces = [piece for group in groups[start:end] for piece in group]
        text, shortened = _condense(pieces)
        truncated |= shortened
        title = _section_title(pieces, groups[end][0] if end < len(groups) else None)
        if title:
            used[title.casefold()] = used.get(title.casefold(), 0) + 1
            if used[title.casefold()] > 1:
                title = f'{title} ({used[title.casefold()]})'
        drafts.append(SectionDraft(title, text))
    return drafts, truncated
