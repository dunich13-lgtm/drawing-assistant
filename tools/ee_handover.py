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

    # ---- chimneys: walls in the top floor's manifest (the builder cuts the roof around walls that pass through it)
    chims = [e for e in b['elements'] if e['kind'] == 'object:facade:chimney']
    if chims and not B['chimneys']:
        from shapely.geometry import Polygon
        per = {}
        for c in chims:
            L = level_for(views[c['view']]['base'])
            per.setdefault(L['name'], []).append(c)
        for lname, cs in per.items():
            mp = os.path.join(out, f'{lname}_manifest.json')
            man = J(mp)
            L = next(x for x in B['levels'] if x['name'] == lname)
            for i, c in enumerate(cs):
                rect = Polygon(c['outline']).minimum_rotated_rectangle
                q = list(rect.exterior.coords)[:4]
                e1, e2 = math.dist(q[0], q[1]), math.dist(q[1], q[2])
                (a, bb, w) = (q[0], q[1], e2) if e1 >= e2 else (q[1], q[2], e1)
                off = ((q[2][0] - q[1][0]) / 2, (q[2][1] - q[1][1]) / 2) if e1 >= e2 else ((q[3][0] - q[2][0]) / 2, (q[3][1] - q[2][1]) / 2)
                axis = [[mm(a[0] + off[0]), mm(a[1] + off[1])], [mm(bb[0] + off[0]), mm(bb[1] + off[1])]]
                wid = f'WCH{i + 1}'
                top = mm(c['top'])
                man['walls'].append(dict(id=wid, type_key=f'WALL.{mm(w)}', thickness_mm=mm(w), thickness_raw_mm=mm(w),
                                         axis=axis, length_mm=mm(max(e1, e2)), openings=[], bridged=[], kind='wall',
                                         height_mm=top - L['elev_mm'], top='chimney', top_mm=top, created_for=None,
                                         extended_for=[], src_handles=[], source=f'{SRC}: chimney from the roof plan'))
                B['chimneys'].append(dict(level=lname, wall=wid, axis=axis, thickness_mm=mm(w), top_mm=top))
            json.dump(man, open(mp, 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
            notes.append(f'chimneys: {len(cs)} walls added to {lname} (top {cs[0]["top"]:+.2f})')

    # ---- stairs
    sp = os.path.join(pdir, 'stairs.json')
    if os.path.exists(sp) and not B.get('stairs'):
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
                end = (c1[0] + u[0] * g, c1[1] + u[1] * g)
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
