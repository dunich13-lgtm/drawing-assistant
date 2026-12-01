"""Path 1 / NIN-22: project facts from PDF drawings (spec 001 R2, D4, D8).

Exact first, AI second (D4): this reads what a vector PDF holds as data, with positions on the sheet:
  - the text layer (TrueType text: titles, room names), merged into lines;
  - the SHX text comments AutoCAD writes into a PDF (PDFSHX): texts drawn in SHX line fonts (numbers, areas, level
    marks) are plotted as lines, but AutoCAD keeps each one as a hidden comment with its content and position;
  - vector drawings (door swing arcs; windows: their tags and the drawings on window layers).
A page with no text and an image on it is a scan: routed to the AI reader (NIN-23), never guessed here.
Scale (D8): read from the sheet ("М 1:100"); when the sheet does not say, it is asked (--scale N records the answer),
never guessed. Every fact keeps its source: file, page, and what it was read from.

Usage: python tools/pdf_reader.py <project> <folder with PDFs | one bundled PDF> [--scale 100]
       -> data/<project>/pdf_facts.json + pdf_facts.md
"""
import argparse
import collections
import glob
import hashlib
import json
import math
import os
import re
import sys

import pymupdf
from shapely.geometry import LineString, Point, box
from shapely.ops import unary_union
from shapely.strtree import STRtree

sys.stdout.reconfigure(encoding='utf-8', errors='replace')
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PT = 25.4 / 72                                       # PDF points -> mm on paper
LEVEL = re.compile(r'(\+-|\+/-|[+\-±]|%%[pP])\s*(\d+[.,]\d{2,3})')
AREA = re.compile(r'(\d+[.,]\d{1,2})\s*(?:m|м)\s*2')
TITLE_WORDS = re.compile(r'план|етаж|кота|партер|сутерен|подпокрив|фасада|разрез|plan|floor|level|elevation|facade|section', re.I)
SCALE = re.compile(r'(?:М|M)\s*1\s*:\s*(\d+)')
ROOM_WORDS = re.compile(r'кухн|дневн|спалн|баня|тоалет|коридор|предвер|балкон|лоджи|склад|килер|трапез|клетка|'
                        r'дом\.?\s*пом|антре|кабинет|офис|wc|room|kitchen|bath|bed|living|hall|storage', re.I)
DATA = {
    'building': re.compile(r'(\d{5}\.\d+\.\d+\.\d+)\s+(\d+[.,]?\d*)\s*м2'),
    'plot': re.compile(r'ПИ\s+(\d{5}\.\d+\.\d+)\s+с\s+площ\s+(\d+[.,]?\d*)\s*м2'),
    'floors': re.compile(r'етажи\s+(\d+)'),
    'apartments': re.compile(r'(\d+)\s+броя\s+жилищни\s+апартаменти'),
    'town': re.compile(r'гр\.\s*([А-Я][а-я]+)'),
    # "ул. ВЕНЕЛИН 127, кв. 169": one or two upper-case words and a number, right before ", кв."
    'street': re.compile(r'(?:ул\.?|\.)\s*„?([А-ЯA-Z]{3,}(?:\s[А-ЯA-Z]{3,})?)\s{1,4}(\d+[а-яa-z]?)\s*,\s*кв\.'),
    'block': re.compile(r'кв\.\s*(\d+)'),
    'upi': re.compile(r'УПИ\s+([IVXLC]+(?:-\d+)?)'),
}


def num(s):
    return float(s.replace(',', '.'))


def fix_cyrillic(t):
    """PDF fonts without a correct Unicode map turn Cyrillic into Latin-extended letters shifted by 0x1D6
    ('ɁȺɋɇȿɆȺɇȿ' = 'ЗАСНЕМАНЕ'): shifted back when most letters fall in that range."""
    if t and all(0x10 <= ord(c) <= 0x1C or c in ' ,.' for c in t):     # digits of the same broken fonts: chr(0x14)+chr(0x18)+chr(0x13) = '150'
        return ''.join(chr(ord(c) + 0x1D) if 0x10 <= ord(c) <= 0x1C else c for c in t)
    letters = [c for c in t if c.isalpha()]
    odd = [c for c in letters if 0x0230 <= ord(c) <= 0x02AF]
    if letters and len(odd) >= 0.6 * len(letters):
        return ''.join(chr(ord(c) + 0x1D6) if 0x0230 <= ord(c) <= 0x02AF else c for c in t)
    return t


def page_texts(pg):
    """[(text, (x0,y0,x1,y1) mm, size_pt, 'text'|'shx')] - text layer lines + SHX comments."""
    out = []
    for b in pg.get_text('dict')['blocks']:
        for line in b.get('lines', []):
            t = fix_cyrillic(''.join(s['text'] for s in line['spans']).strip())
            if t:
                x0, y0, x1, y1 = line['bbox']
                out.append((t, (x0 * PT, y0 * PT, x1 * PT, y1 * PT), max(s['size'] for s in line['spans']), 'text'))
    for a in pg.annots() or []:
        t = (a.info.get('content') or '').strip()
        if t:
            r = a.rect
            out.append((t, (r.x0 * PT, r.y0 * PT, r.x1 * PT, r.y1 * PT), 0.0, 'shx'))
    return out


def center(bb):
    return ((bb[0] + bb[2]) / 2, (bb[1] + bb[3]) / 2)


def door_arcs(pg, scale):
    """Door swing arcs: quarter-circle Bezier curves with a radius of a door leaf (0.55-1.3 m at the sheet's scale)."""
    found = []
    for d in pg.get_drawings():
        for it in d['items']:
            if it[0] != 'c':
                continue
            p0, c1, c2, p3 = it[1], it[2], it[3], it[4]
            chord = math.dist((p0.x, p0.y), (p3.x, p3.y)) * PT * scale / 1000      # metres in the building
            r = chord / math.sqrt(2)
            # a quarter circle as one Bezier: control points ~0.552 r from the ends, at right angles
            if 0.55 <= r <= 1.3:
                m = ((p0.x + p3.x) / 2, (p0.y + p3.y) / 2)
                if not any(math.dist(m, q) < 2 for q in found):
                    found.append(m)
    return len(found)


WIN_LAYER = re.compile(r'window|прозор|fenster|finestr|ventan|fen[eê]tre|дограм|dograma|glaz|остъкл', re.I)
MARKER_LAYER = re.compile(r'marker|tag|mark|text|dim', re.I)


def segments(d):
    """Straight pieces of one PDF drawing (lines, rectangles, quads), in mm on the paper."""
    for it in d['items']:
        if it[0] == 'l':
            pts = [it[1], it[2]]
        elif it[0] == 're':
            r = it[1]
            pts = [pymupdf.Point(r.x0, r.y0), pymupdf.Point(r.x1, r.y0), pymupdf.Point(r.x1, r.y1), pymupdf.Point(r.x0, r.y1), pymupdf.Point(r.x0, r.y0)]
        elif it[0] == 'qu':
            q = it[1]
            pts = [q.ul, q.ur, q.lr, q.ll, q.ul]
        else:
            continue
        for a, b in zip(pts, pts[1:]):
            yield (a.x * PT, a.y * PT, b.x * PT, b.y * PT)


def window_tags(pg, texts):
    """Window tags: two numbers (width over height, '180' / '150') split by a line on a window layer (the marker
    leader). Door tags have their leaders on door layers, so they are not counted."""
    segs = [LineString([(a, b), (c, e)]) for d in pg.get_drawings() if WIN_LAYER.search(d.get('layer') or '')
            for a, b, c, e in segments(d)]
    if not segs:
        return None
    tree = STRtree(segs)
    nums = [t for t in texts if re.fullmatch(r'\d{2,3}', t[0].strip())]
    used, n = set(), 0
    for i, a in enumerate(nums):
        if i in used:
            continue
        ca = center(a[1])
        h = min(a[1][2] - a[1][0], a[1][3] - a[1][1])          # text height (works for turned text too)
        best = min(((math.dist(ca, center(b[1])), j) for j, b in enumerate(nums) if j > i and j not in used),
                   default=None)
        if not best or best[0] >= 3 * h:
            continue
        link = LineString([ca, center(nums[best[1]][1])])
        if any(segs[k].intersects(link) for k in tree.query(link)):
            used |= {i, best[1]}
            n += 1
    return n


def window_bodies(pg, scale):
    """Windows drawn on window layers: the lines grouped into pieces (0.05 m apart at most); a piece 0.4-6 m long and
    at most 1 m deep is a window. Tag leaders across a window can join two windows: lines across the piece longer than
    0.5 m are dropped and the rest regrouped once. A glazed run drawn as one long line is NOT counted (the tags are)."""
    k = scale / 1000                                         # mm on paper -> m in the building
    S = [LineString([(a * k, b * k), (c * k, e * k)]) for d in pg.get_drawings()
         if WIN_LAYER.search(d.get('layer') or '') and not MARKER_LAYER.search(d.get('layer') or '')
         for a, b, c, e in segments(d) if math.hypot(c - a, e - b) * k > 0.005]
    if not S:
        return None
    ang = lambda l: math.atan2(l.coords[1][1] - l.coords[0][1], l.coords[1][0] - l.coords[0][0]) % math.pi

    def groups(lines):
        u = unary_union([l.buffer(0.05) for l in lines])
        G = list(getattr(u, 'geoms', [u]))
        out = [[] for _ in G]
        for l in lines:
            p = l.interpolate(0.5, normalized=True)
            out[min(range(len(G)), key=lambda i: G[i].distance(p))].append(l)
        return out

    def measure(mem):
        w = collections.Counter()
        for l in mem:
            w[round(math.degrees(ang(l)) / 5) * 5 % 180] += l.length
        a = math.radians(w.most_common(1)[0][0])
        ux, uy = math.cos(a), math.sin(a)
        par = [l for l in mem if abs(math.sin(ang(l) - a)) < 0.17]
        al = [x * ux + y * uy for l in par for x, y in l.coords]
        ac = [-x * uy + y * ux for l in par for x, y in l.coords]
        return a, max(al) - min(al), max(ac) - min(ac)

    n, todo = 0, [(g, 0) for g in groups(S)]
    while todo:
        mem, depth = todo.pop()
        a, length, depth_m = measure(mem)
        if 0.4 <= length <= 6.0 and depth_m <= 1.0:
            n += 1
        elif depth == 0:
            rest = [l for l in mem if not (abs(math.sin(ang(l) - a)) > 0.98 and l.length > 0.5)]
            if len(rest) < len(mem):
                todo += [(g, 1) for g in groups(rest)]
    return n


WALL_LAYER = re.compile(r'стен|wall|зид|bearing|structural|masonry|тухл|бетон', re.I)
DIM_LAYER = re.compile(r'dim|размер|оразм', re.I)
DIM_TEXT = re.compile(r'\d{1,3}(?:[  ]?\d{3})*(?:[.,]\d+)?')


def overall_size(pg, scale):
    """Overall size from the drawings on wall layers (m at the sheet's scale): the whole plan, and each building
    (wall groups more than 2 m apart, at least 5 m wide)."""
    k = PT * scale / 1000
    rs = [box(*(v * k for v in d['rect'])) for d in pg.get_drawings() if WALL_LAYER.search(d.get('layer') or '')]
    if not rs:
        return None
    u = unary_union([r.buffer(1.0) for r in rs])
    parts = [g for g in getattr(u, 'geoms', [u]) if min(g.bounds[2] - g.bounds[0], g.bounds[3] - g.bounds[1]) > 5]
    if not parts:
        return None
    size = lambda b: [round(b[2] - b[0] - 2, 2), round(b[3] - b[1] - 2, 2)]
    return dict(whole=size(unary_union(parts).bounds), buildings=[size(g.bounds) for g in parts])


def dimensions(pg, texts, scale):
    """Dimension numbers on dimension layers, each checked against its own dimension line: the distance between the
    extension lines on either side of the number, at the sheet's scale. That gives the unit (cm / mm / m) and shows
    dimension texts that were typed over (written value != drawn length)."""
    segs = [LineString([(a, b), (c, e)]) for d in pg.get_drawings() if DIM_LAYER.search(d.get('layer') or '')
            for a, b, c, e in segments(d) if math.hypot(c - a, e - b) > 2]
    if not segs:
        return None
    tree = STRtree(segs)
    out = []
    for t in texts:
        s_ = t[0].strip()
        if not DIM_TEXT.fullmatch(s_):
            continue
        v = float(s_.replace(' ', '').replace(' ', '').replace(',', '.'))
        x0, y0, x1, y1 = t[1]
        c = Point((x0 + x1) / 2, (y0 + y1) / 2)
        horiz = (x1 - x0) >= (y1 - y0)
        best = None
        for i in tree.query(c.buffer(4)):
            g = segs[i]
            (ax, ay), (bx, by) = g.coords
            if horiz != (abs(bx - ax) >= abs(by - ay)) or not 0.15 * g.length < g.project(c) < 0.85 * g.length:
                continue
            if best is None or g.distance(c) < best[0]:
                best = (g.distance(c), g)
        if not best or best[0] > 3.5:
            continue
        g = best[1]
        (ax, ay), (bx, by) = g.coords
        ang = math.atan2(by - ay, bx - ax)
        pr, cuts = g.project(c), []
        for j in tree.query(g.buffer(0.3)):
            (ex, ey), (fx, fy) = segs[j].coords
            if abs(math.sin(math.atan2(fy - ey, fx - ex) - ang)) < 0.98:      # extension lines: at right angles
                continue
            x = segs[j].intersection(g.buffer(0.3))
            if not x.is_empty:
                cuts.append(g.project(x.centroid))
        lo = max((q for q in cuts if q < pr - 0.5), default=None)
        hi = min((q for q in cuts if q > pr + 0.5), default=None)
        if lo is None or hi is None:
            continue
        L = (hi - lo) * scale / 1000
        unit = next((u for f, u in ((100, 'cm'), (1000, 'mm'), (1, 'm')) if abs(v / f - L) <= max(0.02 * L, 0.011)), None)
        out.append(dict(text=s_, value=v, drawn_m=round(L, 3), unit=unit, horizontal=horiz, at_mm=[round(c.x), round(c.y)]))
    return out


# building data in text documents (explanatory note, specification): "label" then its value, as a table or "LABEL: value"
DOC_LABELS = [
    ('address', r'Административен адрес'), ('building_ids', r'Идентификатори на\s+сградите'),
    ('year_built', r'Година на построяване'), ('ownership', r'Вид собственост'),
    ('sections', r'Брой секции\s*/\s*входове'), ('floors_text', r'Брой етажи'), ('apartments', r'Брой апартаменти'),
    ('gfa_with_basement_m2', r'Разгъната застр?оена площ със сутерен'),
    ('gfa_m2', r'Разгъната застр?оена площ(?! със)(?: по ЗУТ)?'), ('built_up_m2', r'(?<!Разгъната )Застроена площ'),
    ('volume_m3', r'Застроен обем'), ('height_m', r'Височина(?: на сградата)?'), ('category', r'Категория на строежа'),
    ('object_name', r'ОБЕКТ\s*:'), ('investor', r'ВЪЗЛОЖИТЕЛ\s*:'), ('discipline', r'ЧАСТ\s*:'), ('phase', r'ФАЗА\s*:'),
]
AREA_UNIT = r'м²|м2|m2|кв\.?\s*м'
DOC_NUMBER = {'gfa_m2': AREA_UNIT, 'gfa_with_basement_m2': AREA_UNIT, 'built_up_m2': AREA_UNIT,
              'volume_m3': r'м³|м3|m3|куб\s*\.?\s*м', 'height_m': r'\bм\b|\bm\b'}


def document_facts(text):
    """{key: value} from a text page: each label's value is the text up to the next label (empty values dropped)."""
    hits = sorted((m.start(), m.end(), k) for k, rx in DOC_LABELS for m in re.finditer(rx, text))
    out = {}
    for n, (a, b, k) in enumerate(hits):
        if k in out:
            continue
        end = hits[n + 1][0] if n + 1 < len(hits) else len(text)
        raw = text[b:end]
        if k in DOC_NUMBER:            # numbers: blank lines between label and value are common (tab-aligned notes)
            v = re.sub(r'\s+', ' ', raw)[:120]
        else:
            body = raw.lstrip(' :\t\r\n')
            v = re.split(r'\n\s*\n|[ОO]писание|Съгласували', body)[0]
            if k in ('investor', 'discipline', 'phase'):    # 'LABEL: value' on one line
                v = v.split('\n')[0]
        v = re.sub(r'\s+', ' ', v).strip(' :;-–')
        if not v or len(v) > (400 if k == 'object_name' else 200):
            continue
        if k in DOC_NUMBER:
            m = re.search(r'(\d[\d\s]*(?:[.,]\d+)?)\s*(?:' + DOC_NUMBER[k] + ')', v)
            if not m:
                continue
            v = num(re.sub(r'\s', '', m.group(1)))
        elif k == 'apartments':
            m = re.match(r'(\d+)', v)
            v = int(m.group(1)) if m else None
        elif k == 'year_built':
            m = re.search(r'(1[89]\d\d|20\d\d)', v)
            v = int(m.group(1)) if m else None
        if v not in (None, ''):
            out[k] = v
    if 'floors_text' in out:
        m = re.search(r'(\d+)\s+жилищни\s+етаж', out['floors_text'])
        if m:
            out['floors'] = int(m.group(1))                  # residential floors
        m = re.search(r'(\d+)\s+надземни', out['floors_text'])
        if m:
            out['floors_above_ground'] = int(m.group(1))
    m = re.search(r'общо\s+(\d+)\s+(?:отделни|самостоятелни)\s+обекта', text)
    if m:
        out['units'] = int(m.group(1))
    if 'address' not in out:
        m = re.search(r'с адрес\s+(.{8,160}?)(?:,?\s*ID\s*№|,?\s*сграда с идентификатор|\s+за достигане|\n\s*\n)', text, re.S)
        if m:
            out['address'] = re.sub(r'\s+', ' ', m.group(1)).strip(' ,')
    m = re.search(r'ID\s*№\s*:?\s*(\d{5}\.\d+\.\d+(?:\.\d+)?)', text)
    if m and 'building_ids' not in out:
        out['building_ids'] = m.group(1)
    return out


SCHEDULE_TITLE = re.compile(r'СПЕЦИФИКАЦИЯ НА (ДОГРАМА|ПРОЗОРЦИ|ВРАТИ)|(WINDOW|DOOR) SCHEDULE', re.I)
TYPE_MARK = re.compile(r'[ПВWDBP]\d+[а-яa-z]?')      # Latin B / P typed for В / П happen
COUNT = re.compile(r'\d+|---|-')


def schedule(pg):
    """A door / window schedule ('СПЕЦИФИКАЦИЯ НА ДОГРАМА / ВРАТИ'): one row per type (П1, В2 ...) with the count per
    column (facades, floors ...), the total ('общо'), unit and total area, and the size (two numbers in the drawing of the
    type whose product is the unit area). Read by position: the table's text order is scrambled in the PDF."""
    text = pg.get_text()
    m = SCHEDULE_TITLE.search(text)
    if not m:
        return None
    kind = 'doors' if re.search(r'ВРАТИ|DOOR', m.group(0), re.I) else 'windows'
    W = [(w[0], w[1], w[2], w[3], w[4]) for w in pg.get_text('words')]
    total_h = next((w for w in W if w[4].lower() in ('общо', 'total')), None)
    if not total_h:
        return None
    unit_h = next((w for w in W if w[4] == 'ед.'), None)
    all_h = next((w for w in W if w[4] in ('обща',)), None)
    cols = [w for w in W if total_h[1] - 25 < w[1] < total_h[3] + 15 and w[0] < total_h[0] - 20     # the header row
            and re.fullmatch(r'[А-Яа-я]{4,}', w[4])
            and w[4].lower() not in ('фасада', 'графично', 'изображение', 'описание', 'площ')]
    cx = lambda w: (w[0] + w[2]) / 2
    marks = sorted([w for w in W if TYPE_MARK.fullmatch(w[4]) and w[0] < 120], key=lambda w: w[1])
    rows, flags = [], []
    for i, mk in enumerate(marks):
        y0, y1 = mk[1] - 15, (marks[i + 1][1] - 15 if i + 1 < len(marks) else pg.rect.height)
        band = [w for w in W if y0 <= w[1] < y1 and w[1] > total_h[3]]
        tot = [w for w in band if abs(cx(w) - cx(total_h)) < 25 and COUNT.fullmatch(w[4])]
        if not tot:
            continue
        y = tot[0][1]
        cell = lambda h: next((w[4] for w in band if abs(cx(w) - cx(h)) < 30 and abs(w[1] - y) < 8 and w[4] != 'бр.'), None)
        cnt = lambda t: int(t) if t and t.isdigit() else 0
        per = {c[4]: cnt(cell(c)) for c in cols}
        ua = cell(unit_h) if unit_h else None
        ta = cell(all_h) if all_h else None
        ua = float(ua) if ua and re.fullmatch(r'\d+\.\d+', ua) else None
        size = None
        nums = [w for w in band if w[0] < (cols[0][0] if cols else total_h[0]) - 10 and re.fullmatch(r'\d{2,3}', w[4])]
        for a in nums:
            for b in nums:
                if a is not b and ua and abs(int(a[4]) * int(b[4]) / 1e4 - ua) < 0.03 and (a[2] - a[0]) >= (a[3] - a[1]):
                    size = [int(a[4]), int(b[4])]                  # width (written along) x height
        if per and sum(per.values()) != cnt(tot[0][4]):
            flags.append(f"{mk[4]}: columns add up to {sum(per.values())}, total says {cnt(tot[0][4])}")
        desc_h = next((w for w in W if w[4].upper().startswith('ОПИСАНИЕ')), None)
        desc = ''
        if desc_h:                                           # the description column, in reading order
            dw = sorted([w for w in band if w[0] >= desc_h[0] - 25], key=lambda w: (round(w[1] / 4), w[0]))
            desc = ' '.join(w[4] for w in dw).strip()
        rows.append(dict(type=mk[4], total=cnt(tot[0][4]), per_column=per, unit_area_m2=ua,
                         total_area_m2=float(ta) if ta and re.fullmatch(r'\d+\.\d+', ta) else None, size_cm=size,
                         description=desc))
    return dict(kind=kind, rows=rows, flags=flags) if rows else None


MEASURE_TITLE = re.compile(r'ТОПЛОИЗОЛ|ТОПОЛОИЗОЛ|ДЕТАЙЛ|ХИДРОИЗОЛ|ДОГРАМА|МАЗИЛКА|ОБРЪЩАНЕ|ЦОКЪЛ|КОРНИЗ|ТЕРМОПАНЕЛ')
MATERIAL = re.compile(r'цвят|RAL\s*\d|NCS|по мостра', re.I)
THICK = re.compile(r'(EPS|XPS|БПС|ЕПС|вата|термопанел|мембрана|мазилка)[^;]{0,60}?\d+([.,]\d+)?\s*(см|cm|мм|mm)\b', re.I)


def _joined(lines):
    """Text lines in reading order, a line ending with '-' or followed by a lower-case continuation right under it joined."""
    out = []
    for t in sorted(lines, key=lambda t: (round(t[1][1]), t[1][0])):
        x = re.sub(r'\s+', ' ', t[0]).strip()
        if out and abs(out[-1][1][0] - t[1][0]) < 40 and 0 < t[1][1] - out[-1][1][1] < 12 and (
                out[-1][0].endswith('-') or (x[:1].isdigit() and not out[-1][0][-1:].isdigit())):
            out[-1] = (out[-1][0].rstrip('- ') + ' - ' + x if out[-1][0].endswith('-') else out[-1][0] + ' ' + x, t[1])
        else:
            out.append((x, t[1]))
    return out


def design_notes(pg, texts):
    """What a sheet says about the design (for the note's drafted prose, spec 003 D2), without guessing which callout
    belongs to which drawing:
    - details: the detail titles (upper case; a title running over two lines is joined);
    - layers: every line naming a material with a thickness (EPS 15 см, кам. вата 20 cm, XPS 2 см ...);
    - legend: the legend's upper-case lines with their thickness ('... - EPS d = 15 cm');
    - materials: finish and colour lines ('силиконова мазилка цвят по мостра', RAL / NCS)."""
    tl = [t for t in texts if t[3] == 'text']
    out = dict(details=[], layers=[], legend=[], materials=[])
    titles = []
    for t in sorted([t for t in tl if t[0].isupper() and len(t[0].strip()) > 6], key=lambda t: (round(t[1][1]), t[1][0])):
        x = re.sub(r'\s+', ' ', t[0]).strip()
        if titles and abs(titles[-1][1][0] - t[1][0]) < 40 and 0 < t[1][1] - titles[-1][1][1] < 8:
            titles[-1] = (titles[-1][0] + ' ' + x, t[1])
        else:
            titles.append((x, t[1]))
    leg = [t for t in tl if t[0].strip().upper().startswith('ЛЕГЕНДА')]
    for x, bb in titles:
        if not MEASURE_TITLE.search(x) or re.search(r'НАИМЕНОВАНИЕ|ЛЕГЕНДА|ЗАБЕЛЕЖКА', x):
            continue
        if leg and abs(bb[0] - leg[0][1][0]) < 100 and abs(bb[1] - leg[0][1][1]) < 90:
            continue                                             # legend lines are read below
        if re.search(r'ТОПЛОИЗОЛИРАНЕ|ДЕТАЙЛ|ВРЪЗКА', x) and not re.fullmatch(r'ДЕТАЙЛ\s*\d+', x):
            out['details'].append(x)
    for x, _ in _joined(tl):
        m = THICK.search(x)
        if m and len(x) < 120:
            out['layers'].append(x.strip(' -'))
    if leg:
        L = leg[0][1]
        near = [t for t in tl if abs(t[1][0] - L[0]) < 100 and -5 < t[1][1] - L[1] < 90 and t is not leg[0]
                and (t[0].isupper() or re.search(r'EPS|XPS|вата|d\s*=', t[0]))]
        items = []
        for x, _ in _joined(near):
            x = re.sub(r'\s+\d{2,4}\b(?!\s*(cm|см|mm))|\bпп\b', '', x).strip(' -')
            if items and not re.search(r'd\s*=|МАЗИЛКА|ДОГРАМА', items[-1]) and not MEASURE_TITLE.search(x.split(' ')[0]):
                items[-1] = items[-1] + ' ' + x                  # a legend line wrapped onto the next line
            elif MEASURE_TITLE.search(x.upper()) and x.isupper() or re.search(r'd\s*=', x):
                items.append(x)
        out['legend'] = items
    out['materials'] = [t[0].strip() for t in tl if MATERIAL.search(t[0]) and len(t[0]) < 120]
    key = lambda x: re.sub(r'[\s.\-]+', '', x.lower().replace('топлоизоалция', 'топлоизолация').replace('нова', ''))
    for k in out:
        seen, keep = set(), []
        for x in out[k]:
            if key(x) not in seen:
                seen.add(key(x))
                keep.append(x)
        out[k] = keep
    return out if any(out.values()) else None

def scan_page(path, i, size_mm, reading):
    """A scanned page: its facts are what the AI reader saw (tools/scan_reader.py -> scan_readings.json), every
    value marked "please check". Without a reading the page is only listed (nothing is guessed)."""
    page = dict(file=os.path.basename(path), page=i + 1, kind='scan', sheet_mm=size_mm, facts={})
    if not reading:
        page['note'] = 'a scan (no text layer): run tools/scan_reader.py tiles, read the tiles, then rerun'
        return page
    src = f"{os.path.basename(path)} p.{i + 1}: scan read by AI (Claude)"
    pc = 'please check'
    page['kind'] = reading.get('kind', 'other')
    page['title'] = reading.get('title', '')
    page['scan'] = True
    F = page['facts']
    if reading.get('level') is not None:
        F['level'] = dict(value=reading['level'], source=f"{src}: {reading.get('level_source', 'title')}", confidence=pc)
    if reading.get('level_marks'):
        F['level_marks'] = dict(value=sorted(reading['level_marks']), source=f'{src}: level marks', confidence=pc)
    if reading.get('rooms') is not None:
        rooms = [dict(name=r['name'], area_written_m2=r['area_m2'], unsure=bool(r.get('unsure')))
                 for r in reading['rooms'] if not r.get('unsure')]
        F['rooms'] = dict(value=rooms, source=f'{src}: room names and written areas', confidence=pc,
                          unsure=[r for r in reading['rooms'] if r.get('unsure')])
    for k in ('unit_totals', 'gfa_written', 'data_table'):
        if reading.get(k):
            F[k] = dict(value=reading[k], source=f'{src}: {k.replace("_", " ")}', confidence=pc)
    if reading.get('notes'):
        page['note'] = reading['notes']
    return page


def read_page(path, i, pg, scale_answer, readings=None):
    texts = page_texts(pg)
    size_mm = (round(pg.rect.width * PT), round(pg.rect.height * PT))
    imgs = pg.get_images()
    if not texts and imgs:
        R = readings or {}
        fp = hashlib.md5(pg.parent.xref_stream_raw(imgs[0][0])).hexdigest()
        return scan_page(path, i, size_mm, R.get(f"{os.path.basename(path)} p{i + 1}") or R.get(fp))
    tl = [t for t in texts if t[3] == 'text']
    # the title: the largest line with a title word (a grid bubble 'A' can be larger), else the largest line of words
    worded = [t for t in tl if TITLE_WORDS.search(t[0])] or [t for t in tl if sum(c.isalpha() for c in t[0]) >= 4]
    title = max(worded, key=lambda t: t[2]) if worded else None
    if title:                       # a title can run over several lines: the same size, right under each other
        lines = sorted([t for t in tl if t[2] >= title[2] * 0.9 and abs(center(t[1])[0] - center(title[1])[0]) < 120
                        and len(t[0].strip()) >= 3
                        and -5 <= t[1][1] - title[1][1] <= 3 * (title[1][3] - title[1][1]) + 5], key=lambda t: t[1][1])
        bb = (min(t[1][0] for t in lines), min(t[1][1] for t in lines), max(t[1][2] for t in lines), max(t[1][3] for t in lines))
        title = (' '.join(t[0] for t in lines), bb, title[2], 'text')
    T = title[0] if title else ''
    kind = 'facade' if re.search(r'фасада|facade|elevation', T, re.I) else \
        'section' if re.search(r'разрез|section', T, re.I) else 'plan' if T else 'other'
    n_draw = len(pg.get_drawings())                 # a text document (note, specification, bill): text, few lines
    if max(size_mm) <= 430 and (n_draw < 400 and sum(len(t[0]) for t in tl) > 400 or n_draw < 50 and tl):
        kind = 'document'
    src = lambda how: f"{os.path.basename(path)} p.{i + 1}: {how}"
    page = dict(file=os.path.basename(path), page=i + 1, kind=kind, title=T, sheet_mm=size_mm, facts={})
    F = page['facts']
    # scale
    sc = next((int(m.group(1)) for t in texts for m in [SCALE.search(t[0])] if m), None)
    if not sc and any(re.search(r'мащаб|scale', t[0], re.I) for t in texts):    # title block: 'МАЩАБ:' + '1:75'
        sc = next((int(m.group(1)) for t in texts for m in [re.fullmatch(r'\s*1\s*:\s*(\d+)\s*', t[0])] if m), None)
    if sc:
        F['scale'] = dict(value=sc, source=src('scale text on the sheet'), confidence='high')
    elif scale_answer:
        sc = scale_answer
        F['scale'] = dict(value=sc, source='answered by the user (the sheet has no scale)', confidence='user')
    else:
        F['scale'] = dict(value=None, source=src('no scale text or scale bar on the sheet'), confidence='ask')
    # level of a plan: in the title ("... КОТА +2,78"), or the SHX level mark right next to the title
    if kind == 'plan' and title:
        m = LEVEL.search(T)
        if m:
            F['level'] = dict(value=(-1 if m.group(1) == '-' else 1) * num(m.group(2)), source=src(f"title '{T}'"),
                              confidence='high')
        elif re.search(r'кота|level', T, re.I):
            tc = center(title[1])
            cand = [(math.dist(center(t[1]), tc), t) for t in texts if t[3] == 'shx' and LEVEL.fullmatch(t[0].strip())]
            if cand:
                d, t = min(cand, key=lambda c: c[0])
                if d < 60 + (title[1][2] - title[1][0]) / 2:
                    m = LEVEL.fullmatch(t[0].strip())
                    F['level'] = dict(value=(-1 if m.group(1) == '-' else 1) * num(m.group(2)),
                                      source=src(f"title '{T.strip()}' + level text '{t[0]}' next to it (SHX)"),
                                      confidence='high')
    # level marks of facades / sections
    if kind in ('facade', 'section', 'other'):
        lv = sorted({(-1 if m.group(1) == '-' else 1) * num(m.group(2)) for t in texts if t[3] == 'shx'
                     for m in [LEVEL.fullmatch(t[0].strip())] if m})
        F['level_marks'] = dict(value=lv, source=src('level marks (SHX texts)'), confidence='high')
    # rooms: each written area (SHX "11,92 m2") with the nearest room name of the text layer
    if kind == 'plan':
        names = [t for t in tl if ROOM_WORDS.search(t[0])]
        rooms, section_areas, unit_totals = [], [], []
        for t in texts:                      # areas: SHX comments and the text layer (TrueType area labels)
            m = AREA.search(t[0])
            if not m:
                continue
            a = num(m.group(1))
            if re.search(r'секция|РЗП', t[0], re.I) or a > 150:
                section_areas.append((a, t[0]))
                continue
            c = center(t[1])
            near = min(names, key=lambda n: math.dist(center(n[1]), c)) if names else None
            nm = near[0] if near and math.dist(center(near[1]), c) < 15 else '(no name)'
            aps = [n for n in tl if re.match(r'^\s*(Ап|ап|Apt|Unit|апартамент)', n[0])]
            d_ap = min((math.dist(center(n[1]), c) for n in aps), default=1e9)
            d_nm = math.dist(center(near[1]), c) if near else 1e9
            if a > 40 and (nm == '(no name)' or d_ap < 10):   # an apartment / unit total (its 'Ап' label right there)
                unit_totals.append(a)
                continue
            rooms.append(dict(name=nm, area_written_m2=a, at_mm=[round(c[0]), round(c[1])]))
        F['rooms'] = dict(value=rooms, source=src('room areas (SHX texts) with the nearest room name (text layer)'),
                          confidence='high')
        if unit_totals:
            F['unit_totals'] = dict(value=sorted(unit_totals), source=src('areas over 40 m2 with no room name next to '
                                                                           'them: apartment / unit totals'), confidence='medium')
        if section_areas:
            F['gfa_written'] = dict(value=[dict(area_m2=a, text=re.sub(r'(.+?)\1+', r'\1', t)) for a, t in section_areas],
                                    source=src('РЗП texts (SHX)'), confidence='high')
        if sc:
            F['door_arcs'] = dict(value=door_arcs(pg, sc), source=src(f'door swing arcs in the vector drawing (radius '
                                                                       f'0.55-1.3 m at 1:{sc})'), confidence='medium')
        size = overall_size(pg, sc) if sc else None
        if size:
            F['overall_size'] = dict(value=size['whole'], buildings=size['buildings'], unit='m',
                                     source=src(f'drawings on wall layers at 1:{sc} (outer extents)'), confidence='medium')
        dims = dimensions(pg, texts, sc) if sc else None
        if dims:
            ok = [d for d in dims if d['unit']]
            unit = collections.Counter(d['unit'] for d in ok).most_common(1)[0][0] if ok else None
            f_ = {'cm': 100, 'mm': 1000, 'm': 1}.get(unit, 1)
            longest = [max((d['value'] / f_ for d in ok if d['horizontal'] == h), default=None) for h in (True, False)]
            F['dimensions'] = dict(value=len(dims), agree=len(ok), unit=unit, longest_m=longest,
                                   differ=[dict(text=d['text'], drawn_m=d['drawn_m'], at_mm=d['at_mm'])
                                           for d in dims if not d['unit']],
                                   source=src(f'dimension texts on dimension layers, each checked against its drawn line at 1:{sc}'),
                                   confidence='high' if ok else 'please check')
        marks = collections.Counter(t[0].strip().replace('P', 'П').replace('B', 'В') for t in texts
                                    if re.fullmatch(r'[ПВPB]\d{1,2}[а-я]?', t[0].strip()))
        if marks:
            F['type_marks'] = dict(value=dict(sorted(marks.items())), source=src('door / window type marks (П.., В..)'),
                                   confidence='high')
        tags = window_tags(pg, texts)
        bodies = window_bodies(pg, sc) if sc else None
        if tags is not None or bodies is not None:
            n = tags if tags else bodies
            agree = tags is not None and bodies is not None and tags == bodies
            F['windows'] = dict(value=n, tags=tags, bodies=bodies,
                                source=src('window tags (width/height split by a window-layer line)' if tags else
                                           'window-layer drawings grouped into windows'),
                                confidence='high' if agree else 'medium',
                                note=None if agree else f'tags {tags}, drawn windows {bodies}: please check')
    sch = schedule(pg) if kind == 'document' else None
    if sch:
        F['schedule'] = dict(value=sch, source=src(f"{'door' if sch['kind'] == 'doors' else 'window'} schedule table (by position)"),
                             confidence='high')
        page['title'] = ('СПЕЦИФИКАЦИЯ НА ВРАТИ' if sch['kind'] == 'doors' else 'СПЕЦИФИКАЦИЯ НА ДОГРАМА')
    if kind == 'document':
        dfacts = document_facts(pg.get_text())
        if dfacts:
            F['document_facts'] = dict(value=dfacts, source=src('the text of the document (label + value)'), confidence='high')
    dn = design_notes(pg, texts) if kind != 'document' else None
    if dn:
        F['design_notes'] = dict(value=dn, source=src('detail titles + layers, legend, finish / colour notes'),
                                 confidence='high')
    # building data table (any sheet)
    blob = ' '.join(t[0] for t in texts)
    data = {}
    for k, rx in DATA.items():
        ms = rx.findall(blob)
        if ms:
            data[k] = sorted(set(ms))
    if data:
        F['data_table'] = dict(value=data, source=src('the building data table on the sheet'), confidence='high')
    return page


def write_md(pdir, out, compare=None):
    """Fact sheet from the PDFs; with compare = an EE engine output folder (the same building read from its DXFs),
    every value is checked against it (acceptance test, spec 001)."""
    pages = out['pages']
    plans = sorted([p for p in pages if p['kind'] == 'plan' and 'level' in p['facts']], key=lambda p: p['facts']['level']['value'])
    L = [f"# Fact sheet from PDFs: {out['project']}", '', f"Folder: `{out['folder']}`", '', '## Данни и източници', '',
         '| Value | Source | Confidence |', '|---|---|---|']
    data = collections.defaultdict(set)
    srcs = {}
    cf = lambda src: 'please check' if src and 'scan read by AI' in src else 'high'
    for p in pages:
        for k, v in p['facts'].get('data_table', {}).get('value', {}).items():
            for x in v:
                data[k].add(tuple(x) if isinstance(x, (list, tuple)) else x)
            srcs[k] = p['facts']['data_table']['source']
    if data.get('town') or data.get('street'):
        addr = ', '.join(['гр. ' + t for t in sorted(data.get('town', []))] +
                         ['ул. ' + ' '.join(s_) for s_ in sorted(data.get('street', []))] +
                         ['кв. ' + b for b in sorted(data.get('block', []))] + ['УПИ ' + u for u in sorted(data.get('upi', []))])
        L.append(f"| Address: **{addr}** | {srcs.get('town') or srcs.get('street')} | {cf(srcs.get('town') or srcs.get('street'))} |")
    for pid, area in sorted(data.get('plot', [])):
        L.append(f"| Plot ПИ {pid}: **{area} m2** | {srcs['plot']} | {cf(srcs['plot'])} |")
    for bid, area in sorted(data.get('building', [])):
        L.append(f"| Building {bid}, built-up area: **{area} m2** | {srcs['building']} | {cf(srcs['building'])} |")
    for k, label in (('floors', 'Floors'), ('apartments', 'Apartments')):
        if data.get(k):
            L.append(f"| {label}: **{', '.join(sorted(data[k]))}** | {srcs[k]} | {cf(srcs[k])} |")
    marks = sorted({m for p in pages if p['kind'] in ('facade', 'section') for m in p['facts'].get('level_marks', {}).get('value', [])})
    scan_marks = any(p.get('scan') and p['facts'].get('level_marks') for p in pages)
    L.append(f"| Level marks: **{', '.join(f'{m:+.2f}' for m in marks)}** | facades + section "
             f"({'scans read by AI' if scan_marks else 'SHX texts'}) | {'please check' if scan_marks else 'high'} |")
    sc = sorted({p['facts']['scale']['value'] for p in pages if p['facts'].get('scale', {}).get('value')})
    ssrc = sorted({p['facts']['scale']['confidence'] for p in pages if p['facts'].get('scale')})
    L.append(f"| Scale: **1:{', 1:'.join(map(str, sc)) if sc else '?'}** | {'answered by the user' if 'user' in ssrc else 'on the sheets'} | "
             f"{'user' if 'user' in ssrc else 'high'} |")
    known = {}
    if compare:
        for f in glob.glob(os.path.join(compare, 'L*_manifest.json')):
            m = json.load(open(f, encoding='utf-8'))
            known[round(m['level']['elev_mm'] / 1000, 2)] = m
    L += ['', '## Floors', '', '| Level | Plan | Rooms with a written area | Sum m2 | Doors (swing arcs) | Windows (tags / drawn) | РЗП written |'
          + (' Check against the DXF |' if known else ''), '|---|---|---|---|---|---|---|' + ('---|' if known else '')]
    for p in plans:
        f = p['facts']
        lv = f['level']['value']
        rooms = f.get('rooms', {}).get('value', [])
        doors = f.get('door_arcs', {}).get('value')
        gfa = '; '.join(f"{g['area_m2']}" for g in f.get('gfa_written', {}).get('value', [])) or '-'
        w = f.get('windows', {})
        wins = w.get('value')
        wtxt = f"{wins} ({w.get('tags')} / {w.get('bodies')})" if w else '-'
        row = f"| {lv:+.2f} | {p['file']} p.{p['page']} | {len(rooms)} | {sum(r['area_written_m2'] for r in rooms):.2f} | {doors} | {wtxt} | {gfa} |"
        if known:
            m = known.get(round(lv, 2))
            if m:
                kd = sum(1 for o in m['openings'] if o['kind'] == 'door')
                kl = collections.Counter(r['area_label_m2'] for r in m['rooms'] if r.get('area_label_m2'))
                gl = collections.Counter(r['area_written_m2'] for r in rooms)
                matched = sum((kl & gl).values())
                kw = sum(1 for o in m['openings'] if o['kind'] in ('window', 'vent'))     # the engine calls roof-space windows vents
                vents = ' (vents in the engine)' if any(o['kind'] == 'vent' for o in m['openings']) else ''
                dtxt = f"doors {doors}/{kd} {'✓' if doors == kd else '✗'}" if doors is not None else 'doors not read'
                wtxt2 = f"windows {wins}/{kw}{vents} {'✓' if wins == kw else '✗'}" if wins is not None else 'windows not read'
                row += (f" {dtxt}; {wtxt2}; room areas {matched}/{sum(kl.values())} equal"
                        f"{' (the rest: rooms the engine joins, e.g. entrance + corridor, whose two written areas it adds)' if matched < sum(kl.values()) else ''} |")
            else:
                row += ' - |'
        L.append(row)
    for p in plans:
        rooms = p['facts'].get('rooms', {}).get('value', [])
        if not rooms:
            continue
        L += ['', f"### Rooms {p['facts']['level']['value']:+.2f} ({p['file']} p.{p['page']}{', scan: please check' if p.get('scan') else ''})", '', '| Room | Written m2 |', '|---|---|']
        L += [f"| {r['name']} | {r['area_written_m2']} |" for r in rooms]
    if out['questions']:
        L += ['', '## Questions', ''] + [f'- {q}' for q in out['questions']]
    L += ['', '_Read from the PDFs: text layer + SHX text comments + scans read by AI (please check) + vector door arcs + window tags and window-layer drawings. Nothing written to the vault._']
    open(os.path.join(pdir, 'pdf_facts.md'), 'w', encoding='utf-8').write('\n'.join(L) + '\n')


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('project')
    ap.add_argument('folder', help='a folder of PDFs, or one PDF (a bundle: every page is read)')
    ap.add_argument('--scale', type=int, help='the scale the user gave for sheets that do not say it (1:N)')
    ap.add_argument('--compare-ee', help='EE engine output of the same building (from its DXFs): check every value')
    ap.add_argument('--scan-readings', help='what the AI read on the scanned pages (default data/<project>/scan_readings.json)')
    a = ap.parse_args()
    pdir = os.path.join(ROOT, 'data', a.project)
    os.makedirs(pdir, exist_ok=True)
    rp = a.scan_readings or os.path.join(pdir, 'scan_readings.json')
    import scan_reader
    readings = scan_reader.load_readings(rp)
    pages = []
    files = [a.folder] if os.path.isfile(a.folder) else sorted(glob.glob(os.path.join(a.folder, '*.pdf')))
    for path in files:
        d = pymupdf.open(path)
        for i, pg in enumerate(d):
            pages.append(read_page(path, i, pg, a.scale, readings))
    ask = sorted({f"{p['file']} p.{p['page']}" for p in pages if p.get('facts', {}).get('scale', {}).get('confidence') == 'ask'})
    out = dict(project=a.project, folder=a.folder, pages=pages,
               questions=([f"scale of {', '.join(ask)}: the sheets do not say it - answer with --scale N (1:N)"] if ask else []))
    json.dump(out, open(os.path.join(pdir, 'pdf_facts.json'), 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
    for p in pages:
        f = p.get('facts', {})
        print(f"{p['file']} p{p['page']}: {p['kind']:7} | {p.get('title', '')[:45]:45} | scale {f.get('scale', {}).get('value')}"
              f" | level {f.get('level', {}).get('value')} | rooms {len(f.get('rooms', {}).get('value', []))}"
              f" | doors(arcs) {f.get('door_arcs', {}).get('value')} | windows {f.get('windows', {}).get('value')} | marks {f.get('level_marks', {}).get('value', '')}")
    for q in out['questions']:
        print('ASK', q)
    write_md(pdir, out, a.compare_ee)
    print('->', os.path.join(pdir, 'pdf_facts.md'))


if __name__ == '__main__':
    main()
