"""Spec 003 R3 / NIN-29: the КС quantities from the Revit model, the schedules and the drawings, as Excel.

    1. in Revit (bridge): export walls / roofs / floors / openings -> data/<project>/documents/revit_*.tsv
    2. python tools/ks_rules.py <project> <reference КС>      (positions + rules, OK'd by the user)
    3. python tools/ks_measure.py <project>
       -> data/<project>/documents/<project>_КС.xlsx  (+ ks_measured.json)

Measures (m, m2, pcs) - each written next to its position with the rule, and the reference quantity for the check:
  revit:facade_net_area     outer walls above ±0.00: Revit's wall area (openings already taken out)
  revit:facade_gross_area   outer walls above ±0.00: length x height (scaffold, openings included)
  revit:plinth_area         basement outer walls from the terrain mark up to ±0.00, minus their windows
  revit:fire_strips_area    one 0.20 m strip along the outer walls at every floor above the ground floor
  revit:roof_area           the roof's area;  revit:basement_ceiling_area  the basement's floor outline
  revit:chimney_count       chimneys (Path 2 roof chimneys)
  drawings:downpipe_* / gutter_length   Path 2 downpipes (length = top - base) / eaves length
  schedule:*                ks_rules.schedule_measures;  percent:N:<rule>  N % of that rule
An outer wall is one whose centre line runs along its floor's outline (EE engine), within half its thickness + 0.3 m.
"""
import csv
import glob
import json
import os
import re
import sys

from shapely.geometry import LineString, Polygon
from shapely.ops import unary_union

sys.stdout.reconfigure(encoding='utf-8', errors='replace')
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, 'tools'))
import ks_rules  # noqa: E402

STRIP = 0.20       # m, fire strip width (please check per project)


def tsv(path):
    with open(path, encoding='utf-8-sig') as f:
        return list(csv.DictReader(f, delimiter='\t'))


def outlines(pdir):
    out = {}
    for f in glob.glob(os.path.join(pdir, 'EE_output', 'L*_manifest.json')):
        m = json.load(open(f, encoding='utf-8'))
        ps = [Polygon([(x / 1000, y / 1000) for x, y in o['boundary']]).buffer(0) for o in m.get('floor_outlines', [])
              if len(o.get('boundary', [])) >= 3]
        if ps:
            out[os.path.basename(f)[:3]] = (unary_union(ps), m['level']['elev_mm'] / 1000)
    return out


def measures(project):
    pdir = os.path.join(ROOT, 'data', project)
    D = os.path.join(pdir, 'documents')
    walls, roofs = tsv(os.path.join(D, 'revit_walls.tsv')), tsv(os.path.join(D, 'revit_roofs.tsv'))
    opens = tsv(os.path.join(D, 'revit_openings.tsv'))
    outl = outlines(pdir)
    M, why = {}, {}
    # the building's outline per floor: all walls of the floor joined (gaps up to 1.2 m closed); its outer ring is the
    # facade line. (The engine's floor outlines follow the rooms, not the facade.) A wall is outer when its centre line
    # runs along that ring within half its thickness + 0.15 m.
    outer = []
    levels = sorted({re.search(r'\bL(\d\d)\b', w['comments']).group(1) for w in walls if re.search(r'\bL(\d\d)\b', w['comments'] or '')})
    for lv in levels:
        L = 'L' + lv
        ws = [w for w in walls if re.search(r'\b' + L + r'\b', w['comments'] or '') and float(w['length']) > 0.05]
        rects = [LineString([(float(w['x0']), float(w['y0'])), (float(w['x1']), float(w['y1']))]).buffer(float(w['width']) / 2, cap_style=2)
                 for w in ws]
        u = unary_union(rects).buffer(0.6, join_style=2).buffer(-0.6, join_style=2)
        shell = max(getattr(u, 'geoms', [u]), key=lambda g: g.area)
        ring = shell.exterior
        elev = outl[L][1] if L in outl else None
        if elev is None:
            continue
        for w in ws:
            line = LineString([(float(w['x0']), float(w['y0'])), (float(w['x1']), float(w['y1']))])
            tol = float(w['width']) / 2 + 0.15
            if all(ring.distance(line.interpolate(t, normalized=True)) <= tol for t in (0.1, 0.5, 0.9)):
                outer.append(dict(L=L, elev=elev, length=float(w['length']), height=float(w['height']), area=float(w['area'])))
        M.setdefault('_shell', {})[L] = dict(area=round(Polygon(ring).area, 1), perimeter=round(ring.length, 1))
    above = [w for w in outer if w['elev'] >= -0.01]
    base = [w for w in outer if w['elev'] < -0.01]
    M['facade_net_area'] = round(sum(w['area'] for w in above), 2)
    why['facade_net_area'] = f'{len(above)} outer walls above ±0.00, Revit area (openings out)'
    M['facade_gross_area'] = round(sum(w['length'] * w['height'] for w in above), 2)
    why['facade_gross_area'] = f'{len(above)} outer walls above ±0.00, length x height'
    # plinth: from the terrain mark below ±0.00 (the highest negative level mark that is not a floor level) up to 0.00
    P = json.load(open(os.path.join(pdir, 'pdf_facts.json'), encoding='utf-8'))
    floors = {round(e, 2) for _, e in outl.values()}
    marks = sorted({m for p in P['pages'] for m in p.get('facts', {}).get('level_marks', {}).get('value', [])
                    if -2.0 < m < -0.05 and round(m, 2) not in floors})
    if base and marks:
        h = -marks[-1]
        win = sum(float(re.search(r'(\d+)x(\d+)', o['type']).group(1)) * float(re.search(r'(\d+)x(\d+)', o['type']).group(2)) / 1e6
                  for o in opens if o['kind'] == 'window' and re.search(r'\bL00\b', o['comments'] or '') and re.search(r'\d+x\d+', o['type']))
        M['plinth_area'] = round(sum(w['length'] for w in base) * h - win * 0.5, 2)
        why['plinth_area'] = f'basement outer walls {sum(w["length"] for w in base):.1f} m x {h:.2f} m (terrain mark {marks[-1]:+.2f}) - half the basement window area'
    floors_above = sorted({w['L'] for w in above})
    if len(floors_above) > 1:
        per = {L: sum(w['length'] for w in above if w['L'] == L) for L in floors_above[1:]}
        M['fire_strips_area'] = round(sum(per.values()) * STRIP, 2)
        why['fire_strips_area'] = f'one {STRIP} m strip along the outer walls of {len(per)} floors above the ground floor'
    if roofs:
        M['roof_area'] = round(sum(float(r['area']) for r in roofs), 2)
        why['roof_area'] = f'{len(roofs)} roof(s), Revit area'
    if 'L00' in outl and outl['L00'][1] < 0:
        M['basement_ceiling_area'] = round(outl['L00'][0].area, 2)
        why['basement_ceiling_area'] = 'basement floor outline (EE engine)'
    # drawings (Path 2)
    b = json.load(open(os.path.join(pdir, 'build.json'), encoding='utf-8'))
    ch = [e for e in b['elements'] if e['kind'] == 'object:facade:chimney']
    if ch:
        M['chimney_count'] = len(ch)
        why['chimney_count'] = 'Path 2 roof chimneys'
    dp = [e for e in b['elements'] if e['kind'] == 'object:facade:downpipe']
    if dp:
        M['downpipe_count'] = len(dp)
        M['downpipe_length'] = round(sum(e['top'] - e['base'] for e in dp), 2)
        why['downpipe_count'] = why['downpipe_length'] = f'{len(dp)} downpipes drawn on the facades (Path 2)'
    ev = [e for e in b['elements'] if e['kind'] == 'object:facade:eaves']
    if ev and ev[0].get('outline'):
        M['gutter_length'] = round(Polygon(ev[0]['outline']).exterior.length, 2)
        why['gutter_length'] = 'eaves outline length (Path 2), all sides'
    return M, why


def main():
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    project = sys.argv[1]
    pdir = os.path.join(ROOT, 'data', project)
    R = json.load(open(os.path.join(pdir, 'documents', 'ks_rules.json'), encoding='utf-8'))
    pos = R['positions']
    M, why = measures(project)
    used = {p['rule'].split(':')[1] for p in pos if p['rule'].startswith('schedule:')}
    S = ks_rules.schedule_measures(project, used)
    for p in pos:
        r = p['rule']
        q, src = None, ''
        if r.startswith('percent:'):
            _, n, kind, meas = r.split(':')
            if meas in M:
                q, src = round(M[meas] * int(n) / 100, 2), f'{n} % of {meas} ({why.get(meas, "")})'
        elif r.startswith('schedule:') and r.split(':')[1] in S:
            q, src = S[r.split(':')[1]], 'door / window schedule'
        elif r.split(':')[-1] in M and r.split(':')[0] in ('revit', 'drawings'):
            q, src = M[r.split(':')[-1]], why.get(r.split(':')[-1], '')
        p['measured'], p['measured_from'] = q, src
        p['diff_pct'] = round((q - p['qty']) / p['qty'] * 100, 1) if q is not None and p['qty'] else None
    json.dump(dict(measures=M, why=why, positions=pos), open(os.path.join(pdir, 'documents', 'ks_measured.json'), 'w', encoding='utf-8'),
              ensure_ascii=False, indent=1)
    path = write_xlsx(project, R['reference'], pos)
    n = [p for p in pos if p['measured'] is not None]
    ok = [p for p in n if p['diff_pct'] is not None and abs(p['diff_pct']) <= 5]
    print(f"measured {len(n)}/{len(pos)}; within 5 % of the reference: {len(ok)}/{len(n)}; by hand: {len(pos) - len(n)}")
    for p in n:
        print(f"  {p['no']:3} {p['rule']:32} ours {p['measured']:>9}  ref {p['qty']:>9}  {p['diff_pct'] if p['diff_pct'] is not None else '':>6} %")
    print('->', path)


def write_xlsx(project, reference, pos):
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    wb = Workbook()
    ws = wb.active
    ws.title = 'КС'
    bold, warn, hand = Font(bold=True), PatternFill('solid', fgColor='FFF2CC'), PatternFill('solid', fgColor='DDEBF7')
    ws.append([f'КОЛИЧЕСТВЕНА СМЕТКА - {project} (проект, моля проверете)'])
    ws['A1'].font = Font(bold=True, size=13)
    ws.append([f'Позиции по референтна КС: {reference}. Количествата са от модела (Revit), спецификациите и чертежите; '
               'сините редове се попълват ръчно.'])
    ws.append(['№', 'Видове работа', 'м-ка', 'кол-во', 'Източник / правило', 'Референтна КС', 'Разлика %'])
    for c in ws[3]:
        c.font = bold
    group = None
    for p in pos:
        if p['group'] != group:
            group = p['group']
            ws.append(['', group])
            ws[ws.max_row][1].font = bold
        ws.append([p['no'], p['text'], p['unit'], p['measured'],
                   (p['measured_from'] or p['what']) if p['measured'] is not None else f"ръчно: {p['what']}",
                   p['qty'], p['diff_pct']])
        row = ws[ws.max_row]
        if p['measured'] is None:
            for c in row:
                c.fill = hand
        elif p['diff_pct'] is not None and abs(p['diff_pct']) > 5:
            row[6].fill = warn
        row[1].alignment = Alignment(wrap_text=True, vertical='top')
    for col, w in zip('ABCDEFG', (5, 70, 7, 11, 45, 13, 10)):
        ws.column_dimensions[col].width = w
    path = os.path.join(ROOT, 'data', project, 'documents', f'{project}_КС.xlsx')
    try:
        wb.save(path)
    except PermissionError:
        path = path[:-5] + '_v2.xlsx'
        wb.save(path)
    return path


if __name__ == '__main__':
    main()
