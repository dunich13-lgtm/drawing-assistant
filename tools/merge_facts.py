"""Path 1 / NIN-22 follow-up: one fact sheet from the DWG facts and the PDF facts of the same building (spec 001 R5).

Each value is shown once with every source that gave it. Where the two disagree, BOTH values are listed with
their sources and the row is marked "please check" - nothing is picked silently.
  agree     same value from both (areas within 2 %, levels within 1 cm, counts equal)  -> high
  conflict  both have it, different values                                           -> please check
  one only  only one source has it                                                    -> that source's confidence

Usage: python tools/merge_facts.py <dwg project | -> <pdf project>   ('-': PDFs / scans only)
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
    if kind == 'pair':                     # two sizes in m: each within 2 % (or 0.2 m)
        return all(abs(x - y) <= max(0.02 * max(x, y), 0.2) for x, y in zip(sorted(a), sorted(b)))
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
    plans, scans = {}, {}
    for p in pages:                     # a vector page is the main source of its floor; a scan of it is a cross-check
        if p['kind'] == 'plan' and 'level' in p.get('facts', {}):
            lv = round(p['facts']['level']['value'], 2)
            if p.get('scan') and lv in plans:
                scans[lv] = p
            elif not p.get('scan') and lv in plans and plans[lv].get('scan'):
                scans[lv], plans[lv] = plans[lv], p
            else:
                plans[lv] = p
    data, dsrc = collections.defaultdict(set), {}
    for p in pages:
        dt = p.get('facts', {}).get('data_table')
        if dt:
            for k, v in dt['value'].items():
                data[k] |= {tuple(x) if isinstance(x, list) else x for x in v}
                dsrc[k] = dt['source']
    marks = sorted({m for p in pages for m in p.get('facts', {}).get('level_marks', {}).get('value', [])})
    for p in pages:                     # text documents (explanatory note ...): first value of each label wins
        df = p.get('facts', {}).get('document_facts')
        if df:
            for k, v in df['value'].items():
                if 'doc:' + k not in dsrc:
                    data['doc:' + k] = v
                    dsrc['doc:' + k] = df['source']
    return plans, data, dsrc, marks, scans


def merge(dwg_project, pdf_project, out_project=None):
    """dwg_project may be None (PDFs / scans only); the result goes to data/<out_project or dwg or pdf>/."""
    D = json.load(open(os.path.join(ROOT, 'data', dwg_project, 'fact_sheet.json'), encoding='utf-8')) if dwg_project         else dict(facts={}, missing=[], drawing=None)
    P = json.load(open(os.path.join(ROOT, 'data', pdf_project, 'pdf_facts.json'), encoding='utf-8'))
    F = D['facts']
    plans, data, dsrc, marks, scans = pdf_index(P)
    get = lambda k: (F[k]['value'], F[k]['source'], F[k]['confidence']) if k in F else None
    rows = []

    # ---- building
    doc = lambda k: (data['doc:' + k], dsrc['doc:' + k], 'high') if 'doc:' + k in data else None
    built_pdf = sorted(data.get('building', []))
    rows.append(row('built-up area, m2', get('built_up_m2'),
                    (sum(float(a.replace(',', '.')) for _, a in built_pdf), dsrc['building'] + ' (sum of the buildings)',
                     'high') if built_pdf else doc('built_up_m2'), 'area'))
    gfa_pdf = sorted({g['area_m2'] for p in plans.values() for g in p['facts'].get('gfa_written', {}).get('value', [])})
    if gfa_pdf:
        rows.append(row('GFA (РЗП) written on the plans, m2', None, (gfa_pdf, 'РЗП texts on the plans', 'high')))
    # РЗП: the DWG's written value (or its geometry, medium) against the documents' value
    for k, dk, label in (('gfa_without_basement_m2', 'gfa_m2', 'GFA without basement, m2'),
                         ('gfa_with_basement_m2', 'gfa_with_basement_m2', 'GFA with basement, m2')):
        rows.append(row(label, get(k), doc(dk), 'area'))
    fl = data.get('floors')
    rows.append(row('floors', get('residential_floors'),
                    (int(sorted(fl)[0]), dsrc['floors'], 'high') if fl and len(fl) == 1 else doc('floors')))
    if data.get('apartments') or doc('apartments'):
        ap_t = (int(sorted(data['apartments'])[0]), dsrc['apartments'], 'high') if data.get('apartments') else None
        rows.append(row('apartments', ap_t, doc('apartments')) if ap_t and doc('apartments') else
                    row('apartments', None, ap_t or doc('apartments')))
    for k, label in (('address', 'address (documents)'), ('building_ids', 'building / plot identifiers'),
                     ('year_built', 'year built'), ('ownership', 'ownership'), ('sections', 'sections / entrances'),
                     ('floors_text', 'floors (as written)'), ('volume_m3', 'built volume, m3'), ('height_m', 'height, m'),
                     ('category', 'construction category'), ('object_name', 'project (object)'), ('investor', 'investor'),
                     ('discipline', 'part'), ('phase', 'phase'), ('floors_above_ground', 'floors above ground'),
                     ('units', 'separate units (самостоятелни обекти)')):
        if doc(k):
            rows.append(row(label, None, doc(k)))
    # door / window schedules: totals per kind, types, per column; their own inner checks
    sched = collections.defaultdict(list)
    for p in P['pages']:
        sc_ = p.get('facts', {}).get('schedule')
        if sc_:
            sched[sc_['value']['kind']].append((p, sc_['value']))
    for kind, parts in sched.items():
        rows_ = [r for _, v in parts for r in v['rows']]
        cols = collections.Counter()
        for r in rows_:
            cols.update(r['per_column'])
        files = sorted({f"{p['file']}" for p, _ in parts})
        area = sum(r['total_area_m2'] or 0 for r in rows_)
        rows.append(dict(fact=f'{kind} in the schedule', status='PDF only', confidence='high',
                         value=f"{sum(r['total'] for r in rows_)} in {len(rows_)} types ({rows_[0]['type']}-{rows_[-1]['type']}), "
                               f"{area:.2f} m2; " + ', '.join(f'{k} {v}' for k, v in cols.items() if v),
                         sources=[f"{', '.join(files)}: {kind[:-1]} schedule ({len(parts)} pages)"]))
        flags = [f for _, v in parts for f in v.get('flags', [])]
        if flags:
            rows.append(dict(fact=f'{kind} schedule: inner check', status='conflict', confidence='please check',
                             dwg=dict(value='-', source='-'), pdf=dict(value='; '.join(flags), source=', '.join(files))))
    # type marks on the plans against the schedules: a type the drawings use that no schedule lists
    on_plans = collections.Counter()
    for p in plans.values():
        on_plans.update(p['facts'].get('type_marks', {}).get('value', {}))
    listed = {r['type'].replace('P', 'П').replace('B', 'В') for parts in sched.values() for _, v in parts for r in v['rows']}
    if on_plans and listed:
        missing = sorted(t for t in on_plans if t not in listed and t[0] in ('П' if 'windows' in sched else '') + ('В' if 'doors' in sched else ''))
        rows.append(dict(fact='type marks on the plans vs the schedules', status='conflict' if missing else 'agree',
                         confidence='please check' if missing else 'high',
                         **(dict(dwg=dict(value='-', source='-'), pdf=dict(value='on the plans but in no schedule: ' + ', '.join(
                             f'{t} ({on_plans[t]}x)' for t in missing), source='plan sheets + schedules'))
                            if missing else dict(value=f'all {len(on_plans)} marked types are in the schedules',
                                                 sources=['plan sheets + schedules']))))
    for kind, key in (('windows', 'window_count'), ('doors', 'door_count')):
        if sched.get(kind) and get(key):
            n = sum(r['total'] for _, v in sched[kind] for r in v['rows'])
            rows.append(dict(fact=f'{kind}: schedule vs all in the DWG plans', status='PDF only', confidence='high',
                             value=f"schedule {n}, DWG plans {get(key)[0]} - a schedule lists the joinery of this project "
                                   f"(e.g. only what is replaced), so the two need not be equal", sources=['schedule + Path 2']))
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
                     ('slab_thickness', 'slab thickness, m')):
        rows.append(row(label, get(k), None))
    # overall size: written dimensions on the PDF plans first, the wall drawings as the fallback
    # (the plan whose longest written dimensions cover both directions best: overall dimension chains are not drawn
    # on every floor)
    psize = None
    cand = [(min(p['facts']['dimensions']['longest_m']), p) for p in plans.values()
            if all((p['facts'].get('dimensions') or {}).get('longest_m') or [None])]
    best = max(cand, key=lambda c: c[0])[1] if cand else None
    og_p = plans.get(0.0) or (plans[min(plans, key=abs)] if plans else None)
    og = og_p['facts'].get('overall_size') if og_p else None
    if best and (not og or min(best['facts']['dimensions']['longest_m']) > 0.8 * min(og['value'])):
        psize = (sorted(best['facts']['dimensions']['longest_m']),
                 f"{best['file']} p.{best['page']}: longest written dimensions (overall dimension chains)", 'medium')
    elif og:
        psize = (sorted(og['value']), og['source'], og['confidence'])
    dsize = get('overall_size')
    r = row('overall size, m', (sorted(dsize[0]), dsize[1], dsize[2]) if dsize else None, psize, 'pair')
    rows.append(r)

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
        dm = p['facts'].get('dimensions') if p else None
        if dm:
            fr['rows'].append(dict(fact='dimensions (written vs drawn)', value=f"{dm['agree']} of {dm['value']} agree "
                                   f"({dm['unit']}); {len(dm['differ'])} differ: please check", status='PDF only',
                                   confidence=dm['confidence'], sources=[dm['source']]))
        rp = collections.Counter(r['area_written_m2'] for r in (p['facts'].get('rooms', {}).get('value', []) if p else []))
        rd = rooms_dwg.get(lv, collections.Counter())
        if rp or rd:
            both = sum((rp & rd).values())
            fr['rows'].append(dict(fact='written room areas', status='agree' if rp == rd else
                                   ('DWG only' if not rp else 'PDF only' if not rd else 'conflict'),
                                   confidence='high' if rp == rd else 'please check',
                                   value=(f'{both} equal; DWG {sum(rd.values())}, PDF {sum(rp.values())}' if rd and rp
                                          else f'{sum(rp.values())} written areas (PDF)' if rp else f'{sum(rd.values())} written areas (DWG)'),
                                   only_dwg=sorted((rd - rp).elements()), only_pdf=sorted((rp - rd).elements())))
        sc = scans.get(lv)
        if sc and p:
            rs = collections.Counter(r['area_written_m2'] for r in sc['facts'].get('rooms', {}).get('value', []))
            both = sum((rs & rp).values())
            fr['rows'].append(dict(fact='scan of this floor vs the vector PDF', status='agree' if both == sum(rs.values()) else 'conflict',
                                   confidence='high' if both == sum(rs.values()) else 'please check',
                                   value=f"{both} of {sum(rs.values())} scan room areas equal to the PDF's {sum(rp.values())}"
                                         f" ({sc['file']} p.{sc['page']})", only_dwg=sorted((rs - rp).elements()),
                                   only_pdf=sorted((rp - rs).elements())))
        fr['rows'] = [r for r in fr['rows'] if r]
        floors.append(fr)
    if marks:
        dmarks = sorted(dl)
        missing = [m for m in dmarks if not any(abs(m - x) <= 0.01 for x in marks)]
        rows.append(dict(fact='floor levels on the facades / sections (PDF)', value=marks, status='PDF only' if not dmarks
                         else ('agree' if not missing else 'conflict'), confidence='high' if not missing else 'please check',
                         sources=['level marks on the PDF facades / sections'],
                         note=f'DWG floor levels missing from the marks: {missing}' if missing else None))
    # a value only a scan gave (read by AI) stays "please check" until another source or the user confirms it
    for r in [r for r in rows if r] + [r for f in floors for r in f['rows']]:
        srcs = ' '.join(r.get('sources', [])) + ' ' + str(r.get('pdf', {}).get('source', ''))
        if 'scan read by AI' in srcs and r['status'] != 'agree':
            r['confidence'] = 'please check'
    # what the drawings say about the design (spec 003 D2: the note's drafted prose): legend, details, materials, joinery
    design = dict(legend=[], details=[], layers=[], materials=[], joinery=[])
    for p in P['pages']:
        dn = p.get('facts', {}).get('design_notes')
        if dn:
            src = f"{p['file']} p.{p['page']}"
            key = lambda x: re.sub(r'[\s\-]+|\b[ПВ]\d+\b', '', x.upper())     # type marks / dashes do not make a new item
            for k in ('legend', 'details', 'layers', 'materials'):
                for x in dn['value'].get(k, []):
                    if key(x) not in [key(y[0]) for y in design[k]]:
                        design[k].append([re.sub(r'\s+[ПВ]\d+\b', '', x), src])
    for kind, parts in sched.items():
        by_desc = {}
        for p, v in parts:
            for r in v['rows']:
                d = re.split(r'ОТ ИЗПЪЛН|ВСИЧКИ РАЗМЕРИ|ЗАБЕЛЕЖКА', r.get('description') or '')[0]
                m = re.match(r'.*?U\s*=\s*[\d.,]+\s*W/m2K', d)          # up to its U-value; the rest is the next cell
                d = (m.group(0) if m else d).strip(' .;')
                if d:
                    by_desc.setdefault(d, [[], p['file']])[0].append(r['type'])
        for d, (types, f) in by_desc.items():
            design['joinery'].append(dict(kind=kind, types=types, description=d, source=f"{f}: {kind[:-1]} schedule"))
    out = dict(dwg_project=dwg_project, pdf_project=pdf_project, dwg=D.get('drawing'), pdf=P.get('folder'),
               building=[r for r in rows if r], floors=floors, missing_dwg=D.get('missing', []), questions_pdf=P.get('questions', []),
               design=design)
    pdir = os.path.join(ROOT, 'data', out_project or dwg_project or pdf_project)
    os.makedirs(pdir, exist_ok=True)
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
            plain = r['fact'] in ('written room areas', 'scan of this floor vs the vector PDF')
            L.append(f"| {f['level']:+.2f} | {r['fact']} | {r['value'] if plain else cell(r)}"
                     f"{extra} | {mark[r['status']]} |")
    n = sum(r['status'] == 'conflict' for r in out['building']) + sum(r['status'] == 'conflict' for f in out['floors'] for r in f['rows'])
    L += ['', f'**{n} conflicts to check.**']
    if out['missing_dwg'] or out['questions_pdf']:
        L += ['', '## Still missing / open', ''] + [f'- DWG: {m}' for m in out['missing_dwg']] + [f'- PDF: {q}' for q in out['questions_pdf']]
    L += ['', '_Merged from fact_sheet.json (DWG) and pdf_facts.json (PDF). Nothing written to the vault._']
    open(os.path.join(pdir, 'merged_facts.md'), 'w', encoding='utf-8').write('\n'.join(L) + '\n')


def vault_note(project, vault, name, overwrite=False):
    """The merged facts as a note in the explanatory-note vault (spec 001 R6 / D18): the vault's frontmatter fields,
    filled only with values that are not in conflict (a conflict leaves the field empty and is listed in the body),
    plus the merged sheet as "Данни и източници". Only after the user's OK; never overwrites unless overwrite=True."""
    pdir = os.path.join(ROOT, 'data', project)
    M = json.load(open(os.path.join(pdir, 'merged_facts.json'), encoding='utf-8'))
    path = os.path.join(vault, 'projects', name + '.md')
    if os.path.exists(path) and not overwrite:
        raise SystemExit(f'{path} exists - not overwritten (ask the user first)')
    by = {r['fact']: r for r in M['building']}
    val = lambda k: by[k]['value'] if k in by and by[k]['status'] != 'conflict' else None
    q = lambda x: "''" if x in (None, '', []) else ("'" + str(x).replace("'", "''") + "'")
    archs = val('architects') or []
    title, aname = ((archs[0].split(' ', 1) + [''])[:2]) if archs else ('', '')
    addr = val('address (streets)')
    gfa = val('GFA without basement, m2')
    if gfa is None and val('GFA (РЗП) written on the plans, m2'):
        gfa = None                                   # РЗП per section and floor on the plans: not one building total
    ids = val('building / plot identifiers')
    fm = {
        'project_name': val('project (object)'), 'address': val('address (documents)') or ('; '.join(addr) if addr else None),
        'investor': val('investor'), 'discipline': val('part'),
        'permit_ref': ', '.join(val('plot (ПИ)') or []) or ids or None,
        'building_type': 'многофамилна жилищна сграда' if val('apartments') or val('floors') else None,
        'year_built': val('year built'), 'construction_category': val('construction category'),
        'ownership_type': val('ownership'),
        'footprint_area_m2': val('built-up area, m2'), 'gfa_m2': gfa or val('GFA (РЗП) in the documents, m2'),
        'architect_name': aname or None, 'architect_title': title or None, 'date_year': val('year'),
    }
    L = ['---'] + [f'{k}: {v if isinstance(v, (int, float)) else q(v)}' for k, v in fm.items()] + ['---', '']
    conflicts = [r['fact'] for r in M['building'] if r['status'] == 'conflict']
    body = open(os.path.join(pdir, 'merged_facts.md'), encoding='utf-8').read().split(chr(10))[1:]
    L += [f"# {project} — данни от чертежите", '',
          f"Обединено от Drawing assistant (Path 1): DWG `{M.get('dwg')}`, PDF `{M.get('pdf')}`. Всяка стойност е с "
          f"източник; стойности само от сканиране (прочетени от AI) са „please check“. Празните полета горе: "
          f"чертежите не ги съдържат" + (f", или източниците се разминават ({', '.join(conflicts)})." if conflicts else '.'), '',
          '## Данни и източници'] + body
    os.makedirs(os.path.dirname(path), exist_ok=True)
    open(path, 'w', encoding='utf-8').write(chr(10).join(L) + chr(10))
    return path


if __name__ == '__main__':
    if len(sys.argv) != 3:
        sys.exit(__doc__)
    dwg = None if sys.argv[1] == '-' else sys.argv[1]
    o = merge(dwg, sys.argv[2])
    print(open(os.path.join(ROOT, 'data', dwg or sys.argv[2], 'merged_facts.md'), encoding='utf-8').read())
