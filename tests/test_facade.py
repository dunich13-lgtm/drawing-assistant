"""Tests for tools/facade.py (NIN-15). Run: python -m pytest tests/test_facade.py"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'tools'))
import facade  # noqa: E402


def wall_ring(view, x0, y0, x1, y1, t=0.25):
    return {'id': 'W', 'view': view, 'kind': 'cell', 'outline': [[x0, y0], [x1, y0], [x1, y1], [x0, y1], [x0, y0]],
            'holes': [[[x0 + t, y0 + t], [x1 - t, y0 + t], [x1 - t, y1 - t], [x0 + t, y1 - t], [x0 + t, y0 + t]]]}


def test_footprint_fills_rooms():
    fp = facade.footprint([wall_ring('A', 0, 0, 10, 8)], 'A')
    assert abs(fp.area - 80) < 0.01


def test_footprint_ignores_slabs_and_facade_elements():
    els = [wall_ring('A', 0, 0, 10, 8), {**wall_ring('A', 0, 0, 30, 30), 'kind': 'slab'},
           {**wall_ring('A', 0, 0, 30, 30), 'kind': 'object:facade:roof'}]
    assert abs(facade.footprint(els, 'A').area - 80) < 0.01


def seg(x0, y, x1, scale=100):   # one horizontal line in drawing units (cm)
    return {'layer': 'L', 'type': 'LINE', 'paths': [[(x0 * scale, y * scale), (x1 * scale, y * scale)]]}


def test_eave_band_lowest_long_pair_above_top_floor():
    sec = [{'id': 'S1', 'title': 'Фасада Юг', 'drawing_bbox_m': [0, 0, 20, 16], 'zero_y_m': 1.0, 'scale': 1.0}]
    ents = [seg(0, 1.0 + 0.5, 20),            # window sill band: below the top floor, ignored
            seg(0, 1.0 + 11.39, 20), seg(0, 1.0 + 11.49, 20),   # eave band
            seg(5, 1.0 + 14.3, 10)]           # short ridge line: not long enough
    lo, hi, where, widths = facade.eave_band(sec, ents, 0.01, 11.2)
    assert (lo, hi, where) == (11.39, 11.49, ['S1'])
    assert abs(widths[0] - 20) < 1e-6


def test_eave_band_needs_a_facade_title():
    sec = [{'id': 'S1', 'title': 'РАЗРЕЗ А-А', 'drawing_bbox_m': [0, 0, 20, 16], 'zero_y_m': 1.0, 'scale': 1.0}]
    assert facade.eave_band(sec, [seg(0, 12.39, 20), seg(0, 12.49, 20)], 0.01, 11.2) is None


def poly(pts, layer='L', closed=False, scale=100):
    return {'layer': layer, 'type': 'LWPOLYLINE', 'closed': closed, 'paths': [[(x * scale, y * scale) for x, y in pts]]}


def vline(x, y0, y1, scale=100):
    return {'layer': 'L', 'type': 'LINE', 'paths': [[(x * scale, y0 * scale), (x * scale, y1 * scale)]]}


NORTH = {'id': 'S6', 'title': 'ФАСАДА СЕВЕР', 'drawing_bbox_m': [0, 0, 30, 8], 'zero_y_m': 1.0, 'scale': 1.0}


def test_side_profile_left_end_of_north_facade_is_east():
    ents = [vline(5, 1.0, 7.6),                                   # building edge, crosses the canopy level
            poly([(5, 3.82), (3.07, 3.62), (3.07, 3.52), (5, 3.72)]),   # drawn open, ends meet: still a shape
            poly([(3.07, 3.62), (2.99, 3.6), (2.99, 3.52), (3.07, 3.52)], closed=True)]   # edge beam
    (p,) = facade.side_profiles(NORTH, ents, 0.01)
    assert p['side'] == 'E' and abs(p['depth'] - 2.01) < 1e-6
    assert (p['wall_bot'], p['wall_top'], p['out_bot'], p['out_top']) == (2.72, 2.82, 2.52, 2.62)


def test_window_sill_between_walls_is_not_a_canopy():
    ents = [vline(5, 1.0, 7.6), vline(7, 1.0, 7.6), poly([(5, 2.0), (7, 2.0), (7, 2.1), (5, 2.1)], closed=True)]
    assert facade.side_profiles(NORTH, ents, 0.01) == []


def test_cladding_is_cut_at_openings():
    els = [wall_ring('V', 0, 0, 10, 8),
           {'id': 'O1.lintel', 'view': 'V', 'kind': 'infill:window',
            'outline': [[4, 0], [5.2, 0], [5.2, 0.25], [4, 0.25], [4, 0]], 'holes': []}]
    order = [{'id': 'V', 'base': 0.0, 'top': 3.0}]
    ops = [{'id': 'O1', 'view': 'V', 'sill': 0.9, 'head': 2.1}]
    notes = []
    out = facade.cladding({'thickness_m': 0.18, 'source': 'test'}, els, order, ops, notes)
    full = [e for e in out if '.clad.' not in e['id']]
    below = [e for e in out if e['id'].endswith('below1')]
    above = [e for e in out if e['id'].endswith('above1')]
    assert len(full) == 1 and full[0]['base'] == 0.0 and full[0]['top'] == 3.0
    assert below[0]['top'] == 0.9 and above[0]['base'] == 2.1 and above[0]['top'] == 3.0
    xs = [p[0] for p in below[0]['outline']]
    assert abs(min(xs) - 4) < 1e-3 and abs(max(xs) - 5.2) < 1e-3      # only in front of the opening
    assert 'cut at 1 openings' in notes[0]


def test_roof_height_uniform_pitch_flat_at_ridge():
    from shapely.geometry import Polygon
    z = facade.roof_height(Polygon([(0, 0), (20, 0), (20, 10), (0, 10)]), 0.5, 10.0, 12.0)
    assert abs(z(0, 5) - 10.0) < 1e-9                    # on the eave line
    assert abs(z(2, 5) - 11.0) < 1e-6                    # 2 m in: +1 m
    assert abs(z(10, 5) - 12.0) < 1e-9                   # capped at the ridge


def test_roof_faces_stay_between_underside_and_ridge():
    from shapely.geometry import Polygon
    poly = Polygon([(0, 0), (12, 0), (12, 6), (6, 6), (6, 12), (0, 12)])      # L-shape: a valley at the inner corner
    z = facade.roof_height(poly, 0.5, 10.0, 11.5)
    faces, zmin, zmax = facade.roof_faces(poly, z, 0.25)
    pts = [p for f in faces for p in f]
    assert abs(zmin - 9.75) < 1e-6 and abs(zmax - 11.5) < 1e-6
    assert min(p[2] for p in pts) >= 9.75 - 1e-3 and max(p[2] for p in pts) <= 11.5 + 1e-3


def test_facade_to_plan_mirrors_the_north_facade():
    from shapely.geometry import Polygon
    roof = Polygon([(100, 0), (140, 0), (140, 20), (100, 20)])
    assert facade.facade_to_plan('N', roof, 3.0, 0.0) == 137.0      # north facade: left end = east
    assert facade.facade_to_plan('S', roof, 3.0, 0.0) == 103.0
    assert facade.facade_to_plan('W', roof, 3.0, 0.0) == 17.0       # west facade: left end = north
