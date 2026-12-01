"""Tests for tools/note_docx.py (NIN-25): facts with sources, gaps and conflicts marked. Run: python tests/test_note_docx.py"""
import json
import os
import shutil
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'tools'))
sys.stdout.reconfigure(encoding='utf-8')
import docx  # noqa: E402
import note_docx as N  # noqa: E402


def test_facts_filled_missing_marked_conflict_listed():
    project = '_test_note_docx'
    pdir = os.path.join(N.ROOT, 'data', project)
    os.makedirs(pdir, exist_ok=True)
    try:
        M = dict(building=[
            dict(fact='built-up area, m2', value=555.0, status='agree', confidence='high', sources=['DWG text', 'note p.4']),
            dict(fact='investor', value='ОБЩИНА X', status='PDF only', confidence='high', sources=['note p.1']),
            dict(fact='height, m', status='conflict', confidence='please check',
                 dwg=dict(value=19.9, source='facades'), pdf=dict(value=20.4, source='note p.4')),
        ], floors=[], design=dict(
            legend=[['ТОПЛОИЗОЛАЦИЯ ФАСАДНИ СТЕНИ - EPS d = 15 cm', 'plan p.2']], details=[['ТОПЛОИЗОЛИРАНЕ ПО ВЪНШНИ СТЕНИ', 'detail p.15']],
            layers=[], materials=[['силиконова мазилка цвят по мостра', 'facade p.14']],
            joinery=[dict(kind='windows', types=['П1', 'П2'], description='PVC дограма U=1,20W/m2K', source='schedule')]))
        json.dump(M, open(os.path.join(pdir, 'merged_facts.json'), 'w', encoding='utf-8'), ensure_ascii=False)
        json.dump(dict(pages=[]), open(os.path.join(pdir, 'pdf_facts.json'), 'w', encoding='utf-8'))
        path, found, missing, checks = N.build(project, dict(company='ОФИС', designer='арх. Х'))
        d = docx.Document(path)
        rows = {r.cells[0].text.rstrip(':'): r.cells[1].text for r in d.tables[0].rows}
        assert rows['Застроена площ'] == '555.00 кв. м;'                   # no source marks in the note itself
        assert rows['Височина на сградата'] == N.MISSING                  # in conflict: not filled, listed instead
        text = '\n'.join(p.text for p in d.paragraphs)
        side = open(os.path.join(pdir, 'documents', f'{project}_записка_източници.md'), encoding='utf-8').read()
        assert 'ВЪЗЛОЖИТЕЛ: ОБЩИНА X' in text and 'Източници' not in text and 'За проверка' not in text
        assert 'height, m: DWG 19.9' in side and '| Застроена площ | DWG text; note p.4 |' in side
        assert [p.text for p in d.sections[0].header.paragraphs] == ['ОФИС', '']      # no object line in the header
        assert 'Височина на сградата' in missing and len(checks) == 1
        assert 'Топлоизолация фасадни стени - EPS d = 15 cm;' in text and 'П1, П2: PVC дограма U=1,20W/m2K;' in text
        assert 'Силиконова мазилка цвят по мостра;' in text
        assert text.count(N.DRAFT) >= 4                                 # every drafted paragraph is marked
    finally:
        shutil.rmtree(pdir, ignore_errors=True)


if __name__ == '__main__':
    for n, f in list(globals().items()):
        if n.startswith('test_'):
            f()
            print('ok', n)
