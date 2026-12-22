"""Repair structure that the native PDF tags describe wrongly or not at all.

convert.py keeps every tagged glyph in logical order, but some source tags
group content badly: one list item holding forty references, a paragraph cut
at a page break, a link covering a whole sentence instead of its citation.
The rules here run on the finished Markdown and only move boundaries. They
never add, drop or reorder words; the one exception is a hyphen removed when a
line-wrapped word is rejoined, which uses the converter's reviewed word list.

Corrections that need judgment about a particular paper belong in
reviewed-edits.json, which convert.py applies after these rules.
"""
from __future__ import annotations

import collections
import re

ANCHOR = re.compile(r'(?:<a id="page-\d+"></a>\s*)+')
LINK = re.compile(r'(?<![\\!])\[((?:\\.|[^\]\\\[])*)\]\(<#page-(\d+)>\)')
REFERENCES = re.compile(r'#+ (?:Chapter \d+ – |[\dIVX.]+ )?(?:references(?: and notes)?|bibliography)\s*', re.I)


def split_blocks(text):
    """Split on blank lines, keeping fenced code and HTML tables whole."""
    blocks, current, fence, table = [], [], None, False
    for line in text.split('\n'):
        mark = re.match(r'\s*(`{3,})', line)
        if fence:
            if mark and len(mark[1]) >= len(fence) and not line.strip().strip('`'):
                fence = None
        elif mark:
            fence = mark[1]
        elif '<table' in line:
            table = True
        if '</table>' in line:
            table = False
        elif not line.strip() and not fence and not table:
            if current:
                blocks.append('\n'.join(current))
                current = []
            continue
        current.append(line)
    if current:
        blocks.append('\n'.join(current))
    return blocks


def is_prose(block):
    return not re.match(r'\s|[#>|<!`-]|\*\*Formula|\\?[•*]', block)


def join_fragments(blocks, normalize, counts):
    """Rejoin a paragraph that a page or column break cut in two.

    The first half must stop without closing punctuation and the second must
    start in lower case. Page anchors between them move ahead of the paragraph,
    where convert.py already places the anchors of a multi-page paragraph.
    """
    result = []
    for block in blocks:
        if re.match(r'[a-z]{2,}[ ,]|a ', block) and is_prose(block):
            i = len(result) - 1
            while i >= 0 and ANCHOR.fullmatch(result[i]):
                i -= 1
            if i >= 0 and (is_prose(result[i]) or result[i].startswith('- ')) and len(result[i]) > 60 and re.search(r'[A-Za-z,’”)-]$', result[i]):
                anchors = result[i + 1:]
                joined = normalize(result[i] + '\n' + block)
                result[i:] = anchors + [joined]
                counts['page_break_paragraphs_joined'] += 1
                continue
        result.append(block)
    return result


def repair_references(blocks, normalize, counts):
    """Give every numbered reference its own list item."""
    start = next((i for i in range(len(blocks) - 1, -1, -1) if REFERENCES.fullmatch(blocks[i])), None)
    if start is None:
        return blocks
    end = next((i for i in range(start + 1, len(blocks)) if blocks[i].startswith('#')), len(blocks))
    section = blocks[start + 1:end]
    bracket = any(re.match(r'\s*[->]? *\\\[1\\\]', b) for b in section)
    output, last, number = [], None, 0
    entries = [i for i, b in enumerate(section)
               if re.match(r'\s*[->]? *\\\[\d{1,3}\\\] ' if bracket else r'\s*-? *\d{1,3}\. ?[A-Z\[]', b)]

    def between(index, piece):
        # Text printed between two numbered entries can only belong to the
        # first of them. Running footers and notes are the exceptions.
        return (bool(entries) and entries[0] < index < entries[-1]
                and not re.match(r'Proc\. ACM Hum\.-Comput\. Interact\., Vol|Received |>|<sup>', piece))

    for position_in_section, block in enumerate(section):
        if ANCHOR.fullmatch(block) or re.match(r'\s*(?:!|<table|```)', block):
            output.append(block)
            continue
        item = re.match(r'\s*- ', block)
        text = re.sub(r'^\s*[->] ', '', block).strip() if item or re.match(r'> *\\\[\d', block) else block
        text = re.sub(r'^(\d{1,3})\.(?=[A-Z])', r'\1. ', text)
        # Follow the printed numbering if an entry was lost in the source tags.
        own = re.match(r'\\\[(\d{1,3})\\\] ' if bracket else r'(\d{1,3})\. ', text)
        if own and number < int(own[1]) <= number + 5:
            number = int(own[1]) - 1
        pieces, position = [], 0
        while True:
            label = (re.compile(rf'(?:(?<=[\s´])|^)\\\[{number + 1}\\\](?=\s)') if bracket
                     else re.compile(rf'^{number + 1}\. ')).search(text, position)
            if not label:
                break
            pieces.append(text[position:label.start()].strip() if position or label.start() else None)
            number += 1
            position = label.start()
            # Advance past this label so that the next search starts after it.
            following = (re.compile(rf'(?<=[\s´])\\\[{number + 1}\\\](?=\s)').search(text, label.end()) if bracket else None)
            stop = following.start() if following else len(text)
            pieces.append(('entry', text[position:stop].strip()))
            position = stop
            if not following:
                break
        if not pieces:
            pieces = [text]
        first = True
        for piece in pieces:
            if not piece:
                continue
            if isinstance(piece, tuple):
                output.append('- ' + piece[1])
                counts['references_separated'] += not first
                last = len(output) - 1
                first = False
                continue
            continued = last is not None and (item or first and len(pieces) > 1 or re.match(r'[a-z(]', piece)
                                              or output[last].endswith(('-', ','))
                                              or between(position_in_section, piece))
            if continued:
                output[last] = normalize(output[last] + '\n' + piece)
                counts['reference_fragments_joined'] += 1
                # Keep an anchor met inside the entry just ahead of it.
                moved = [b for b in output[last + 1:] if ANCHOR.fullmatch(b)]
                if moved:
                    rest = [b for b in output[last + 1:] if not ANCHOR.fullmatch(b)]
                    output[last:] = moved + [output[last]] + rest
                    last += len(moved)
            else:
                output.append(('- ' if item else '') + piece)
            first = False
    return blocks[:start + 1] + output + blocks[end:]


def citation_links(text, counts):
    """Move a citation link off the sentence around it and onto its number.

    Some PDFs tag a whole printed line as the link. Those links become plain
    text, and each citation number in the paper then links to the page that the
    paper's correctly tagged citations (or its reference list) give for it.
    """
    allowed = re.compile(r'(?i)\b(?:figures?|figs?|tables?|sections?|appendix|equations?|eq|et al|and)\b')

    def broad(label):
        return (re.search(r'\\[\[\]]|^\d+,?$', label)
                and re.search(r'[A-Za-z]{2,}', allowed.sub('', label)) or re.fullmatch(r'\s*(?:.*[^\d\s,\\\[\]])?\s*\\\[\s*', label))

    if not any(broad(m[1]) for m in LINK.finditer(text)):
        return text
    headings = [m for m in re.finditer(r'(?m)^#.*$', text) if REFERENCES.fullmatch(m[0])]
    before = re.findall(r'<a id="page-(\d+)"></a>', text[:headings[-1].start()]) if headings else []
    first_page = max(map(int, before), default=1)
    votes = collections.defaultdict(collections.Counter)
    for match in LINK.finditer(text):
        number = re.fullmatch(r'(?:\\\[)?(\d{1,3})(?:\\\]|,)?', match[1].strip())
        if number and int(match[2]) >= first_page and not broad(match[1]):
            votes[number[1]][match[2]] += 1
    page, inside = None, False
    listed = {}
    for block in split_blocks(text):
        if REFERENCES.fullmatch(block):
            inside = True
        for value in re.findall(r'<a id="page-(\d+)"></a>', block):
            page = value
        entry = re.match(r'\s*- (?:\\\[)?(\d{1,3})(?:\\\]|\.) ', block)
        if inside and entry:
            listed.setdefault(entry[1], page)
    pages = {n: votes[n].most_common(1)[0][0] if n in votes else p for n, p in listed.items()}

    def unwrap(match):
        if not broad(match[1]):
            return match[0]
        counts['sentence_links_narrowed'] += 1
        return match[1]

    body, tail = text, ''
    if headings:
        body, tail = text[:headings[-1].start()], text[headings[-1].start():]
    body = LINK.sub(unwrap, body)
    # Citation groups hold only numbers, separators and links to page anchors.
    link = r'\[(?:\\\[)?[\d, –-]+(?:\\\])?\]\(<#page-\d+>\)'
    group = re.compile(rf'\\\[(?:{link}|[\d,;\s–-])+\\\]')

    def relink(match):
        plain = LINK.sub(r'\1', match[0][2:-2])
        if not re.fullmatch(r'[\d,;\s–-]+', plain) or not all(n in pages for n in re.findall(r'\d+', plain)):
            return match[0]
        # An index such as infoItems[1] or $x[0] is code, not a citation.
        word = re.search(r'\S*$', body[:match.start()])[0]
        if re.search(r'[a-z][A-Z]|[_$)=.\]]\w*$', word) and '](' not in match[0]:
            return match[0]
        return '\\[' + re.sub(r'\d+', lambda n: f'[{n[0]}](<#page-{pages[n[0]]}>)' if pages.get(n[0]) else n[0], plain) + '\\]'

    # Brackets may themselves sit in a link label ("[\[3\]](...)"); open those first.
    body = re.sub(r'(?<!Figure )(?<!Table )(?<!Section )(?<![\\!])\[((?:\\\[)?[\d, –-]*(?:\\\])?[,.]?)\]\(<#page-(\d+)>\)',
                  lambda m: m[1] if int(m[2]) >= first_page else m[0], body)
    body = group.sub(relink, body)
    return body + tail


def order_blank_page_anchors(blocks):
    """Put the anchor of an intentionally blank page before the next page."""
    present = {int(n) for b in blocks for n in re.findall(r'<a id="page-(\d+)">', b)}
    while blocks and re.fullmatch(r'<a id="page-(\d+)"></a>', blocks[-1]):
        page = int(re.search(r'\d+', blocks[-1])[0])
        target = f'<a id="page-{page + 1}"></a>'
        index = next((i for i, b in enumerate(blocks[:-1]) if target in b), None)
        if page + 1 not in present or index is None:
            break
        blocks.insert(index, blocks.pop())
    return blocks


def clean(text, normalize):
    counts = collections.Counter()
    # Scripts left empty by the source tags also leave a space before punctuation.
    text = re.sub(r'(?:<su[bp]>\s*</su[bp]>)+(?: (?=[,.);]))?', '', text)
    blocks = split_blocks(text)
    empty = [b for b in blocks if re.fullmatch(r'\s*-\s*', b)]
    counts['empty_list_items_removed'] = len(empty)
    blocks = [b for b in blocks if not re.fullmatch(r'\s*-\s*', b)]
    blocks = join_fragments(blocks, normalize, counts)
    blocks = repair_references(blocks, normalize, counts)
    blocks = order_blank_page_anchors(blocks)
    # Image descriptions and code can hold bracketed numbers that cite nothing.
    kept = []

    def hide(match):
        kept.append(match[0])
        return f'\x00{len(kept) - 1}\x00'

    text = re.sub(r'(?ms)^```.*?^```$|^!\[.*?\]\(\.\./figures/[^)\s]+\)$', hide, '\n\n'.join(blocks))
    text = citation_links(text, counts)
    if counts['sentence_links_narrowed']:
        # Those links also hid words wrapped across two of the printed lines.
        text = re.sub(r'\b([A-Za-z]{2,}-) (?!(?:and|or|to|nor|vs)\b)([a-z]{2,})\b',
                      lambda m: normalize(m[1] + '\n' + m[2]), text)
    text = re.sub(r'\b([nxyz])- (?=(?:axis|coordinate|grams?|position)\b)', r'\1-', text)
    text = re.sub(r'\x00(\d+)\x00', lambda m: kept[int(m[1])], text)
    return text, {k: v for k, v in counts.items() if v}


def apply_edits(text, edits):
    """Apply reviewed corrections, each of which must match exactly once."""
    for edit in edits:
        where = (edit['pdf'], edit['page'], edit['kind'])
        if edit['kind'] == 'replace':
            assert text.count(edit['find']) == 1, (*where, text.count(edit['find']), edit['find'])
            text = text.replace(edit['find'], edit['replace'])
        elif edit['kind'] == 'caption':
            image = re.compile(r'(?s)!\[(?:\\.|[^\]\\]|\[\d+\]\([^)]*\))*?\]\([^)\s]*/' + re.escape(edit['image']) + r'\)')
            assert len(image.findall(text)) == 1, where
            text = image.sub(lambda m: m[0] + '\n\n' + edit['caption'], text)
        elif edit['kind'] == 'table_caption':
            start = text.index(f'pdf-table-{edit["node"]}-')
            end = text.index('</table>', start) + len('</table>')
            text = text[:end] + '\n\n' + edit['caption'] + text[end:]
        elif edit['kind'] == 'join_code':
            text = join_code(text, edit['first_line'], where)
        else:
            raise AssertionError((*where, 'unknown kind'))
    return text


def join_code(text, first_line, where):
    """Make one listing of the adjacent code blocks that follow first_line."""
    blocks = split_blocks(text)
    starts = [i for i, b in enumerate(blocks) if b.startswith('```') and b.split('\n')[1].strip() == first_line]
    assert len(starts) == 1, (*where, starts)
    end = start = starts[0]
    anchors, code = [], []
    while end < len(blocks) and (blocks[end].startswith('```') or ANCHOR.fullmatch(blocks[end])):
        (code if blocks[end].startswith('```') else anchors).append(blocks[end])
        end += 1
    assert len(code) > 1, where
    body = '\n'.join('\n'.join(b.split('\n')[1:-1]) for b in code)
    return '\n\n'.join(blocks[:start] + anchors + ['```\n' + body + '\n```'] + blocks[end:])
