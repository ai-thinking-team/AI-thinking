"""Rule-based notes for when no AI is available.

Everything here is copied from the document itself: informative sentences
become the points, definition-like sentences become the terms, and the
questions blank out key terms. Nothing is rephrased or invented, and the page
labels the result as basic.
"""

import random
import re
from collections import Counter
from dataclasses import dataclass

from django.utils import translation
from django.utils.translation import gettext as _

from .extraction import CJK, INSTITUTION, NUMBERING


BLANK = '____'
MAX_POINTS = 5
MAX_TERMS = 5
MAX_POINT_CHARS = 260
SHORT_SECTION_CHARS = 500
MAX_NARRATION_CHARS = 1100

_CJK = re.compile(f'[{CJK}]')
_KANA = re.compile('[\u3041-\u30fa]')
_VIETNAMESE = re.compile('[ăâđêôơưàảãáạằẳẵắặầẩẫấậèẻẽéẹềểễếệìỉĩíịòỏõóọồổỗốộờởỡớợùủũúụừửữứựỳỷỹýỵ]', re.IGNORECASE)
_WORD = re.compile(r"[^\W\d_]+(?:['’-][^\W\d_]+)*")


def _words(text):
    return frozenset(text.split())


_STOPWORDS = {
    'vi': _words(
        'là của và các những một có được trong cho với này đó khi thì mà để từ đến ra vào lên xuống ở tại theo về như '
        'nhưng nếu vì nên do bởi hay hoặc cũng đã đang sẽ không chưa rất nhiều ít hơn nhất mỗi mọi cả chỉ phải cần '
        'ta chúng nó họ ai gì nào sao thế đây kia ấy vậy lại còn vẫn rồi sau trước trên dưới giữa ngoài hai ba '
        'bốn gồm bao gọi tức việc cái bằng qua nhằm tất đều cùng xem dùng giúp làm bị nhau khác nữa '
        'thường luôn sang tới xét đặt dựa nhờ mới quá lúc ngay vừa bất kỳ tùy trở thành đi biết '
        'tuy nhiên đồng thời hãy bạn em thầy cô bài'
    ),
    'en': _words(
        'a an the of and or to in on at by for with from as is are was were be been being this that these those it '
        'its they them their we our you your he she his her i not no nor but if then than so such can could may might '
        'must shall should will would do does did have has had which who whom whose what when where why how there here '
        'also each every all any some most more less many much few both either neither into onto over under between '
        'about above below after before during while because since until through using used use uses called known '
        'one two three first second only very just other another same different example examples however therefore '
        'thus hence e.g i.e etc per via within without up down out off again once new say says mean means make makes '
        'give gives take takes keep keeps leave leaves become becomes get gets need needs show shows lets let'
    ),
    'ja': _words('場合 必要 以下 以上 例 次 時 上 下 中 前 後 人 物 事 点 一つ 二つ 今回 自分 我々 私 私達 図 表 式 章 節 項 頁 他 各 '
                 '使用 利用 可能 存在 重要 一般 特徴 意味 説明 問題 最初 最後 全て 全体 部分'),
}
# Fixed expressions that would otherwise leave half a word at the edge of a phrase.
_VI_BREAKS = re.compile(
    r'\b(?:có thể|không thể|cụ thể|ví dụ|bao gồm|nghĩa là|tức là|gọi là|thông qua|một số|đa số)\b', re.IGNORECASE)
_NOUN_SIGNS = _words('the a an of in each this that same other for between its their every any no and')
_PRONOUNS = _words(
    'đây đó kia nó chúng ta tôi bạn họ này điều cái những các một mỗi có nếu khi vì do nhưng và hoặc để trong theo tuy '
    'this that these those it there here what which who he she they we you i if when while in on at for to and but or '
    'so because as such one another both our my your its their his her not'
)
_LABELS = {
    'ví dụ', 'vd', 'vd1', 'vd2', 'nb', 'ex', 'eg', 'lưu ý', 'chú ý', 'ghi chú', 'bài tập', 'câu hỏi', 'yêu cầu', 'mục tiêu', 'gợi ý', 'trả lời', 'đáp án',
    'giảng viên', 'sinh viên', 'họ tên', 'email', 'nguồn', 'hình', 'bảng', 'kết luận', 'nhận xét', 'tóm tắt',
    'example', 'examples', 'note', 'notes', 'exercise', 'question', 'answer', 'hint', 'source', 'figure', 'table',
    'lecturer', 'instructor', 'teacher', 'student', 'date', 'summary', 'goal', 'goals', 'objective', 'objectives',
    'input', 'output', 'step', 'warning', 'tip', 'remember', 'http', 'https',
    '例', '例題', '注意', '注', '問題', '解答', '答え', 'ヒント', '出典', '図', '表', '担当', '講師', '目的', '目標', 'まとめ', 'ポイント',
}
_ABBREVIATIONS = _words(
    'e.g i.e etc vs dr mr mrs ms prof fig no vol eq tp ths ts gs pgs v.v vd tr st approx ch sec al cf ed pp p'
)
_CUES = re.compile(
    r'quan trọng|chủ yếu|đặc điểm|bao gồm|gồm có|gồm|dùng để|vì vậy|do đó|nguyên nhân|kết quả|nhờ|khác với|luôn|điều kiện|'
    r'\b(?:important|key|main|consists? of|includes?|used to|used for|therefore|because|causes?|results? in|'
    r'must|always|never|unlike|whereas|requires?|allows?|ensures?)\b|'
    r'重要|特徴|構成|含む|ために|したがって|つまり|原因|結果|必ず|違い|条件|役割|目的',
    re.IGNORECASE,
)
# Who teaches what, where and when: on every title slide, never on the exam.
_ADMIN_LINE = re.compile(
    r'^(?:giảng viên|gv|gvhd|giáo viên|sinh viên|svth|họ và tên|họ tên|mssv|môn|môn học|lớp|khoa|trường|tác giả|biên soạn|'
    r'ngày|học kỳ|phòng|lecturer|instructor|teacher|professor|author|student|name|class|course|department|semester|'
    r'date|room|office hours|担当|担当者|講師|教員|氏名|学籍番号|科目|学科|日付|日時|教室)\s*[:：]|^(?:dr|prof|ths|ts|pgs)\.\s',
    re.IGNORECASE,
)
_NOISE = re.compile(r'https?://|www\.|[^\s@]{1,64}@[^\s@]+|©|[{}]|;\s*$|==|\bISBN\b')


def detect_language(text):
    """'ja', 'vi' or 'en', judged by the script of the text."""
    letters = sum(char.isalpha() for char in text) or 1
    if len(_KANA.findall(text)) / letters > 0.08 or len(_CJK.findall(text)) / letters > 0.4:
        return 'ja'
    if len(_VIETNAMESE.findall(text)) / letters > 0.06:
        return 'vi'
    return 'en'


# --- Reading the section ----------------------------------------------------

@dataclass
class _Statement:
    text: str
    heading: str
    order: int
    language: str
    score: float = 0.0
    definition: tuple = None


def _blocks(text):
    """(heading, lines) pairs of a stored section."""
    blocks = [('', [])]
    for line in text.splitlines():
        if line.startswith('## '):
            blocks.append((line[3:].strip(), []))
        elif line.strip():
            blocks[-1][1].append(line.strip())
    return [block for block in blocks if block[0] or block[1]]


def split_sentences(line):
    sentences = []
    start = 0
    for match in re.finditer(r'[。！？]+[」』）)]?\s*|[.!?…]+["”’)\]]?\s+', line):
        before = line[start:match.start()]
        after = line[match.end():match.end() + 1]
        if match.group()[0] == '.':
            last = before.rsplit(' ', 1)[-1].strip('("“')
            is_initial = len(last) == 1 and last.isascii() and last.isupper()
            if after.islower() or last.casefold() in _ABBREVIATIONS or is_initial or before.strip().isdigit():
                continue
        sentences.append(line[start:match.end()].strip())
        start = match.end()
    sentences.append(line[start:].strip())
    return [sentence for sentence in sentences if sentence]


def _length(text, language):
    """Roughly the number of words."""
    return len(_CJK.findall(text)) / 2 if language == 'ja' else len(_WORD.findall(text))


def _is_readable(text):
    if _NOISE.search(text):
        return False
    return sum(char.isalpha() or char.isspace() for char in text) >= len(text) * 0.7


def _shorten(text, limit=MAX_POINT_CHARS):
    if len(text) <= limit:
        return text
    head = text[:limit]
    cut = max(head.rfind(mark) for mark in (', ', '; ', '、', ': ', ' – '))
    if cut < limit * 0.5:
        cut = head.rfind(' ') if ' ' in head[int(limit * 0.5):] else limit
    return head[:cut].rstrip(' ,;、:–') + '…'


def _strip_marker(text):
    """Drop list numbering such as "1." or "b)"."""
    return re.sub(r'^(?:\(?(?:\d{1,2}|[a-zA-Z])[.)]|[-–•])\s+(?=\S)', '', text)


# --- Definitions ------------------------------------------------------------

_VI_CALLED = re.compile(
    r'^(?P<definition>.{2,220}?)\s+(?:thì\s+)?(?:còn\s+)?(?:được\s+)?gọi\s+là\s+(?:các\s+|một\s+)?'
    r'(?P<term>[^,.;:()]{2,50})[.]?$', re.IGNORECASE)
_VI_IS = re.compile(
    r'^(?P<term>[^,.;:?!]{2,70}?)\s+(?:được\s+(?:định\s+nghĩa|hiểu)\s+là|có\s+nghĩa\s+là|nghĩa\s+là|là)\s+'
    r'(?P<definition>.{12,})$', re.IGNORECASE)
_VI_USED = re.compile(
    r'^(?P<term>[^,.;:?!]{2,60}?)\s+'
    r'(?P<definition>(?:(?:được\s+)?(?:dùng|sử\s+dụng)\s+để|xảy\s+ra\s+khi|diễn\s+ra\s+khi|đo|cho\s+biết)\s+.{8,})$',
    re.IGNORECASE)
_VI_STRONG = re.compile(
    r'^(?:một|loại|dạng|tập|quá trình|cấu trúc|phương pháp|sự|khả năng|hiện tượng|đại lượng|kiểu|cách|hệ|đơn vị|'
    r'hàm|mô hình|tổng|tỉ|tỷ|số|nơi|chất|thuật toán|kỹ thuật|công cụ|ngôn ngữ|nút|phần|chuỗi|dãy|bộ|thành phần|tế bào|'
    r'nhóm|mức|cơ quan|chương trình|đoạn|trạng thái|mối|lượng|giá trị|khoảng|độ|việc|những|các)\b', re.IGNORECASE)
_EN_CALLED = re.compile(
    r'^(?P<definition>.{2,220}?),?\s+(?:is|are)\s+(?:also\s+)?(?:called|known as|referred to as|termed)\s+'
    r'(?:the\s+|an?\s+)?(?P<term>[^,.;:()]{2,50})[.]?$', re.IGNORECASE)
_EN_IS = re.compile(
    r'^(?:(?:an?|the)\s+)?(?P<term>[^,.;:?!]{2,60}?)\s+(?P<verb>is defined as|are defined as|refers to|refer to|means|is|are)\s+'
    r'(?P<definition>.{12,})$', re.IGNORECASE)
_EN_DOES = re.compile(
    r'^(?:(?:an?|the)\s+)?(?P<term>[^,.;:?!]{2,60}?)\s+'
    r'(?P<definition>(?:measures|describes|says that|states that|occurs when|happens when|consists of)\s+.{8,})$',
    re.IGNORECASE)
_EN_STRONG = re.compile(
    r'^(?:an?|the|any|one of|when|where|how|a kind of|the process|data|structures?|programs?|cells?|parts?)\b',
    re.IGNORECASE)
_JA_CALLED = re.compile(
    r'^(?P<definition>.{3,200}?)(?:のこと)?を、?(?P<term>[^、。をはが「」]{2,30}|「[^」]{2,30}」)と(?:呼ぶ|呼びます|呼ばれ|いう|いいます|言う|言います)')
_JA_IS = re.compile(
    r'^(?P<term>[^、。？！\s]{2,30}?)(?P<verb>とは、?|は、?)(?P<definition>[^。]{8,}?)'
    r'(?P<ending>のことである|のことです|のこと|である|であり.*|です|をいう|をいいます|を指す|を指します|だ)?[。]?$')
# "This process is called …": the definition is in the sentence before.
_REFERS_BACK = re.compile(
    r'^(?:this|these|it|they|nó|chúng|đây|đó)(?:\s+\S+)?$|\b(?:này|đó|trên|ấy)$|^(?:この|これ|その|それ)[^、]{0,12}$',
    re.IGNORECASE)
_LABELLED = re.compile(r'^(?P<term>[^:：|–—]{2,50}?)\s*(?:[:：]|\s[–—-]\s)\s*(?P<definition>.{12,})$')
# "Income of the buyer: …" describes a factor; "Law of demand: …" names something.
_VI_DESCRIBES = re.compile(r'\s(?:của|khi|theo|trong|với|cho|từ|do|khác)\s', re.IGNORECASE)
_EN_DESCRIBES = re.compile(r"\s(?:when|if|with|without|for|from|by|your|their|its)\s|['’]s\s", re.IGNORECASE)
_NAMED = re.compile(r'^(?:định )?luật|^định lý|^định lí|^nguyên l[ýí]|^quy tắc|^công thức|\b(?:law|theorem|rule|principle)\b',
                    re.IGNORECASE)
_VI_NOT_TERM_END = _words('đó đây hay tức phải nghĩa gọi chính vẫn thì sẽ mà không cũng đều có chỉ được coi xem')


def _good_term(term, language):
    folded = term.casefold()
    if folded in _LABELS or not any(char.isalpha() for char in term) or _NOISE.search(term):
        return False
    if language == 'ja' and _CJK.search(term):
        return (
            2 <= len(term) <= 25 and not re.match('これ|それ|あれ|ここ|そこ|この|その|あの|次|以下|私|我々|本章|本節|例えば|また', term)
            and not re.search('[がをにで]', term)
        )
    words = folded.split()
    if not words or len(words) > 7 or len(term) > 60 or words[0] in _PRONOUNS or words[-1] in _VI_NOT_TERM_END:
        return False
    return re.match(r'(?:câu|bài|chương|hình|bảng|bước|step|chapter|figure|table|slide|question)\s*\d', folded) is None


def _tidy_term(term):
    term = re.sub(r'\s*\([^)]*\)?\s*$', '', term).strip(' "“”‘’「」『』*-–')
    return re.sub(r'^(?:khái niệm|thuật ngữ|the term|term)\s+', '', term, flags=re.IGNORECASE)


def _tidy_definition(definition):
    definition = _shorten(definition.strip().rstrip('.。'), 220)
    return definition[:1].upper() + definition[1:]


def find_definition(sentence, language):
    """(term, definition, strength 1-3) when the sentence defines something."""
    sentence = _strip_marker(sentence.strip())
    if sentence.endswith(('?', '？')) or _ADMIN_LINE.match(sentence):
        return None
    candidates = []
    if language == 'ja':
        match = _JA_CALLED.match(sentence)
        if match:
            candidates.append((match['term'], match['definition'], 3))
        match = _JA_IS.match(sentence)
        if match:
            strong = match['verb'].startswith('とは')
            if strong or match['ending']:
                candidates.append((match['term'], match['definition'], 3 if strong else 2))
    if language == 'vi':
        match = _VI_CALLED.match(sentence)
        if match:
            candidates.append((match['term'], match['definition'], 3))
        else:
            match = _VI_IS.match(sentence)
            if match and not match['term'].casefold().endswith('gọi'):
                term, definition = match['term'], match['definition']
                # "Cây nhị phân là cây …": naming the wider class is how definitions start.
                same_class = term.split()[0].casefold() == definition.split()[0].casefold()
                candidates.append((term, definition, 3 if same_class or _VI_STRONG.match(definition) else 1))
            match = _VI_USED.match(sentence)
            if match:
                candidates.append((match['term'], match['definition'], 2))
    if language == 'en':
        match = _EN_CALLED.match(sentence)
        if match:
            candidates.append((match['term'], match['definition'], 3))
        else:
            match = _EN_IS.match(sentence)
            if match and (match['verb'].casefold() not in ('is', 'are') or _EN_STRONG.match(match['definition'])):
                candidates.append((match['term'], match['definition'], 3))
            match = _EN_DOES.match(sentence)
            if match:
                candidates.append((match['term'], match['definition'], 2))
    match = _LABELLED.match(sentence)
    if match:
        term, definition = match['term'], match['definition']
        describes, defines = (
            (_VI_DESCRIBES, _VI_STRONG) if language == 'vi' else (_EN_DESCRIBES, _EN_STRONG)
        )
        if language == 'ja' or not describes.search(term) or _NAMED.search(term) or defines.match(definition):
            candidates.append((term, definition, 2))
    for term, definition, strength in candidates:
        term = _tidy_term(term)
        if _good_term(term, language):
            return term, _tidy_definition(definition), strength
    return None


# --- Key terms --------------------------------------------------------------

def _key_phrases(text, language):
    """Phrases the text keeps coming back to, most telling first."""
    stopwords = _STOPWORDS[language]
    surfaces = {}
    counts = Counter()

    def add(phrase):
        counts[phrase.casefold()] += 1
        surfaces.setdefault(phrase.casefold(), Counter())[phrase] += 1

    if language == 'ja':
        for run in re.findall(r'(?:[々\u4e00-\u9fff]|[\u30a1-\u30faー]|[A-Za-z0-9])+', text):
            if 2 <= len(run) <= 14 and run not in stopwords and re.search('[\u4e00-\u9fff\u30a1-\u30faA-Za-z]', run):
                add(run)
    else:
        sizes = (2, 3, 4) if language == 'vi' else (1, 2, 3)
        nouns = set()
        for segment in re.split(r'[^\w\s\'’-]|\d|\n', _VI_BREAKS.sub('.', text)):
            words = _WORD.findall(segment)
            nouns.update(after.casefold() for before, after in zip(words, words[1:]) if before.casefold() in _NOUN_SIGNS)
            for size in sizes:
                for start in range(len(words) - size + 1):
                    gram = words[start:start + size]
                    folded = [word.casefold() for word in gram]
                    if folded[0] in stopwords or folded[-1] in stopwords:
                        continue
                    if size == 1 and len(gram[0]) < 5 and not gram[0].isupper():
                        continue
                    if size > 2 and any(word in stopwords for word in folded[1:-1]):
                        continue
                    add(' '.join(gram))
    phrases = {phrase: count for phrase, count in counts.items() if count >= 2}
    if language == 'en':
        # A single word must have been used as a noun; verbs make poor answers.
        phrases = {phrase: count for phrase, count in phrases.items() if ' ' in phrase or phrase in nouns}
    # "nhị phân" says nothing that "cây nhị phân" does not when both appear as often.
    for phrase in sorted(phrases, key=len):
        if any(phrase in other and phrase != other and phrases[other] >= phrases[phrase] for other in phrases):
            del phrases[phrase]
    ranked = sorted(phrases, key=lambda phrase: (-phrases[phrase] * (1 + 0.3 * phrase.count(' ')), text.casefold().find(phrase)))
    return [surfaces[phrase].most_common(1)[0][0] for phrase in ranked[:40]]


def _contains(text, term):
    return _term_pattern(term).search(text) is not None


def _term_pattern(term):
    pattern = re.escape(term)
    if not _CJK.search(term):
        pattern = rf'(?<!\w){pattern}(?!\w)'
    return re.compile(pattern, re.IGNORECASE)


# --- Points -----------------------------------------------------------------

def _statements(blocks, phrases):
    """Every usable statement of the section, scored by how much it tells."""
    statements = []
    order = 0
    for heading, lines in blocks:
        fragments = []
        for line in lines:
            previous = ''
            for sentence in split_sentences(line):
                before, previous = previous, sentence
                sentence = _strip_marker(sentence)
                language = detect_language(sentence)
                if not _is_readable(sentence) or _ADMIN_LINE.match(sentence):
                    continue
                order += 1
                definition = find_definition(sentence, language)
                if definition and _REFERS_BACK.search(definition[1]):
                    definition = before and (definition[0], _tidy_definition(before), definition[2])
                    sentence = f'{before}{"" if language == "ja" else " "}{sentence}' if before else sentence
                length = _length(sentence, language)
                complete = definition and length >= 4 or sentence[-1] in '.。!！…)' and length >= 6
                if complete or length >= 9:
                    statements.append(_Statement(sentence, heading, order, language, definition=definition))
                elif sentence[-1] not in '?？' and length >= 1:
                    if not INSTITUTION.search(sentence):
                        fragments.append(sentence.rstrip(' .;；:。'))
        if fragments:
            # Slides are mostly fragments; together with their title they make a statement.
            text = '; '.join(fragments[:6])
            text = f'{NUMBERING.sub("", heading)}: {text}' if heading else text
            if _length(text, detect_language(text)) >= 4:
                order += 1
                statements.append(_Statement(text, heading, order, detect_language(text), score=-0.5))

    seen_headings = set()
    for statement in statements:
        text = statement.text
        length = _length(text, statement.language)
        score = statement.score
        if statement.definition:
            score += statement.definition[2]
        if _CUES.search(text):
            score += 1
        score += min(2, 0.5 * sum(_contains(text, phrase) for phrase in phrases[:12]))
        if statement.heading and any(
            word.casefold() in text.casefold() for word in _WORD.findall(statement.heading) if len(word) > 2
        ):
            score += 0.5
        if statement.heading not in seen_headings:
            seen_headings.add(statement.heading)
            score += 0.7
        first = (_WORD.findall(text) or [''])[0].casefold()
        if first in ('đây', 'đó', 'nó', 'điều', 'this', 'that', 'these', 'those', 'it', 'they') or re.match('これ|それ|この|その', text):
            score -= 1.5
        if text.endswith(('?', '？')):
            score -= 3
        if length < 7:
            score -= 0.7
        elif length > 45:
            score -= 1
        statement.score = score
    return statements


def _similar(first, second):
    def grams(text):
        text = re.sub(r'\W+', '', text.casefold())
        return {text[index:index + 3] for index in range(len(text) - 2)}
    a, b = grams(first), grams(second)
    return bool(a and b) and len(a & b) / min(len(a), len(b)) > 0.7


def _by_turns(statements):
    """Best first, but the best one of every heading before the second of any."""
    turns = Counter()
    ranked = []
    for statement in sorted(statements, key=lambda item: (-item.score, item.order)):
        ranked.append((turns[statement.heading], len(ranked), statement))
        turns[statement.heading] += 1
    return [statement for _turn, _rank, statement in sorted(ranked, key=lambda entry: entry[:2])]


def _pick_points(statements):
    headings = len({statement.heading for statement in statements})
    useful = [statement for statement in statements if statement.score > -1]
    if sum(len(statement.text) for statement in useful) <= SHORT_SECTION_CHARS:
        # A slide or two is a summary already; leaving lines out would only lose theory.
        wanted = len(useful)
    else:
        wanted = round(len(statements) * 0.6)
    wanted = min(MAX_POINTS, max(2, headings, wanted))
    picked = []
    for statement in _by_turns(statements):
        if len(picked) == wanted:
            break
        if not any(_similar(statement.text, other.text) for other in picked):
            picked.append(statement)
    return sorted(picked, key=lambda item: item.order)


def _points(picked, text):
    points = [_shorten(item.text) for item in picked]
    if len(points) < 2:
        # Very little text: show what there is, line by line.
        for line in text.splitlines():
            line = _shorten(line.removeprefix('## ').strip())
            if line and not any(_similar(line, point) or line in point for point in points):
                points.append(line)
            if len(points) == 3:
                break
    if len(points) == 1:
        halves = re.split(r'(?<=[,;:、；：])\s*', points[0], maxsplit=1)
        points = [half.strip(' ,;、') for half in halves if half.strip()]
    return points


# --- Questions --------------------------------------------------------------

def _capitalised(term):
    return term[:1].upper() + term[1:]


def _options(answer, sentence, pool, language):
    """Three other terms of the document that could look right in the blank."""
    size = len(answer.split())
    folded = answer.casefold()
    candidates = []
    for position, term in enumerate(pool):
        other = term.casefold()
        if other in folded or folded in other or _contains(sentence, term):
            continue
        if any(other in kept.casefold() or kept.casefold() in other for _cost, kept in candidates):
            continue
        cost = abs(len(term.split()) - size) * 2 + abs(len(term) - len(answer)) / 6 + position * 0.1
        cost += 3 * (bool(_CJK.search(term)) != bool(_CJK.search(answer))) + 2 * (term.isupper() != answer.isupper())
        candidates.append((cost, term))
    return [term for _cost, term in sorted(candidates, key=lambda item: item[0])[:3]]


def _blanked(sentence, term, language):
    text, found = _term_pattern(term).subn(BLANK, sentence)
    remaining = _length(text.replace(BLANK, ''), language)
    return _shorten(text, 320) if found and remaining >= 4 and BLANK in text[:300] else None


def _questions(statements, points, terms, phrases, pool, title):
    choices = []
    spare = []
    used_terms = set()
    used_statements = set()
    asked = Counter()
    definitions = [(item, item.definition[0]) for item in statements if item.definition]
    definitions.sort(key=lambda pair: (-pair[0].definition[2], pair[0].order))
    clear = [pair for pair in definitions if pair[0].definition[2] >= 2]
    repeated = [
        (item, phrase, _term_pattern(phrase).search(item.text))
        for item in statements if not item.text.endswith(('?', '？'))
        for phrase in phrases
    ]
    # What a sentence is about usually opens it; words further on are often verbs.
    repeated = [
        (item, phrase) for item, phrase, match in sorted(
            (entry for entry in repeated if entry[2]),
            key=lambda entry: entry[2].start() / len(entry[0].text) * 3 - entry[0].score,
        )
    ]
    others = repeated + definitions[len(clear):]
    # Ask about every heading once before asking about one of them again.
    turns = [(0, pair) for pair in clear + others] + [(3, pair) for pair in clear + others]
    for most, (statement, term) in turns:
        if len(choices) == 3:
            break
        if asked[statement.heading] > most:
            continue
        if term.casefold() in used_terms or statement.order in used_statements:
            continue
        blanked = _blanked(statement.text, term, statement.language)
        if not blanked:
            continue
        options = _options(term, statement.text, pool, statement.language)
        used_terms.add(term.casefold())
        used_statements.add(statement.order)
        asked[statement.heading] += 1
        explanation = _('The document says: “%(sentence)s”') % {'sentence': _shorten(statement.text, 400)}
        if len(options) < 3:
            spare.append({
                'type': 'short',
                'prompt': _('Which word or phrase is missing? “%(sentence)s”') % {'sentence': blanked},
                'choices': [], 'answer': '', 'key_points': [term], 'explanation': explanation,
            })
            continue
        options = [_capitalised(option) for option in (term, *options)]
        answer = options[0]
        random.Random(statement.text).shuffle(options)
        choices.append({
            'type': 'choice',
            'prompt': _('Choose the term that fits the blank: “%(sentence)s”') % {'sentence': blanked},
            'choices': options, 'answer': answer, 'key_points': [], 'explanation': explanation,
        })

    # Terms that no question has asked about yet come first.
    blanked_terms = {question['answer'].casefold() for question in choices}
    shorts = [
        {
            'type': 'short',
            'prompt': _('In your own words, what does “%(term)s” mean?') % {'term': term['term']},
            'choices': [], 'answer': '', 'key_points': [term['definition']], 'explanation': '',
        }
        for term in sorted(terms, key=lambda term: term['term'].casefold() in blanked_terms)
    ]
    recall = {
        'type': 'short',
        'prompt': (
            _('Without looking back, what are the main ideas of “%(title)s”?') % {'title': title} if title
            else _('Without looking back, what are the main ideas of this part?')
        ),
        'choices': [], 'answer': '', 'key_points': points, 'explanation': '',
    }
    return [*choices, recall, *spare, *shorts][:max(3, len(choices) + 1)]


# --- Entry point ------------------------------------------------------------

def _narration(title, points):
    sentences = []
    for part in filter(None, [title, *points]):
        part = part.replace(' | ', ', ').replace(' · ', ', ').rstrip()
        if part[-1] not in '.!?。！？…':
            part += '。' if _CJK.search(part[-1]) else '.'
        sentences.append(part)
    text = ''
    for sentence in sentences:
        if text and len(text) + len(sentence) > MAX_NARRATION_CHARS:
            break
        text += ('' if not text or _CJK.search(sentence[:1]) else ' ') + sentence
    return text


def build_basic_notes(section_text, *, document_text='', title='', language='en'):
    """Notes in the same shape as validated AI notes; `language` is for the question wording."""
    blocks = _blocks(section_text)
    text_language = detect_language(section_text)
    phrases = _key_phrases(section_text, text_language)
    statements = _statements(blocks, phrases)
    picked = _pick_points(statements)
    points = _points(picked, section_text)

    terms = []
    # With more headings than points, terms speak for the ones that are left out.
    covered = {item.heading for item in picked} if len({item.heading for item in statements}) > MAX_POINTS else set()
    for statement in sorted(statements, key=lambda item: (
        item.heading in covered, -(item.definition or (0, 0, 0))[2], item.order,
    )):
        if statement.definition and len(terms) < MAX_TERMS:
            term, definition, _strength = statement.definition
            if term.casefold() not in {known['term'].casefold() for known in terms}:
                terms.append({'term': _capitalised(term), 'definition': definition, 'order': statement.order})
    terms = [
        {'term': term['term'], 'definition': term['definition']}
        for term in sorted(terms, key=lambda term: term['order'])
    ]

    document_text = document_text or section_text
    pool = [term['term'] for term in terms]
    for _heading, lines in _blocks(document_text):
        for line in lines:
            for sentence in split_sentences(line):
                definition = find_definition(sentence, detect_language(sentence))
                if definition and definition[2] >= 2:
                    pool.append(definition[0])
    pool += phrases + _key_phrases(document_text, text_language)
    distinct = {}
    for term in pool:
        distinct.setdefault(term.casefold(), term)
    pool = list(distinct.values())

    with translation.override(language):
        questions = _questions(statements, points, terms, phrases, pool, title)
    return {
        'title': title or _shorten(points[0], 80) if points else title,
        'points': points,
        'example': '',
        'terms': terms,
        'narration': _narration(title, points),
        'questions': questions,
        'language': text_language,
    }
