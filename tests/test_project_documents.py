"""Tests for tools/project_documents.py (NIN-30): stops and the report. Run: python tests/test_project_documents.py"""
import json
import os
import shutil
import subprocess
import sys

HERE = os.path.dirname(__file__)
ROOT = os.path.abspath(os.path.join(HERE, '..'))
sys.stdout.reconfigure(encoding='utf-8')
ENV = dict(os.environ, PYTHONIOENCODING='utf-8')


def cmd(project, *extra):
    return subprocess.run([sys.executable, os.path.join(ROOT, 'tools', 'project_documents.py'), project, *extra],
                          capture_output=True, text=True, encoding='utf-8', env=ENV)


def test_no_facts_stops_and_writes_nothing():
    r = cmd('_test_docs_nofacts')
    assert r.returncode != 0 and 'project-facts' in (r.stdout + r.stderr)
    assert not os.path.exists(os.path.join(ROOT, 'data', '_test_docs_nofacts'))


def test_note_made_and_stop_without_revit():
    project = '_test_docs_norevit'
    pdir = os.path.join(ROOT, 'data', project)
    os.makedirs(pdir, exist_ok=True)
    try:
        M = dict(building=[dict(fact='built-up area, m2', value=100.0, status='PDF only', confidence='high', sources=['note p.1'])],
                 floors=[], design={})
        json.dump(M, open(os.path.join(pdir, 'merged_facts.json'), 'w', encoding='utf-8'), ensure_ascii=False)
        json.dump(dict(pages=[]), open(os.path.join(pdir, 'pdf_facts.json'), 'w', encoding='utf-8'))
        r = cmd(project)
        assert r.returncode == 10, r.stdout + r.stderr
        assert 'no Revit export' in r.stdout
        rep = open(os.path.join(pdir, 'documents', f'{project}_документи.md'), encoding='utf-8').read()
        assert f'{project}_записка.docx' in rep and '## Open' in rep
    finally:
        shutil.rmtree(pdir, ignore_errors=True)


if __name__ == '__main__':
    for n, f in list(globals().items()):
        if n.startswith('test_'):
            f()
            print('ok', n)
