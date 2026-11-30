"""Path 1 / NIN-19 (the 'hand over' half): after the EE engine ran on the folder written by ee_export.py, add what Path 2
already measured and the engine could not read from this drawing, in the engine's own format, so the EE Revit
builder builds it. Only what the engine left empty is filled; every added item says where it came from.

  slab      levels[].slab_mm / slabs[].thickness_mm  <- Path 2 (measured in the section, or the user's answer)
  roof      building.json roofs[]  <- Path 2's sloping roof: outline (the roof plan), pitch, eave (facades)
  chimneys  walls of the top floor's manifest + building.json chimneys[]  <- the roof plan's chimneys, top from the facades
  stairs    building.json stairs[]  <- Path 2's staircases: flights -> straight runs (start / end / width), risers

The builder's slab thickness is still given per build ("slab 12 cm"); the value is printed here.
Usage: python tools/ee_handover.py <project>      (data/<project>/EE_output must exist)
"""
import json
import math
import os
import sys

sys.stdout.reconfigure(encoding='utf-8', errors='replace')
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SRC = 'Drawing assistant (Path 2)'


def mm(v):
    return round(v * 1000)


def main(project):
    pdir = os.path.join(ROOT, 'data', project)
    out = os.path.join(pdir, 'EE_output')
    J = lambda p: json.load(open(p, encoding='utf-8'))
    B = J(os.path.join(out, 'building.json'))
    b = J(os.path.join(pdir, 'build.json'))
    views = {v['id']: v for v in b['views']}
    lvl_of = {round(L['elev_mm']): L for L in B['levels']}
    names = sorted(B['levels'], key=lambda L: L['elev_mm'])

    def level_for(z):                                  # the EE level a Path 2 floor (base, metres) belongs to
        return lvl_of.get(mm(z)) or min(names, key=lambda L: abs(L['elev_mm'] - mm(z)))

    notes = []
    # ---- slab
    m = J(os.path.join(pdir, 'measured.json')).get('slab_thickness') if os.path.exists(os.path.join(pdir, 'measured.json')) else None
    bans_p = os.path.join(pdir, 'building_answers.json')
    bans = J(bans_p) if os.path.exists(bans_p) else {}
    t = bans.get('slab_thickness_m') or (m or {}).get('value')
    if t:
        src = 'user' if bans.get('slab_thickness_m') else (m or {}).get('source', 'measured')
        for L in B['levels']:
            if 'assumed' in str(L.get('slab_source', '')).lower() or L.get('slab_source') in (None, '', 'assumed'):
                L['slab_mm'], L['slab_source'] = mm(t), f'{SRC}: {src}'
        for s in B['slabs']:
            s['thickness_mm'], s['source'] = mm(t), f'{SRC}: {src}'
        notes.append(f'slab {mm(t)} mm ({src}) - give it to the builder: "slab {mm(t) / 10:g} cm"')

    # ---- slab / balcony outlines Revit cannot use (crossing themselves): made valid, split into parts if needed
    from shapely.geometry import Polygon as _P
    fixed = 0
    for key in ('slabs', 'balconies'):
        keep = []
        for s_ in B.get(key, []):
            pts = s_.get('boundary') or []
            if len(pts) < 3:
                keep.append(s_); continue
            P = _P(pts)
            if P.is_valid:
                keep.append(s_); continue
            parts = [g for g in getattr(P.buffer(0), 'geoms', [P.buffer(0)]) if g.area >= 1e6]   # >= 1 m2 (mm)
            for j, g in enumerate(sorted(parts, key=lambda g: -g.area)):
                g = g.simplify(5)
                n = dict(s_, boundary=[[round(x), round(y)] for x, y in list(g.exterior.coords)[:-1]],
                         area_m2=round(g.area / 1e6, 2), holes=[])
                if j:
                    n['id'] = f"{s_['id']}-{j + 1}"
                n['source'] = f"{s_.get('source', '')}; outline made valid by the {SRC} hand-over"
                keep.append(n)
            fixed += 1
        B[key] = keep
    if fixed:
        notes.append(f'{fixed} slab / balcony outlines crossed themselves: made valid')

    # ---- roof
    roof = [e for e in b['elements'] if e['kind'] == 'object:facade:roof_slope']
    if roof and not B['roofs']:
        fsrc = next((n for n in b.get('facade_notes', []) if n.startswith('sloping roof')), '')
        import re
        pitch = float(re.search(r'pitch ([\d.]+) deg', fsrc).group(1)) if 'pitch' in fsrc else None
        ridge = float(re.search(r'ridge ([+\-][\d.]+)', fsrc).group(1)) if 'ridge' in fsrc else None
        for i, r in enumerate(roof):
            base_L = level_for(views[r['view']]['base'])
            eave = r['base'] + 0.25                    # underside at the eave line + the shell (Path 2: 0.25 m)
            pts = [[mm(x), mm(y)] for x, y in r['outline'][:-1]]
            B['roofs'].append(dict(id=f'P2R{i + 1}', kind='hip', base_level=base_L['name'], eave_mm=mm(eave),
                                   thickness_mm=250, eave_top_mm=mm(eave), base_offset_mm=mm(eave) - base_L['elev_mm'],
                                   slope_deg=pitch, overhang_mm=None, footprint=pts,
                                   ridge_expected_mm=mm(ridge) if ridge else None,
                                   note=f'{SRC}: outline from the roof plan, pitch / eave / ridge from the facades; '
                                        f'thickness 250 mm assumed'))
            notes.append(f'roof {B["roofs"][-1]["id"]}: {len(pts)} points, pitch {pitch} deg, eave {eave:+.2f} on '
                         f'{base_L["name"]}, ridge {ridge}')

    # Revit footprint roofs need a clean outline: no tiny or zero-length edges (left by closing small gaps)
    for r in B['roofs']:
        if str(r.get('id', '')).startswith('P2R') and r.get('footprint'):
            P = _P(r['footprint']).buffer(0)
            P = max(getattr(P, 'geoms', [P]), key=lambda g: g.area).simplify(20)
            pts = [[round(x), round(y)] for x, y in list(P.exterior.coords)[:-1]]
            if len(pts) != len(r['footprint']):
                notes.append(f"roof {r['id']}: outline cleaned {len(r['footprint'])} -> {len(pts)} points (edges under 2 cm removed)")
            r['footprint'] = pts

    # ---- chimneys: walls in the top floor's manifest (the builder cuts the roof around walls that pass through it)
    chims = [e for e in b['elements'] if e['kind'] == 'object:facade:chimney']
    if chims and (not B['chimneys'] or all(str(c.get('wall', '')).startswith('WCH') or c.get('wall') for c in B['chimneys'])):
        B['chimneys'] = []
        from shapely.geometry import Polygon
        per = {}
        for c in chims:
            L = level_for(views[c['view']]['base'])
            per.setdefault(L['name'], []).append(c)
        for lname, cs in per.items():
            mp = os.path.join(out, f'{lname}_manifest.json')
            man = J(mp)
            L = next(x for x in B['levels'] if x['name'] == lname)
            man['walls'] = [w for w in man['walls'] if not str(w['id']).startswith('WCH')]   # re-runnable
            raised = added = 0
            for i, c in enumerate(cs):
                top = mm(c['top'])
                # the engine may already have this chimney as shaft walls of the roof space: raise those to the top
                shape = Polygon([(mm(x), mm(y)) for x, y in c['outline']]).buffer(100)
                own = [w for w in man['walls'] if w.get('kind') in ('shaft', 'wall') and w.get('top') != 'roof'
                       and shape.contains(Polygon([tuple(w['axis'][0]), tuple(w['axis'][1]),
                                                   (w['axis'][1][0] + 1, w['axis'][1][1] + 1)]).centroid)]
                if own:
                    for w in own:
                        w['top'], w['top_mm'], w['height_mm'] = 'chimney', top, top - L['elev_mm']
                        w['source'] = f'{SRC}: chimney top from the facades'
                    B['chimneys'].append(dict(level=lname, wall=own[0]['id'], axis=own[0]['axis'],
                                              thickness_mm=own[0]['thickness_mm'], top_mm=top))
                    raised += 1
                    continue
                rect = Polygon(c['outline']).minimum_rotated_rectangle
                q = list(rect.exterior.coords)[:4]
                e1, e2 = math.dist(q[0], q[1]), math.dist(q[1], q[2])
                (a, bb, w) = (q[0], q[1], e2) if e1 >= e2 else (q[1], q[2], e1)
                off = ((q[2][0] - q[1][0]) / 2, (q[2][1] - q[1][1]) / 2) if e1 >= e2 else ((q[3][0] - q[2][0]) / 2, (q[3][1] - q[2][1]) / 2)
                axis = [[mm(a[0] + off[0]), mm(a[1] + off[1])], [mm(bb[0] + off[0]), mm(bb[1] + off[1])]]
                wid = f'WCH{i + 1}'
                added += 1
                man['walls'].append(dict(id=wid, type_key=f'WALL.{mm(w)}', thickness_mm=mm(w), thickness_raw_mm=mm(w),
                                         axis=axis, length_mm=mm(max(e1, e2)), openings=[], bridged=[], kind='wall',
                                         height_mm=top - L['elev_mm'], top='chimney', top_mm=top, created_for=None,
                                         extended_for=[], src_handles=[], source=f'{SRC}: chimney from the roof plan'))
                B['chimneys'].append(dict(level=lname, wall=wid, axis=axis, thickness_mm=mm(w), top_mm=top))
            json.dump(man, open(mp, 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
            notes.append(f'chimneys on {lname} (top {cs[0]["top"]:+.2f}): {raised} found as shaft walls of the engine '
                         f'(raised to the top), {added} added as walls')

    # ---- the floor under a handed-over roof is roof space: its walls stop under the roof (builder stage 'attach'),
    # only the chimney walls go through it (stage 'chimneys') - as the engine does when it reads the roof itself
    for r in B['roofs']:
        if not str(r.get('id', '')).startswith('P2R'):
            continue
        lname = r['base_level']
        mp = os.path.join(out, f'{lname}_manifest.json')
        man = J(mp)
        n = 0
        for w in man['walls']:
            if w.get('top') != 'chimney' and w.get('kind', 'wall') in ('wall', 'shaft') and w.get('top') != 'roof':
                w['top'], w['height_mm'] = 'roof', None
                n += 1
        man['level']['kind'] = 'roofspace'
        for L in B['levels']:
            if L['name'] == lname:
                L['kind'] = 'roofspace'
        json.dump(man, open(mp, 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
        if n:
            notes.append(f'{lname} is roof space under roof {r["id"]}: {n} walls stop under the roof')

    # ---- stairs
    sp = os.path.join(pdir, 'stairs.json')
    if os.path.exists(sp) and (not B.get('stairs') or all(str(x.get('how', [''])[0]).startswith(SRC) for x in B['stairs'])):
        B['stairs'] = []
        for sc in J(sp)['staircases']:
            v = views.get(sc['view'])
            if not v or not sc.get('flights'):
                continue
            dx, dy = v.get('dx', 0.0), v.get('dy', 0.0)
            base_L = level_for(sc['base'])
            up = [x for x in names if x['elev_mm'] > base_L['elev_mm']]
            if not up:
                continue
            runs = []
            for f in sc['flights']:
                st = f['steps']
                if not st:
                    continue
                cen = lambda s_: (sum(p[0] for p in s_['outline'][:-1]) / (len(s_['outline']) - 1) + dx,
                                  sum(p[1] for p in s_['outline'][:-1]) / (len(s_['outline']) - 1) + dy)
                c0, c1 = cen(st[0]), cen(st[-1])
                L_ = math.dist(c0, c1) or 1
                u = ((c1[0] - c0[0]) / L_, (c1[1] - c0[1]) / L_)
                g = f['going'] / 2
                start = (c0[0] - u[0] * g, c0[1] - u[1] * g)
                # like the engine: a run of n risers is n - 1 treads long (the last riser goes up onto the landing /
                # floor), else Revit counts one riser too many and the flights miss the landing
                run_len = (f['risers'] - 1) * f['going']
                end = (start[0] + u[0] * run_len, start[1] + u[1] * run_len)
                runs.append(dict(start=[mm(start[0]), mm(start[1])], end=[mm(end[0]), mm(end[1])],
                                 width_mm=mm(f['width']), tread_mm=mm(f['going']), risers=f['risers'],
                                 # Path 2's steps are solid blocks from the floor: the flight starts one riser under
                                 # its first step's top
                                 base_rel_mm=mm(st[0]['top'] - sc['rise'] - sc['base'])))
            if not runs:
                continue
            B['stairs'].append(dict(id=sc['id'], base_level=base_L['name'], top_level=up[0]['name'],
                                    height_mm=mm(sc['floor_to_floor']), risers=sc['risers'],
                                    tread_mm=runs[0]['tread_mm'], shape=f'{len(runs)} flight(s)', runs=runs, landings=[],
                                    how=[f'{SRC}: {sc.get("rise_source", "")}; {sc.get("walk_line", "")}'],
                                    handle=None))
        notes.append(f'stairs: {len(B["stairs"])} staircases')

    B.setdefault('notes', []).append(f'{SRC} hand-over: ' + '; '.join(notes))
    json.dump(B, open(os.path.join(out, 'building.json'), 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
    with open(os.path.join(out, 'SUMMARY.txt'), 'a', encoding='utf-8') as fh:
        fh.write('\nHAND-OVER FROM THE DRAWING ASSISTANT (values the engine could not read from this drawing)\n')
        for n in notes:
            fh.write(f'  {n}\n')
    print('\n'.join(notes))


if __name__ == '__main__':
    main(sys.argv[1])
