"""Path 1 / NIN-22 follow-up: one fact sheet from the DWG facts and the PDF facts of the same building (spec 001 R5).

Each value is shown once with every source that gave it. Where the two disagree, BOTH values are listed with
their sources and the row is marked "please check" - nothing is picked silently.
  agree     same value from both (areas within 2 %, levels within 1 cm, counts equal)  -> high
  conflict  both have it, different values                                           -> please check
  one only  only one source has it                                                    -> that source's confidence

Usage: python tools/merge_facts.py <dwg project> <pdf project>
       reads data/<dwg>/fact_sheet.json (tools/fact_sheet.py) + data/<pdf>/pdf_facts.json (tools/pdf_reader.py)
       -> data/<dwg>/merged_facts.json + merged_facts.md
"""
import collections
import json
import os
import re
import sys

sys.stdout.reconfigure(encoding='utf-8', errors='replace')
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def same(a, b, kind):
    if a is None or b is None:
        return None
    if kind == 'area':
        return abs(a - b) <= 0.02 * max(abs(a), abs(b))
    if kind == 'level':
        return abs(a - b) <= 0.01
    if kind == 'set':
        return set(a) == set(b)
    return a == b


def row(label, dwg, pdf, kind='count'):
    """dwg / pdf: (value, source, confidence) or None."""
    if dwg and pdf:
        ok = same(dwg[0], pdf[0], kind)
        if ok:
            return dict(fact=label, value=dwg[0], status='agree', confidence='high', sources=[dwg[1], pdf[1]])
        return dict(fact=label, value=None, status='conflict', confidence='please check',
                    dwg=dict(value=dwg[0], source=dwg[1]), pdf=dict(value=pdf[0], source=pdf[1]))
    one, who = (dwg, 'DWG') if dwg else (pdf, 'PDF')
    if not one:
        return None
    return dict(fact=label, value=one[0], status=f'{who} only', confidence=one[2], sources=[one[1]])


def pdf_index(pf):
    """The PDF facts per building fact and per floor."""
    pages = pf['pages']
    plans = {round(p['facts']['level']['value'], 2): p for p in pages
             if p['kind'] == 'plan' and 'level' in p.get('facts', {})}
    data, dsrc = collections.defaultdict(set), {}
    for p in pages:
        dt = p.get('facts', {}).get('data_table')
        if dt:
            for k, v in dt['value'].items():
                data[k] |= {tuple(x) if isinstance(x, list) else x for x in v}
                dsrc[k] = dt['source']
    marks = sorted({m for p in pages for m in p.get('facts', {}).get('level_marks', {}).get('value', [])})
    return plans, data, dsrc, marks


def merge(dwg_project, pdf_project):
    D = json.load(open(os.path.join(ROOT, 'data', dwg_project, 'fact_sheet.json'), encoding='utf-8'))
    P = json.load(open(os.path.join(ROOT, 'data', pdf_project, 'pdf_facts.json'), encoding='utf-8'))
    F = D['facts']
    plans, data, dsrc, marks = pdf_index(P)
    get = lambda k: (F[k]['value'], F[k]['source'], F[k]['confidence']) if k in F else None
    rows = []

    # ---- building
    built_pdf = sorted(data.get('building', []))
    rows.append(row('built-up area, m2', get('built_up_m2'),
                    (sum(float(a.replace(',', '.')) for _, a in built_pdf), dsrc['building'] + ' (sum of the buildings)',
                     'high') if built_pdf else None, 'area'))
    gfa_pdf = sorted({g['area_m2'] for p in plans.values() for g in p['facts'].get('gfa_written', {}).get('value', [])})
    if gfa_pdf:
        rows.append(row('GFA (РЗП) written on the plans, m2', None, (gfa_pdf, 'РЗП texts on the plans', 'high')))
    for k, label in (('gfa_without_basement_m2', 'GFA without basement, m2'), ('gfa_with_basement_m2', 'GFA with basement, m2')):
        rows.append(row(label, get(k), None))
    fl = data.get('floors')
    rows.append(row('floors', get('residential_floors'),
                    (int(sorted(fl)[0]), dsrc['floors'], 'high') if fl and len(fl) == 1 else None))
    if data.get('apartments'):
        rows.append(row('apartments', None, (sorted(data['apartments']), dsrc['apartments'], 'high')))
    plot_pdf = sorted({pid for pid, _ in data.get('plot', [])})
    rows.append(row('plot (ПИ)', get('plot_id'), (plot_pdf, dsrc['plot'], 'high') if plot_pdf else None, 'set'))
    if data.get('plot'):
        rows.append(row('plot area, m2', None, (sorted(a for _, a in data['plot']), dsrc['plot'], 'high')))
    street_pdf = sorted('ул. ' + ' '.join(s) for s in data.get('street', []))
    norm = lambda xs: sorted({re.sub(r'\W+', '', x.lower()) for x in xs})
    a_dwg, a_pdf = get('address'), (street_pdf, dsrc['street'], 'high') if street_pdf else None
    r = row('address (streets)', (norm(a_dwg[0]), a_dwg[1], a_dwg[2]) if a_dwg else None,
            (norm(a_pdf[0]), a_pdf[1], a_pdf[2]) if a_pdf else None, 'set')        # compared without spaces / dots
    if r:                                                                           # shown as written
        if r['status'] == 'conflict':
            r['dwg']['value'], r['pdf']['value'] = a_dwg[0], a_pdf[0]
        else:
            r['value'] = (a_dwg or a_pdf)[0]
    rows.append(r)
    for k, label in (('architects', 'architects'), ('year', 'year'), ('ridge_level', 'ridge level, m'),
                     ('slab_thickness', 'slab thickness, m'), ('overall_size', 'overall size, m')):
        rows.append(row(label, get(k), None))

    # ---- floors: levels, doors, windows, written room areas
    dl = {round(v['level'], 2): v for v in F.get('levels', {}).get('value', [])}
    floors = []
    rooms_dwg = collections.defaultdict(collections.Counter)
    for r in F.get('rooms', {}).get('value', []):
        if r.get('area_written_m2'):
            rooms_dwg[round(r['level'], 2)][r['area_written_m2']] += 1
    for lv in sorted(set(dl) | set(plans)):
        p = plans.get(lv)
        pfx = f"{p['file']} p.{p['page']}" if p else None
        fr = dict(level=lv, dwg_plan=dl[lv]['title'] if lv in dl else None, pdf_plan=pfx, rows=[])
        fr['rows'].append(row('plan for this level', (lv, 'DWG plan title', 'high') if lv in dl else None,
                              (lv, f'{pfx}: plan title', 'high') if p else None, 'level'))
        dd = F.get('door_count', {}).get('per_floor', {})
        dw = F.get('window_count', {}).get('per_floor', {})
        key = next((k for k in dd if abs(float(k) - lv) < 0.01), None)
        if p:
            pd_ = p['facts'].get('door_arcs', {}).get('value')
            pw = p['facts'].get('windows', {})
        else:
            pd_, pw = None, {}
        fr['rows'].append(row('doors', (dd[key], 'DWG openings (Path 2)', 'medium') if key is not None else None,
                              (pd_, f'{pfx}: door swing arcs', 'medium') if pd_ is not None else None))
        wkey = next((k for k in dw if abs(float(k) - lv) < 0.01), None)
        fr['rows'].append(row('windows', (dw[wkey], 'DWG openings (Path 2)', 'medium') if wkey is not None else None,
                              (pw['value'], f"{pfx}: {pw['source'].split(': ', 1)[-1]}", pw['confidence'])
                              if pw.get('value') is not None else None))
        rp = collections.Counter(r['area_written_m2'] for r in (p['facts'].get('rooms', {}).get('value', []) if p else []))
        rd = rooms_dwg.get(lv, collections.Counter())
        if rp or rd:
            both = sum((rp & rd).values())
            fr['rows'].append(dict(fact='written room areas', status='agree' if rp == rd else
                                   ('DWG only' if not rp else 'PDF only' if not rd else 'conflict'),
                                   confidence='high' if rp == rd else 'please check',
                                   value=f'{both} equal; DWG {sum(rd.values())}, PDF {sum(rp.values())}',
                                   only_dwg=sorted((rd - rp).elements()), only_pdf=sorted((rp - rd).elements())))
        fr['rows'] = [r for r in fr['rows'] if r]
        floors.append(fr)
    if marks:
        dmarks = sorted(dl)
        missing = [m for m in dmarks if not any(abs(m - x) <= 0.01 for x in marks)]
        rows.append(dict(fact='floor levels on the facades / sections (PDF)', value=marks, status='PDF only' if not dmarks
                         else ('agree' if not missing else 'conflict'), confidence='high' if not missing else 'please check',
                         sources=['level marks on the PDF facades / sections'],
                         note=f'DWG floor levels missing from the marks: {missing}' if missing else None))
    out = dict(dwg_project=dwg_project, pdf_project=pdf_project, dwg=D.get('drawing'), pdf=P.get('folder'),
               building=[r for r in rows if r], floors=floors, missing_dwg=D.get('missing', []), questions_pdf=P.get('questions', []))
    pdir = os.path.join(ROOT, 'data', dwg_project)
    json.dump(out, open(os.path.join(pdir, 'merged_facts.json'), 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
    write_md(pdir, out)
    return out


def show(v):
    if isinstance(v, list):
        return ', '.join(map(str, v))
    return str(v)


def cell(r):
    if r['status'] == 'conflict':
        return (f"**DWG {show(r['dwg']['value'])}** ({r['dwg']['source']}) vs **PDF {show(r['pdf']['value'])}** "
                f"({r['pdf']['source']})")
    return f"**{show(r['value'])}**" + (f" ({'; '.join(r['sources'])})" if r.get('sources') else '')


def write_md(pdir, out):
    mark = {'agree': '✓ both', 'conflict': '⚠ please check', 'DWG only': 'DWG only', 'PDF only': 'PDF only'}
    L = [f"# Merged facts: {out['dwg_project']} (DWG) + {out['pdf_project']} (PDF)", '',
         f"DWG: `{out['dwg']}` · PDF: `{out['pdf']}`", '',
         'Agree = both sources give the same value. Conflict = both listed, nothing picked: please check.', '',
         '## Building', '', '| Fact | Value and sources | Status |', '|---|---|---|']
    for r in out['building']:
        L.append(f"| {r['fact']} | {cell(r)}{' - ' + r['note'] if r.get('note') else ''} | {mark[r['status']]} |")
    L += ['', '## Floors', '', '| Level | Fact | Value and sources | Status |', '|---|---|---|---|']
    for f in out['floors']:
        for r in f['rows']:
            extra = ''
            if r['fact'] == 'written room areas' and r['status'] == 'conflict':
                extra = f" - only in DWG: {show(r['only_dwg'][:8])}; only in PDF: {show(r['only_pdf'][:8])}"
            L.append(f"| {f['level']:+.2f} | {r['fact']} | {cell(r) if r['fact'] != 'written room areas' else r['value']}"
                     f"{extra} | {mark[r['status']]} |")
    n = sum(r['status'] == 'conflict' for r in out['building']) + sum(r['status'] == 'conflict' for f in out['floors'] for r in f['rows'])
    L += ['', f'**{n} conflicts to check.**']
    if out['missing_dwg'] or out['questions_pdf']:
        L += ['', '## Still missing / open', ''] + [f'- DWG: {m}' for m in out['missing_dwg']] + [f'- PDF: {q}' for q in out['questions_pdf']]
    L += ['', '_Merged from fact_sheet.json (DWG) and pdf_facts.json (PDF). Nothing written to the vault._']
    open(os.path.join(pdir, 'merged_facts.md'), 'w', encoding='utf-8').write('\n'.join(L) + '\n')


if __name__ == '__main__':
    if len(sys.argv) != 3:
        sys.exit(__doc__)
    o = merge(sys.argv[1], sys.argv[2])
    print(open(os.path.join(ROOT, 'data', sys.argv[1], 'merged_facts.md'), encoding='utf-8').read())
