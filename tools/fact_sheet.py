"""Path 1 / NIN-21: project fact sheet from a DWG (spec 001 R5 / R6, D6-D10).

Every value has a source (where in the drawing / which tool measured it) and a confidence:
  drawing   written in the drawing (text, title block, tag)                       -> high
  measured  measured from the drawing's geometry by Path 2 / the EE engine          -> high / medium
  check     two sources disagree (written vs measured > 2 %), or a guess was needed -> "please check"
Written values are the main values; values from geometry are the check (D7: > 2 % difference is flagged).
Nothing is guessed: what the drawing does not hold is listed as missing.

Needs the Path 2 run (/build-3d) and, for rooms, the EE engine output (tools/ee_export.py --run).
Usage: python tools/fact_sheet.py <project>  -> data/<project>/fact_sheet.json + fact_sheet.md (preview)
       python tools/fact_sheet.py <project> --vault <vault folder> <note name>   (after the user's OK)
The vault note is NOT written here: that needs the user's OK each time (spec 001 D10 / D18).
"""
import collections
import glob
import json
import os
import re
import sys

from shapely.geometry import Polygon
from shapely.ops import unary_union

sys.stdout.reconfigure(encoding='utf-8', errors='replace')
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, 'tools'))
import dwg_inventory as inv  # noqa: E402
import facade  # noqa: E402

AREA_RX = {
    'built_up_m2': re.compile(r'застроена\s+площ\D{0,12}([\d\s.,]+)\s*(?:м2|m2|м²|m²)', re.I),
    'gfa_without_basement_m2': re.compile(r'РЗП\s+без\s+сутерен\D{0,12}([\d\s.,]+)\s*(?:м2|m2|м²|m²)', re.I),
    'gfa_with_basement_m2': re.compile(r'РЗП\s+(?:със|с)\s+сутерен\D{0,12}([\d\s.,]+)\s*(?:м2|m2|м²|m²)', re.I),
    'gfa_m2': re.compile(r'^\s*РЗП\s*[-=:]?\s*([\d\s.,]+)\s*(?:м2|m2|м²|m²)', re.I),
}
FLOORS_RX = re.compile(r'брой\s+(?:жил\.?\s*)?етажи\s*[-=:]\s*(\d+)', re.I)
PLOT_RX = re.compile(r'(?:ПИ|УПИ)[^\n]{0,30}?(\d{5}\.\d+\.\d+|[IVXLC]+-?\d+)', re.I)
STREET_RX = re.compile(r'^\s*ул\.\s*[^\n]{2,40}№\s*\d+\w?\s*$', re.I)
ARCH_RX = re.compile(r'^\s*арх\.\s+[А-ЯA-Z][^\n]{2,50}$')
YEAR_RX = re.compile(r'^\s*(19|20)\d\d\s*$')
LABELS = {'НАИМЕНОВАНИЕ': 'object_name', 'ВЪЗЛОЖИТЕЛ': 'investor', 'ФАЗА': 'phase', 'РАЗРЕШЕНИЕ': 'permit_no'}


def num(s):
    s = s.replace(' ', '').replace(' ', '')
    if s.count(',') == 1 and s.count('.') == 0:
        s = s.replace(',', '.')
    elif s.count(',') and s.count('.'):
        s = s.replace('.', '').replace(',', '.') if s.rfind(',') > s.rfind('.') else s.replace(',', '')
    try:
        return float(s)
    except ValueError:
        return None


def fact(value, unit, source, confidence, **kw):
    return dict(value=value, unit=unit, source=source, confidence=confidence, **kw)


def compare(written, measured, label):
    """Main value = written; geometry = check; > 2 % flagged (spec 001 D7)."""
    if written is None:
        return None
    d = (measured - written['value']) / written['value'] * 100 if measured and written['value'] else None
    written['check'] = (f"{label} from the geometry: {measured:.1f} m2 ({d:+.1f} %)" if d is not None else 'no geometry check')
    if d is not None and abs(d) > 2:
        written['confidence'] = 'please check'
        written['check'] += ' - more than 2 % apart'
    return written


def main(project):
    pdir = os.path.join(ROOT, 'data', project)
    J = lambda n: json.load(open(os.path.join(pdir, n), encoding='utf-8'))
    pj, b = J('project.json'), J('build.json')
    dwg = ', '.join(d['drawing'] for d in pj.get('drawings', [])) or pj.get('zero_level', {}).get('source', '')[-40:]
    F, missing = {}, []

    # ---- texts of the drawing (model space + block definitions, e.g. the title block)
    texts = []
    for path in glob.glob(os.path.join(pdir, 'inventory', '*.tsv')):
        for r in inv.load(path):
            if r[1] in ('TEXT', 'MTEXT', 'ATTRIB') and len(r) > 7:
                t = inv.clean(r[7]).strip()
                if t:
                    texts.append((r[0], r[2], t))

    for key, rx in AREA_RX.items():
        for owner, lay, t in texts:
            m = rx.search(t)
            if m and num(m.group(1)):
                F[key] = fact(num(m.group(1)), 'm2', f"text '{t}' (layer {lay})", 'high')
                break
    for owner, lay, t in texts:
        m = FLOORS_RX.search(t)
        if m:
            F['residential_floors'] = fact(int(m.group(1)), '', f"text '{t}'", 'high')
            break
    plots = sorted({m.group(1) for _, _, t in texts for m in [PLOT_RX.search(t)] if m})
    if plots:
        F['plot_id'] = fact(plots, '', 'texts in the drawing (ПИ / УПИ)', 'high')
    streets = sorted({t for owner, _, t in texts if STREET_RX.match(t)})
    if streets:
        F['address'] = fact(streets, '', 'street texts in the drawing (title block / plan)', 'medium')
    title = [(owner, t) for owner, _, t in texts if owner.lower().startswith(('antetka', 'антетка', 'title', 'съгласув'))]
    archs = [t for o, t in title if ARCH_RX.match(t)]
    if archs:
        F['architects'] = fact(archs, '', 'title block texts (' + ', '.join(sorted({o for o, _ in title})) + ')', 'high')
    years = [t for o, t in title if YEAR_RX.match(t)]
    if years:
        F['year'] = fact(int(years[0]), '', 'title block text', 'high')
    for label, key in LABELS.items():
        if key not in F:
            missing.append(f"{key}: the title block field '{label}' is empty in model space (probably filled on the "
                           f"sheet layouts, which are not read yet)")

    # ---- levels and floors (Path 2)
    views = sorted(b['views'], key=lambda v: v['base'])
    F['levels'] = fact([dict(level=round(v['base'], 2), title=v['title'], height=round(v['top'] - v['base'], 2))
                        for v in views], 'm', 'floor plans: level from the title, height from the section / next level '
                                              '(Path 2 heights.json)', 'high')
    notes = b.get('facade_notes', [])
    ridge = next((float(m.group(1)) for n in notes for m in [re.search(r'ridge ([+\-][\d.]+)', n)] if m), None)
    if ridge is not None:
        F['ridge_level'] = fact(ridge, 'm', 'facades (sloping roof lines), Path 2', 'high')
    meas = J('measured.json') if os.path.exists(os.path.join(pdir, 'measured.json')) else {}
    if (meas.get('slab_thickness') or {}).get('value'):
        F['slab_thickness'] = fact(meas['slab_thickness']['value'], 'm', meas['slab_thickness']['source'], 'high')

    # ---- footprints: built-up area and GFA from the geometry (check values)
    els = [e for e in b['elements'] if not e['kind'].startswith('object:facade')]
    fps = {v['id']: facade.footprint(els, v['id'], close=1.5) for v in views}
    above = [v for v in views if v['base'] >= -0.01]
    ground = min(above, key=lambda v: v['base']) if above else views[0]
    g = fps[ground['id']]
    x0, y0, x1, y1 = g.bounds
    F['overall_size'] = fact([round(x1 - x0, 2), round(y1 - y0, 2)], 'm', f"ground floor outline ({ground['title'][:30]}), "
                             'bounding box', 'medium', note='outer wall faces; the street sides may be at an angle')
    built = g.area
    gfa_no_base = sum(fps[v['id']].area for v in above if fps[v['id']].area > 0.15 * built)
    gfa_base = gfa_no_base + sum(fps[v['id']].area for v in views if v['base'] < -0.01)
    per_floor = ', '.join(f"{v['base']:+.2f}: {fps[v['id']].area:.0f}" for v in views)
    for key, m_, label in (('built_up_m2', built, 'ground floor outline'),
                           ('gfa_without_basement_m2', gfa_no_base, 'sum of floor outlines above ±0.00'),
                           ('gfa_with_basement_m2', gfa_base, 'sum of all floor outlines')):
        if key in F:
            compare(F[key], m_, label)
            if F[key]['confidence'] == 'please check' and key.startswith('gfa'):
                F[key]['check'] += (f'; floor outlines from the geometry (m2) {per_floor} - floors whose outline is '
                                    'open (wide openings, loggias, a sparse attic) come out too small, so the geometry '
                                    'cannot confirm the written value here')
        else:
            F[key] = fact(round(m_, 1), 'm2', f'{label} (geometry; no written value found)', 'medium')

    # ---- doors and windows (Path 2 openings, per floor)
    ops = J('openings.json')['openings'] if os.path.exists(os.path.join(pdir, 'openings.json')) else []
    base_of = {v['id']: v['base'] for v in views}
    per = collections.defaultdict(collections.Counter)
    for o in ops:
        per[round(base_of.get(o['view'], 0), 2)][o['kind']] += 1
    F['door_count'] = fact(sum(c['door'] for c in per.values()), '', 'Path 2 openings (one per opening; tags give the '
                           'kind where present)', 'medium', per_floor={k: c['door'] for k, c in sorted(per.items())})
    F['window_count'] = fact(sum(c['window'] for c in per.values()), '', 'Path 2 openings', 'medium',
                             per_floor={k: c['window'] for k, c in sorted(per.items())})
    F['passage_count'] = fact(sum(c['passage'] for c in per.values()), '', 'Path 2 openings (no door leaf drawn)',
                              'medium')

    # ---- rooms (EE engine manifests: written area vs geometry)
    rooms = []
    for f in sorted(glob.glob(os.path.join(pdir, 'EE_output', 'L*_manifest.json'))):
        m = json.load(open(f, encoding='utf-8'))
        lv = m['level']['elev_mm'] / 1000
        for r in m['rooms']:
            off = r.get('area_label_m2')                     # written in the drawing (None: no area label)
            geo = r.get('area_geometry_m2') or r.get('area_model_m2')
            d = (geo - off) / off * 100 if off and geo else None
            name = r.get('name') or '(no name)'
            parts = [x.strip() for x in name.split('/') if x.strip() and not re.search(r'\d', x)]
            several = len(parts) >= 3                        # e.g. 'Ап. 17 / коридор / кухня / тоалетна': not split
            why = []
            if d is not None and abs(d) > 2:
                why.append(f'written vs geometry {d:+.1f} %')
            if several:
                why.append('several room names in one room: an inner wall does not close it')
            rooms.append(dict(level=round(lv, 2), name=name, area_written_m2=off, area_geometry_m2=geo,
                              diff_pct=round(d, 1) if d is not None else None, flag=bool(why), why='; '.join(why),
                              source=('room label (written) / closed walls (geometry)' if off else
                                      'closed walls (geometry) - no area written in the drawing')))
    if rooms:
        F['rooms'] = fact(rooms, 'm2', 'EE engine manifests (written labels and closed wall outlines)', 'high')
    else:
        missing.append('rooms: run tools/ee_export.py --run first (the EE engine reads the room labels)')

    out = dict(project=project, drawing=dwg, facts=F, missing=missing)
    json.dump(out, open(os.path.join(pdir, 'fact_sheet.json'), 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
    write_md(pdir, out)
    print(open(os.path.join(pdir, 'fact_sheet.md'), encoding='utf-8').read()[:6000])


def write_md(pdir, out):
    F = out['facts']
    L = [f"# Fact sheet: {out['project']}", '', f"Source drawing: {out['drawing']}", '',
         '## Данни и източници', '', '| Value | Unit | Source | Confidence |', '|---|---|---|---|']
    order = ['address', 'plot_id', 'architects', 'year', 'residential_floors', 'overall_size', 'built_up_m2',
             'gfa_without_basement_m2', 'gfa_with_basement_m2', 'ridge_level', 'slab_thickness', 'door_count',
             'window_count', 'passage_count']
    names = {'address': 'Address', 'plot_id': 'Plot (ПИ)', 'architects': 'Architects', 'year': 'Year',
             'residential_floors': 'Residential floors', 'overall_size': 'Overall size', 'built_up_m2': 'Built-up area (ЗП)',
             'gfa_without_basement_m2': 'GFA without basement (РЗП)', 'gfa_with_basement_m2': 'GFA with basement',
             'ridge_level': 'Ridge level', 'slab_thickness': 'Slab thickness', 'door_count': 'Doors',
             'window_count': 'Windows', 'passage_count': 'Open passages'}
    for k in order:
        if k not in F:
            continue
        f = F[k]
        v = f['value']
        v = ', '.join(map(str, v)) if isinstance(v, list) else (f'{v:,.2f}'.replace(',', ' ') if isinstance(v, float) else v)
        src = f['source'] + (f" — {f['check']}" if f.get('check') else '')
        L.append(f"| {names[k]}: **{v}** | {f['unit']} | {src} | {f['confidence']} |")
    L += ['', '## Levels', '', '| Level | Height | Plan |', '|---|---|---|']
    for lv in F['levels']['value']:
        L.append(f"| {lv['level']:+.2f} | {lv['height']:.2f} | {lv['title']} |")
    if 'rooms' in F:
        rooms = F['rooms']['value']
        fl = [r for r in rooms if r['flag']]
        written = sum(1 for r in rooms if r['area_written_m2'])
        L += ['', f"## Rooms ({len(rooms)}; area written in the drawing for {written}; {len(fl)} to check)", '',
              '| Level | Room | Written m2 | Geometry m2 | Diff | Check |', '|---|---|---|---|---|---|']
        for r in rooms:
            L.append(f"| {r['level']:+.2f} | {r['name'][:60]} | {r['area_written_m2'] or '-'} | {r['area_geometry_m2'] or '-'} | "
                     f"{(str(r['diff_pct']) + ' %') if r['diff_pct'] is not None else '-'} | {('⚠ ' + r['why']) if r['flag'] else ''} |")
    if out['missing']:
        L += ['', '## Not found in the drawing', ''] + [f'- {m}' for m in out['missing']]
    L += ['', '_Preview only: nothing is written to the vault without your OK._']
    open(os.path.join(pdir, 'fact_sheet.md'), 'w', encoding='utf-8').write('\n'.join(L) + '\n')


def vault_note(project, vault, name, overwrite=False):
    """Write the fact sheet into the explanatory-note vault (spec 001 D10): the vault's frontmatter fields unchanged
    (filled only where the drawing gives the value, else left empty), plus a 'Данни и източници' section. Only after
    the user's OK; an existing note is never overwritten unless overwrite=True."""
    pdir = os.path.join(ROOT, 'data', project)
    fs = json.load(open(os.path.join(pdir, 'fact_sheet.json'), encoding='utf-8'))
    F = fs['facts']
    path = os.path.join(vault, 'projects', name + '.md')
    if os.path.exists(path) and not overwrite:
        raise SystemExit(f'{path} exists - not overwritten (ask the user first)')
    v = lambda k: F[k]['value'] if k in F else None
    q = lambda x: "''" if x in (None, '', []) else ("'" + str(x).replace("'", "''") + "'")
    archs = v('architects') or []
    first = archs[0] if archs else ''
    title, aname = (first.split(' ', 1) + [''])[:2] if first else ('', '')
    rooms = v('rooms') or []
    residential = any(re.search(r'\bАп\.', r['name']) for r in rooms) or v('residential_floors')
    fm = {
        'project_name': None, 'address': '; '.join(v('address') or []) or None, 'investor': None, 'discipline': None,
        'permit_ref': ', '.join(v('plot_id') or []) or None,
        'building_type': 'многофамилна жилищна сграда' if residential else None,
        'year_built': None, 'construction_category': None, 'ownership_type': None,
        'footprint_area_m2': v('built_up_m2'), 'gfa_m2': v('gfa_without_basement_m2'),
        'architect_name': aname or None, 'architect_title': title or None, 'date_year': v('year'),
    }
    L = ['---'] + [f'{k}: {val if isinstance(val, (int, float)) and val is not None else q(val)}' for k, val in fm.items()] + ['---', '']
    md = open(os.path.join(pdir, 'fact_sheet.md'), encoding='utf-8').read().split('\n')
    body = md[md.index('## Данни и източници'):] if '## Данни и източници' in md else md
    body = [x for x in body if not x.startswith('_Preview only')]
    L += [f"# {project} — данни от чертежа", '',
          f"Извлечено от `{fs['drawing']}` от Drawing assistant (Path 1); всяка стойност е с източник и степен на "
          f"доверие. Празните полета горе чертежът не ги съдържа (вж. „Not found in the drawing“).", ''] + body
    os.makedirs(os.path.dirname(path), exist_ok=True)
    open(path, 'w', encoding='utf-8').write('\n'.join(L) + '\n')
    return path


if __name__ == '__main__':
    if len(sys.argv) > 3 and sys.argv[2] == '--vault':        # only after the user's OK (spec 001 D10 / D18)
        print('written:', vault_note(sys.argv[1], sys.argv[3], sys.argv[4] if len(sys.argv) > 4 else sys.argv[1]))
    else:
        main(sys.argv[1])
