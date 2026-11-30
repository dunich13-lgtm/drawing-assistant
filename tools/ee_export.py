"""Path 1 / NIN-18: the open DWG -> the EE engine's input folder, automatically (spec 001 revision 2, D14).

The EE engine (C:\\EE_engine) wants one DXF per floor plan, facade and section, in millimetres, each with its title
("... КОТА +2,78", "ФАСАДА СЕВЕР", "РАЗРЕЗ ..."). Path 2 already knows where every view is on the sheet, its level,
the real units and the plans' north; this cuts each view out of the open DWG into its own DXF (AutoCAD Wblock to a
temporary copy -> DXF 2018; the client drawing is never changed) and makes each copy read the way the engine reads:
  - geometry scaled to mm when the declared units were wrong (Path 2's level-mark check);
  - an added title, larger than any other text, in the engine's wording: plans 'ПЛАН КОТА +3,30' (the level Path 2
    found), facades 'ФАСАДА СЕВЕР/ЮГ/ИЗТОК/ЗАПАД' = the PLAN side they show (diagonal names turned with the plans'
    north), sections 'РАЗРЕЗ ...'.
Then the engine can be run on the folder (--run), followed by tools/ee_handover.py (roof, chimneys, stairs, slab
that the engine could not read from this drawing).

Needs Path 2's setup for the project first (/build-3d up to its floors: areas.json, heights, sections.json, build.json).
Usage: python tools/ee_export.py <project> [--run]   -> data/<project>/ee_input/*.dxf (+ EE_output with --run)
"""
import argparse
import json
import os
import re
import subprocess
import sys

import ezdxf
from ezdxf.math import Matrix44

sys.stdout.reconfigure(encoding='utf-8', errors='replace')
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, 'tools'))
import dwg_inventory as inv  # noqa: E402
import facade  # noqa: E402

EE_ROOT = r'C:\EE_engine'
SIDE_BG = {'N': 'СЕВЕР', 'S': 'ЮГ', 'E': 'ИЗТОК', 'W': 'ЗАПАД'}
VIEW_TITLE = re.compile(r'фасада|facade|elevation|ansicht|изглед|разрез|section|schnitt', re.I)


def level_text(m):
    return f"{'+' if m >= 0 else '-'}{abs(m):.2f}".replace('.', ',')


def titles_below(project, k, box, below=6.0):
    """View titles (facade / section) just under a drawing: x inside it, y up to `below` m under its bottom."""
    x0, y0, x1, y1 = box
    import glob
    out = []
    for path in glob.glob(os.path.join(ROOT, 'data', project, 'inventory', '*.tsv')):
        for r in inv.load(path):
            if r[0] == '*Model' and r[1] in ('TEXT', 'MTEXT') and len(r) > 7:
                t = inv.clean(r[7])
                if not VIEW_TITLE.search(t) or len(t) > 80:
                    continue
                x, y = (float(c) * k for c in r[5].split(',')[:2])
                if x0 - 1 <= x <= x1 + 1 and y0 - below <= y <= y0 + 1.0:
                    out.append((y0 - y, t))
    return [t for _, t in sorted(out)]


def views_to_export(project):
    """[(name, kind, window_m, title_to_add)] from Path 2's data."""
    pdir = os.path.join(ROOT, 'data', project)
    J = lambda n: json.load(open(os.path.join(pdir, n), encoding='utf-8'))
    pj, ar, b = J('project.json'), J('areas.json'), J('build.json')
    k = pj['units_to_m']
    bans_p = os.path.join(pdir, 'building_answers.json')
    facade.PLAN_UP = (json.load(open(bans_p, encoding='utf-8')) if os.path.exists(bans_p) else {}).get('plan_up', 'N')
    out = []
    built = {v['id']: v for v in b['views']}
    for v in ar['views']:
        if v['kind'] != 'plan' or v['id'] not in built:
            continue
        x0, y0, x1, y1 = v['bbox_m']
        lvl = built[v['id']]['base']
        bv = built[v['id']]
        out.append((f"plan_{level_text(lvl).replace(',', '.')}", 'plan', (x0 - 2, y0 - 6, x1 + 2, y1 + 2),
                    f"ПЛАН КОТА {level_text(lvl)}", v['titles'][0]['text'] if v['titles'] else '',
                    (bv.get('dx', 0.0), bv.get('dy', 0.0)), v['id']))   # stacked like Path 2: floors line up
    spath = os.path.join(pdir, 'sections.json')
    seen = []
    for s in (json.load(open(spath, encoding='utf-8'))['views'] if os.path.exists(spath) else []):
        if not s.get('drawing_bbox_m'):
            continue
        x0, y0, x1, y1 = s['drawing_bbox_m']
        cols = s.get('columns_x_m') or []
        x0, x1 = min([x0] + cols) - 1, max([x1] + cols) + 1
        if any(abs(x0 - a) < 1 and abs(y0 - c) < 1 for a, c in seen):
            continue                                              # the same drawing seen from two level columns
        seen.append((x0, y0))
        tt = titles_below(project, k, (x0, y0, x1, y1)) or [s['title']]
        title = tt[0]
        if re.search(r'разрез|section|schnitt', title, re.I):
            out.append((f"section_{len(seen)}", 'section', (x0, y0 - 6, x1, y1 + 2), f"РАЗРЕЗ {title}", title,
                        (0.0, -s['zero_y_m']), None))                 # ±0.00 at y = 0: y is the elevation
            continue
        side = facade.orient(title)
        if not side:
            print(f"  skipped '{title}': not a facade along a plan side (no compass word, or the plans' north not set)")
            continue
        out.append((f"facade_{side}_{len(seen)}", 'facade', (x0, y0 - 6, x1, y1 + 2), f"ФАСАДА {SIDE_BG[side]}", title,
                    (0.0, -s['zero_y_m']), None))
    return out, k, pj


def fix_copy(path, kind, title, scale_to_mm, label, shift_m=(0.0, 0.0), k=0.001, ops=None, opening_layers=()):
    """The exported copy, made to read like the engine expects: mm, moved into place (floors stacked; facades and
    sections with ±0.00 at y = 0), and the engine-style title as the largest text."""
    doc = ezdxf.readfile(path)
    msp = doc.modelspace()
    move = (shift_m[0] / 0.001, shift_m[1] / 0.001)                 # metres -> mm (after the scaling)
    if abs(scale_to_mm - 1) > 1e-9 or move != (0.0, 0.0):
        m = Matrix44.scale(scale_to_mm) @ Matrix44.translate(move[0], move[1], 0)
        bad = 0
        for e in list(msp):
            try:
                e.transform(m)
            except Exception:
                bad += 1
                msp.delete_entity(e)
        if bad:
            print(f"    {bad} entities could not be scaled and were left out")
    doc.header['$INSUNITS'] = 4
    hs, xs, ys = [], [], []
    for e in msp:
        if e.dxftype() in ('TEXT', 'MTEXT'):
            hs.append(e.dxf.char_height if e.dxftype() == 'MTEXT' else e.dxf.height)
        try:
            p = e.dxf.insert if e.dxf.hasattr('insert') else (e.dxf.start if e.dxf.hasattr('start') else None)
            if p is not None:
                xs.append(p[0]); ys.append(p[1])
        except Exception:
            pass
    h = max(hs or [250.0]) * 1.5
    at = (min(xs or [0.0]), min(ys or [0.0]) - 3 * h)
    msp.add_text(title, height=h, dxfattribs={'layer': 'EE_TITLE', 'insert': at})
    handed = add_openings(doc, ops, set(opening_layers)) if ops is not None else None
    doc.saveas(path)
    if handed:
        print(f"    handed over: {handed['door']} doors, {handed['window']} windows (standard blocks + W/H/sill tags)")
    print(f"  {os.path.basename(path)}: {kind}, title '{title}' (from '{label[:40]}')"
          + (f", scaled x{scale_to_mm:g} to mm" if abs(scale_to_mm - 1) > 1e-9 else ''))


def add_openings(doc, ops, opening_layers):
    """Path 2's doors and windows, handed over in the form the EE engine reads today (spec 001 D15, the 'hand over'
    half): a standard door block (frame, leaf, swing arc) or window block at each opening, as wide as the opening
    (windows as thick as the wall), plus a tag block (W / H / sill in cm). The original opening blocks of the copy are
    removed so nothing is counted twice. Open passages get no block (the wall stays open there).
    ops: Path 2 openings of this floor, outlines in metres in the copy's (stacked) coordinates."""
    import math
    from shapely.geometry import Polygon
    msp = doc.modelspace()
    # remove the drawing's own door / window blocks: those on opening layers, and any block the engine itself would
    # take for a door or window by its shape (else it counts them next to the handed-over ones)
    sys.path.insert(0, os.path.join(EE_ROOT, 'engine'))
    try:
        import engine as ee_engine
        clf = ee_engine.Classifier(doc)
    except Exception:
        clf = None
    gone = 0
    for e in list(msp.query('INSERT')):
        kind = clf.kind(e.dxf.name)[0] if clf else None
        if e.dxf.layer in opening_layers or kind in ('door', 'window'):
            msp.delete_entity(e)
            gone += 1
    if 'EE_DOOR' not in doc.blocks:
        b = doc.blocks.new('EE_DOOR')                     # 1000 mm door: frame, 2 jambs, leaf, 90° swing
        b.add_line((0, 0), (1000, 0)); b.add_line((0, -100), (0, 100)); b.add_line((1000, -100), (1000, 100))
        b.add_line((0, 0), (0, 1000)); b.add_arc((0, 0), 1000, 0, 90)
        w = doc.blocks.new('EE_WINDOW')                   # 1000 x 1000 mm window: frame faces + glass lines
        for y in (-500, -50, 0, 50, 500):
            w.add_line((0, y), (1000, y))
        w.add_line((0, -500), (0, 500)); w.add_line((1000, -500), (1000, 500))
        for name in ('D EE_TAG', 'W EE_TAG'):              # tag blocks: W / H / sill in cm (the engine's markers)
            t = doc.blocks.new(name)
            t.add_line((0, 0), (300, 0))
            for i, tag in enumerate(('AC_MarkerText1', 'AC_MarkerText2', 'AC_MarkerText3')):
                t.add_attdef(tag, (0, -150 * (i + 1)), dxfattribs={'height': 100})
    for lay in ('EE_OPENING', 'EE_TAG'):
        if lay not in doc.layers:
            doc.layers.add(lay)
    n = {'door': 0, 'window': 0}
    for o in ops:
        if o['kind'] not in ('door', 'window') or o['sill'] is None or o['head'] is None:
            continue
        rect = Polygon(o['outline']).minimum_rotated_rectangle
        c = list(rect.exterior.coords)[:4]
        e1 = (c[1][0] - c[0][0], c[1][1] - c[0][1]); e2 = (c[2][0] - c[1][0], c[2][1] - c[1][1])
        L1, L2 = math.hypot(*e1), math.hypot(*e2)
        (ax, L), (bx, T) = ((e1, L1), (e2, L2)) if abs(L1 - o['length_m']) <= abs(L2 - o['length_m']) else ((e2, L2), (e1, L1))
        if L < 0.3 or T <= 0:
            continue
        u = (ax[0] / L, ax[1] / L)
        cx, cy = rect.centroid.x, rect.centroid.y
        start = ((cx - u[0] * L / 2) * 1000, (cy - u[1] * L / 2) * 1000)
        rot = math.degrees(math.atan2(u[1], u[0]))
        if o['kind'] == 'door':
            sc = L                                         # uniform: the swing arc stays an arc (radius = width)
            msp.add_blockref('EE_DOOR', start, dxfattribs={'layer': 'EE_OPENING', 'rotation': rot, 'xscale': sc, 'yscale': sc})
        else:
            msp.add_blockref('EE_WINDOW', start, dxfattribs={'layer': 'EE_OPENING', 'rotation': rot, 'xscale': L, 'yscale': T})
        # the engine pairs a tag with the opening whose insert point is nearest (within 1.5 m): put it right there
        tag = msp.add_blockref('D EE_TAG' if o['kind'] == 'door' else 'W EE_TAG', start, dxfattribs={'layer': 'EE_TAG'})
        tag.add_auto_attribs({'AC_MarkerText1': f"{L * 100:.0f}", 'AC_MarkerText2': f"{(o['head'] - o['sill']) * 100:.0f}",
                              'AC_MarkerText3': f"{o['sill'] * 100:.0f}"})
        n[o['kind']] += 1
    return n


def write_layermap(project, outdir):
    """The layer roles the user confirmed in Path 2, in the EE engine's terms (read by the engine for this folder)."""
    import csv
    lm = json.load(open(os.path.join(ROOT, 'data', project, 'layermap.json'), encoding='utf-8'))
    rows = []
    for name, v in lm['layers'].items():
        r, low = v['role'], name.lower()
        if r == 'object':
            role, std = 'wall_face', 'EX-WALL-FACE'
        elif r == 'opening':
            door = re.search(r'врат|door|tür|tuer|porte|puert', low)
            role, std = 'opening', ('EX-DOOR' if door else 'EX-WIND')
        elif r == 'stairs':
            role, std = 'stair', 'EX-STAIR'
        elif r == 'annotation' and re.search(r'помещ|room|raum|stanz', low):
            role, std = 'room_text', 'EX-ROOM-TEXT'
        else:
            role, std = 'ignore', ''
        rows.append({'source_layer': name, 'standard_layer': std, 'role': role,
                     'evidence': f"Drawing assistant: role '{r}' confirmed by the user", 'confidence': 'user'})
    rows.append({'source_layer': 'EE_OPENING', 'standard_layer': 'EX-DOOR', 'role': 'opening',
                 'evidence': 'doors / windows handed over from the Drawing assistant', 'confidence': 'user'})
    rows.append({'source_layer': 'EE_TAG', 'standard_layer': 'EX-DOOR-TAG', 'role': 'marker',
                 'evidence': 'W / H / sill tags handed over from the Drawing assistant', 'confidence': 'user'})
    rows.append({'source_layer': 'EE_TITLE', 'standard_layer': '', 'role': 'ignore',
                 'evidence': 'title added by the Drawing assistant for the engine', 'confidence': 'user'})
    with open(os.path.join(outdir, 'layermap.csv'), 'w', encoding='utf-8', newline='') as fh:
        w = csv.DictWriter(fh, fieldnames=['source_layer', 'standard_layer', 'role', 'evidence', 'confidence'])
        w.writeheader()
        w.writerows(rows)
    print(f"  layermap.csv: {len(rows)} layer roles handed over")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('project')
    ap.add_argument('--run', action='store_true', help='run the EE engine on the folder afterwards')
    a = ap.parse_args()
    pdir = os.path.join(ROOT, 'data', a.project)
    views, k, pj = views_to_export(a.project)
    outdir = os.path.join(pdir, 'ee_input')
    os.makedirs(outdir, exist_ok=True)
    for f in os.listdir(outdir):
        if f.lower().endswith('.dxf'):
            os.remove(os.path.join(outdir, f))
    scale_to_mm = k / 0.001
    write_layermap(a.project, outdir)
    ps = os.path.join(ROOT, 'tools', 'acad', 'acad_export_region.ps1')
    print(f"{len(views)} views -> {outdir}")
    ops_all = json.load(open(os.path.join(pdir, 'openings.json'), encoding='utf-8'))['openings']         if os.path.exists(os.path.join(pdir, 'openings.json')) else []
    lmj = json.load(open(os.path.join(pdir, 'layermap.json'), encoding='utf-8'))['layers']
    opening_layers = [n for n, v in lmj.items() if v['role'] == 'opening']
    for name, kind, (x0, y0, x1, y1), title, label, shift, vid in views:
        path = os.path.join(outdir, name + '.dxf')
        r = subprocess.run(['powershell', '-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', ps,
                            '-X0', str(x0 / k), '-X1', str(x1 / k), '-Y0', str(y0 / k), '-Y1', str(y1 / k), '-Out', path],
                           capture_output=True, text=True, encoding='utf-8', errors='replace')
        if r.returncode != 0 or not os.path.exists(path):
            print(f"  {name}: export failed: {(r.stdout + r.stderr).strip()[:300]}")
            continue
        fix_copy(path, kind, title, scale_to_mm, label, shift, k,
                 [o for o in ops_all if o['view'] == vid] if vid else None, opening_layers)
    if a.run:
        out = os.path.join(pdir, 'EE_output')
        env = dict(os.environ, PYTHONIOENCODING='utf-8')
        r = subprocess.run([sys.executable, os.path.join(EE_ROOT, 'engine', 'ee_run.py'), outdir, out],
                           capture_output=True, text=True, encoding='utf-8', errors='replace', env=env)
        print(r.stdout[-6000:])
        if r.returncode != 0:
            print(r.stderr[-3000:])
            return
        import ee_handover                                     # what the engine could not read: from Path 2
        print('\nhand-over from Path 2:')
        ee_handover.main(a.project)


if __name__ == '__main__':
    main()
