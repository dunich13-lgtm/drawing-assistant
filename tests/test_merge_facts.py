"""Tests for tools/merge_facts.py: agree / conflict / one source (NIN-22 follow-up). Run: python tests/test_merge_facts.py"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'tools'))
sys.stdout.reconfigure(encoding='utf-8')
import merge_facts as M  # noqa: E402


def test_areas_agree_within_2_percent():
    r = M.row('built-up', (555.0, 'dwg text', 'high'), (550.0, 'pdf table', 'high'), 'area')
    assert r['status'] == 'agree' and r['value'] == 555.0 and r['sources'] == ['dwg text', 'pdf table']


def test_conflict_keeps_both():
    r = M.row('windows', (28, 'dwg', 'medium'), (33, 'pdf', 'high'))
    assert r['status'] == 'conflict' and r['confidence'] == 'please check'
    assert r['dwg']['value'] == 28 and r['pdf']['value'] == 33 and r['value'] is None


def test_one_source_and_none():
    assert M.row('year', (2025, 'title block', 'high'), None)['status'] == 'DWG only'
    assert M.row('apartments', None, (['12'], 'table', 'high'))['status'] == 'PDF only'
    assert M.row('x', None, None) is None


def test_levels_within_1_cm_and_sets():
    assert M.row('plan', (3.3, 'a', 'high'), (3.305, 'b', 'high'), 'level')['status'] == 'agree'
    assert M.row('plot', (['1.2.3'], 'a', 'high'), (['1.2.3'], 'b', 'high'), 'set')['status'] == 'agree'


if __name__ == '__main__':
    for n, f in list(globals().items()):
        if n.startswith('test_'):
            f()
            print('ok', n)
