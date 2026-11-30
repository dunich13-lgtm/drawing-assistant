"""Tests for tools/openings.py glazing strips and sill labels (NIN-17 follow-up). Run: python tests/test_openings.py"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'tools'))
sys.stdout.reconfigure(encoding='utf-8')
from shapely.geometry import box  # noqa: E402
from shapely.ops import unary_union  # noqa: E402
import openings  # noqa: E402


def test_sill_label_forms():
    rx = openings.SILL_LABEL
    assert float(rx.match('ПП=68').group(1)) == 68
    assert rx.match('ПП=68cm').group(2) == 'cm'
    assert rx.match('PP: 0.9 m').group(2) == 'm'
    assert rx.match('ПП=68 някакъв текст') is None


def test_corner_window_drawn_as_glazing_lines_is_found():
    # an L of walls 0.5 thick with a 2.3 m gap; the gap is glazed (two parallel lines 0.47 apart)
    walls = unary_union([box(0, 0, 0.5, 3), box(2.8, 0, 6, 0.5)])
    segs = [((0.5, 0.02), (2.8, 0.02)), ((0.5, 0.49), (2.8, 0.49))]
    found = openings.glazing_strips(segs, walls, [])
    assert len(found) == 1 and abs(found[0]['length'] - 2.3) < 1e-6 and abs(found[0]['thickness'] - 0.47) < 1e-6


def test_terrace_edge_lines_are_not_glazing():
    walls = unary_union([box(0, 0, 0.5, 3)])
    segs = [((0.5, 0.0), (9.5, 0.0)), ((0.5, 0.24), (9.5, 0.24))]       # 9 m long: an edge, not an opening
    assert openings.glazing_strips(segs, walls, []) == []


if __name__ == '__main__':
    fs = [v for k, v in sorted(globals().items()) if k.startswith('test_')]
    bad = 0
    for f in fs:
        try:
            f()
            print('PASS', f.__name__)
        except Exception as e:
            bad += 1
            print('FAIL', f.__name__, repr(e))
    print(f'\n{len(fs) - bad}/{len(fs)} passed')
