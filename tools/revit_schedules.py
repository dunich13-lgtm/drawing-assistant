"""Spec 003 R2 / NIN-27: door and window schedules from the Revit model, checked against the drawings' schedules.

    1. in Revit (bridge): export the openings of the model -> data/<project>/documents/revit_openings.tsv
       (kind, id, type 'EX_W_<w>x<h>', level, EE source handle, comments, x, y in m)  - see docs/pipeline-project-facts.md
    2. python tools/revit_schedules.py <project>
       -> data/<project>/documents/<project>_спецификации.xlsx  (+ revit_schedules.json)

Sheets: Прозорци / Врати - every opening type of the model (size) per floor, total, area; Сравнение - each type of the
drawings' schedule (PDF) against the model's OUTER openings of the same size (±5 cm, either way round), and per facade.
An opening is outer when it sits on its floor's outline (EE engine floor_outlines, within 0.6 m); its facade is the
direction it faces outward, turned by the plans' north (building_answers.json 'plan_up'). Differences are listed: the
drawings' schedule is the project's new joinery, the model is the surveyed building.
"""
import collections
import glob
import json
import math
import os
import re
import sys

from shapely.geometry import Point, Polygon
from shapely.ops import unary_union

sys.stdout.reconfigure(encoding='utf-8', errors='replace')
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, 'tools'))
import ks_rules  # noqa: E402

ANGLE = {'N': 0, 'NE': 45, 'E': 90, 'SE': 135, 'S': 180, 'SW': 225, 'W': 270, 'NW': 315}
FACADE_BG = {'NE': 'Североизток', 'SE': 'Югоизток', 'SW': 'Югозапад', 'NW': 'Северозапад',
             'N': 'Север', 'E': 'Изток', 'S': 'Юг', 'W': 'Запад'}
OUTER_TOL = 0.6          # m from the floor outline
SIZE_TOL = 5             # cm


def load_openings(project):
    p = os.path.join(ROOT, 'data', project, 'documents', 'revit_openings.tsv')
    rows = []
    with open(p, encoding='utf-8-sig') as f:
        head = f.readline().rstrip('\n').split('\t')
        for ln in f:
            r = dict(zip(head, ln.rstrip('\n').split('\t')))
            m = re.search(r'(\d+)x(\d+)', r['type'])
            lv = re.search(r'\bL(\d\d)\b', r['comments'] or '')
            if not m or not lv:
                continue
            rows.append(dict(kind=r['kind'], id=r['id'], type=r['type'], level=r['level'], L=f'L{lv.group(1)}',
                             w=int(m.group(1)) / 10, h=int(m.group(2)) / 10, x=float(r['x']), y=float(r['y'])))
    return rows


def outlines(project):
    out = {}
    for f in glob.glob(os.path.join(ROOT, 'data', project, 'EE_output', 'L*_manifest.json')):
        m = json.load(open(f, encoding='utf-8'))
        polys = [Polygon([(x / 1000, y / 1000) for x, y in o['boundary']]).buffer(0) for o in m.get('floor_outlines', [])
                 if len(o.get('boundary', [])) >= 3]
        if polys:
            out[os.path.basename(f)[:3]] = unary_union(polys)
    return out


def classify(rows, outl, plan_up):
    """outer (on the floor outline) and its facade (the outward direction as a compass point)."""
    for r in rows:
        g = outl.get(r['L'])
        r['outer'], r['facade'] = False, None
        if g is None:
            continue
        p = Point(r['x'], r['y'])
        if g.exterior.distance(p) if g.geom_type == 'Polygon' else g.boundary.distance(p) > OUTER_TOL:
            continue
        if g.boundary.distance(p) > OUTER_TOL:
            continue
        r['outer'] = True
        q = g.boundary.interpolate(g.boundary.project(p))            # the nearest outline point
        dx, dy = q.x - p.x, q.y - p.y
        if math.hypot(dx, dy) < 0.05:                                # on the line: step outward by testing both sides
            c = g.centroid
            dx, dy = p.x - c.x, p.y - c.y
        else:
            inside = g.contains(Point(p.x - dx * 0.5 / math.hypot(dx, dy), p.y - dy * 0.5 / math.hypot(dx, dy)))
            if not inside:
                dx, dy = -dx, -dy
        a = (math.degrees(math.atan2(dx, dy)) + ANGLE[plan_up]) % 360   # 0 = plan top, clockwise
        r['facade'] = min(('NE', 'SE', 'SW', 'NW'), key=lambda k: min(abs(ANGLE[k] - a), 360 - abs(ANGLE[k] - a)))
    return rows


def same_size(r, size):
    w, h = size
    return (abs(r['w'] - w) <= SIZE_TOL and abs(r['h'] - h) <= SIZE_TOL) or (abs(r['w'] - h) <= SIZE_TOL and abs(r['h'] - w) <= SIZE_TOL)


def build(project):
    pdir = os.path.join(ROOT, 'data', project)
    ba = os.path.join(pdir, 'building_answers.json')
    plan_up = json.load(open(ba, encoding='utf-8')).get('plan_up', 'N') if os.path.exists(ba) else 'N'
    rows = classify(load_openings(project), outlines(project), plan_up)
    sched = ks_rules.schedule_rows(project)
    levels = sorted({(r['L'], r['level']) for r in rows})

    # the model's schedule: per kind, per type (size), count per floor
    model = {}
    for kind in ('window', 'door'):
        types = collections.defaultdict(collections.Counter)
        for r in rows:
            if r['kind'] == kind:
                types[(r['w'], r['h'])][r['L']] += 1
        model[kind] = [dict(size=list(k), per_level=dict(v), total=sum(v.values()), area=round(k[0] * k[1] / 1e4 * sum(v.values()), 2),
                            outer=sum(1 for r in rows if r['kind'] == kind and (r['w'], r['h']) == k and r['outer']))
                       for k, v in sorted(types.items())]
    # comparison: each drawings' schedule type against the model's outer openings of that size
    # comparison per type: each OUTER model opening goes to the schedule type nearest in size (within 40 cm); the
    # survey's opening sizes are not the design's frame sizes, so this split is approximate - the totals are the check
    comp, near = [], collections.Counter()
    for kind, sk in (('window', 'windows'), ('door', 'doors')):
        T = [x for x in sched if x['kind'] == sk and x['size']]
        for r in rows:
            if r['kind'] != kind or not r['outer'] or not T:
                continue
            d = lambda x: min(abs(r['w'] - x['size'][0]) + abs(r['h'] - x['size'][1]),
                              abs(r['w'] - x['size'][1]) + abs(r['h'] - x['size'][0]))
            b = min(T, key=d)
            near[b['type'] if d(b) <= 40 else (kind, 'far')] += 1
    for x in sched:
        kind = 'window' if x['kind'] == 'windows' else 'door'
        comp.append(dict(type=x['type'], kind=kind, size=x['size'], schedule=x['n'],
                         model=near.get(x['type'], 0) if x['size'] else None,
                         note='' if x['size'] else 'no size in the schedule'))
    totals = []
    for kind, sk in (('window', 'windows'), ('door', 'doors')):
        totals.append(dict(kind=kind, schedule=sum(x['n'] for x in sched if x['kind'] == sk),
                           schedule_area=round(sum(x['area'] for x in sched if x['kind'] == sk), 2),
                           model_outer=sum(1 for r in rows if r['kind'] == kind and r['outer']),
                           model_outer_area=round(sum(r['w'] * r['h'] / 1e4 for r in rows if r['kind'] == kind and r['outer']), 2),
                           model_far=near.get((kind, 'far'), 0)))
    per_facade = collections.defaultdict(lambda: dict(schedule=0, model=0))
    for kind in ('window', 'door'):
        for r in rows:
            if r['kind'] == kind and r['outer'] and r['facade']:
                per_facade[(kind, FACADE_BG[r['facade']])]['model'] += 1
    P = json.load(open(os.path.join(pdir, 'pdf_facts.json'), encoding='utf-8'))
    for p in P['pages']:
        sc = p.get('facts', {}).get('schedule')
        for r in (sc['value']['rows'] if sc else []):
            for col, n in r['per_column'].items():
                per_facade[('window' if sc['value']['kind'] == 'windows' else 'door', col)]['schedule'] += n
    out = dict(project=project, plan_up=plan_up, levels=levels, model=model, comparison=comp, totals=totals,
               per_facade=[dict(kind=k, facade=f, **v) for (k, f), v in sorted(per_facade.items())],
               counts=dict(model_windows=sum(1 for r in rows if r['kind'] == 'window'),
                           model_doors=sum(1 for r in rows if r['kind'] == 'door'),
                           outer_windows=sum(1 for r in rows if r['kind'] == 'window' and r['outer']),
                           outer_doors=sum(1 for r in rows if r['kind'] == 'door' and r['outer'])))
    json.dump(out, open(os.path.join(pdir, 'documents', 'revit_schedules.json'), 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
    return out, write_xlsx(project, out)


def write_xlsx(project, out):
    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill
    wb = Workbook()
    bold, warn = Font(bold=True), PatternFill('solid', fgColor='FFF2CC')
    levels = out['levels']
    for i, (kind, title) in enumerate((('window', 'Прозорци'), ('door', 'Врати'))):
        ws = wb.active if i == 0 else wb.create_sheet()
        ws.title = title
        ws.append([f'{title} в модела (Revit, заснемане) по размер и етаж'])
        ws['A1'].font = bold
        ws.append(['Размер (см)'] + [lv for _, lv in levels] + ['Общо', 'от тях външни', 'Площ (м²)'])
        for c in ws[2]:
            c.font = bold
        for t in out['model'][kind]:
            ws.append([f"{t['size'][0]:g} x {t['size'][1]:g}"] + [t['per_level'].get(L, '') for L, _ in levels]
                      + [t['total'], t['outer'], t['area']])
        ws.append(['Общо'] + [sum(t['per_level'].get(L, 0) for t in out['model'][kind]) for L, _ in levels]
                  + [sum(t['total'] for t in out['model'][kind]), sum(t['outer'] for t in out['model'][kind]),
                     round(sum(t['area'] for t in out['model'][kind]), 2)])
        for c in ws[ws.max_row]:
            c.font = bold
        ws.column_dimensions['A'].width = 16
    ws = wb.create_sheet('Сравнение')
    ws.append(['Общо', 'Вид', '', 'Бр. в спецификацията', 'Бр. външни в модела', 'Разлика', 'Площ спецификация (м²)',
               'Площ външни в модела (м²)'])
    for c in ws[1]:
        c.font = bold
    for t in out['totals']:
        ws.append(['общо', 'прозорци' if t['kind'] == 'window' else 'врати', '', t['schedule'], t['model_outer'],
                   t['model_outer'] - t['schedule'], t['schedule_area'], t['model_outer_area']])
    ws.append([])
    ws.append(['Тип (спецификация)', 'Вид', 'Размер (см)', 'Бр. в спецификацията', 'Бр. в модела (приблизително, най-близък размер)',
               'Разлика', '', 'Бележка'])
    for c in ws[ws.max_row]:
        c.font = bold
    for r in out['comparison']:
        d = None if r['model'] is None else r['model'] - r['schedule']
        ws.append([r['type'], 'прозорец' if r['kind'] == 'window' else 'врата',
                   f"{r['size'][0]} x {r['size'][1]}" if r['size'] else '', r['schedule'], r['model'], d, '', r.get('note', '')])
        if d:
            for c in ws[ws.max_row]:
                c.fill = warn
    ws.append([])
    ws.append(['По фасади', 'Вид', '', 'Бр. в спецификацията', 'Бр. външни в модела', 'Разлика'])
    for c in ws[ws.max_row]:
        c.font = bold
    for r in out['per_facade']:
        ws.append([r['facade'], 'прозорец' if r['kind'] == 'window' else 'врата', '', r['schedule'], r['model'], r['model'] - r['schedule']])
    ws.append([])
    ws.append(['Спецификацията (PDF) е новата дограма по проекта; моделът е заснетата сграда (размери на отворите по заснемане).'])
    for p in json.load(open(os.path.join(ROOT, 'data', project, 'pdf_facts.json'), encoding='utf-8'))['pages']:
        for f in (p.get('facts', {}).get('schedule', {}).get('value', {}) or {}).get('flags', []):
            ws.append([f'Спецификацията сама: {f} - моля проверете ({p["file"]} стр. {p["page"]})'])
            ws[ws.max_row][0].fill = warn
    ws.append(['Разпределението по типове е приблизително: типовете са проектно решение, моделът не ги съдържа. Проверката е по общия брой и площ.'])
    for col, w in zip('ABCDEFGH', (18, 10, 14, 20, 30, 10, 40, 24)):
        ws.column_dimensions[col].width = w
    path = os.path.join(ROOT, 'data', project, 'documents', f'{project}_спецификации.xlsx')
    try:
        wb.save(path)
    except PermissionError:                              # open in Excel: saved beside it
        path = path[:-5] + '_v2.xlsx'
        wb.save(path)
    return path


if __name__ == '__main__':
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    out, path = build(sys.argv[1])
    c = out['counts']
    for t in out['totals']:
        print(f"{t['kind']:6}: schedule {t['schedule']} ({t['schedule_area']} m2), model outer {t['model_outer']} ({t['model_outer_area']} m2),"
              f" {(t['model_outer'] - t['schedule']) / t['schedule'] * 100:+.1f} %")
    for r in out['per_facade']:
        print(f"  {r['kind']:6} {r['facade']:12} schedule {r['schedule']:3}  model {r['model']}")
    print('->', path)
