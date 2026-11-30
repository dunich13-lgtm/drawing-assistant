"""Openings in plan walls (spec 002 R5 / NIN-11). Drawing-style independent: openings are found as GAPS between
wall ends, not from blocks or schedules (schedules usually don't come with the drawings).

Per plan view: walls = union of its built areas. A morphological closing (mitre buffer out/in by half the widest
opening) bridges every gap; closing minus walls = candidate gaps. A gap is an opening when it is a rectangle,
0.5-3.3 m long, as thick as a wall (6-80 cm), and touches walls at both short ends only.
Kind: the nearest door/window block (layers with role 'opening') within 0.6 m -> door / window; none -> passage.
Sill/head heights (relative to the floor), first source wins:
  1. note or block attribute at the opening (пп=90, H=210 ...)      (none in Venelin R4)
  2. section / facade that draws the opening                         (via sections.py, only if verified)
  3. typical values per project, CONFIRMED by the user once          (data/<p>/openings_answers.json)
  4. ask
Usage: python tools/openings.py <project> [--plot V15]  -> data/<project>/openings.json
       python tools/openings.py <project> --set window.sill=0.9 --set window.head=2.1 --set door.head=2.1 --set passage.head=2.1
"""
import argparse
import collections
import glob
import json
import math
import os
import re
import sys

sys.stdout.reconfigure(encoding='utf-8', errors='replace')
sys.path.insert(0, os.path.dirname(__file__))
import dwg_inventory as inv  # noqa: E402
from shapely import STRtree  # noqa: E402
from shapely.geometry import LineString, Point, Polygon  # noqa: E402
from shapely.ops import unary_union  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PROPOSAL = {'window': {'sill': 0.90, 'head': 2.10}, 'door': {'sill': 0.0, 'head': 2.10}, 'passage': {'sill': 0.0, 'head': 2.10}}


def poly(shape):
    return Polygon(shape['outline'], shape['holes']).buffer(0)


def wall_ends(walls, min_t, max_t):
    """Short boundary edges of the wall polygons (as long as a wall is thick), with their outward normal."""
    polys = list(walls.geoms) if hasattr(walls, 'geoms') else [walls]
    ends = []
    for p in polys:
        p = p.simplify(0.005)
        for ring in [p.exterior, *p.interiors]:
            c = list(ring.coords)
            for a, b in zip(c, c[1:]):
                L = math.dist(a, b)
                if not (min_t <= L <= max_t):
                    continue
                u = ((b[0] - a[0]) / L, (b[1] - a[1]) / L)
                m = ((a[0] + b[0]) / 2, (a[1] + b[1]) / 2)
                n = (-u[1], u[0])
                if walls.contains(Point(m[0] + n[0] * 0.01, m[1] + n[1] * 0.01)):
                    n = (-n[0], -n[1])                       # outward: away from the wall material
                ends.append({'a': a, 'b': b, 'm': m, 'u': u, 'n': n, 'len': L})
    return ends


def find_gaps(walls, max_open=3.3, min_open=0.5, min_t=0.06, max_t=0.8):
    """Openings = pairs of wall ends that face each other across empty space."""
    ends = wall_ends(walls, min_t, max_t)
    if not ends:
        return []
    tree = STRtree([Point(e['m']) for e in ends])
    inner = walls.buffer(-0.005)
    best = {}
    for i, e in enumerate(ends):
        for j in tree.query(Point(e['m']).buffer(max_open + 0.1)):
            if j == i:
                continue
            f = ends[j]
            if e['n'][0] * f['n'][0] + e['n'][1] * f['n'][1] > -0.98:        # must face each other
                continue
            dx, dy = f['m'][0] - e['m'][0], f['m'][1] - e['m'][1]
            s = dx * e['n'][0] + dy * e['n'][1]                                # distance in front of e
            if not (min_open <= s <= max_open):
                continue
            # overlap of the two end edges along e's direction
            pa = sorted(((p[0] - e['m'][0]) * e['u'][0] + (p[1] - e['m'][1]) * e['u'][1]) for p in (e['a'], e['b']))
            pb = sorted(((p[0] - e['m'][0]) * e['u'][0] + (p[1] - e['m'][1]) * e['u'][1]) for p in (f['a'], f['b']))
            ov = min(pa[1], pb[1]) - max(pa[0], pb[0])
            if ov < 0.6 * min(e['len'], f['len']):
                continue
            lateral = abs(dx * e['u'][0] + dy * e['u'][1])                    # both ends on one wall line
            if lateral > 0.05 + abs(e['len'] - f['len']) / 2 or abs(e['len'] - f['len']) > 0.12:
                continue
            rect = Polygon([e['a'], e['b'], f['a'], f['b']]).convex_hull
            if rect.area <= 0 or rect.area < 0.9 * s * min(e['len'], f['len']):  # must be a true rectangle
                continue
            if rect.intersection(inner).area > 0.02 * rect.area:                 # something in between
                continue
            key = tuple(sorted((i, j)))
            if key not in best:
                best[key] = {'geom': rect, 'length': s, 'thickness': (e['len'] + f['len']) / 2, 'axis': e['n']}
    # each wall end belongs to at most one opening: keep the shortest pairing per end
    used, out = set(), []
    for key, g in sorted(best.items(), key=lambda kv: kv[1]['length']):
        if key[0] in used or key[1] in used:
            continue
        used.update(key)
        out.append(g)
    return out


SILL_LABEL = re.compile(r'^\s*(?:ПП|PP|BRH|BRÜSTUNG|SILL)\s*[=:]\s*(\d+(?:[.,]\d+)?)\s*(cm|см|m|м)?\s*$', re.I)


def sill_labels(project, k):
    """'ПП=68' style labels (window parapet / sill height) in model space: [(Point, metres, text)]."""
    out = []
    for path in glob.glob(os.path.join(ROOT, 'data', project, 'inventory', '*.tsv')):
        for r in inv.load(path):
            if r[0] == '*Model' and r[1] in ('TEXT', 'MTEXT') and len(r) > 7:
                t = inv.clean(r[7])
                m = SILL_LABEL.match(t)
                if m:
                    v = float(m.group(1).replace(',', '.'))
                    unit = (m.group(2) or '').lower()
                    v = v / 100 if unit in ('cm', 'см') or (not unit and v > 10) else v
                    x, y = (float(c) * k for c in r[5].split(',')[:2])
                    out.append((Point(x, y), round(v, 3), t))
    return out


def glazing_strips(segs, walls, gaps, tol=0.2):
    """Windows drawn as two parallel thin lines in a wall gap (glazing on a view-line layer), incl. corner windows
    that no pair of facing wall ends can find. A strip counts when it lies in empty space, is as thick as the wall
    whose end it starts at (within `tol`), and is not an opening found already."""
    ends = wall_ends(walls, 0.06, 0.8)
    taken = unary_union([g['geom'] for g in gaps]) if gaps else Polygon()
    cands = []
    for i, (a1, b1) in enumerate(segs):
        L1 = math.dist(a1, b1)
        u = ((b1[0] - a1[0]) / L1, (b1[1] - a1[1]) / L1)
        n = (-u[1], u[0])
        for a2, b2 in segs[i + 1:]:
            L2 = math.dist(a2, b2)
            u2 = ((b2[0] - a2[0]) / L2, (b2[1] - a2[1]) / L2)
            if abs(u[0] * u2[1] - u[1] * u2[0]) > 0.02:
                continue
            d = (a2[0] - a1[0]) * n[0] + (a2[1] - a1[1]) * n[1]
            if not 0.2 <= abs(d) <= 0.8:          # a wall-thick strip (thinner pairs: sills, furniture)
                continue
            t1 = sorted([0.0, L1])
            t2 = sorted(((p[0] - a1[0]) * u[0] + (p[1] - a1[1]) * u[1]) for p in (a2, b2))
            lo, hi = max(t1[0], t2[0]), min(t1[1], t2[1])
            if not 0.4 <= hi - lo <= 3.3:                   # as long as an opening, not a terrace edge
                continue
            P = lambda t, off: (a1[0] + u[0] * t + n[0] * off, a1[1] + u[1] * t + n[1] * off)
            rect = Polygon([P(lo, 0), P(hi, 0), P(hi, d), P(lo, d)])
            if rect.intersection(walls).area > 0.05 * rect.area or rect.intersection(taken).area > 0.5 * rect.area:
                continue
            mids = [P(lo, d / 2), P(hi, d / 2)]
            touch = [e for e in ends for m in mids if math.dist(e['m'], m) <= 0.1 and abs(e['len'] - abs(d)) <= tol]
            if touch:
                # the glazing lines often span the whole drawn wall incl. its outer insulation zone (which is not on a
                # wall layer): the window is as thick as the masonry it sits in -> trim it to the wall end's width
                e = touch[0]
                vs = sorted(((p[0] - a1[0]) * n[0] + (p[1] - a1[1]) * n[1]) for p in (e['a'], e['b']))
                w0, w1 = max(vs[0], min(0.0, d)), min(vs[1], max(0.0, d))
                if w1 - w0 >= 0.1:
                    rect = Polygon([P(lo, w0), P(hi, w0), P(hi, w1), P(lo, w1)])
                    cands.append({'geom': rect, 'length': hi - lo, 'thickness': w1 - w0, 'axis': n, 'glazing': True,
                                  'span': (w0, w1), 'origin': a1})
    out = []
    for c in sorted(cands, key=lambda c: -c['geom'].area):          # one strip per place: the widest pair
        if all(c['geom'].intersection(o['geom']).area < 0.3 * c['geom'].area for o in out):
            out.append(c)
    return out


def strip_ends(g):
    """The two short edges of a strip rectangle: [(p, q), (p, q)]."""
    c = list(g['geom'].exterior.coords)[:4]
    e = [(c[i], c[(i + 1) % 4]) for i in range(4)]
    return sorted(e, key=lambda ab: math.dist(*ab))[:2]


def corner_posts(strips, walls, reach=1.2):
    """Two glazing strips at right angles whose ends are within `reach`: the corner between them is a post (drawn on
    other layers, e.g. a steel / timber corner post). The post = the rectangle spanned by the two end edges in the
    first strip's frame, minus any wall. Returns [(strip_a, strip_b, post polygon)]."""
    out = []
    for i, a in enumerate(strips):
        for b in strips[i + 1:]:
            if abs(a['axis'][0] * b['axis'][0] + a['axis'][1] * b['axis'][1]) > 0.1:
                continue                                    # not at right angles
            best = min(((ea, eb) for ea in strip_ends(a) for eb in strip_ends(b)),
                       key=lambda p: math.dist(((p[0][0][0] + p[0][1][0]) / 2, (p[0][0][1] + p[0][1][1]) / 2),
                                               ((p[1][0][0] + p[1][1][0]) / 2, (p[1][0][1] + p[1][1][1]) / 2)))
            ea, eb = best
            ma = ((ea[0][0] + ea[1][0]) / 2, (ea[0][1] + ea[1][1]) / 2)
            mb = ((eb[0][0] + eb[1][0]) / 2, (eb[0][1] + eb[1][1]) / 2)
            if math.dist(ma, mb) > reach:
                continue
            n, t = a['axis'], (-a['axis'][1], a['axis'][0])
            pts = [*ea, *eb]
            us = [p[0] * t[0] + p[1] * t[1] for p in pts]
            vs = [p[0] * n[0] + p[1] * n[1] for p in pts]
            P = lambda u_, v_: (t[0] * u_ + n[0] * v_, t[1] * u_ + n[1] * v_)
            box_ = Polygon([P(min(us), min(vs)), P(max(us), min(vs)), P(max(us), max(vs)), P(min(us), max(vs))])
            # an L flush with both walls: the box, but only within each strip's wall band (its thickness, extended
            # along its length) - nothing sticks out past either wall face
            def band(g):
                c = list(g['geom'].exterior.coords)[:4]
                (p0, p1), (q0, q1) = strip_ends(g)
                ln = LineString([((p0[0] + p1[0]) / 2, (p0[1] + p1[1]) / 2), ((q0[0] + q1[0]) / 2, (q0[1] + q1[1]) / 2)])
                L = ln.length or 1
                dx, dy = (ln.coords[1][0] - ln.coords[0][0]) / L * 50, (ln.coords[1][1] - ln.coords[0][1]) / L * 50
                return Polygon([(x - dx, y - dy) for x, y in (p0, p1)] + [(x + dx, y + dy) for x, y in (p1, p0)]).convex_hull
            post = box_.intersection(band(a).union(band(b)))
            post = post.difference(walls).difference(a['geom']).difference(b['geom'])
            if post.area > 0.01:
                out.append((a, b, post))
    return out


TAG_MARK = re.compile(r'^(?:NO|NR|MARK|TYPE|TAG|ВИД|ТИП|МАРКА|ПОЗ|POS)\.?$', re.I)
TAG_W = re.compile(r'^(?:HOR|W|WIDTH|B|BREITE|ШИРОЧИНА|ШИР|ШИРИНА)\.?$', re.I)
TAG_H = re.compile(r'^(?:VER|H|HEIGHT|HÖHE|HOEHE|ВИСОЧИНА|ВИС|ВИСОКА)\.?$', re.I)
TAG_SILL = re.compile(r'^(?:SILL|ПП|ПАРАПЕТ|BRH|BRÜSTUNG|PARAPET|SH)\.?$', re.I)


def _cm(v):
    """'145' -> 1.45 m, '220+60' -> 2.80 m, '1.45' -> 1.45 m; None if not a size."""
    parts = re.findall(r'\d+(?:[.,]\d+)?', v or '')
    if not parts or not re.fullmatch(r'\s*\d+(?:[.,]\d+)?(?:\s*\+\s*\d+(?:[.,]\d+)?)*\s*', v):
        return None
    tot = sum(float(x.replace(',', '.')) for x in parts)
    return round(tot / 100 if tot > 10 else tot, 3)


def opening_tags(project, k):
    """Door / window tag blocks on the plans (attributes: mark, width, height, sill), e.g. No=П07 HOR=145 VER=205
    SILL=80. Returns [{'pt', 'mark', 'kind', 'w', 'h', 'sill', 'text'}] in metres (drawing position)."""
    out = []
    for path in glob.glob(os.path.join(ROOT, 'data', project, 'inventory', '*.tsv')):
        cur, prev = {}, None
        rows = [r for r in inv.load(path) if r[1] == 'ATTRIB' and len(r) > 7]
        def flush(c):
            if 'w' in c and ('h' in c or 'mark' in c):
                m = (c.get('mark') or '').strip()
                kind = ('window' if re.match(r'^[ПпWwFf]', m) else 'door' if re.match(r'^[ВвBbDdTt]', m) else None)
                out.append({'pt': c['pt'], 'mark': m, 'kind': kind, 'w': c['w'], 'h': c.get('h'), 'sill': c.get('sill'),
                            'text': ' '.join(f"{t}={v}" for t, v in c['raw'])})
        for r in rows:
            tag, val = r[4], inv.clean(r[7])
            field = ('mark' if TAG_MARK.match(tag) else 'w' if TAG_W.match(tag) else 'h' if TAG_H.match(tag)
                     else 'sill' if TAG_SILL.match(tag) else None)
            if field is None:
                continue
            if field in cur or r[0] != prev:                 # a new block starts
                flush(cur)
                cur = {'raw': []}
            prev = r[0]
            cur['raw'].append((tag, val))
            cur[field] = val if field == 'mark' else _cm(val)
            if field in ('mark', 'w') or 'pt' not in cur:
                x, y = (float(c) * k for c in r[5].split(',')[:2])
                cur['pt'] = Point(x, y)
        flush(cur)
    return [t for t in out if t['w']]


def merge_layered(gaps):
    """A wall drawn as two bands side by side (masonry + an outer layer) gives each opening once per band, and glazing
    lines can repeat one: openings whose rectangles touch across the wall and overlap >= 50 % along it are one opening.
    The merged one spans both bands; its length is that of the thicker band (the masonry reveal)."""
    from shapely.ops import unary_union as _uu

    def along(g):                      # unit vector along the wall, from the rectangle (the side as long as the opening)
        c = list(g['geom'].minimum_rotated_rectangle.exterior.coords)[:3]
        e = [(c[1][0] - c[0][0], c[1][1] - c[0][1]), (c[2][0] - c[1][0], c[2][1] - c[1][1])]
        v = min(e, key=lambda d: abs(math.hypot(*d) - g['length']))
        L = math.hypot(*v) or 1
        return (v[0] / L, v[1] / L)

    def span(geom, d):
        pts = [c for part in getattr(geom, 'geoms', [geom]) for c in list(part.exterior.coords)[:-1]]
        vals = [x * d[0] + y * d[1] for x, y in pts]
        return min(vals), max(vals)

    out = []
    for g in sorted(gaps, key=lambda g: -g['thickness']):
        t = along(g)
        for h in out:
            ht = h['_along']
            if abs(abs(ht[0] * t[0] + ht[1] * t[1]) - 1) > 0.02 or h['geom'].distance(g['geom']) > 0.02:
                continue
            b0, b1 = span(h['geom'], ht)
            c0, c1 = span(g['geom'], ht)
            if min(b1, c1) - max(b0, c0) < 0.5 * min(b1 - b0, c1 - c0):
                continue
            hn = (-ht[1], ht[0])                             # across the wall
            n0, n1 = span(_uu([h['geom'], g['geom']]), hn)
            P = lambda u_, v_: (ht[0] * u_ + hn[0] * v_, ht[1] * u_ + hn[1] * v_)
            h['geom'] = Polygon([P(b0, n0), P(b1, n0), P(b1, n1), P(b0, n1)])
            h['thickness'] = n1 - n0
            h['merged'] = h.get('merged', 0) + 1
            h.setdefault('alt_lengths', []).append(g['length'])   # e.g. the window in the outer band (tags give it)
            if g.get('glazing'):
                h['glazing'] = True
            break
        else:
            out.append(dict(g, _along=t))
    for g in out:
        g.pop('_along', None)
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('project')
    ap.add_argument('--set', action='append', default=[], help='kind.sill=..., kind.head=... (user-confirmed typical values)')
    ap.add_argument('--plot', help='comma-separated plan view ids to draw')
    a = ap.parse_args()
    pdir = os.path.join(ROOT, 'data', a.project)
    k = json.load(open(os.path.join(pdir, 'project.json'), encoding='utf-8'))['units_to_m']
    lm = json.load(open(os.path.join(pdir, 'layermap.json'), encoding='utf-8'))['layers']
    ar = json.load(open(os.path.join(pdir, 'areas.json'), encoding='utf-8'))
    bd = json.load(open(os.path.join(pdir, 'build.json'), encoding='utf-8'))
    apath = os.path.join(pdir, 'openings_answers.json')
    ans = json.load(open(apath, encoding='utf-8')) if os.path.exists(apath) else {}
    for s in a.set:
        key, _, val = s.partition('=')
        kind, _, what = key.partition('.')
        if kind not in PROPOSAL or what not in ('sill', 'head'):
            sys.exit(f'bad --set {s}')
        ans.setdefault(kind, {})[what] = float(val)
    if a.set:
        json.dump(ans, open(apath, 'w', encoding='utf-8'), indent=1)

    mpath = os.path.join(pdir, 'measured.json')
    measured = json.load(open(mpath, encoding='utf-8')).get('openings', {}) if os.path.exists(mpath) else {}
    disagreements = set()
    door_layers = {n for n, v in lm.items() if v['role'] == 'opening' and any(w in n.lower() for w in ('door', 'врат', 'tür', 'tuer'))}
    open_layers = {n for n, v in lm.items() if v['role'] == 'opening'}
    blocks = []
    for path in glob.glob(os.path.join(pdir, 'inventory', '*.tsv')):
        for r in inv.load(path):
            if r[0] == '*Model' and r[1] == 'INSERT' and r[2] in open_layers and len(r) > 5:
                x, y = (float(c) * k for c in r[5].split(',')[:2])
                blocks.append({'pt': Point(x, y), 'kind': 'door' if r[2] in door_layers else 'window', 'layer': r[2], 'name': r[4]})
    # Doors/windows are often drawn as plain geometry (swing arcs, frame lines), not blocks: use any entity on an
    # opening layer (from the geometry dump) as evidence too, placed at the centre of its bounding box.
    gpath = os.path.join(pdir, 'geometry_opening_section_view.tsv')
    import geom
    if os.path.exists(gpath):
        for e in geom.load(gpath):
            if e['layer'] not in open_layers or e['type'] == 'INSERT':
                continue
            pts = [p for path in e['paths'] for p in path]
            if pts:
                xs, ys = [p[0] for p in pts], [p[1] for p in pts]
                if (max(xs) - min(xs)) * k > 4 or (max(ys) - min(ys)) * k > 4:
                    continue                    # long lines (facade/section linework on these layers) say nothing
                blocks.append({'pt': Point((min(xs) + max(xs)) / 2 * k, (min(ys) + max(ys)) / 2 * k),
                               'kind': 'door' if e['layer'] in door_layers else 'window', 'layer': e['layer'],
                               'name': e['type'].lower()})
    btree = STRtree([b['pt'] for b in blocks]) if blocks else None
    # thin lines on view-line / opening layers (glazing drawn as two parallel lines), metres, drawn coordinates
    view_layers = {n for n, v in lm.items() if v['role'] in ('section_view', 'opening')}
    vsegs = []
    if os.path.exists(gpath):
        for e in geom.load(gpath):
            if e['layer'] in view_layers and e['type'] in ('LINE', 'LWPOLYLINE', 'POLYLINE'):
                for path in e['paths']:
                    for (x1, y1), (x2, y2) in zip(path, path[1:]):
                        if math.dist((x1, y1), (x2, y2)) * k >= 0.4:
                            vsegs.append(((x1 * k, y1 * k), (x2 * k, y2 * k)))
    labels = sill_labels(a.project, k)
    tags = opening_tags(a.project, k)
    # attributes of mirrored blocks (extrusion -Z) come in the block's own coordinates: x is flipped. A tag outside
    # every plan whose mirror lies in one is mirrored back.
    pboxes = [v['bbox_m'] for v in ar['views'] if v['kind'] == 'plan']
    inside = lambda x, y: any(b[0] - 3 <= x <= b[2] + 3 and b[1] - 3 <= y <= b[3] + 3 for b in pboxes)
    for t in tags:
        if not inside(t['pt'].x, t['pt'].y) and inside(-t['pt'].x, t['pt'].y):
            t['pt'] = Point(-t['pt'].x, t['pt'].y)
    tags = [t for t in tags if inside(t['pt'].x, t['pt'].y)]
    ttree = STRtree([t['pt'] for t in tags]) if tags else None
    tag_used = collections.Counter()
    layered_merged = {}
    views_bbox = {v['id']: v['bbox_m'] for v in ar['views']}

    built_views = {v['id']: v for v in bd['views']}
    by_view = collections.defaultdict(list)
    for e in ar['areas']:
        if e['view'] in built_views:
            by_view[e['view']].append(e)
    openings, summary = [], {}
    for vid, es in sorted(by_view.items()):
        walls = unary_union([poly(s) for e in es for s in e['shape']])
        wtree_items = [(poly(s), e) for e in es for s in e['shape']]
        wtree = STRtree([p for p, _ in wtree_items])
        gaps = find_gaps(walls)
        bx0, by0, bx1, by1 = views_bbox[vid]
        segs = [sg for sg in vsegs if all(bx0 - 1 <= x <= bx1 + 1 and by0 - 1 <= y <= by1 + 1 for x, y in sg)]
        # glazing lines alone are ambiguous (terrace edges, light shafts): a strip needs a sill label within 1.5 m
        # or door/window evidence within 0.6 m
        for g in glazing_strips(segs, walls, gaps):
            c = g['geom'].centroid
            if any(l[0].distance(c) <= 1.5 for l in labels) or (
                    btree is not None and any(g['geom'].distance(blocks[i]['pt']) <= 0.6
                                              for i in btree.query(g['geom'].buffer(0.6)))):
                gaps.append(g)
        n_before = len(gaps)
        gaps = merge_layered(gaps)
        if len(gaps) < n_before:
            layered_merged[vid] = n_before - len(gaps)
        posts = corner_posts([g for g in gaps if g.get('glazing')], walls, )
        for a_, b_, post in posts:
            a_.setdefault('posts', []).append(post)
        cnt = collections.Counter()
        v = built_views[vid]
        for g in gaps:
            kind, blk = 'passage', None
            if btree is not None:
                near = [blocks[i] for i in btree.query(g['geom'].buffer(0.6)) if g['geom'].distance(blocks[i]['pt']) <= 0.6]
                if near:
                    blk = min(near, key=lambda b: g['geom'].distance(b['pt']))
                    kind = blk['kind']
            if g.get('glazing') and kind == 'passage':
                kind = 'window'                                 # glazing lines across the gap: a window
            # a tag block at this opening (mark / width / height / sill), its width matching the opening's length
            tag = None
            if ttree is not None:
                c = g['geom'].centroid
                lens = [g['length']] + g.get('alt_lengths', [])
                fit = lambda t_: min(abs(t_['w'] - L_) for L_ in lens)
                near = [tags[i] for i in ttree.query(c.buffer(2.0)) if tags[i]['pt'].distance(c) <= 2.0
                        and fit(tags[i]) <= 0.12]
                if near:
                    tag = min(near, key=lambda t: (fit(t), t['pt'].distance(c)))
                    if tag['kind']:
                        kind = tag['kind']
            sources = {}
            meas_kind = measured.get(kind) or (measured.get('door') if kind == 'passage' else None)
            for what in ('sill', 'head'):
                if kind in ans and what in ans[kind]:          # the user's explicit answer wins
                    sources[what] = (ans[kind][what], f'typical {kind} {what} for this project (confirmed by the user)')
                    if meas_kind and abs(meas_kind[what] - ans[kind][what]) > 0.02:
                        disagreements.add(f"{kind} {what}: user {ans[kind][what]:.2f} vs {meas_kind['source']}")
                elif meas_kind:                                 # measured in the drawing: automatic
                    sources[what] = (meas_kind[what], f"{meas_kind['source']} (automatic)")
                elif what == 'sill' and kind in ('door', 'passage'):
                    sources[what] = (0.0, f'{kind}: starts at the floor')
                else:
                    sources[what] = (None, f'not measurable in the drawing - ask (typical {kind} {what} is often {PROPOSAL[kind][what]:.2f})')
            if tag and tag['h']:                                   # the tag at this opening wins over typical values
                sill = (tag['sill'] if kind == 'window' and tag['sill'] is not None else 0.0)
                if kind == 'window' and tag['sill'] is None:
                    sill = sources['sill'][0]
                if sill is not None:
                    src = f"tag '{tag['text']}' at the opening"
                    sources['sill'] = (round(sill, 3), src if kind == 'window' else f'{kind}: starts at the floor ({src})')
                    sources['head'] = (round(sill + tag['h'], 3), src)
                    tag_used[kind] += 1
            if kind == 'window' and labels and not (tag and tag['h']):   # a 'ПП=68' label at this window wins
                c = g['geom'].centroid
                lab = min(labels, key=lambda l: l[0].distance(c))
                if lab[0].distance(c) <= 1.5:
                    if sources['sill'][0] is not None and abs(sources['sill'][0] - lab[1]) > 0.02:
                        disagreements.add(f"window sill: label {lab[2]} at some windows vs typical {sources['sill'][0]:.2f}")
                    sources['sill'] = (lab[1], f"label '{lab[2]}' next to the window")
            adj = [wtree_items[i][1] for i in wtree.query(g['geom'].buffer(0.02))]
            layer = collections.Counter((x['layers'] or ['?'])[0] for x in adj).most_common(1)[0][0] if adj else '?'
            outline = [[round(x + (v['dx'] if v['moved'] else 0), 4), round(y + (v['dy'] if v['moved'] else 0), 4)]
                       for x, y in list(g['geom'].exterior.coords)]
            openings.append({'id': f'O{len(openings) + 1}', 'view': vid, 'kind': kind, 'length_m': round(g['length'], 3),
                             'thickness_m': round(g['thickness'], 3), 'wall_layer': layer, 'outline': outline,
                             'block': blk and f"{blk['layer']}:{blk['name']}",
                             'base': v['base'], 'top': v['top'],
                             'sill': sources['sill'][0], 'sill_source': sources['sill'][1],
                             'head': sources['head'][0], 'head_source': sources['head'][1],
                             **({'glazing': True} if g.get('glazing') else {}),
                             **({'posts': [[[round(x + (v['dx'] if v['moved'] else 0), 4), round(y + (v['dy'] if v['moved'] else 0), 4)]
                                            for x, y in q.exterior.coords]
                                           for p_ in g['posts'] for q in (getattr(p_, 'geoms', None) or [p_])]}
                                if g.get('posts') else {})})
            cnt[kind] += 1
        summary[vid] = dict(cnt)
        if a.plot and vid in a.plot.split(','):
            plot(a.project, vid, walls, [o for o in openings if o['view'] == vid], v)
    if tags:
        print(f"opening tags on the plans: {len(tags)}; used at {sum(tag_used.values())} openings {dict(tag_used)}")
    if layered_merged:
        print(f"openings found twice in layered walls (two bands) or by glazing too, merged: {layered_merged}")
    resolved = sum(1 for o in openings if o['sill'] is not None and o['head'] is not None)
    missing = sorted({f"{o['kind']}.{w}" for o in openings for w in ('sill', 'head') if o[w] is None})
    json.dump({'project': a.project, 'answers': ans, 'measured': measured, 'proposal': PROPOSAL, 'openings': openings,
               'per_view': summary, 'missing': missing, 'disagreements': sorted(disagreements)},
              open(os.path.join(pdir, 'openings.json'), 'w', encoding='utf-8'), ensure_ascii=False)
    tot = collections.Counter(o['kind'] for o in openings)
    print(f"openings {len(openings)} ({dict(tot)}) | heights resolved {resolved} | opening blocks in drawing {len(blocks)}")
    if missing:
        print('ASK (not measurable in the drawing):', ', '.join(f"{m} (often {PROPOSAL[m.split('.')[0]][m.split('.')[1]]:.2f})" for m in missing))
    for d in sorted(disagreements):
        print('NOTE user answer differs from the drawing:', d)
    for vid, c in summary.items():
        print(f"  {vid:4} {built_views[vid]['title'][:34]:34} {c}")
    lens = collections.Counter((o['kind'], round(o['length_m'], 1)) for o in openings)
    print('most common sizes (kind, length m):', lens.most_common(10))


def plot(project, vid, walls, ops, v):
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    from matplotlib.patches import Polygon as MP
    col = {'door': '#e45756', 'window': '#4c78a8', 'passage': '#f2a541'}
    fig, ax = plt.subplots(figsize=(20, 11), dpi=110)
    for p in (walls.geoms if hasattr(walls, 'geoms') else [walls]):
        ax.add_patch(MP(list(p.exterior.coords), closed=True, fc='#cfcfcf', ec='black', lw=0.2))
    for o in ops:
        dx, dy = (v['dx'], v['dy']) if v['moved'] else (0, 0)
        ax.add_patch(MP([[x - dx, y - dy] for x, y in o['outline']], closed=True, fc=col[o['kind']], ec='none'))
    ax.autoscale(); ax.set_aspect('equal'); ax.axis('off')
    ax.set_title(f"{vid} {v['title']} - openings: red door, blue window, orange passage (no block)")
    out = os.path.join(ROOT, 'views', project); os.makedirs(out, exist_ok=True)
    fn = os.path.join(out, f'openings_{vid}.png'); fig.savefig(fn, bbox_inches='tight'); print('plot:', fn)


if __name__ == '__main__':
    main()
