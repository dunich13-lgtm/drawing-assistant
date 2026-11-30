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


def test_glazing_is_trimmed_to_the_masonry():
    # wall 0.3 thick (y 0..0.3); the glazing lines span 0.47 (wall + outer insulation zone drawn on other layers)
    walls = unary_union([box(0, 0, 0.5, 3), box(2.8, 0.0, 6, 0.3)])
    segs = [((0.5, -0.17), (2.8, -0.17)), ((0.5, 0.3), (2.8, 0.3))]
    (g,) = openings.glazing_strips(segs, walls, [])
    x0, y0, x1, y1 = g['geom'].bounds
    assert abs(y0 - 0.0) < 1e-6 and abs(y1 - 0.3) < 1e-6           # flush with the wall, nothing sticks out


def test_terrace_edge_lines_are_not_glazing():
    walls = unary_union([box(0, 0, 0.5, 3)])
    segs = [((0.5, 0.0), (9.5, 0.0)), ((0.5, 0.24), (9.5, 0.24))]       # 9 m long: an edge, not an opening
    assert openings.glazing_strips(segs, walls, []) == []


def test_corner_post_joins_two_glazing_runs():
    # Harmanli: glazing up the bay end (x -106.08..-105.6, y 17.26..18.12) and along the office
    # (x -105.59..-103.29, y 18.6..19.09); the corner between them is a post
    walls = unary_union([box(-106.2, 16.6, -105.6, 17.26), box(-103.29, 18.77, -102.3, 19.09)])
    a = {'geom': box(-106.08, 17.26, -105.6, 18.12), 'axis': (1.0, 0.0)}
    b = {'geom': box(-105.59, 18.6, -103.29, 19.09), 'axis': (0.0, 1.0)}
    ((_, _, post),) = openings.corner_posts([a, b], walls)
    x0, y0, x1, y1 = post.bounds
    assert (round(x0, 2), round(y0, 2), round(x1, 2), round(y1, 2)) == (-106.08, 18.12, -105.59, 19.09)
    # trimmed to the masonry, the post is an L inside both walls: nothing past either wall face
    a2 = {'geom': box(-106.08, 17.26, -105.79, 18.12), 'axis': (1.0, 0.0)}
    b2 = {'geom': box(-105.59, 18.78, -103.29, 19.09), 'axis': (0.0, 1.0)}
    ((_, _, post2),) = openings.corner_posts([a2, b2], walls)
    from shapely.geometry import Point
    assert not post2.covers(Point(-105.7, 18.4))                    # the outer corner stays open (outside)
    assert post2.covers(Point(-105.9, 18.4)) and post2.covers(Point(-105.7, 18.9))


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
