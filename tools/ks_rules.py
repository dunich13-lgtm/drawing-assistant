"""Spec 003 R3 / NIN-28: the КС (bill of quantities) positions of a reference КС, each with a quantity rule.

    python tools/ks_rules.py <project> <reference КС .pdf>
    -> data/<project>/documents/ks_rules.json + ks_rules.md (for the user to OK before anything is measured)

A position is (№, text, unit, reference quantity, group). Its rule says how the quantity is measured:
  revit:<measure>     from the Revit model (EE build): wall / roof / slab areas, chimney counts ...
  schedule:<measure>  from the door / window schedule: areas, widths, perimeters of the joinery types
  drawings:<measure>  from the drawings (Path 2): downpipe / gutter lengths
  percent of another rule, when the text says so ('(60%)')
  manual              not in the model or the drawings (survey items: decor, AC units, waste m3 ...): left empty
Rules are matched on the position's text (first match wins); data/<project>/ks_rules_answers.json overrides any of them
({"<№>": "<rule>"}), so the user's corrections are kept between runs.
"""
import json
import os
import re
import sys

sys.stdout.reconfigure(encoding='utf-8', errors='replace')
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# (text pattern, rule, what it measures) - first match wins; the order matters (specific before general)
RULES = [
    (r'отпадъци', 'manual', 'waste volume: the contractor / designer estimates it'),
    (r'корниз', 'manual', 'cornices: only where drawn on the facades (length by hand)'),
    (r'табакер', 'manual', 'roof hatches: count on the roof plan (not in the model)'),
    (r'бордове|капандури и комини', 'manual', 'flashing at eaves / dormers: not in the model'),
    (r'носеща конструкция', 'manual', 'timber to replace: from the survey (the % is of the timber volume)'),
    (r'термопанел', 'manual', 'small roof panels over bay terraces: by hand'),
    (r'тавани на балконски', 'manual', 'balcony ceilings: not in the model'),
    (r'демонтаж.*(скеле)|скеле', 'revit:facade_gross_area', 'facade area of all outer walls incl. openings (scaffold)'),
    (r'грунд.*фасад|EPS.*(външни стени|фасад)|силиконова мазилка по фасадни', 'revit:facade_net_area',
     'outer wall area above ±0.00 minus openings'),
    (r'шпакловка по фасадни', 'revit:facade_net_area', 'outer wall area above ±0.00 minus openings (+ reveals: please check)'),
    (r'XPS.*сутерен|мозаечна.*цокъл', 'revit:plinth_area', 'basement outer wall area above ground minus openings'),
    (r'противопожарни ивици', 'revit:fire_strips_area', 'strip length along each floor x strip width (please check)'),
    (r'обръщане.*прозоречни|около прозоречни отвори', 'schedule:reveal_area', 'window perimeter (4 sides) x reveal depth 0.25 m'),
    (r'очукване', 'manual', 'damaged plaster: only a survey shows it'),
    (r'водосточни тръби', 'drawings:downpipe_length', 'downpipe lengths (facades, Path 2)'),
    (r'улук', 'drawings:gutter_length', 'gutter length = eaves length (roof)'),
    (r'казанче', 'drawings:downpipe_count', 'one per downpipe'),
    (r'шапки на коминни', 'revit:chimney_count', 'chimneys in the model'),
    (r'\(\s*(\d+)\s*%\s*\)', 'percent:revit:roof_area', 'the given % of the roof area'),
    (r'покрив|керемиди|ребрата|паропропусклива', 'revit:roof_area', 'roof area (sloped)'),
    (r'междинна плоча.*сутерен|към неуто?пляем сутерен', 'revit:basement_ceiling_area', 'floor area over the basement'),
    (r'U\s*=\s*1[,.]20|троен стъклопакет.*жилищни', 'schedule:area_rest',
     'schedule area of all joinery not counted in another position (U=1.40, entrance, basement door)'),
    (r'1[.,]40', 'schedule:area_u140', 'schedule area of the U=1.40 joinery'),
    (r'входна.*врата|алуминиев профил', 'schedule:area_entrance_doors', 'schedule area of the aluminium entrance doors'),
    (r'врата към сутерен', 'schedule:area_basement_door', 'schedule area of the basement door'),
    (r'демонтаж на стара дограма', 'schedule:area_rest', 'the joinery replaced = the new joinery of position U=1.20'),
    (r'перваз', 'schedule:sill_length', 'sum of the widths of all windows'),
    (r'вътрешно обръщане', 'schedule:inner_reveal_length', '3 sides of the windows and the PVC balcony doors'),
]


GROUP_WORDS = ('ЕСМ', 'Демонтажни', 'Монтажни', 'Mонтажни', 'Други', 'ДЕМОНТАЖНИ', 'МОНТАЖНИ')


def is_group(t):
    """A group header row of the КС: 'ЕСМ №1 - ...', 'Демонтажни работи', 'Монтажни работи' (Latin M too), 'Други'."""
    return t.strip().startswith(GROUP_WORDS)


def parse_ks(pdf):
    """[{no, text, unit, qty, group}] from a КС table: № | work | unit | quantity, read by column position. A position's
    number sits in the middle of its (multi-line) text, so every line goes to the NEAREST number on the page."""
    import pymupdf
    out, group, head, esm, sub = [], '', None, '', ''
    for pg in pymupdf.open(pdf):
        W = pg.get_text('words')
        h = {w[4]: w for w in W if w[4] in ('м-ка', 'кол-во')}
        top = 0
        if len(h) == 2:
            head, top = h, h['м-ка'][3] + 12
        if not head:
            continue
        ux, qx = head['м-ка'][0] - 8, head['кол-во'][0] - 8
        lines = []                                       # (y centre, x, text) of every text line
        for blk in pg.get_text('dict')['blocks']:
            for ln in blk.get('lines', []):
                t = ''.join(sp['text'] for sp in ln['spans']).strip()
                if t:
                    lines.append(((ln['bbox'][1] + ln['bbox'][3]) / 2, ln['bbox'][0], ln['bbox'][2], t))
        nums = sorted([((w[1] + w[3]) / 2, int(w[4])) for w in W if w[0] < 72 and re.fullmatch(r'\d{1,3}', w[4]) and w[1] > top])
        if not nums:
            continue
        rows = {n: dict(no=n, y=y, text=[], unit=[], qty=None) for y, n in nums}
        # the table's rows are drawn as rectangles: a line belongs to the position whose row rectangle holds it
        edges = sorted({round(v, 1) for d in pg.get_drawings() for it in d['items'] if it[0] == 're' and it[1].width > 150
                        for v in (it[1].y0, it[1].y1)} | {round(it[1].y, 1) for d in pg.get_drawings() for it in d['items']
                        if it[0] == 'l' and abs(it[1].y - it[2].y) < 0.5 and abs(it[2].x - it[1].x) > 150})
        spans = {}
        for ny, n in nums:                               # a position's row: from the row line above its number to below
            above = [e for e in edges if e < ny - 1]
            below = [e for e in edges if e > ny + 1]
            spans[n] = (above[-1] if above else ny - 30, below[0] if below else ny + 30)

        def row_of(y):
            hit = [n for n, (y0, y1) in spans.items() if y0 - 0.3 <= y <= y1 + 0.3]
            if len(hit) == 1:
                return hit[0]
            if not edges:
                return min(nums, key=lambda v: abs(v[0] - y))[1]
            return min(hit, key=lambda n: abs(rows[n]['y'] - y)) if hit else None
        groups = []
        for y, x0, x1, t in lines:
            if y < top or x0 < 72 and re.fullmatch(r'\d{1,3}', t):
                continue
            if is_group(t) and x0 > 90:
                groups.append((y, t))
                continue
            if re.match(r'(ОБЕКТ|Дата|гр\.|Изготвил|арх\.)', t.strip()):
                continue
            n = row_of(y)
            if n is None:                                # a row with no number (group header row)
                continue
            r = rows[n]
            if x0 >= qx and re.fullmatch(r'[\d.,]+', t):
                r['qty'] = float(t.replace(',', '.'))
            elif ux <= x0 < qx:
                r['unit'].append(t)
            elif 72 < x0 < ux:
                r['text'].append((y, t))
        for y, n in nums:
            r = rows[n]
            for gy, t in [gg for gg in groups if gg[0] < y]:   # two levels: 'ЕСМ №1 - ...' / 'Демонтажни работи'
                if t.startswith('ЕСМ') or t.startswith('Други'):
                    esm, sub = t, ''
                else:
                    sub = t
                group = ' / '.join(x for x in (esm, sub) if x)
            out.append(dict(no=n, text=re.sub(r'\s+', ' ', ' '.join(t for _, t in sorted(r['text']))).strip(),
                            unit=' '.join(r['unit']).strip(), qty=r['qty'], group=group))
            groups = [gg for gg in groups if gg[0] > y]
    seen, keep = set(), []
    for p in out:
        if p['no'] not in seen and p['text']:
            seen.add(p['no'])
            keep.append(p)
    return keep


UNIT_OF = {'area': 'м²', 'length': 'м', 'count': 'бр.'}


def measure_unit(rule):
    m = rule.split(':')[-1]
    return 'count' if m.endswith('count') else 'length' if m.endswith('length') else 'area'


def rule_for(text, unit=''):
    """The first rule whose pattern fits the text AND whose measure has the position's unit (an area rule never fills a
    count or a volume); otherwise manual."""
    for rx, rule, what in RULES:
        m = re.search(rx, text, re.I)
        if not m:
            continue
        if rule.startswith('percent:'):
            rule, what = rule.replace('percent:', f'percent:{m.group(1)}:'), what.replace('the given %', f'{m.group(1)} %')
        if rule != 'manual' and unit and UNIT_OF[measure_unit(rule)] != unit.split()[0]:
            if rule.endswith('facade_gross_area') and unit.split()[0] == 'м':     # scaffold given in m: still the facade
                return rule, what + ' (the КС gives "м"; please check the unit)'
            return 'manual', f'the matching measure gives {UNIT_OF[measure_unit(rule)]}, the КС wants {unit}: by hand'
        return rule, what
    return 'manual', 'not in the model or the drawings: from the survey / the designer'


REVEAL_DEPTH = 0.25           # m, outer reveal insulated around a window (please check per project)


def schedule_rows(project):
    """The project's door / window schedule rows (from pdf_facts.json): kind, type, count, area, size, U-value, text."""
    P = json.load(open(os.path.join(ROOT, 'data', project, 'pdf_facts.json'), encoding='utf-8'))
    rows = []
    for p in P['pages']:
        sc = p.get('facts', {}).get('schedule')
        for r in (sc['value']['rows'] if sc else []):
            d = r.get('description') or ''
            u = re.search(r'U\s*=\s*([\d,.]+)', d)
            rows.append(dict(kind=sc['value']['kind'], type=r['type'], n=r['total'], area=r['total_area_m2'] or 0,
                             size=r['size_cm'], u=u.group(1).replace(',', '.') if u else None, text=d))
    return rows


def schedule_measures(project, used):
    """Schedule measures (m2 / m). 'area_rest' = all joinery minus what other positions of THIS КС take (used)."""
    R = schedule_rows(project)
    if not R:
        return {}
    S = lambda f: round(sum(r['area'] for r in R if f(r)), 2)
    W = [r for r in R if r['kind'] == 'windows' and r['size']]
    m = dict(area_u140=S(lambda r: r['kind'] == 'windows' and r['u'] == '1.40'),
             area_entrance_doors=S(lambda r: r['kind'] == 'doors' and 'входна' in r['text']),
             area_basement_door=S(lambda r: r['kind'] == 'doors' and 'сутерен' in r['text']),
             sill_length=round(sum(r['size'][0] / 100 * r['n'] for r in W), 2),
             inner_reveal_length=round(sum((r['size'][0] + 2 * r['size'][1]) / 100 * r['n'] for r in R if r['size'] and (
                 r['kind'] == 'windows' or 'PVC' in r['text'])), 2),          # windows + PVC balcony doors (user, 2026-12-01)
             reveal_area=round(sum(2 * (r['size'][0] + r['size'][1]) / 100 * r['n'] for r in W) * REVEAL_DEPTH, 2))
    m['area_rest'] = round(S(lambda r: True) - sum(m[k] for k in ('area_u140', 'area_entrance_doors', 'area_basement_door')
                                                   if k in used), 2)
    m['_no_size'] = [r['type'] for r in R if not r['size']]
    return m


def main():
    if len(sys.argv) != 3:
        sys.exit(__doc__)
    project, pdf = sys.argv[1], sys.argv[2]
    pdir = os.path.join(ROOT, 'data', project)
    ans_p = os.path.join(pdir, 'ks_rules_answers.json')
    answers = json.load(open(ans_p, encoding='utf-8')) if os.path.exists(ans_p) else {}
    pos = parse_ks(pdf)
    for p in pos:
        p['rule'], p['what'] = rule_for(p['text'], p['unit'])
        a = answers.get(str(p['no']))
        if isinstance(a, dict):                          # {"rule": ..., "note": ...}
            p['rule'] = a.get('rule', p['rule'])
            p['what'] += f" - {a['note']}" if a.get('note') else ''
        elif a:
            p['rule'], p['what'] = a, "the user's answer"
    out = os.path.join(pdir, 'documents')
    os.makedirs(out, exist_ok=True)
    src = {k: sum(1 for p in pos if p['rule'].split(':')[0] == k) for k in ('revit', 'schedule', 'drawings', 'percent', 'manual')}
    used = {p['rule'].split(':')[1] for p in pos if p['rule'].startswith('schedule:')}
    sm = schedule_measures(project, used)
    for p in pos:                                        # schedule rules can be checked now (no Revit needed)
        if p['rule'].startswith('schedule:') and p['rule'].split(':')[1] in sm:
            p['schedule_now'] = sm[p['rule'].split(':')[1]]
            if p['qty']:
                p['diff_pct'] = round((p['schedule_now'] - p['qty']) / p['qty'] * 100, 1)
    json.dump(dict(reference=os.path.basename(pdf), positions=pos), open(os.path.join(out, 'ks_rules.json'), 'w', encoding='utf-8'),
              ensure_ascii=False, indent=1)
    L = [f'# КС positions and quantity rules: {project}', '', f'Reference КС: `{os.path.basename(pdf)}` - {len(pos)} positions.',
         'Sources: ' + ', '.join(f'{k} {v}' for k, v in src.items()) + '.',
         'Revit / drawings rules are measured in NIN-29; schedule rules are already measured below (no Revit needed).'
         + (f" Types without a size in the schedule: {', '.join(sm['_no_size'])}." if sm.get('_no_size') else ''), '',
         '| № | Group | Position (start) | Unit | Ref. qty | Rule | What it measures | From the schedule now |',
         '|---|---|---|---|---|---|---|---|']
    for p in pos:
        now = ''
        if 'schedule_now' in p:
            d = p.get('diff_pct')
            now = f"{p['schedule_now']}" + (f" ({d:+.1f} %{' ✓' if abs(d) <= 5 else ' ⚠'})" if d is not None else '')
        L.append(f"| {p['no']} | {p['group'][:30]} | {p['text'][:70]} | {p['unit']} | {p['qty'] if p['qty'] is not None else ''} | "
                 f"`{p['rule']}` | {p['what']} | {now} |")
    open(os.path.join(out, 'ks_rules.md'), 'w', encoding='utf-8').write(chr(10).join(L) + chr(10))
    print(f'{len(pos)} positions; ' + ', '.join(f'{k} {v}' for k, v in src.items()))
    print('->', os.path.join(out, 'ks_rules.md'))


if __name__ == '__main__':
    main()
