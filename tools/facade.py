"""Facade elements (NIN-15, building profile): adds them to data/<project>/build.json after build_data.py.

1. Lower roofs: where a floor is bigger than the floor above it, the uncovered part gets a flat roof slab at the
   upper floor's level, as thick as the floor slabs (measured or confirmed).
2. Eaves overhang: the roof outline comes from the roof plan (a plan view titled roof / покрив / Dach ...,
   its elevation linework); it is placed over the building by the same sheet step as the floor plans. The eave band
   (bottom / top) is measured in the facades: the long horizontal line pair just above the top storey's floor.
   Only the ring outside the top storey's walls is built.
   Sloping roof (NIN-16): pitch, edge and ridge levels from the roof lines in the facades; a uniform-pitch roof shell
   over the eave outline (flat at the ridge); top-floor elements are cut to end under it. No roof plan: flat roof
   slab at the level mark just under the top of the walls (parapet above).
3. Canopies: a thin shape sticking out from a wall edge in a facade gives depth and levels (side view); plan
   posts / hangers along that wall give width and position, accepted only when the width matches a line in the
   facade of that side (front view). Facade sides come from the titles (север / north / ...), plan north = +y.
Nothing is asked: what cannot be measured is left out and reported (facade.json 'notes').

Usage: python tools/facade.py <project>   (re-runnable: replaces its own elements in build.json)
"""
import collections
import json
import math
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
       'canopy': ['DWG canopy', [170, 200, 215], None], 'cladding': ['DWG cladding', [120, 125, 130], None],
       'gutter': ['DWG gutter', [95, 95, 100], None], 'sill': ['DWG window sill', [70, 72, 78], None],
       'insulation': ['DWG insulation', [225, 205, 120], None]}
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


COMPASS8 = [('NW', r'северо-?запад|severozapad|north-?west|nord-?west|nordovest|noroeste|nord-?ouest'),
            ('NE', r'северо-?изток|severoiztok|north-?east|nord-?ost|nordest|noreste|nord-?est'),
            ('SW', r'юго-?запад|jugozapad|south-?west|süd-?west|sud-?ovest|suroeste|sud-?ouest'),
            ('SE', r'юго-?изток|jugoiztok|south-?east|süd-?ost|sud-?est|sureste')] + COMPASS
ANGLE = {'N': 0, 'NE': 45, 'E': 90, 'SE': 135, 'S': 180, 'SW': 225, 'W': 270, 'NW': 315}
PLAN_UP = 'N'      # the compass direction at the top of the plan sheets (building_answers.json 'plan_up'; default N)


def compass(title):
    return next((k for k, rx in COMPASS8 if re.search(rx, title, re.I)), None)


def orient(title):
    """The plan side (N = top of the sheet, E = right, S, W) a facade titled e.g. 'Фасада Северозапад' shows, with the
    plans' own north (PLAN_UP) taken into account. None when the facade is not along a plan side."""
    c = compass(title)
    if not c:
        return None
    a = (ANGLE[c] - ANGLE[PLAN_UP]) % 360
    if min(a % 90, 90 - a % 90) > 10:
        return None
    return ['N', 'E', 'S', 'W'][round(a / 90) % 4]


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


def cladding(cl, els, order, openings, notes, buildup=None):
    """Ventilated facade / cladding on the outside of every floor at or above ground (base >= -0.10), floor to top of
    its walls; cut in front of openings (kept below the sill and above the head). With a build-up measured in the
    detail: insulation from the wall face, an empty air gap, then the panel; else one layer of cl['thickness_m']."""
    if buildup:
        layers = [('insulation', 0.0, buildup['insulation'], MAT['insulation']),
                  ('panel', buildup['insulation'] + buildup['air'], buildup['total'], MAT['cladding'])]
        t = buildup['total']
        src = f"{buildup['source']}: insulation {buildup['insulation']:.3f}, air {buildup['air']:.3f}, panel "               f"{buildup['panel']:.3f} m; sides: {cl['source'].split(';')[-1].strip()}"
    else:
        t = cl['thickness_m']
        layers = [('', 0.0, t, MAT['cladding'])]
        src = cl['source']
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
        n_op = set()
        for lname, d0, d1, mat in layers:
            inner = fp.buffer(d0, join_style='mitre') if d0 else fp
            ring = fp.buffer(d1, join_style='mitre').difference(inner)
            tag = f'.{lname}' if lname else ''
            fronts = []
            for o, rect in ops[v['id']]:
                f = opening_front(rect, t + 0.2).intersection(ring)
                if f.area > 0.0005:
                    fronts.append((o, f))
                    n_op.add(o['id'])
            full = ring.difference(unary_union([f for _, f in fronts]).buffer(0.001)) if fronts else ring
            src_b = f"{src}; on the outside of {v['id']}"
            for i, p in enumerate(polys(full, 0.001)):
                out.append(element(f"{v['id']}.clad{tag}{i + 1}", v['id'], 'cladding', mat, p, v['base'], v['top'],
                                   src_b, f"floor {v['base']:+.2f} to the top of the walls {v['top']:+.2f}"))
            for o, f in fronts:
                for j, p in enumerate(polys(f, 0.0005)):
                    if o.get('sill', 0) > 0.01:
                        out.append(element(f"{v['id']}.clad{tag}.{o['id']}.below{j + 1}", v['id'], 'cladding', mat, p,
                                           v['base'], v['base'] + o['sill'], src_b, f"under opening {o['id']} (sill {o['sill']:.2f})"))
                    if v['base'] + o['head'] < v['top'] - 0.01:
                        out.append(element(f"{v['id']}.clad{tag}.{o['id']}.above{j + 1}", v['id'], 'cladding', mat, p,
                                           v['base'] + o['head'], v['top'], src_b, f"over opening {o['id']} (head {o['head']:.2f})"))
        notes.append(f"cladding on {v['id']}: {t:.2f} m outside the walls"
                     + (f" (insulation {layers[0][2]:.3f} + air {buildup['air']:.3f} + panel {buildup['panel']:.3f} m, "
                        f"from the detail)" if buildup else '') + f", cut at {len(n_op)} openings")
    return out


def roof_slope(secs, ents, u, eave_top):
    """Sloping roof in the facades: straight lines rising from the eave (lower end <= 0.3 m above the eave band top)
    over at least 2 m. Returns (edge level, ridge level, rise per metre, facades) as medians, or None."""
    found = []
    for s in secs:
        if not FACADE_WORDS.search(s['title']) or 'drawing_bbox_m' not in s:
            continue
        x0, y0, x1, y1 = s['drawing_bbox_m']
        lv = lambda y: (y - s['zero_y_m']) / s['scale']
        for ax, ay, bx, by in lines_m(ents, u):
            if not (x0 - 0.5 <= min(ax, bx) and max(ax, bx) <= x1 + 0.5):
                continue
            (lx, ly), (hx, hy) = sorted([(ax, lv(ay)), (bx, lv(by))], key=lambda p: p[1])
            run, rise = abs(hx - lx) * s['scale'], hy - ly
            if run >= 2.0 and 0.3 <= rise and eave_top - 0.05 <= ly <= eave_top + 0.3:
                found.append((round(ly, 2), round(hy, 2), rise / run, s['id']))
    if not found:
        return None
    ridge = collections.Counter(f[1] for f in found).most_common(1)[0][0]
    main_ = [f for f in found if abs(f[1] - ridge) < 0.02]
    return (statistics.median(f[0] for f in main_), ridge, statistics.median(f[2] for f in main_),
            sorted({f[3] for f in main_}))


def roof_height(poly, k, edge, ridge, band=0.25):
    """Uniform-pitch roof over `poly`: edge level on the outline, rising k per metre inwards, flat at the ridge.
    Distance inwards is measured like a roof grows: mitred inward offsets of the outline (sharp valleys at inner
    corners, hips at outer corners), interpolated inside each 0.25 m band."""
    from shapely.geometry import Point
    from shapely.prepared import prep
    tmax = (ridge - edge) / k
    levels, offs = [], []
    t_ = 0.0
    while t_ <= tmax + band:
        o = poly.buffer(-t_, join_style='mitre') if t_ else poly
        if o.is_empty:
            break
        levels.append(t_); offs.append((prep(o), o.boundary))
        t_ += band
    def z(x, y):
        pt = Point(x, y)
        lo, hi = 0, len(levels) - 1          # largest offset level that still contains the point
        while lo < hi:
            mid = (lo + hi + 1) // 2
            if offs[mid][0].covers(pt):
                lo = mid
            else:
                hi = mid - 1
        d = levels[lo] + offs[lo][1].distance(pt)
        return min(edge + k * d, ridge)
    return z


def roof_faces(poly, z, thick, step=0.5, depth=2):
    """Faces of a roof shell (all triangles, so SketchUp never has to split a face itself): the top surface sampled on
    a grid of cells clipped to the outline. A cell that lies in one roof plane joins that plane; a cell across a
    hip / valley / ridge is split in four, down to `depth` times (0.5 m -> 12.5 cm), then triangulated. Each plane is
    merged and triangulated (constrained Delaunay). The same surface `thick` lower underneath, and the edge band."""
    import shapely
    from shapely.geometry import box
    x0, y0, x1, y1 = poly.bounds
    planes, loose, zs = collections.defaultdict(list), [], []

    def plane_of(top):
        (ax, ay, az), (bx, by, bz), (cx, cy, cz) = top[0], top[1], top[2]
        det = (bx - ax) * (cy - ay) - (cx - ax) * (by - ay)
        if abs(det) < 1e-12:
            return None
        a_ = ((bz - az) * (cy - ay) - (cz - az) * (by - ay)) / det
        b_ = ((bx - ax) * (cz - az) - (cx - ax) * (bz - az)) / det
        c_ = az - a_ * ax - b_ * ay
        return (a_, b_, c_) if all(abs(a_ * x + b_ * y + c_ - h) < 0.002 for x, y, h in top) else None

    def cell(bx0, by0, size, d):
        c = box(bx0, by0, bx0 + size, by0 + size).intersection(poly)
        for p in polys(c, 1e-8):
            pts = list(p.exterior.coords)[:-1]
            top = [(x, y, z(x, y)) for x, y in pts]
            zs.extend(h for _, _, h in top)
            pl = plane_of(top)
            if pl is None and d < depth:
                h = size / 2
                for ox, oy in ((0, 0), (h, 0), (0, h), (h, h)):
                    sub = box(bx0 + ox, by0 + oy, bx0 + ox + h, by0 + oy + h).intersection(p)
                    if not sub.is_empty:
                        cell(bx0 + ox, by0 + oy, h, d + 1)
                return
            if pl is None:
                pl = plane_of(top[:3]) or (0.0, 0.0, top[0][2])
                loose.append(top)
                continue
            # key in local coordinates (around the roof's corner): far from the origin a tiny slope difference
            # would otherwise move the plane by metres
            c_loc = pl[2] + pl[0] * x0 + pl[1] * y0
            planes[(round(pl[0], 3), round(pl[1], 3), round(c_loc / 0.01))].append((p, pl))

    nx, ny = int((x1 - x0) / step) + 1, int((y1 - y0) / step) + 1
    for i in range(nx):
        for j in range(ny):
            cell(x0 + i * step, y0 + j * step, step, 0)
    faces = []

    def add(tri):
        faces.append([(round(x, 4), round(y, 4), round(h, 4)) for x, y, h in tri])
        faces.append([(round(x, 4), round(y, 4), round(h - thick, 4)) for x, y, h in reversed(tri)])

    for cells in planes.values():
        a_, b_, c_ = cells[0][1]
        merged = unary_union([c for c, _ in cells]).buffer(0).simplify(0.03)
        for t in shapely.get_parts(shapely.constrained_delaunay_triangles(merged)):
            cs = list(t.exterior.coords)[:-1]
            add([(x, y, a_ * x + b_ * y + c_) for x, y in cs])
    for top in loose:
        for i in range(1, len(top) - 1):
            add([top[0], top[i], top[i + 1]])
    ring = list(poly.exterior.coords)
    for (ax, ay), (bx, by) in zip(ring, ring[1:]):
        za, zb = z(ax, ay), z(bx, by)
        faces.append([(ax, ay, round(za - thick, 4)), (bx, by, round(zb - thick, 4)), (bx, by, round(zb, 4)),
                      (ax, ay, round(za, 4))])
    return faces, min(zs) - thick, max(zs)


def sloping_roof(roof, secs, ents, u, band, els, order, rv, notes, shift=(0.0, 0.0)):
    """Roof shell over the placed roof outline; top-floor elements are cut to end under it."""
    sl = roof_slope(secs, ents, u, band[1])
    if not sl:
        notes.append('roof: no sloping roof lines found in the facades - left out')
        return []
    edge, ridge, k, where = sl
    thick = 0.25
    z = roof_height(roof, k, edge, ridge)
    out = []
    storey = next((v for v in reversed(order) if v['base'] <= band[0]), order[-1])
    for i, p in enumerate(polys(roof, 1.0)):
        faces, zmin, zmax = roof_faces(p, z, thick)
        e = element(f"{storey['id']}.roof_slope{i + 1}", storey['id'], 'roof_slope', MAT['roof'], p, zmin, zmax,
                    f"roof edge {edge:+.2f} on the eave line, {thick:.2f} m roof build-up (assumed)",
                    f"pitch {k:.3f} ({math.degrees(math.atan(k)):.1f} deg), flat at the ridge {ridge:+.2f}: measured in "
                    f"the facades {', '.join(where)}; outline from roof plan {rv['id']}")
        e['faces'] = faces
        out.append(e)
    # chimneys: small closed shapes in the roof plan, from under the roof up to the chimney top in the facades
    tops = collections.Counter()
    for s_ in secs:
        if not FACADE_WORDS.search(s_['title']) or 'drawing_bbox_m' not in s_:
            continue
        fx0, fy0, fx1, fy1 = s_['drawing_bbox_m']
        for ax, ay, bx, by in lines_m(ents, u):
            if abs(ax - bx) < 0.003 and fx0 - 0.5 <= ax <= fx1 + 0.5:
                hi_lv = (max(ay, by) - s_['zero_y_m']) / s_['scale']
                if ridge + 0.1 < hi_lv < ridge + 3.0:
                    tops[round(hi_lv, 2)] += 1
    if tops:
        ctop = tops.most_common(1)[0][0]
        x0, y0, x1, y1 = rv['bbox_m']
        n = 0
        rings_rp = [Polygon(q).buffer(0) for _, q in closed_rings(ents, u)
                    if all(x0 - 1 <= x <= x1 + 1 and y0 - 1 <= y <= y1 + 1 for x, y in q)]
        for c in rings_rp:
            if not (0.15 <= c.area <= 4.0):
                continue
            # a chimney has its flues drawn inside (smaller closed shapes); an empty rectangle is a roof window
            if not any(o is not c and o.area < 0.6 * c.area and c.buffer(0.01).contains(o) for o in rings_rp):
                continue
            c = translate(c, *shift)
            if not roof.contains(c.centroid) or any(c.equals_exact(o2, 0.02) for o2 in [Polygon(e['outline']) for e in out if 'chimney' in e['kind']]):
                continue
            if c.area / c.minimum_rotated_rectangle.area < 0.9:      # chimneys are rectangles
                continue
            base_c = min(z(x, y) for x, y in c.exterior.coords) - thick
            if ctop <= base_c:
                continue
            n += 1
            out.append(element(f"{storey['id']}.chimney{n}", storey['id'], 'chimney', MAT['eaves'], Polygon(c.exterior),
                               base_c, ctop, f'from under the roof ({base_c:+.2f})',
                               f"chimney top {ctop:+.2f} measured in the facades ({tops[ctop]} lines); outline from roof plan {rv['id']}"))
        if n:
            notes.append(f'chimneys: {n} from roof plan {rv["id"]}, top {ctop:+.2f} from the facades')
    # elements of the floors under the roof end below its underside (lowest point over their outline)
    cut = 0
    for e in els:
        if e['kind'] == 'slab' or e['view'] != storey['id']:
            continue
        under = min(z(x, y) for x, y in e['outline']) - thick
        if under <= e['base'] + 0.02:
            e['drop'] = True                       # lies above the roof surface: not built
            continue
        if e['top'] > under + 0.005:
            e.setdefault('top_drawn', e['top'])
            e['top'] = round(max(under, e['base'] + 0.05), 4)
            e['height_source'] += f"; cut to {e['top']:+.2f} under the sloping roof"
            cut += 1
    notes.append(f"sloping roof: edge {edge:+.2f}, pitch {math.degrees(math.atan(k)):.1f} deg, ridge {ridge:+.2f} "
                 f"(facades {', '.join(where)}); {cut} elements of {storey['id']} cut to end under it")
    return out


def flat_roof(secs, els, order, t, notes):
    """No roof plan: flat roof slab on the top floor, its top at the highest level mark in the sections that lies
    0.05..0.8 m under the top of the walls (sections before facades); the walls above it stay as parapets."""
    top = order[-1]
    marks = []
    for s in secs:
        sec_first = 0 if re.search(r'разрез|section|schnitt|sezione|corte|coupe', s['title'], re.I) else 1
        for lv in s.get('levels', []):
            if top['top'] - 0.8 <= lv <= top['top'] - 0.05:
                marks.append((sec_first, -lv, s['id']))
    if not marks or not t:
        notes.append('flat roof: no roof level mark under the top of the walls - left out')
        return []
    _, neg, sid = min(marks)
    lvl = -neg
    fp = footprint(els, top['id'])
    out = [element(f"{top['id']}.roof_flat{i + 1}", top['id'], 'roof', MAT['roof'], p, lvl - t, lvl,
                   f'slab thickness {t} m (as the floor slabs)', f"roof level {lvl:+.2f} from {sid}; walls above it = parapet")
           for i, p in enumerate(polys(fp, 2.0))]
    notes.append(f"flat roof on {top['id']} at {lvl:+.2f} (level mark in {sid}), parapet to {top['top']:+.2f}")
    return out


GUTTER_LAYERS = re.compile(r'улу[кц]|uluk|gutter|rinne|grondai|canal[oó]n|goutti|водосточ|fallrohr|downpipe|drain', re.I)


def facade_to_plan(o, roof, fx, fmin):
    """Plan coordinate along the wall of facade side `o` for facade x `fx`; the facade's eave line starts at `fmin`
    and the roof outline (`roof`) is the same eave line in plan. Viewer outside, plan north = +y."""
    rx0, ry0, rx1, ry1 = roof.bounds
    d = fx - fmin
    return {'N': rx1 - d, 'S': rx0 + d, 'E': ry0 + d, 'W': ry1 - d}[o]


def gutters_downpipes(secs, ents, u, roof, band, els, order, notes):
    """Gutter along the eave and downpipes, from the gutter layer in the facades (plans rarely show them).
    Gutter: the long horizontal gutter-layer line pair at the eave (levels), as wide as it runs past the eave line.
    Downpipes: vertical gutter-layer line pairs (0.06-0.2 m apart = diameter) reaching up to the eave; placed along
    the wall by mapping facade x through the eave line, against the outer wall face of the top full floor."""
    gents = [e for e in ents if GUTTER_LAYERS.search(e['layer'])]
    if not gents:
        return []
    out, lo_e = [], band[0]
    gut_levels, gut_over, pipes = [], [], []
    for s in secs:
        o = orient(s['title'])
        if not o or not FACADE_WORDS.search(s['title']) or 'drawing_bbox_m' not in s:
            continue
        x0, y0, x1, y1 = s['drawing_bbox_m']
        lv = lambda y: (y - s['zero_y_m']) / s['scale']
        inside = lambda x: x0 - 0.5 <= x <= x1 + 0.5
        # this facade's eave line (any layer) gives the facade -> plan mapping
        eave_x = [x for ax, ay, bx, by in lines_m(ents, u) if abs(ay - by) < 0.003 and inside(ax) and inside(bx)
                  and abs(lv(ay) - lo_e) < 0.006 and abs(bx - ax) > 1 for x in (ax, bx)]
        if not eave_x:
            continue
        fmin, fmax = min(eave_x), max(eave_x)
        hs, vs = collections.Counter(), collections.defaultdict(list)
        for ax, ay, bx, by in lines_m(gents, u):
            if not (inside(ax) and inside(bx) and y0 - 4 <= min(ay, by) <= y1 + 0.5):
                continue
            if abs(ay - by) < 0.003 and abs(bx - ax) >= 0.9 * (fmax - fmin):
                hs[round(lv(ay), 3)] = max(hs[round(lv(ay), 3)], abs(bx - ax))
                gut_over.append(((max(ax, bx) - min(ax, bx)) - (fmax - fmin)) / 2)
            elif abs(ax - bx) < 0.003 and abs(ay - by) > 0.5:
                vs[round(ax, 3)].append((lv(min(ay, by)), lv(max(ay, by))))
        near = sorted(lv_ for lv_ in hs if abs(lv_ - lo_e) <= 0.4)
        if len(near) >= 2:
            gut_levels.append((near[0], near[-1]))
        xs = sorted(vs)
        used = set()
        for i, xa in enumerate(xs):
            for xb in xs[i + 1:]:
                if xb - xa > 0.2:
                    break
                if xb - xa < 0.06 or xa in used or xb in used:
                    continue
                spans = vs[xa] + vs[xb]
                bot, top = min(a for a, _ in spans), max(b for _, b in spans)
                if top < lo_e - 0.5:                     # does not reach the eave: not a downpipe
                    continue
                used |= {xa, xb}
                pipes.append({'o': o, 'along': facade_to_plan(o, roof, (xa + xb) / 2, fmin), 'd': xb - xa,
                              'bot': bot, 'top': top, 'facade': s['id']})
    if gut_levels:
        g0 = statistics.median(a for a, _ in gut_levels)
        g1 = statistics.median(b for _, b in gut_levels)
        overs = [g for g in gut_over if 0.02 <= g <= 0.3]          # lines just as long as the eave line say nothing
        w = statistics.median(overs) if overs else 0.10
        ring = roof.buffer(w, join_style='mitre').difference(roof)
        storey = next((v for v in reversed(order) if v['base'] <= g0), order[-1])
        for i, p in enumerate(polys(ring, 0.05)):
            out.append(element(f"{storey['id']}.gutter{i + 1}", storey['id'], 'gutter', MAT['gutter'], p, g0, g1,
                               f'gutter {g0:+.2f}..{g1:+.2f} from the gutter lines in {len(gut_levels)} facades',
                               f'{w:.2f} m outside the eave line (the gutter runs that far past it in the facades)'))
        notes.append(f'gutter along the eaves at {g0:+.2f}..{g1:+.2f}, {w:.2f} m wide')
    # downpipes: same plan position seen in two copies of a facade -> one pipe
    from shapely.geometry import LineString, Point
    top_full = next((v for v in reversed(order) if v['top'] <= lo_e + 0.05), order[-1])
    fp = footprint(els, top_full['id'])
    seen, n = [], 0
    for p in sorted(pipes, key=lambda p: (p['o'], p['along'])):
        if any(q['o'] == p['o'] and abs(q['along'] - p['along']) < 0.05 for q in seen):
            continue
        seen.append(p)
        bx0, by0, bx1, by1 = fp.bounds
        if p['o'] in ('N', 'S'):
            ln = LineString([(p['along'], by0 - 5), (p['along'], by1 + 5)])
        else:
            ln = LineString([(bx0 - 5, p['along']), (bx1 + 5, p['along'])])
        hit = fp.intersection(ln)
        if hit.is_empty:
            continue
        cs = [c for g in getattr(hit, 'geoms', [hit]) for c in g.coords]
        r = p['d'] / 2
        face = {'N': max(c[1] for c in cs), 'S': min(c[1] for c in cs), 'E': max(c[0] for c in cs),
                'W': min(c[0] for c in cs)}[p['o']]
        off = {'N': 1, 'E': 1, 'S': -1, 'W': -1}[p['o']] * (r + 0.03)
        cx, cy = (p['along'], face + off) if p['o'] in ('N', 'S') else (face + off, p['along'])
        n += 1
        circ = Point(cx, cy).buffer(r, quad_segs=3)
        out.append(element(f"{top_full['id']}.downpipe{n}", top_full['id'], 'downpipe', MAT['gutter'], circ,
                           p['bot'], p['top'], f"from {p['bot']:+.2f} (facade {p['facade']})",
                           f"diameter {p['d']:.2f} m and top {p['top']:+.2f} from the facade {p['facade']}; along the "
                           f"{p['o']} wall at the facade position mapped through the eave line"))
    if n:
        notes.append(f'downpipes: {n} from the facades (diameter {statistics.median(p["d"] for p in seen):.2f} m)')
    return out


SILL = {'over': 0.04, 'thick': 0.03}     # typical outer sill board (assumed): past the outer face, thickness


def _halfplane(p0, n, far=50.0):
    """Big square on the side of the line through p0 (perpendicular to n) that n points to."""
    t = (-n[1], n[0])
    return Polygon([(p0[0] + t[0] * far, p0[1] + t[1] * far), (p0[0] - t[0] * far, p0[1] - t[1] * far),
                    (p0[0] - t[0] * far + n[0] * far, p0[1] - t[1] * far + n[1] * far),
                    (p0[0] + t[0] * far + n[0] * far, p0[1] + t[1] * far + n[1] * far)])


def sill_boards(els, order, openings, clad_t, notes, clad_out=()):
    """Outer window sill board under every window with a sill: from the outer face of the window frame to
    SILL['over'] past the outer wall face (past the cladding when there is one), its top right under the frame.
    Under the board, outside the frame, the wall piece under the window and the cladding pieces under it are lowered
    by the board thickness, so the board sits on them instead of inside them."""
    from shapely.geometry import Point
    out = []
    fps = {v['id']: footprint(els, v['id'], close=1.5) for v in order}
    base_of = {v['id']: v['base'] for v in order}
    by_id = {e['id']: e for e in els}
    th = SILL['thick']
    for o in openings:
        if o.get('kind') != 'window' or o.get('sill', 0) <= 0.05 or o['view'] not in fps:
            continue
        piece = by_id.get(o['id'] + '.sill')
        frame = by_id.get(o['id'] + '.bottom')
        if not piece or not frame:
            continue
        rect = Polygon(piece['outline']).minimum_rotated_rectangle
        pts = list(rect.exterior.coords)[:4]
        edges = [(pts[i], pts[(i + 1) % 4]) for i in range(4)]
        (a, b), (c, d) = sorted(edges, key=lambda e: -((e[1][0] - e[0][0]) ** 2 + (e[1][1] - e[0][1]) ** 2))[:2]
        mid = lambda p, q: ((p[0] + q[0]) / 2, (p[1] + q[1]) / 2)
        m1, m2 = mid(a, b), mid(c, d)
        L = ((m2[0] - m1[0]) ** 2 + (m2[1] - m1[1]) ** 2) ** 0.5 or 1
        n = ((m1[0] - m2[0]) / L, (m1[1] - m2[1]) / L)
        fp = fps[o['view']]
        outside = lambda m, s_: not fp.covers(Point(m[0] + s_ * n[0] * 0.15, m[1] + s_ * n[1] * 0.15))
        if outside(m1, 1):
            face, on = (a, b), n
        elif outside(m2, -1):
            face, on = (c, d), (-n[0], -n[1])
        else:
            continue                                                 # inner wall: no outer sill
        f0 = face[0]
        dist = lambda p: (p[0] - f0[0]) * on[0] + (p[1] - f0[1]) * on[1]
        frame_out = max(dist(p) for p in frame['outline'])          # frame outer face (negative: inside the wall)
        top = round(frame['base'], 4)                               # right under the frame
        fo = (f0[0] + on[0] * frame_out, f0[1] + on[1] * frame_out)
        go = clad_t + SILL['over']
        (fx0, fy0), (fx1, fy1) = face
        P = lambda x, y, k: (x + on[0] * k, y + on[1] * k)
        poly = Polygon([P(fx0, fy0, frame_out), P(fx1, fy1, frame_out), P(fx1, fy1, go), P(fx0, fy0, go)])
        poly = poly if poly.exterior.is_ccw else Polygon(list(poly.exterior.coords)[::-1])
        out.append(element(f"{o['id']}.sill_board", o['view'], 'sill_board', MAT['sill'], poly, top - th, top,
                           f"top right under the window frame ({top - base_of[o['view']]:.2f} above the floor; "
                           f"{o.get('sill_source', '')[:50]})",
                           f"from the frame's outer face to {SILL['over']:.2f} m past the outer face"
                           f"{' and the cladding' if clad_t else ''}, {th:.2f} m thick (typical sizes, assumed)"))
        # the wall piece under the window: outside the frame it ends under the board
        inner = Polygon(piece['outline']).buffer(0).difference(_halfplane(fo, on))
        outer = Polygon(piece['outline']).buffer(0).intersection(_halfplane(fo, on))
        if not outer.is_empty and outer.area > 1e-5:
            piece['outline'] = [[round(x, 4), round(y, 4)] for x, y in max(polys(inner, 0), key=lambda q: q.area).exterior.coords]
            for k_, q in enumerate(polys(outer, 1e-6)):
                els.append({**piece, 'id': f"{o['id']}.sill_out{k_ + 1}", 'top': round(top - th, 4),
                            'outline': [[round(x, 4), round(y, 4)] for x, y in q.exterior.coords], 'holes': [],
                            'height_source': piece['height_source'] + '; outside the frame: under the sill board'})
        for e in clad_out:                                            # cladding under this window
            if f".{o['id']}.below" in e['id'] and abs(e['top'] - top) < 0.005:
                e['top'] = round(top - th, 4)
                e['height_source'] += '; ends under the sill board'
    if out:
        notes.append(f"window sill boards: {len(out)} right under the window frames (typical {th:.2f} m thick, "
                     f"{SILL['over']:.2f} m past the outer face{' and cladding' if clad_t else ''} - assumed sizes)")
    return out


VENT_WORDS = re.compile(r'вентилир|ventilat|hinterl[üu]ft|vorgeh[äa]ngt|rainscreen|ventilad|ventil[ée]e', re.I)
INSUL_LAYERS = re.compile(r'изол|isol|insul|вата|vuna|wool|d[äa]mm|xps|eps|folij|фолио|membran', re.I)
PANEL_LAYERS = re.compile(r'kamen(?!a)|камък|stone|panel|облицов|cladding|plate|hpl|ламарин|fibro', re.I)


def detail_window(project):
    """Drawing-unit window around the ventilated-facade detail (sections.json view titled 'вентилируема фасада'...)."""
    pdir = os.path.join(ROOT, 'data', project)
    u = json.load(open(os.path.join(pdir, 'areas.json'), encoding='utf-8'))['units_to_m']
    for s_ in json.load(open(os.path.join(pdir, 'sections.json'), encoding='utf-8'))['views']:
        if VENT_WORDS.search(s_['title']) and 'drawing_bbox_m' in s_:
            x0, y0, x1, y1 = s_['drawing_bbox_m']
            return [round(v / u) for v in (x0 - 3, x1 + 3, y0 - 3, y1 + 3)]
    return None


def detail_buildup(project, lm):
    """Ventilated-facade build-up measured in the detail dump (data/<p>/detail_cladding.tsv, acad_window_geom format):
    vertical lines on the wall, insulation/membrane and panel layers. Returns {'insulation', 'air', 'panel', 'total',
    'source'} in metres, or None."""
    pdir = os.path.join(ROOT, 'data', project)
    path = os.path.join(pdir, 'detail_cladding.tsv')
    if not os.path.exists(path):
        return None
    u = json.load(open(os.path.join(pdir, 'areas.json'), encoding='utf-8'))['units_to_m']
    walls = {k for k, v in lm['layers'].items() if v['role'] == 'object'}
    vert = collections.defaultdict(list)
    for row in open(path, encoding='utf-8').read().splitlines():
        r = row.split('\t')
        if len(r) < 3 or r[0] not in ('L', 'P'):
            continue
        pts = []
        for tok in r[2].split():
            try:
                pts.append(tuple(float(c) * u for c in tok.split(',')[:2]))
            except ValueError:
                pass
        for (ax, ay), (bx, by) in zip(pts, pts[1:]):
            if abs(ax - bx) < 0.0005 and abs(ay - by) >= 0.3:
                vert[r[1]].append(ax)
    wall_x = sorted({round(x, 4) for k, xs in vert.items() if k in walls for x in xs})
    ins_x = sorted({round(x, 4) for k, xs in vert.items() if INSUL_LAYERS.search(k) and k not in walls for x in xs})
    pan_x = sorted({round(x, 4) for k, xs in vert.items() if PANEL_LAYERS.search(k) and not INSUL_LAYERS.search(k)
                    for x in xs})
    if not wall_x or not pan_x:
        return None
    # the outer side is where the panel lies; the wall face is the wall line nearest to it
    side = 1 if statistics.mean(pan_x) > statistics.mean(wall_x) else -1
    face = max(wall_x) if side > 0 else min(wall_x)
    off = lambda x: side * (x - face)
    pans = sorted(off(x) for x in pan_x if off(x) > 0)
    if not pans:
        return None
    outer = pans[-1]
    inner = max([p for p in pans[:-1] if outer - p <= 0.04] or [outer - 0.01])
    ins = [off(x) for x in ins_x if 0 < off(x) < inner]
    ins_out = max(ins) if ins else 0.0
    return {'insulation': round(ins_out, 3), 'air': round(inner - ins_out, 3), 'panel': round(outer - inner, 3),
            'total': round(outer, 3), 'source': 'measured in the ventilated-facade detail (wall face -> insulation/membrane '
            '-> air gap -> panel)'}


def roof_plan_from_title(project, ar_views, ents, u):
    """A roof plan drawn only in view lines (no wall geometry) is not found as a view: use its title (a plan title with
    roof words) and the view lines above it, within the size of the largest plan. -> pseudo view or None."""
    import dwg_inventory as inv
    import glob
    plans = [v for v in ar_views if v['kind'] == 'plan']
    if not plans:
        return None
    W = max(v['bbox_m'][2] - v['bbox_m'][0] for v in plans) * 1.15
    H = max(v['bbox_m'][3] - v['bbox_m'][1] for v in plans) * 1.15
    for path in glob.glob(os.path.join(ROOT, 'data', project, 'inventory', '*.tsv')):
        for r in inv.load(path):
            if r[0] != '*Model' or r[1] not in ('TEXT', 'MTEXT') or len(r) <= 7:
                continue
            t = inv.clean(r[7])
            if not (ROOF_WORDS.search(t) and re.search(r'план|plan|grundriss|pianta|planta', t, re.I)) or len(t) > 80:
                continue
            tx, ty = (float(c) * u for c in r[5].split(',')[:2])
            if any(v['bbox_m'][0] - 1 <= tx <= v['bbox_m'][2] + 1 and v['bbox_m'][1] - 1 <= ty <= v['bbox_m'][3] + 1
                   for v in plans):
                continue                                  # a roof title inside a floor plan (a note), not a view title
            box_ = (tx - 0.75 * W, ty - 1.0, tx + 0.75 * W, ty + H)    # titles are not always centred
            pts = [(x, y) for ax, ay, bx, by in lines_m(ents, u) for x, y in ((ax, ay), (bx, by))
                   if box_[0] <= ax <= box_[2] and box_[1] <= ay <= box_[3] and box_[0] <= bx <= box_[2]
                   and box_[1] <= by <= box_[3]]
            if len(pts) < 20:
                continue
            xs, ys = zip(*pts)
            return {'id': 'ROOF', 'kind': 'plan', 'bbox_m': [min(xs), min(ys), max(xs), max(ys)],
                    'titles': [{'text': t, 'distance': 0.0}]}
    return None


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
    global PLAN_UP
    bans_p0 = os.path.join(pdir, 'building_answers.json')
    PLAN_UP = (json.load(open(bans_p0, encoding='utf-8')) if os.path.exists(bans_p0) else {}).get('plan_up', 'N')
    if any(compass(s_['title']) in ('NE', 'NW', 'SE', 'SW') for s_ in secs) and PLAN_UP == 'N':
        notes.append('facades are named NE / NW / SE / SW but the north of the plans is not set (building_answers plan_up): '
                     'facades not used for gutters / downpipes / canopies')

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
    fpath = os.path.join(pdir, 'geometry_facade.tsv')
    extra = geom.load(fpath) if os.path.exists(fpath) else []
    top = order[-1]
    sloped = False
    roof_views = [v for v in ar['views'] if v['kind'] == 'plan' and v['id'] not in views
                  and any(ROOF_WORDS.search(t_['text']) for t_ in v['titles'][:1])]
    if not roof_views and ents:
        rv_ = roof_plan_from_title(project, ar['views'], ents, u)
        if rv_:
            roof_views = [rv_]
            notes.append(f"roof plan '{rv_['titles'][0]['text'][:40]}' drawn in view lines only: taken from its title")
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
        # the roof outline: the view lines joined across small gaps (<= 0.4 m: lines that stop short of a corner),
        # every closed piece filled (wings can be drawn as separate roofs), then shrunk back
        blob = unary_union([s.buffer(0.2) for s in segs]) if segs else Polygon()
        cand = polys(blob, 4.0)
        roof = (unary_union([Polygon(p.exterior) for p in cand]).buffer(-0.2, join_style='mitre') if cand else None)
        if roof is not None and roof.is_empty:
            roof = None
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
                         f"from roof plan {rv['id']}")
            sr = sloping_roof(translate(roof, best[2], best[3]), secs, ents, u, band, els, order, rv, notes,
                              shift=(best[2], best[3]))
            out += sr
            sloped = bool(sr)
            out += gutters_downpipes(secs, ents + extra, u, translate(roof, best[2], best[3]), band, els, order, notes)
    if not sloped:
        out += flat_roof(secs, els, order, t, notes)

    # 3. canopies: side profile from one facade, width/position from plan posts, checked against the front facade
    out += canopies(secs, ents + extra, u, ar['views'], views, els, order, notes)

    # 4. cladding (ventilated facade): only where the user said so - the plans and facades don't mark it
    bans_p = os.path.join(pdir, 'building_answers.json')
    cl = (json.load(open(bans_p, encoding='utf-8')) if os.path.exists(bans_p) else {}).get('cladding')
    opath = os.path.join(pdir, 'openings.json')
    ops = json.load(open(opath, encoding='utf-8'))['openings'] if os.path.exists(opath) else []
    if cl and cl.get('sides') == 'all':
        bu = detail_buildup(project, lm)
        out += cladding(cl, els, order, ops, notes, bu)
        if bu:
            cl = dict(cl, thickness_m=bu['total'])

    # 5. outer window sill boards
    dropped = sum(1 for e in els if e.get('drop'))
    els = [e for e in els if not e.get('drop')]           # sill_boards may add wall pieces (under the boards)
    out += sill_boards(els, order, ops, (cl or {}).get('thickness_m', 0) if (cl or {}).get('sides') == 'all' else 0,
                       notes, [e for e in out if e['kind'] == 'object:facade:cladding'])

    if dropped:
        notes.append(f'{dropped} elements lie above the roof surface and are not built')
    b['elements'] = [e for e in els if not e.get('drop')] + out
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
    return [k for k, v in lm['layers'].items() if (CANOPY_LAYERS.search(k) or GUTTER_LAYERS.search(k))
            and v['role'] not in ('object', 'opening')]


if __name__ == '__main__':
    if len(sys.argv) > 2 and sys.argv[2] == '--candidate-layers':
        print('|'.join(candidate_layers(sys.argv[1])))
    elif len(sys.argv) > 2 and sys.argv[2] == '--detail-window':
        w = detail_window(sys.argv[1])
        print(' '.join(str(v) for v in w) if w else '')
    else:
        main(sys.argv[1])
