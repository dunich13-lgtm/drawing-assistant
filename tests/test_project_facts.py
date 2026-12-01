"""Tests for tools/project_facts.py: inventory, stops, PDF-only merge (spec 001 R1). Run: python tests/test_project_facts.py"""
import json
import os
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(__file__)
sys.path.insert(0, os.path.join(HERE, '..', 'tools'))
sys.stdout.reconfigure(encoding='utf-8')
import pymupdf  # noqa: E402
import project_facts as P  # noqa: E402

ROOT = os.path.abspath(os.path.join(HERE, '..'))


def make_folder():
    d = tempfile.mkdtemp()
    doc = pymupdf.open()
    pg = doc.new_page(width=842, height=595)
    pg.insert_text((100, 100), 'FLOOR PLAN LEVEL +2,78', fontsize=14)
    for i in range(60):                                  # a drawing: lines, not a text document
        pg.draw_line((100 + i * 5, 200), (100 + i * 5, 400))
    doc.save(os.path.join(d, 'plan.pdf'))
    pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 40, 30), False)
    pix.clear_with(220)
    pix.save(os.path.join(d, 'photo.png'))
    open(os.path.join(d, 'notes.txt'), 'w').write('x')
    open(os.path.join(d, 'house.dwg'), 'wb').write(b'AC1032')
    return d


def test_inventory_routes_every_file():
    inv = {os.path.basename(p): (k, r) for p, k, n, r, note in P.inventory(make_folder())}
    assert inv['plan.pdf'] == ('PDF (vector)', 'pdf_reader')
    assert inv['photo.png'][1] == 'scan_reader'
    assert inv['house.dwg'][1] == 'Path 2 + fact_sheet'
    assert inv['notes.txt'][1] == '-'


def test_stops_for_unread_scan_and_missing_scale():
    folder = make_folder()
    project = '_test_project_facts'
    pdir = os.path.join(ROOT, 'data', project)
    try:
        r = subprocess.run([sys.executable, os.path.join(ROOT, 'tools', 'project_facts.py'), project, folder],
                           capture_output=True, text=True, encoding='utf-8')
        assert r.returncode == 10, r.stdout + r.stderr
        assert 'not read yet' in r.stdout and 'scale of plan.pdf' in r.stdout
        assert os.path.exists(os.path.join(pdir, 'scan_tiles', 'index.json'))
        md = open(os.path.join(pdir, 'project_facts.md'), encoding='utf-8').read()
        assert '## Open - needed before the sheet is complete' in md
        r = subprocess.run([sys.executable, os.path.join(ROOT, 'tools', 'project_facts.py'), project, folder, '--scale', '100',
                            '--vault', tempfile.mkdtemp(), 'x'], capture_output=True, text=True, encoding='utf-8')
        assert 'vault note NOT written' in r.stdout          # the scan is still unread
        m = json.load(open(os.path.join(pdir, 'merged_facts.json'), encoding='utf-8'))
        assert m['dwg_project'] is None and [f['level'] for f in m['floors']] == [2.78]
    finally:
        shutil.rmtree(pdir, ignore_errors=True)


def test_missing_folder_writes_nothing():
    project = '_test_project_facts_missing'
    r = subprocess.run([sys.executable, os.path.join(ROOT, 'tools', 'project_facts.py'), project, os.path.join(tempfile.gettempdir(), 'no_such_folder_x')],
                       capture_output=True, text=True, encoding='utf-8')
    assert r.returncode != 0 and 'nothing written' in (r.stdout + r.stderr)
    assert not os.path.exists(os.path.join(ROOT, 'data', project))


if __name__ == '__main__':
    for n, f in list(globals().items()):
        if n.startswith('test_'):
            f()
            print('ok', n)
