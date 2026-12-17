"""Text for agents (.md): knowledge files for AI agents such as ImmoMind.

Pages with a usable text layer are read directly; scanned pages are read from
an OCR text page supplied by the caller. Redaction marks and replacement texts
of the editor are respected, so the text never contains marked content.
Every page starts with a marker like "--- MV Seite 13 ---" so agents can cite
paragraph and page. Long exports are split at page boundaries.
"""
import re
import json
import datetime
import unicodedata
from collections import Counter
import pymupdf as fitz
import workflows as wf

REDACTED = '[geschwärzt]'
NO_TEXT = '[kein Text erkannt]'
SOFT_LIMIT = 140_000   # split above this many characters
HARD_LIMIT = 150_000   # ImmoMind: maximum characters per knowledge file
EDGE = .08             # top / bottom share of the page for headers and footers

PAGE_NUMBER = re.compile(r'^(?:-\s*)?(?:seite|page|s\.)?\s*\d{1,4}\s*(?:(?:von|/|of)\s*\d{1,4})?(?:\s*-)?$', re.I)
LIST_START = re.compile(r'^(?:§|\(?\d{1,3}[.)]\s|\(?[a-zäöü][.)]\s|[-–•·▪*]\s|[☐☑☒□■✓✗]|\d+\.\d+)')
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
        # Content order, not coordinates: rotated replacements stay readable.
        for w in p.get_text('words'):
            box = (w[0]/p.rect.width, w[1]/p.rect.height, w[2]/p.rect.width, w[3]/p.rect.height)
            add_word(lines, (w[5], w[6]), REDACTED if covered(box, marks) else w[4])
    return [l for l in (clean(' '.join(t)) for t in lines.values()) if l]


def page_blocks(page, words, marks=(), edits=(), writer=None):
    """Blocks of a page in reading order (top to bottom, left to right).

    Returns [{'box': (x0, y0, x1, y1) normalized, 'lines': [str, ...]}].
    """
    edit_rects = [entry['rect'] for entry in edits]
    blocks, used = {}, set()
    for w in words:
        box = rect_in_view(page, w[:4])
        if covered(box, edit_rects):
            continue
        block = blocks.setdefault(w[5], {'box': list(box), 'lines': {}})
        b = block['box']
        block['box'] = [min(b[0], box[0]), min(b[1], box[1]), max(b[2], box[2]), max(b[3], box[3])]
        hidden = [i for i, m in enumerate(marks) if covered(box, [m])]
        used.update(hidden)
        block['lines'].setdefault(w[6], []).append((box, REDACTED if hidden else w[4]))
    # Marks over content that is already gone (e.g. a finished, redacted PDF)
    # still leave a visible placeholder, inline where a line passes through.
    for i, m in enumerate(marks):
        if i in used or covered(m, edit_rects):
            continue
        middle = (m[1] + m[3]) / 2
        target = next((line for block in blocks.values() for line in block['lines'].values()
                       if min(t[0][1] for t in line) <= middle <= max(t[0][3] for t in line)), None)
        if target is None:
            blocks[('mark', i)] = {'box': list(m), 'lines': {0: [(tuple(m), REDACTED)]}}
        else:
            pos = next((k for k, t in enumerate(target) if t[0][0] > m[0]), len(target))
            target.insert(pos, (tuple(m), REDACTED))
    result = []
    for block in blocks.values():
        lines = []
        for tokens in block['lines'].values():
            words = []
            for _, token in tokens:
                if not (token == REDACTED and words and words[-1] == REDACTED):
                    words.append(token)
            lines.append(clean(' '.join(words)))
        lines = [l for l in lines if l]
        if lines:
            result.append({'box': tuple(block['box']), 'lines': lines})
    for entry in edits:
        lines = replacement_lines(page, entry, marks, writer)
        if lines:
            result.append({'box': tuple(entry['rect']), 'lines': lines})
    result.sort(key=lambda b: (round(b['box'][1], 3), b['box'][0]))
    return result


def zone(block):
    middle = (block['box'][1] + block['box'][3]) / 2
    return 'top' if middle <= EDGE else 'bottom' if middle >= 1 - EDGE else None


def edge_key(text):
    return re.sub(r'[^a-zäöüß]', '', text.casefold())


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


def paragraphs(blocks):
    out = []
    for block in blocks:
        lines = block['lines']
        if out and re.search(r'[A-Za-zÄÖÜäöüß]-$', out[-1]) and lines[0][:1].islower():
            out[-1] = '\n'.join(join_lines(out[-1].split('\n') + lines))
        else:
            out.append('\n'.join(join_lines(lines)))
    return out


def extract(doc, ocr_words, marks=None, edits=None, writer=None):
    """Read all pages of a document.

    ocr_words(index) returns OCR word tuples for a page without usable text.
    writer(page, entries) draws replacement texts (app.write_edits) so marks
    apply to them word by word. Returns {'pages': [text | None], 'ocr_pages': [n]}.
    """
    marks, edits = marks or {}, edits or {}
    pages, ocr_pages = [], []
    for n, page in enumerate(doc):
        if wf.has_text(page):
            words = page.get_text('words')
        else:
            words = ocr_words(n)
            ocr_pages.append(n+1)
        pages.append(page_blocks(page, words, marks.get(str(n), []), edits.get(str(n), []), writer))
    # Headers / footers: same text in the top or bottom 8 % on at least half
    # of the pages (and on at least two). Digits are ignored, so running page
    # numbers inside a footer do not prevent the match.
    counts = Counter()
    for blocks in pages:
        counts.update({(zone(b), edge_key(' '.join(b['lines']))) for b in blocks if zone(b)})
    repeated = {k for k, c in counts.items() if k[1] and c >= 2 and c >= len(pages) / 2}
    texts = []
    for blocks in pages:
        kept = []
        for b in blocks:
            if zone(b):
                if (zone(b), edge_key(' '.join(b['lines']))) in repeated:
                    continue
                b = dict(b, lines=[l for l in b['lines'] if not PAGE_NUMBER.match(l)])
                if not b['lines']:
                    continue
            kept.append(b)
        texts.append('\n\n'.join(paragraphs(kept)) or None)
    return {'pages': texts, 'ocr_pages': ocr_pages}


def doc_code(index):
    return 'MV' if index == 0 else f'NT{index}'


def valid_code(code):
    code = re.sub(r'\s+', ' ', str(code or '')).strip()
    if not code or len(code) > 20 or '-' * 3 in code:
        raise ValueError('Dokumentkürzel: 1–20 Zeichen, z. B. MV oder NT1')
    return code


def build(documents, title, date=None, soft=SOFT_LIMIT, hard=HARD_LIMIT):
    """Markdown parts for one document or several merged documents.

    documents: [{'title', 'code', 'name', 'pages': [text | None], 'ocr_pages': [n]}
                | {'title', 'name', 'error'}]
    Returns a list of part texts, each at most `hard` characters.
    """
    date = date or datetime.date.today().strftime('%d.%m.%Y')
    merged = len(documents) > 1
    names = ', '.join(d['name'] for d in documents)
    total = sum(len(d.get('pages', [])) for d in documents)
    ocr = sum(len(d.get('ocr_pages', [])) for d in documents)

    def header(x, y):
        line = f'Quelle: {names} · Seiten: {total} · Export: {date} · OCR-Seiten: {ocr}'
        return f'# {title}\n{line}' + (f' · Teil {x} von {y}' if y > 1 else '')

    room = soft - len(header(99, 99)) - 400
    units = []  # (document index, text)
    for i, d in enumerate(documents):
        if d.get('error'):
            units.append((i, f'[FEHLER: Datei konnte nicht gelesen werden ({d["error"]}). Inhalt fehlt.]'))
            continue
        code = valid_code(d.get('code'))
        for n, text in enumerate(d['pages'], 1):
            marker, text = f'--- {code} Seite {n} ---', text or NO_TEXT
            chunk = ''
            for para in text.split('\n\n'):
                while len(para) > room:  # extreme single paragraph: cut hard
                    units.append((i, f'{marker}\n\n{para[:room]}'))
                    para, marker = para[room:], f'--- {code} Seite {n} (Fortsetzung) ---'
                if chunk and len(chunk) + len(para) + 2 > room:
                    units.append((i, f'{marker}\n\n{chunk}'))
                    chunk, marker = '', f'--- {code} Seite {n} (Fortsetzung) ---'
                chunk = f'{chunk}\n\n{para}' if chunk else para
            units.append((i, f'{marker}\n\n{chunk}'))

    parts, current, size, last_doc = [], [], 0, None
    for i, text in units:
        section = ''
        if merged and i != last_doc:
            started = any(j == i for p in parts for j, _ in p) or any(j == i for j, _ in current)
            section = f'## {documents[i]["title"]}' + (' (Fortsetzung)' if started else '')
        addition = len(section) + len(text) + 4
        if current and size + addition > room:
            parts.append(current)
            current, size = [], 0
            if merged:
                section = f'## {documents[i]["title"]}' + (' (Fortsetzung)' if any(j == i for p in parts for j, _ in p) else '')
                addition = len(section) + len(text) + 4
        current.append((i, (section + '\n\n' if section else '') + text))
        size += addition
        last_doc = i
    if current or not parts:
        parts.append(current)
    result = []
    for x, part in enumerate(parts, 1):
        text = '\n\n'.join([header(x, len(parts))] + [t for _, t in part]) + '\n'
        if len(text) > hard:
            raise ValueError('Textteil überschreitet die Zeichengrenze')
        result.append(text)
    return result


def part_names(stem, count):
    return [f'{stem}.md'] if count == 1 else [f'{stem}_Teil{n}.md' for n in range(1, count + 1)]


def pages_label(n):
    return '1 Seite' if n == 1 else f'{n} Seiten'


def compact_ranges(numbers):
    out, start = [], None
    for i, n in enumerate(numbers):
        if start is None:
            start = n
        if i == len(numbers)-1 or numbers[i+1] != n+1:
            out.append(str(start) if start == n else f'{start}–{n}')
            start = None
    return ', '.join(out)


def overview(groups):
    """Index of all tenants with documents, page counts and OCR hints."""
    total = sum(len(g['documents']) for g in groups)
    out = ['# Übersicht', f'{len(groups)} Mieter / Gruppen · {total} Dokumente']
    for g in groups:
        out.append(f'\n## {g["name"]}')
        for d in g['documents']:
            if d.get('error'):
                info = f'FEHLER: {d["error"]}'
            else:
                info = f'Kürzel {d.get("code", "?")} · ' + pages_label(len(d.get('pages', [])))
                if d.get('ocr_pages'):
                    info += f' · OCR auf Seite {compact_ranges(d["ocr_pages"])} – Zahlen/Namen prüfen'
                empty = [n for n, t in enumerate(d.get('pages', []), 1) if not t]
                if empty:
                    info += f' · {NO_TEXT}: Seite {compact_ranges(empty)}'
            out.append(f'- {d["name"]}: {info}')
    return '\n'.join(out) + '\n'


JSON_FORMAT = 'pdf-werkzeug/text'
JSON_VERSION = 1


def build_json(documents, title, date=None):
    """Structured export (.json) of the same text as build().

    One file, never split: pages keep their number and citation mark
    ("MV Seite 13"), so tools can cite paragraph and page like the .md.
    documents: same shape as for build(). Returns the JSON text (UTF-8, LF).
    """
    date = date or datetime.date.today().isoformat()
    docs = []
    for i, d in enumerate(documents):
        if d.get('error'):
            docs.append({'titel': d['title'], 'datei': d['name'], 'fehler': d['error'], 'seiten': []})
            continue
        code = valid_code(d.get('code'))
        ocr = set(d.get('ocr_pages', []))
        pages = [{'seite': n, 'marke': f'{code} Seite {n}', 'ocr': n in ocr,
                  'absaetze': text.split('\n\n') if text else []}
                 for n, text in enumerate(d['pages'], 1)]
        docs.append({'titel': d['title'], 'datei': d['name'], 'kuerzel': code, 'fehler': None,
                      'seitenzahl': len(pages), 'ocr_seiten': sorted(ocr),
                      'seiten_ohne_text': [p['seite'] for p in pages if not p['absaetze']], 'seiten': pages})
    data = {
        'format': JSON_FORMAT, 'version': JSON_VERSION, 'titel': title, 'export': date,
        'quelle': [d['name'] for d in documents],
        'seiten_gesamt': sum(len(d.get('pages', [])) for d in documents),
        'ocr_seiten_gesamt': sum(len(d.get('ocr_pages', [])) for d in documents),
        'hinweise': {'geschwaerzt': REDACTED, 'zitat': '<kuerzel> Seite <n>, z. B. „§ 14.3 MV, S. 13“'},
        'dokumente': docs,
    }
    return json.dumps(data, ensure_ascii=False, indent=2) + '\n'
