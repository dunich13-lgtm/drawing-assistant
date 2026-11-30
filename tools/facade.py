"""Facade elements (NIN-15, building profile): adds them to data/<project>/build.json after build_data.py.

1. Lower roofs: where a floor is bigger than the floor above it, the uncovered part gets a flat roof slab at the
   upper floor's level, as thick as the floor slabs (measured or confirmed).
2. Eaves overhang: the roof outline comes from the roof plan (a plan view titled roof / покрив / Dach ...,
   its elevation linework); it is placed over the building by the same sheet step as the floor plans. The eave band
   (bottom / top) is measured in the facades: the long horizontal line pair just above the top storey's floor.
   Only the ring outside the top storey's walls is built; the sloping roof is a later step.
3. Canopies: a thin shape sticking out from a wall edge in a facade gives depth and levels (side view); plan
   posts / hangers along that wall give width and position, accepted only when the width matches a line in the
   facade of that side (front view). Facade sides come from the titles (север / north / ...), plan north = +y.
Nothing is asked: what cannot be measured is left out and reported (facade.json 'notes').

Usage: python tools/facade.py <project>   (re-runnable: replaces its own elements in build.json)
"""
import collections
import json
import os
import re
import statistics
import sys

from shapely.affinity import translate
from shapely.geometry import LineString, Polygon
from shapely.ops import unary_union

import geom

sys.stdout.reconfigure(encoding='utf-8', errors='replace')
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOF_WORDS = re.compile(r'покрив|pokriv|roof|dach|tetto|techo|toit|cubierta', re.I)
FACADE_WORDS = re.compile(r'фасад|fasad|facade|façade|elevation|ansicht|prospetto|alzado|изглед', re.I)
MAT = {'roof': ['DWG roof', [150, 110, 95], None], 'eaves': ['DWG eaves', [235, 235, 230], None],
       'canopy': ['DWG canopy', [170, 200, 215], None], 'cladding': ['DWG cladding', [120, 125, 130], None]}
# layers that may hold canopies / steel parts, dumped by the runner even when their role is 'ignore'
CANOPY_LAYERS = re.compile(r'навес|naves|canopy|vordach|pensilina|marquesina|auvent|стомана|stahl|steel|acier|'
                           r'acciaio|метал|metal', re.I)
COMPASS = [('N', r'север|sever|north|nord'), ('S', r'юг|south|süd|\bsud\b'), ('E', r'изток|iztok|east|\bost\b|\best\b'),
           ('W', r'запад|zapad|west|ovest|oeste|ouest')]
# which plan side the LEFT / RIGHT end of a facade shows (viewer outside, facing the wall; plan north = +y)
LEFT_SIDE = {'N': 'E', 'S': 'W', 'E': 'S', 'W': 'N'}
RIGHT_SIDE = {'N': 'W', 'S': 'E', 'E': 'N', 'W': 'S'}


def footprint(elements, view, close=0.05):
    """Filled outer outline of a floor (walls + openings), courtyards and rooms included. `close`: gaps in the outer
    walls up to 2 x close are bridged (e.g. 1.5 -> 3 m, for the cladding outline)."""
    parts = [Polygon(e['outline'], e['holes']).buffer(0) for e in elements
             if e['view'] == view and e['kind'] != 'slab' and not e['kind'].startswith('object:facade')]
    if not parts:
        return Polygon()
    u = unary_union(parts).buffer(close, join_style='mitre').buffer(-close, join_style='mitre')
    return unary_union([Polygon(p.exterior) for p in getattr(u, 'geoms', [u])])


def polys(g, min_area):
    return [p for p in getattr(g, 'geoms', [g]) if isinstance(p, Polygon) and p.area >= min_area]


def element(eid, view, kind, mat, p, base, top, src_base, src_h):
    return {'id': eid, 'area': None, 'view': view, 'kind': f'object:facade:{kind}', 'layer': mat[0], 'tag': mat[0],
            'mat': mat, 'base': round(base, 4), 'top': round(top, 4),
            'outline': [[round(x, 4), round(y, 4)] for x, y in p.exterior.coords],
            'holes': [[[round(x, 4), round(y, 4)] for x, y in h.coords] for h in p.interiors],
            'base_source': src_base, 'height_source': src_h}


def lines_m(ents, u):
    for e in ents:
        for p in e['paths']:
            for (x1, y1), (x2, y2) in zip(p, p[1:]):
                yield x1 * u, y1 * u, x2 * u, y2 * u


def eave_band(secs, ents, u, floor):
    """Lowest long horizontal line above `floor` in each facade, with the next line <= 0.5 m above it."""
    found = []
    for s in secs:
        if not FACADE_WORDS.search(s['title']) or 'drawing_bbox_m' not in s:
            continue
        x0, y0, x1, y1 = s['drawing_bbox_m']
        ys = collections.Counter()
        for ax, ay, bx, by in lines_m(ents, u):
            if abs(ay - by) < 0.005 and x0 - 0.5 <= min(ax, bx) and max(ax, bx) <= x1 + 0.5 and y0 <= ay <= y1:
                ys[round((ay - s['zero_y_m']) / s['scale'], 2)] += abs(bx - ax)
        long_ = sorted(lv for lv, ln in ys.items() if ln >= 0.6 * (x1 - x0) and lv > floor + 0.05)
        if long_:
            lo = long_[0]
            hi = next((lv for lv in long_[1:] if lv - lo <= 0.5), None)
            xs = [x for ax, ay, bx, by in lines_m(ents, u) if abs(ay - by) < 0.005 and x0 - 0.5 <= min(ax, bx)
                  and max(ax, bx) <= x1 + 0.5 and abs((ay - s['zero_y_m']) / s['scale'] - lo) < 0.006 for x in (ax, bx)]
            found.append((lo, hi, s['id'], (max(xs) - min(xs)) * s['scale']))
    if not found:
        return None
    lo = statistics.median(f[0] for f in found)
    his = [f[1] for f in found if f[1] is not None]
    hi = statistics.median(his) if his else None
    return lo, hi, [f[2] for f in found], [f[3] for f in found]


def orient(title):
    return next((k for k, rx in COMPASS if re.search(rx, title, re.I)), None)


def closed_rings(ents, u, near=0.3):
    """Closed shapes: flagged closed, or a polyline of 4+ points whose ends meet (within `near` m: thin shapes are
    often drawn open, one short side missing)."""
    for e in ents:
        for p in e['paths']:
            if len(p) < 3:
                continue
            q = [(x * u, y * u) for x, y in p]
            if e.get('closed') or (len(q) >= 4 and abs(q[0][0] - q[-1][0]) + abs(q[0][1] - q[-1][1]) <= near):
                yield e['layer'], q


def side_profiles(sec, ents, u):
    """Canopies seen from the side: thin closed shapes (0.03-0.3 m thick, 0.8-3 m long) that stick out from a wall
    edge of the facade (a tall vertical crossing their level). Small closed parts touching the free end (edge beam)
    are added. Returns [{side, depth, wall_bot, wall_top, out_bot, out_top, layer, facade}]."""
    o = orient(sec['title'])
    if not o or 'drawing_bbox_m' not in sec:
        return []
    x0, y0, x1, y1 = sec['drawing_bbox_m']
    lv = lambda y: (y - sec['zero_y_m']) / sec['scale']
    inside = lambda x, y: x0 - 0.5 <= x <= x1 + 0.5 and y0 - 0.5 <= y <= y1 + 0.5
    talls = [(ax, lv(min(ay, by)), lv(max(ay, by))) for ax, ay, bx, by in lines_m(ents, u)
             if abs(ax - bx) < 0.003 and abs(ay - by) >= 3 and inside(ax, ay) and inside(bx, by)]
    rings = [(l, q) for l, q in closed_rings(ents, u) if all(inside(x, y) for x, y in q)]
    small = [(l, q) for l, q in rings if max(x for x, _ in q) - min(x for x, _ in q) <= 0.15]
    out = []
    for lay, q in rings:
        xs = [x for x, _ in q]
        a, b = min(xs), max(xs)
        if not 0.8 <= b - a <= 3.0:
            continue
        ends = {}
        for x in (a, b):
            h = [lv(y) for xx, y in q if abs(xx - x) < 0.01]
            ends[x] = (min(h), max(h)) if h else None
        if not all(ends.values()) or not all(0.03 <= t - bt <= 0.3 for bt, t in ends.values()):
            continue
        mid = statistics.mean(v for e in ends.values() for v in e)
        crossing = [tx for tx, t0, t1 in talls if t0 <= mid - 0.05 and t1 >= mid + 0.05]
        walls = [x for x in (a, b) if any(abs(tx - x) < 0.02 for tx in crossing)]
        if len(walls) != 1 or any(a + 0.02 < tx < b - 0.02 for tx in crossing):
            continue
        w = walls[0]
        free = b if w == a else a
        for l2, q2 in small:   # edge beam at the free end
            if any(abs(x - free) < 0.02 for x, _ in q2):
                free = max(x for x, _ in q2) if w == a else min(x for x, _ in q2)
        bot_w, top_w = ends[w]
        bot_o, top_o = ends[a if w == b else b]
        out.append({'side': (LEFT_SIDE if free < w else RIGHT_SIDE)[o], 'depth': round(abs(free - w), 3),
                    'wall_bot': round(bot_w, 3), 'wall_top': round(top_w, 3), 'out_bot': round(bot_o, 3),
                    'out_top': round(top_o, 3), 'layer': lay, 'facade': sec['id']})
    return out


def front_lengths(sec, ents, u, lo, hi):
    """Lengths of horizontal lines in a facade between levels lo and hi (canopy fronts, beams)."""
    x0, y0, x1, y1 = sec['drawing_bbox_m']
    res = []
    for ax, ay, bx, by in lines_m(ents, u):
        lvl = (ay - sec['zero_y_m']) / sec['scale']
        if (abs(ay - by) < 0.003 and x0 - 0.5 <= min(ax, bx) and max(ax, bx) <= x1 + 0.5 and lo <= lvl <= hi
                and 1.0 <= abs(bx - ax) <= 8.0):
            res.append(round(abs(bx - ax), 3))
    return res


def plan_anchors(ar_views, bviews, ents, u):
    """Small closed parts (posts, hangers <= 0.3 m) in the built plan views, moved like their view; deduplicated."""
    seen, out = set(), []
    for v in ar_views:
        if v['id'] not in bviews or v['kind'] != 'plan':
            continue
        o = bviews[v['id']]
        x0, y0, x1, y1 = v['bbox_m']
        for lay, q in closed_rings(ents, u):
            xs, ys = [x for x, _ in q], [y for _, y in q]
            if max(xs) - min(xs) > 0.3 or max(ys) - min(ys) > 0.3:
                continue
            cx, cy = (min(xs) + max(xs)) / 2, (min(ys) + max(ys)) / 2
            if not (x0 - 3 <= cx <= x1 + 3 and y0 - 3 <= cy <= y1 + 3):
                continue
            c = (round(cx + o['dx'], 4), round(cy + o['dy'], 4))
            key = (round(c[0] / 0.02), round(c[1] / 0.02))
            if key not in seen:
                seen.add(key)
                out.append({'c': c, 'size': max(max(xs) - min(xs), max(ys) - min(ys)), 'layer': lay})
    return out


def canopies(secs, ents, u, ar_views, bviews, els, order, notes):
    """Side profile (depth, levels) from one facade + width/position from plan posts or hangers along that wall,
    accepted only when the width matches a line in the front facade (within 0.25 m)."""
    by_side = collections.defaultdict(list)
    for s in secs:
        for p in side_profiles(s, ents, u):
            by_side[p['side']].append(p)
    anchors = plan_anchors(ar_views, bviews, ents, u) if by_side else []
    out = []
    for side, ps in sorted(by_side.items()):
        med = {k: statistics.median(p[k] for p in ps) for k in ('depth', 'wall_bot', 'wall_top', 'out_bot', 'out_top')}
        lvl = (med['wall_bot'] + med['out_bot']) / 2
        storey = next((v for v in reversed(order) if v['base'] <= lvl), order[0])
        fp = footprint(els, storey['id'])
        if fp.is_empty:
            continue
        bx0, by0, bx1, by1 = fp.bounds
        horiz = side in ('W', 'E')       # that wall runs along y
        wall = {'W': bx0, 'E': bx1, 'S': by0, 'N': by1}[side]
        sign = {'W': -1, 'E': 1, 'S': -1, 'N': 1}[side]
        near = []
        for a in anchors:
            off = sign * ((a['c'][0] if horiz else a['c'][1]) - wall)
            along = a['c'][1] if horiz else a['c'][0]
            lim = (by0, by1) if horiz else (bx0, bx1)
            if 0.05 <= off <= med['depth'] + 0.2 and lim[0] - 0.5 <= along <= lim[1] + 0.5:
                near.append((off, along, a['size']))
        groups, last = [], None      # posts at the same distance from the wall (within 8 cm) form one group
        for off, along, sz in sorted(near):
            if last is None or off - last > 0.08:
                groups.append([])
            groups[-1].append((along, sz))
            last = off
        fronts = [L for s in secs if orient(s['title']) == side and 'drawing_bbox_m' in s
                  for L in front_lengths(s, ents, u, med['out_bot'] - 0.1, med['out_top'] + 0.1)]   # the canopy edge
        best = None
        for g in groups:
            if len(g) < 2 or not fronts:
                continue
            lo_ = min(a - sz / 2 for a, sz in g)
            hi_ = max(a + sz / 2 for a, sz in g)
            fl = min(fronts, key=lambda L: abs(L - (hi_ - lo_)))
            err = abs(fl - (hi_ - lo_))
            if err <= 0.25 and (best is None or err < best[0]):
                best = (err, lo_, hi_, fl, len(g))
        where = ', '.join(sorted({p['facade'] for p in ps}))
        if not best:
            notes.append(f"canopy on the {side} side seen in {where} ({med['depth']:.2f} m deep at {lvl:+.2f}): "
                         f"no plan posts/hangers matching a front width in the {side} facade - left out")
            continue
        _, lo_, hi_, fl, n = best
        d = med['depth']
        if horiz:
            pts = [(wall, lo_), (wall + sign * d, lo_), (wall + sign * d, hi_), (wall, hi_)]
        else:
            pts = [(lo_, wall), (lo_, wall + sign * d), (hi_, wall + sign * d), (hi_, wall)]
        poly = Polygon(pts)
        if not poly.exterior.is_ccw:
            poly = Polygon(pts[::-1])
        thick = statistics.mean([med['wall_top'] - med['wall_bot'], med['out_top'] - med['out_bot']])
        out.append(element(f"{storey['id']}.canopy{side}", storey['id'], 'canopy', MAT['canopy'], poly, lvl, lvl + thick,
                           f"side profile in {where}: {med['wall_bot']:+.2f}..{med['wall_top']:+.2f} at the wall, "
                           f"{med['out_bot']:+.2f}..{med['out_top']:+.2f} at the edge (built flat at the mean)",
                           f"{d:.2f} m deep ({where}); {hi_ - lo_:.2f} m wide from {n} plan posts/hangers, front "
                           f"{fl:.2f} m in the {side} facade"))
        notes.append(f"canopy on the {side} side: {hi_ - lo_:.2f} x {d:.2f} m at {lvl:+.2f}..{lvl + thick:+.2f} "
                     f"(drawn sloping {med['wall_top'] - med['out_top']:+.2f} m to its edge; built flat)")
    return out


def opening_front(rect, reach):
    """The strip in front of / behind an opening: its rectangle pushed `reach` m out on both wall faces."""
    pts = list(rect.minimum_rotated_rectangle.exterior.coords)[:4]
    e = [((pts[(i + 1) % 4][0] - pts[i][0]), (pts[(i + 1) % 4][1] - pts[i][1])) for i in range(4)]
    i = min(range(4), key=lambda k: e[k][0] ** 2 + e[k][1] ** 2)          # a short edge = across the wall
    L = (e[i][0] ** 2 + e[i][1] ** 2) ** 0.5 or 1
    dx, dy = e[i][0] / L * reach, e[i][1] / L * reach
    a, b_, c, d = pts[i], pts[(i + 1) % 4], pts[(i + 2) % 4], pts[(i + 3) % 4]
    return Polygon([(a[0] - dx, a[1] - dy), (b_[0] + dx, b_[1] + dy), (c[0] + dx, c[1] + dy), (d[0] - dx, d[1] - dy)])


def cladding(cl, els, order, openings, notes):
    """Ventilated facade / cladding layer of thickness t on the outside of every floor at or above ground
    (base >= -0.10), floor to top of its walls; cut in front of openings (kept below the sill and above the head)."""
    t = cl['thickness_m']
    out = []
    ops = collections.defaultdict(list)
    for o in openings:
        piece = next((e for e in els if e['id'].startswith(o['id'] + '.') and e['kind'].startswith('infill')), None)
        if piece:
            ops[o['view']].append((o, Polygon(piece['outline']).buffer(0)))
    for v in order:
        if v['base'] < -0.10:
            continue
        fp = footprint(els, v['id'], close=1.5)
        if fp.is_empty:
            continue
        ring = fp.buffer(t, join_style='mitre').difference(fp)
        fronts = []
        for o, rect in ops[v['id']]:
            f = opening_front(rect, t + 0.2).intersection(ring)
            if f.area > 0.005:
                fronts.append((o, f))
        full = ring.difference(unary_union([f for _, f in fronts]).buffer(0.001)) if fronts else ring
        src_b = f"{cl['source']}; on the outside of {v['id']}"
        for i, p in enumerate(polys(full, 0.01)):
            out.append(element(f"{v['id']}.clad{i + 1}", v['id'], 'cladding', MAT['cladding'], p, v['base'], v['top'],
                               src_b, f"floor {v['base']:+.2f} to the top of the walls {v['top']:+.2f}"))
        n_op = 0
        for o, f in fronts:
            for j, p in enumerate(polys(f, 0.005)):
                if o.get('sill', 0) > 0.01:
                    out.append(element(f"{v['id']}.clad.{o['id']}.below{j + 1}", v['id'], 'cladding', MAT['cladding'], p,
                                       v['base'], v['base'] + o['sill'], src_b, f"under opening {o['id']} (sill {o['sill']:.2f})"))
                if v['base'] + o['head'] < v['top'] - 0.01:
                    out.append(element(f"{v['id']}.clad.{o['id']}.above{j + 1}", v['id'], 'cladding', MAT['cladding'], p,
                                       v['base'] + o['head'], v['top'], src_b, f"over opening {o['id']} (head {o['head']:.2f})"))
            n_op += 1
        notes.append(f"cladding on {v['id']}: {t:.2f} m outside the walls, {ring.area / t:.0f} m of facade, "
                     f"cut at {n_op} openings")
    return out


def main(project):
    pdir = os.path.join(ROOT, 'data', project)
    J = lambda n: json.load(open(os.path.join(pdir, n), encoding='utf-8'))
    b, ar, lm = J('build.json'), J('areas.json'), J('layermap.json')
    secs = J('sections.json')['views'] if os.path.exists(os.path.join(pdir, 'sections.json')) else []
    u = ar['units_to_m']
    els = [e for e in b['elements'] if not e['kind'].startswith('object:facade')]
    views = {v['id']: v for v in b['views']}
    order = sorted(views.values(), key=lambda v: v['base'])
    out, notes = [], []

    # slab thickness, as used for the floor slabs
    t = next((round(e['top'] - e['base'], 4) for e in els if e['kind'] == 'slab'), None)

    # 1. lower roofs
    if t:
        for lo, up in zip(order, order[1:]):
            rest = footprint(els, lo['id']).difference(footprint(els, up['id']).buffer(0.02, join_style='mitre'))
            rest = rest.buffer(-0.6, join_style='mitre').buffer(0.6, join_style='mitre')   # narrower than 1.2 m: outline noise, not a roof
            for i, p in enumerate(polys(rest, 2.0)):
                out.append(element(f"{up['id']}.roof{i + 1}", up['id'], 'roof', MAT['roof'], p, up['base'] - t, up['base'],
                                   f'slab thickness {t} m (as the floor slabs)',
                                   f"part of {lo['id']} not covered by {up['id']}; top = {up['id']} floor {up['base']:+.2f}"))
                notes.append(f"roof over the lower part of {lo['id']}: {p.area:.1f} m2 at {up['base']:+.2f}")

    # 2. eaves overhang from the roof plan
    roles = {k: v['role'] for k, v in lm['layers'].items()}
    gpath = os.path.join(pdir, 'geometry_opening_section_view.tsv')
    ents = [e for e in geom.load(gpath) if roles.get(e['layer']) == 'section_view'] if os.path.exists(gpath) else []
    top = order[-1]
    roof_views = [v for v in ar['views'] if v['kind'] == 'plan' and v['id'] not in views
                  and any(ROOF_WORDS.search(t_['text']) for t_ in v['titles'][:1])]
    band = eave_band(secs, ents, u, top['base']) if ents else None
    if not roof_views:
        notes.append('eaves: no roof plan found (a plan titled roof / покрив) - left out')
    elif not band or band[1] is None:
        notes.append('eaves: no eave band found in the facades - left out')
    else:
        rv = roof_views[0]
        x0, y0, x1, y1 = rv['bbox_m']
        segs = [LineString([(ax, ay), (bx, by)]) for ax, ay, bx, by in lines_m(ents, u)
                if x0 - 1 <= min(ax, bx) and max(ax, bx) <= x1 + 1 and y0 - 1 <= min(ay, by) and max(ay, by) <= y1 + 1
                and (ax, ay) != (bx, by)]
        blob = unary_union([s.buffer(0.03) for s in segs]) if segs else Polygon()
        cand = polys(blob, 4.0)
        roof = Polygon(max(cand, key=lambda p: p.area).exterior).buffer(-0.03, join_style='mitre') if cand else None
        # placement: the top storey's offset + k sheet steps (the plans are laid out at a fixed step)
        fp_top = footprint(els, top['id'])
        moved = [(v['dx'], v['dy']) for v in views.values() if v.get('moved') and not v.get('check') and (v['dx'] or v['dy'])]
        step = min(moved, key=lambda d: d[0] ** 2 + d[1] ** 2) if moved else None
        best = None
        if roof is not None and step and not fp_top.is_empty:
            for k in range(-12, 13):
                dx, dy = top['dx'] + k * step[0], top['dy'] + k * step[1]
                r = translate(roof, dx, dy)
                score = r.intersection(fp_top).area / fp_top.area
                d = r.centroid.distance(fp_top.centroid)
                if best is None or (round(score, 2), -d) > (round(best[0], 2), -best[1]):
                    best = (score, d, dx, dy, k)
        if not best or best[0] < 0.9:
            notes.append(f"eaves: roof plan {rv['id']} could not be placed over {top['id']} - left out")
        else:
            lo_, hi_, where, widths = band
            storey = next((v for v in reversed(order) if v['base'] <= lo_), top)
            # the facades show the real eave edge: when the roof plan outline is consistently wider (gutter line,
            # fascia), inset it to the facade widths
            bx0, by0, bx1, by1 = roof.bounds
            diffs = [min((bx1 - bx0) - w, (by1 - by0) - w, key=abs) for w in widths]
            inset = 0.0
            if diffs and max(diffs) - min(diffs) <= 0.02 and 0.01 < statistics.median(diffs) <= 0.4:
                inset = statistics.median(diffs) / 2
                roof = roof.buffer(-inset, join_style='mitre')
            notes.append(f"eaves: roof plan outline vs facade eave lines: {', '.join(f'{d:+.2f}' for d in diffs)} m"
                         + (f" -> inset {inset:.2f} m per side to match the facades" if inset else
                            ' (kept as drawn in the roof plan)'))
            ring = translate(roof, best[2], best[3]).difference(footprint(els, storey['id']))
            ring = ring.buffer(-0.02, join_style='mitre').buffer(0.02, join_style='mitre')
            for i, p in enumerate(polys(ring, 0.5)):
                out.append(element(f"{storey['id']}.eaves{i + 1}", storey['id'], 'eaves', MAT['eaves'], p, lo_, hi_,
                                   f"eave band {lo_:+.2f}..{hi_:+.2f} measured in the facades {', '.join(where)} (automatic)",
                                   f"roof outline from roof plan {rv['id']} ({rv['titles'][0]['text'][:30]}), placed "
                                   f"{best[4]:+d} sheet steps from {top['id']}, {best[0]:.0%} of the top floor inside it; "
                                   f"only the part outside the walls of {storey['id']}"))
            notes.append(f"eaves: {sum(1 for e in out if 'eaves' in e['kind'])} ring(s) at {lo_:+.2f}..{hi_:+.2f} "
                         f"from roof plan {rv['id']}; the sloping roof is not built yet")

    # 3. canopies: side profile from one facade, width/position from plan posts, checked against the front facade
    fpath = os.path.join(pdir, 'geometry_facade.tsv')
    extra = geom.load(fpath) if os.path.exists(fpath) else []
    out += canopies(secs, ents + extra, u, ar['views'], views, els, order, notes)

    # 4. cladding (ventilated facade): only where the user said so - the plans and facades don't mark it
    bans_p = os.path.join(pdir, 'building_answers.json')
    cl = (json.load(open(bans_p, encoding='utf-8')) if os.path.exists(bans_p) else {}).get('cladding')
    opath = os.path.join(pdir, 'openings.json')
    if cl and cl.get('sides') == 'all':
        ops = json.load(open(opath, encoding='utf-8'))['openings'] if os.path.exists(opath) else []
        out += cladding(cl, els, order, ops, notes)

    b['elements'] = els + out
    b['counts']['facade'] = len(out)
    b['counts']['elements'] = len(b['elements'])
    b['facade_notes'] = notes
    json.dump(b, open(os.path.join(pdir, 'build.json'), 'w', encoding='utf-8'), ensure_ascii=False)
    json.dump({'elements': [e['id'] for e in out], 'notes': notes},
              open(os.path.join(pdir, 'facade.json'), 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
    print(f'facade elements {len(out)}')
    for n in notes:
        print('  ' + n)




def candidate_layers(project):
    """Layers the runner dumps to geometry_facade.tsv (canopy / steel names, any role but object and opening)."""
    lm = json.load(open(os.path.join(ROOT, 'data', project, 'layermap.json'), encoding='utf-8'))
    return [k for k, v in lm['layers'].items() if CANOPY_LAYERS.search(k) and v['role'] not in ('object', 'opening')]


if __name__ == '__main__':
    if len(sys.argv) > 2 and sys.argv[2] == '--candidate-layers':
        print('|'.join(candidate_layers(sys.argv[1])))
    else:
        main(sys.argv[1])
