"""Compact text export for AI agents (Markdown or plain text).

Pages with a usable text layer are read directly; scanned pages are read from
an OCR text page supplied by the caller. Redaction marks and replacement texts
of the editor are respected, so the text never contains marked content.
"""
import re
import unicodedata
from collections import Counter
import pymupdf as fitz
import workflows as wf

REDACTED = '[geschwärzt]'
FORMATS = ('md', 'txt')

PAGE_NUMBER = re.compile(r'^(?:-\s*)?(?:seite|page|s\.)?\s*\d{1,4}\s*(?:(?:von|/|of)\s*\d{1,4})?(?:\s*-)?$', re.I)
LIST_START = re.compile(r'^(?:§|\(?\d{1,3}[.)]\s|\(?[a-zäöü][.)]\s|[-–•·▪*]\s|[☐☑☒□■✓✗]|\d+\.\d+)')
SECTION = re.compile(r'^(?:§\s*\d+[a-z]?|art(?:ikel)?\.?\s*\d+|\d{1,2}(?:\.\d{1,2})*\.?\s+[A-ZÄÖÜ])\s*\S*', re.I)
LIGATURES = str.maketrans({'\ufb00': 'ff', '\ufb01': 'fi', '\ufb02': 'fl', '\ufb03': 'ffi', '\ufb04': 'ffl', '\ufb05': 'st', '\ufb06': 'st', '\xad': None, '\u00a0': ' '})
FILL_LINE = re.compile(r'([_.…·\-–])\1{3,}')


def clean(text):
    text = unicodedata.normalize('NFC', text).translate(LIGATURES)
    text = FILL_LINE.sub(lambda m: '___' if m.group(1) == '_' else '…', text)
    return re.sub(r'\s+', ' ', text).strip()


def rect_in_view(page, rect):
    """Word rectangle (unrotated page space) as normalized viewer coordinates."""
    r = fitz.Rect(rect) * page.rotation_matrix
    return r.x0/page.rect.width, r.y0/page.rect.height, r.x1/page.rect.width, r.y1/page.rect.height


def covered(box, rects):
    """True if a rectangle hides any part of the word.

    Conservative: a mark over only a few characters (e.g. part of an IBAN)
    suppresses the whole word. A sliver touching the line above or below
    (less than 30 % of the word height) does not count.
    """
    x0, y0, x1, y1 = box
    height = max(1e-9, y1-y0)
    for r in rects:
        w = min(x1, r[2])-max(x0, r[0])
        h = min(y1, r[3])-max(y0, r[1])
        if w > 0 and h/height >= .3:
            return True
    return False


def add_word(lines, key, token):
    line = lines.setdefault(key, [])
    if not (token == REDACTED and line and line[-1] == REDACTED):
        line.append(token)


def replacement_lines(page, entry, marks, writer):
    """Lines of a replacement text, with redaction marks applied to it."""
    if writer is None:
        text = [clean(l) for l in entry.get('text', '').splitlines()]
        return [REDACTED] if text and covered(entry['rect'], marks) else [l for l in text if l]
    lines = {}
    with fitz.open() as overlay:
        p = overlay.new_page(width=page.rect.width, height=page.rect.height)
        writer(p, [entry])
        for w in p.get_text('words', sort=True):
            box = (w[0]/p.rect.width, w[1]/p.rect.height, w[2]/p.rect.width, w[3]/p.rect.height)
            add_word(lines, (w[5], w[6]), REDACTED if covered(box, marks) else w[4])
    return [l for l in (clean(' '.join(t)) for t in lines.values()) if l]


def page_blocks(page, words, marks=(), edits=(), writer=None):
    """Group words into blocks of lines in reading order; returns [[line, ...], ...]."""
    edit_rects = [entry['rect'] for entry in edits]
    blocks, order = {}, []
    for w in words:
        box = rect_in_view(page, w[:4])
        if covered(box, edit_rects):
            continue
        if w[5] not in blocks:
            blocks[w[5]] = {'y': box[1], 'lines': {}}
            order.append(w[5])
        add_word(blocks[w[5]]['lines'], w[6], REDACTED if covered(box, marks) else w[4])
    result = []
    for b in order:
        lines = [clean(' '.join(tokens)) for tokens in blocks[b]['lines'].values()]
        lines = [l for l in lines if l]
        if lines:
            result.append((blocks[b]['y'], lines))
    for entry in edits:
        text = replacement_lines(page, entry, marks, writer)
        if text:
            y = entry['rect'][1]
            pos = next((i for i, (by, _) in enumerate(result) if by > y), len(result))
            result.insert(pos, (y, text))
    return [lines for _, lines in result]


def edge_key(line):
    return re.sub(r'[^a-zäöüß]', '', line.casefold())


def repeated_edges(pages):
    """Lines that repeat at the top or bottom of many pages (letterheads, footers)."""
    if len(pages) < 3:
        return set()
    counts = Counter()
    for blocks in pages:
        lines = [l for b in blocks for l in b]
        counts.update({edge_key(l) for l in lines[:1] + lines[-1:]})
    return {k for k, n in counts.items() if n >= 3 and n >= len(pages)*.6}


def join_lines(lines):
    """Reflow lines of one block; keep breaks before list items and sections."""
    out = []
    for line in lines:
        if not out or LIST_START.match(line):
            out.append(line)
            continue
        prev = out[-1]
        if re.search(r'[A-Za-zÄÖÜäöüß]-$', prev) and line[:1].islower():
            out[-1] = prev[:-1] + line
        else:
            out[-1] = prev + ' ' + line
    return out


def heading(line):
    return len(line) <= 90 and bool(SECTION.match(line)) and not line.endswith((',', ';', '.', ':'))


def render(pages, fmt='md', title='Dokument', page_markers=True, note=''):
    if fmt not in FORMATS:
        raise ValueError('Textformat muss md oder txt sein')
    edges = repeated_edges(pages)
    parts = [f'# {title}' if fmt == 'md' else title]
    if note:
        parts.append(note)
    for n, blocks in enumerate(pages):
        body, total, seen = [], sum(map(len, blocks)), 0
        for block in blocks:
            lines = []
            for line in block:
                edge = seen == 0 or seen == total-1
                seen += 1
                if edge and (PAGE_NUMBER.match(line) or edge_key(line) in edges):
                    continue
                lines.append(line)
            if not lines:
                continue
            if fmt == 'md' and heading(lines[0]) and (len(lines) == 1 or len(lines[0]) < 60):
                body.append('## ' + lines[0])
                lines = lines[1:]
            if lines:
                if body and not body[-1].startswith('## ') and not body[-1].endswith(('.', ':', ';', '!', '?')) and lines[0][:1].islower():
                    body[-1] = '\n'.join(join_lines(body[-1].split('\n') + lines))
                else:
                    body.append('\n'.join(join_lines(lines)))
        if page_markers and len(pages) > 1:
            parts.append(f'[Seite {n+1}]')
        if body:
            parts.append('\n\n'.join(body))
    return '\n\n'.join(parts).strip() + '\n'


def document_text(doc, ocr_words, marks=None, edits=None, fmt='md', title='Dokument', page_markers=True, writer=None):
    """Convert a PDF document to compact text.

    ocr_words(index) must return OCR word tuples for a page without usable text.
    writer(page, entries) draws replacement texts (app.write_edits) so marks
    can be applied to them word by word.
    Returns (text, stats).
    """
    marks, edits = marks or {}, edits or {}
    pages, ocr_pages, empty = [], [], []
    for n, page in enumerate(doc):
        if wf.has_text(page):
            words = page.get_text('words', sort=True)
        else:
            words = ocr_words(n)
            ocr_pages.append(n+1)
        blocks = page_blocks(page, words, marks.get(str(n), []), edits.get(str(n), []), writer)
        if not blocks:
            empty.append(n+1)
        pages.append(blocks)
    note = f'Quelle: {title}.pdf · {len(doc)} Seiten'
    if ocr_pages:
        note += f' · Texterkennung (OCR) auf Seite {compact_ranges(ocr_pages)}, Fehler möglich'
    if empty:
        note += f' · ohne erkannten Text: Seite {compact_ranges(empty)}'
    if fmt == 'md':
        note = '> ' + note
    text = render(pages, fmt, title, page_markers, note)
    return text, {'pages': len(doc), 'ocr_pages': ocr_pages, 'empty_pages': empty, 'characters': len(text)}


def compact_ranges(numbers):
    out, start = [], None
    for i, n in enumerate(numbers):
        if start is None:
            start = n
        if i == len(numbers)-1 or numbers[i+1] != n+1:
            out.append(str(start) if start == n else f'{start}–{n}')
            start = None
    return ', '.join(out)
