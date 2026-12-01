"""Spec 003 R1 / NIN-25: the explanatory note (.docx) from the merged facts, laid out like the user's real note.

    python tools/note_docx.py <project> [--office data/_office/office.json]
    python tools/note_docx.py --office-from <reference note .pdf>      (once: the office details from a real note)

Structure (from ZAPISKA_Benkovski R5): office header on every page; cover (object, investor, part, phase, consulting
specialists, place / year, designer); contents; the note: source documents, purpose, technical data (facts, each with
a numbered source), description, condition, design solution, materials and colours, prepared by; then "За проверка"
(conflicts, values only one source gave, values not found) and "Източници" (the numbered sources).
Facts come only from data/<project>/merged_facts.json. Prose sections are yellow placeholders until NIN-26 drafts
them; a missing value is a yellow "[няма в чертежите]". Output: data/<project>/documents/<project>_записка.docx.
"""
import argparse
import datetime
import json
import os
import re
import sys

from docx import Document
from docx.enum.text import WD_BREAK, WD_COLOR_INDEX
from docx.shared import Pt

sys.stdout.reconfigure(encoding='utf-8', errors='replace')
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OFFICE = os.path.join(ROOT, 'data', '_office', 'office.json')     # the user's office details: local, not committed
FONT = 'Times New Roman'
MISSING = '[няма в чертежите]'
DRAFT = '[проект – моля проверете]'

# technical data rows: (label in the note, fact names in merged_facts.json, first one found wins, unit)
TECH = [
    ('Застроена площ', ['built-up area, m2'], 'кв. м'),
    ('Разгъната застроена площ по ЗУТ', ['GFA without basement, m2'], 'кв. м'),
    ('Разгъната застроена площ със сутерен', ['GFA with basement, m2'], 'кв. м'),
    ('Застроен обем', ['built volume, m3'], 'куб. м'),
    ('Категория на строежа', ['construction category'], ''),
    ('Година на построяване', ['year built'], 'г.'),
    ('Вид собственост', ['ownership'], ''),
    ('Височина на сградата', ['height, m'], 'м'),
    ('Брой етажи', ['floors (as written)', 'floors above ground', 'floors'], ''),
    ('Брой самостоятелни обекти', ['separate units (самостоятелни обекти)', 'apartments'], ''),
    ('Идентификатор', ['building / plot identifiers', 'plot (ПИ)'], ''),
]
PROSE = ['Описание на сградата', 'Състояние на сградата', 'Проектно решение', 'Материали и цветово решение']


def office_from(pdf):
    """The office details from a real note's cover: company, address line, consulting specialists, designer, city."""
    import pymupdf
    pg = pymupdf.open(pdf)[0]
    lines = [ln.strip() for ln in pg.get_text().split('\n') if ln.strip()]
    company = lines[0]
    addr = next((ln for ln in lines if ln.lower().startswith('адрес')), '')
    i = next((n for n, ln in enumerate(lines) if ln.startswith('Съгласували')), None)
    specs, part = [], None
    for ln in lines[i + 1:] if i is not None else []:
        if re.match(r'\d{4}\s*г', ln):
            break
        m = re.match(r'(Част [^:]+):\s*(.*)', ln)
        if m:
            part = m.group(1)
            ln = m.group(2)
        name = re.sub(r'[.…\s]+$', '', re.sub(r'\s{2,}.*', '', ln)).strip()
        if part and re.match(r'(инж|арх)\.', name):
            specs.append([part, name])
            part = None
    text = pg.get_text()
    designer = re.search(r'/\s*(арх\.[^/\n]+?)\s*/?$', text, re.M) or re.search(r'Проектант:.*?\n\s*/?(арх\.?\s*[^\n/]+)', text)
    if not designer:
        designer = re.search(r'/(арх\.\s*\S+[^\n]*)', text)
    city = re.search(r'\n\s*(гр\.\s*[А-Яа-я]+)\s', text)
    return dict(company=company, address=addr, specialists=specs,
                designer=designer.group(1).strip(' /') if designer else '', city=city.group(1) if city else '',
                source=os.path.basename(pdf))


class Sources:
    """Numbered sources: [n] after a value, listed at the end."""
    def __init__(self):
        self.items = []

    def ref(self, src):
        if src not in self.items:
            self.items.append(src)
        return f'[{self.items.index(src) + 1}]'


def run(par, text, bold=False, size=12, mark=False, sup=False):
    r = par.add_run(text)
    r.bold, r.font.size, r.font.name = bold, Pt(size), FONT
    if mark:
        r.font.highlight_color = WD_COLOR_INDEX.YELLOW
    if sup:
        r.font.superscript = True
    return r


def facts_index(M):
    by = {}
    for r in M['building']:
        by.setdefault(r['fact'], r)
    return by


def value_of(r):
    """(text, sources) of a merged row, or None when it is in conflict / empty."""
    if not r or r['status'] == 'conflict' or r.get('value') in (None, '', []):
        return None
    v = r['value']
    if isinstance(v, list):
        v = ', '.join(str(x) for x in v)
    elif isinstance(v, float):
        v = f'{v:.2f}'.rstrip('0').rstrip('.') if v != int(v) else f'{v:.2f}'
    return str(v), r.get('sources', [])


def sentence(x):
    """Upper-case drawing text as a sentence: first letter capital, Cyrillic words lower case, EPS / XPS / U= kept."""
    words = []
    for w in x.split(' '):
        keep = re.fullmatch(r'[A-Z]{2,}\d*|U=.*|EI\d+|[A-Z]\d+', w) or re.search(r'\d', w)
        words.append(w if keep else w.lower())
    s = ' '.join(words).strip()
    return s[:1].upper() + s[1:]


def draft_paragraph(doc, text, sources, S):
    """One drafted paragraph: the draft mark first, then the text, then its sources."""
    p = doc.add_paragraph()
    run(p, DRAFT + ' ', mark=True, size=10)
    run(p, text)
    for s in dict.fromkeys(sources):
        run(p, S.ref(s), size=9, sup=True)
    return p


def bullet(doc, text, source, S):
    p = doc.add_paragraph(style='List Bullet')
    run(p, text)
    run(p, S.ref(source), size=9, sup=True)


def draft_prose(doc, M, fact, S, P):
    """Spec 003 D2 / NIN-26: the prose sections drafted ONLY from what the drawings and documents say, every paragraph
    marked as a draft with its sources; what the drawings do not show stays a marked gap."""
    D = M.get('design', {})
    # --- description: from the facts
    run(doc.add_paragraph(), 'Описание на сградата:', bold=True)
    parts, srcs = [], []
    for names, tmpl in ((['address (documents)', 'address (streets)'], 'Сградата се намира на адрес {}.'),
                        (['year built'], 'Въведена е в експлоатация през {} г.'),
                        (['floors (as written)'], 'Брой етажи: {}.'),
                        (['sections / entrances'], 'Секции / входове: {}.'),
                        (['separate units (самостоятелни обекти)', 'apartments'], 'В сградата има общо {} самостоятелни обекта.'),
                        (['height, m'], 'Височината на сградата е {} м.')):
        v = fact(names)
        if v:
            parts.append(tmpl.format(v[0]))
            srcs += v[1]
    levels = sorted({p['facts']['level']['value'] for p in P['pages'] if p['kind'] == 'plan' and 'level' in p['facts']})
    if levels:
        parts.append('Етажите са на коти ' + ', '.join(f'{x:+.2f}'.replace('+0.00', '±0.00') for x in levels) + '.')
        srcs.append('plan titles (PDF)')
    if parts:
        draft_paragraph(doc, ' '.join(parts), srcs, S)
    run(doc.add_paragraph(), f'{DRAFT} Конструкция, покрив, инсталации: не се виждат от чертежите - попълват се от '
                             'обследването / техническия паспорт.', mark=True)

    # --- condition: not in drawings
    run(doc.add_paragraph(), 'Състояние на сградата:', bold=True)
    leg = [x for x, _ in D.get('legend', [])]
    p = doc.add_paragraph()
    run(p, f'{DRAFT} Състоянието не се вижда от чертежите - попълва се от огледа / обследването за ЕЕ.', mark=True)
    if any('ЗАСНЕМАНЕ' in x for x in leg):
        src = next(s for x, s in D['legend'] if 'ЗАСНЕМАНЕ' in x)
        draft_paragraph(doc, 'На плановете е отбелязана съществуващата дограма (по заснемане) и новата дограма.', [src], S)

    # --- design solution: legend, details, joinery
    run(doc.add_paragraph(), 'Проектно решение:', bold=True)
    ins = [(x, s) for x, s in D.get('legend', []) if re.search(r'd\s*=|ИЗОЛАЦ', x)]
    if ins:
        draft_paragraph(doc, 'Проектът предвижда следните топлоизолационни мерки (по легендата на плановете):', [], S)
        for x, s in ins:
            bullet(doc, sentence(x) + ';', s, S)
    if D.get('details'):
        draft_paragraph(doc, 'Изпълнението е показано в детайлите:', [], S)
        for x, s in D['details']:
            bullet(doc, sentence(x) + ';', s, S)
    if D.get('joinery'):
        draft_paragraph(doc, 'Новата дограма и вратите (по спецификациите):', [], S)
        for j in D['joinery']:
            bullet(doc, f"{', '.join(j['types'])}: {j['description']};", j['source'], S)
    if not (ins or D.get('details') or D.get('joinery')):
        run(doc.add_paragraph(), f'{DRAFT} Чертежите не показват мерки - попълва се от проектанта.', mark=True)
    run(doc.add_paragraph(), f'{DRAFT} Мерки по други части (напр. ОВК, ВиК, електро - слънчеви колектори, осветление) '
                             'не се виждат от архитектурните чертежи - попълват се от проектанта.', mark=True)

    # --- materials and colours
    run(doc.add_paragraph(), 'Материали и цветово решение:', bold=True)
    mats = D.get('materials', []) + [(x, s) for x, s in D.get('legend', []) if re.search(r'МАЗИЛКА', x) and (x, s) not in D.get('materials', [])]
    if mats:
        draft_paragraph(doc, 'Фасадните покрития (по чертежите):', [], S)
        for x, s in mats:
            bullet(doc, sentence(x) + ';', s, S)
    else:
        run(doc.add_paragraph(), f'{DRAFT} Чертежите не показват материали и цветове - попълва се от проектанта.', mark=True)


def build(project, office):
    pdir = os.path.join(ROOT, 'data', project)
    M = json.load(open(os.path.join(pdir, 'merged_facts.json'), encoding='utf-8'))
    by = facts_index(M)
    S = Sources()
    doc = Document()
    st = doc.styles['Normal']
    st.font.name, st.font.size = FONT, Pt(12)

    def fact(names):
        for n in names:
            v = value_of(by.get(n))
            if v:
                return v
        return None

    obj = fact(['project (object)'])
    addr = fact(['address (documents)', 'address (streets)'])
    ids = fact(['building / plot identifiers', 'plot (ПИ)'])
    title_line = obj[0] if obj else ('Обект с адрес ' + addr[0] if addr else MISSING)

    # header on every page: office + object
    hp = doc.sections[0].header.paragraphs[0]
    run(hp, office.get('company', ''), bold=True, size=14)
    run(doc.sections[0].header.add_paragraph(), office.get('address', ''), size=8)
    run(doc.sections[0].header.add_paragraph(), title_line, bold=True, size=10)

    # cover
    p = doc.add_paragraph()
    run(p, 'ОБЕКТ: ', bold=True, size=14)
    run(p, title_line, bold=True, size=14, mark=not obj)
    if obj:
        run(p, S.ref(obj[1][0]), size=9, sup=True)
    for label, names, default in (('ВЪЗЛОЖИТЕЛ:', ['investor'], None), ('ЧАСТ:', ['part'], 'АРХИТЕКТУРА'),
                                  ('ФАЗА:', ['phase'], None)):
        p = doc.add_paragraph()
        run(p, label + ' ', bold=True)
        v = fact(names)
        if v:
            run(p, v[0], bold=True)
            run(p, S.ref(v[1][0]), size=9, sup=True)
        else:
            run(p, default or MISSING, bold=True, mark=not default)
    if office.get('specialists'):
        p = doc.add_paragraph()
        run(p, 'Съгласували специалисти:', bold=True)
        for part, name in office['specialists']:
            run(doc.add_paragraph(), f'{part}: {name}  ………………………………')
    p = doc.add_paragraph()
    run(p, f"{datetime.date.today().year} г.    {office.get('city', '')}    Проектант: ………………  /{office.get('designer', '')}/")
    p.add_run().add_break(WD_BREAK.PAGE)

    # contents (the drawing list from the PDF pages that were read)
    P = json.load(open(os.path.join(pdir, 'pdf_facts.json'), encoding='utf-8'))
    levels = sorted({p['facts']['level']['value'] for p in P['pages'] if p['kind'] == 'plan' and 'level' in p['facts']})
    run(doc.add_paragraph(), 'СЪДЪРЖАНИЕ:', size=14)
    for n, t in enumerate(['Челен лист', 'Съдържание', 'Проектантска правоспособност', 'Застраховка на проектанта',
                           'Обяснителна записка', 'Спецификация', 'Количествена сметка', 'Чертежи'], 1):
        run(doc.add_paragraph(), f'{n}. {t};')
    if levels:
        run(doc.add_paragraph(), '   Планове на кота ' + ', '.join(f'{x:+.2f}'.replace('+0.00', '±0.00') for x in levels))
    for kind, t in (('section', 'Разрези'), ('facade', 'Фасади')):
        if any(p['kind'] == kind for p in P['pages']):
            run(doc.add_paragraph(), '   ' + t)
    doc.paragraphs[-1].add_run().add_break(WD_BREAK.PAGE)

    # the note
    run(doc.add_paragraph(), 'ОБЯСНИТЕЛНА ЗАПИСКА', bold=True, size=14)
    p = doc.add_paragraph()
    run(p, 'Настоящият проект е разработен въз основа на: ')
    run(p, DRAFT + ' (изходни документи - напр. техническа спецификация, доклад от обследване за ЕЕ, технически паспорт)', mark=True)
    run(doc.add_paragraph(), 'Цел на проекта:', bold=True)
    p = doc.add_paragraph()
    run(p, (f'Подобряване на енергийните характеристики на сградата с адрес {addr[0]}' if addr else MISSING) + '. ', mark=not addr)
    run(p, DRAFT, mark=True)

    run(doc.add_paragraph(), 'Технически показатели на сградата:', bold=True)
    tb = doc.add_table(rows=0, cols=2)
    tb.style = 'Table Grid'
    found = {}
    for label, names, unit in TECH:
        c = tb.add_row().cells
        run(c[0].paragraphs[0], label + ':')
        v = fact(names)
        if v:
            run(c[1].paragraphs[0], f'{v[0]} {unit}'.strip() + ';')
            run(c[1].paragraphs[0], S.ref('; '.join(v[1])), size=9, sup=True)
            found[label] = v[0]
        else:
            run(c[1].paragraphs[0], MISSING, mark=True)

    draft_prose(doc, M, fact, S, P)
    p = doc.add_paragraph()
    run(p, f"Изготвил: …………………………………………….   {office.get('designer', '')}", size=11)

    # appendix: what needs checking, and the sources
    doc.add_paragraph().add_run().add_break(WD_BREAK.PAGE)
    run(doc.add_paragraph(), 'За проверка', bold=True, size=14)
    checks = [r for r in M['building'] if r['status'] == 'conflict' or r.get('confidence') == 'please check']
    for r in checks:
        if r['status'] == 'conflict':
            t = f"{r['fact']}: DWG {r['dwg']['value']} ({r['dwg']['source']}) / PDF {r['pdf']['value']} ({r['pdf']['source']})"
        else:
            t = f"{r['fact']}: {r.get('value')} - само от сканиране, моля проверете"
        run(doc.add_paragraph(style='List Bullet'), t, size=10)
    missing = [label for label, _, _ in TECH if label not in found]
    if missing:
        run(doc.add_paragraph(style='List Bullet'), 'Липсват в чертежите: ' + ', '.join(missing), size=10)
    if not checks and not missing:
        run(doc.add_paragraph(), 'Няма разминавания между източниците.', size=10)
    run(doc.add_paragraph(), 'Източници', bold=True, size=14)
    for n, s in enumerate(S.items, 1):
        run(doc.add_paragraph(), f'[{n}] {s}', size=9)

    out = os.path.join(pdir, 'documents')
    os.makedirs(out, exist_ok=True)
    path = os.path.join(out, f'{project}_записка.docx')
    doc.save(path)
    return path, found, missing, checks


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('project', nargs='?')
    ap.add_argument('--office', default=OFFICE)
    ap.add_argument('--office-from', help='take the office details from a real note (PDF) once')
    a = ap.parse_args()
    if a.office_from:
        o = office_from(a.office_from)
        os.makedirs(os.path.dirname(OFFICE), exist_ok=True)
        json.dump(o, open(OFFICE, 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
        print('office details ->', OFFICE, json.dumps(o, ensure_ascii=False))
        if not a.project:
            return
    office = json.load(open(a.office, encoding='utf-8')) if os.path.exists(a.office) else {}
    if not office:
        print('NOTE no office details yet: --office-from <a real note .pdf> (header and cover stay empty)')
    path, found, missing, checks = build(a.project, office)
    print(f'facts filled: {len(found)}/{len(TECH)}; missing: {missing}; to check: {len(checks)}')
    print('->', path)


if __name__ == '__main__':
    main()
