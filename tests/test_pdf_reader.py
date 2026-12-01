"""Tests for tools/pdf_reader.py window counting and broken-font digits (NIN-22). Run: python tests/test_pdf_reader.py"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'tools'))
sys.stdout.reconfigure(encoding='utf-8')
import pymupdf  # noqa: E402
import pdf_reader as R  # noqa: E402


def page_with(layers):
    """A one-page PDF; layers = {layer name: [draw(page, oc)]}."""
    doc = pymupdf.open()
    pg = doc.new_page(width=842, height=595)
    for name, draws in layers.items():
        oc = doc.add_ocg(name)
        for d in draws:
            d(pg, oc)
    return pymupdf.open('pdf', doc.tobytes())[0]


def window(x, y, oc_pg=None):
    """A window 1.5 m long, 0.25 m deep at 1:100 (paper mm -> points), with its leader across it."""
    k = 72 / 25.4

    def draw(pg, oc):
        for dy in (0, 0.8, 1.7, 2.5):
            pg.draw_line((x * k, (y + dy) * k), ((x + 15) * k, (y + dy) * k), oc=oc, width=0.2)
        pg.draw_line(((x + 7.5) * k, (y - 6) * k), ((x + 7.5) * k, (y + 9) * k), oc=oc, width=0.2)   # tag leader
    return draw


def tag(x, y):
    k = 72 / 25.4

    def draw(pg, oc):
        pg.insert_text(((x + 4) * k, (y - 3) * k), '150', fontsize=7, rotate=90)    # turned, either side of the leader
        pg.insert_text(((x + 10) * k, (y - 3) * k), '120', fontsize=7, rotate=90)
    return draw


def test_broken_font_digits():
    assert R.fix_cyrillic(chr(0x14) + chr(0x18) + chr(0x13)) == '150'
    assert R.fix_cyrillic('140') == '140'


def test_windows_counted_from_tags_and_drawings():
    pg = page_with({'100-Прозорци': [window(50, 50), window(100, 50), window(150, 120)], 'text': [tag(50, 50), tag(100, 50)]})
    assert R.window_bodies(pg, 100) == 3
    assert R.window_tags(pg, R.page_texts(pg)) == 2       # the third window has no tag


def test_door_tags_not_windows():
    pg = page_with({'090-Врати': [window(50, 50)], 'text': [tag(50, 50)]})
    assert R.window_tags(pg, R.page_texts(pg)) is None
    assert R.window_bodies(pg, 100) is None


def scan_pdf(path):
    """A one-page 'scan': no text layer, one image."""
    pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 60, 40), False)
    pix.clear_with(200)
    doc = pymupdf.open()
    pg = doc.new_page(width=842, height=595)
    pg.insert_image(pg.rect, pixmap=pix)
    doc.save(path)
    return pymupdf.open(path)


def test_scan_reading_found_by_fingerprint_and_marked_please_check():
    import json
    import tempfile
    import scan_reader
    d = tempfile.mkdtemp()
    doc = scan_pdf(os.path.join(d, 'Scan-1.pdf'))
    fp = scan_reader.fingerprint(doc, doc[0].get_images()[0][0])
    os.makedirs(os.path.join(d, 'scan_tiles'))
    json.dump({'Scan-1.pdf p1': {'fingerprint': fp}}, open(os.path.join(d, 'scan_tiles', 'index.json'), 'w'))
    json.dump({'Scan-1.pdf p1': {'kind': 'plan', 'title': 'ПЛАН КОТА +2,78', 'level': 2.78,
                                 'rooms': [{'name': 'кухня', 'area_m2': 8.25}, {'name': 'балкон', 'area_m2': 9.75, 'unsure': True}]}},
              open(os.path.join(d, 'scan_readings.json'), 'w', encoding='utf-8'), ensure_ascii=False)
    readings = scan_reader.load_readings(os.path.join(d, 'scan_readings.json'))
    out = R.read_page('bundle.pdf', 4, doc[0], None, readings)          # another name and page: found by fingerprint
    assert out['kind'] == 'plan' and out['facts']['level']['value'] == 2.78
    assert out['facts']['level']['confidence'] == 'please check'
    assert [r['area_written_m2'] for r in out['facts']['rooms']['value']] == [8.25]     # the unsure one is left out
    assert len(out['facts']['rooms']['unsure']) == 1


def test_scan_without_reading_is_only_listed():
    import tempfile
    doc = scan_pdf(os.path.join(tempfile.mkdtemp(), 'Scan-2.pdf'))
    out = R.read_page('Scan-2.pdf', 0, doc[0], None, {})
    assert out['kind'] == 'scan' and out['facts'] == {} and 'scan_reader' in out['note']


def test_document_facts_label_then_value():
    text = chr(10).join([
        'ОБЕКТ: Ремонт на сграда',
        'ВЪЗЛОЖИТЕЛ: ОБЩИНА X',
        'ФАЗА: ТЕХНИЧЕСКИ ПРОЕКТ',
        'Данни за сградата:',
        'Административен адрес',
        'гр. X, ул. Y № 5',
        'Година на построяване',
        '1974 г.',
        'Брой етажи',
        'полуподземен етаж, 4 жилищни етажа',
        'Брой апартаменти',
        '16 (тристайни)',
        'Застроена площ',
        'Разгъната застроена площ',
        '2 138 м²',
        'Височина',
        '14,47 м',
        'Категория на строежа',
        'IV (четвърта)',
    ])
    f = R.document_facts(text)
    assert f['investor'] == 'ОБЩИНА X' and f['phase'] == 'ТЕХНИЧЕСКИ ПРОЕКТ'
    assert f['address'] == 'гр. X, ул. Y № 5' and f['year_built'] == 1974 and f['floors'] == 4
    assert f['apartments'] == 16 and f['gfa_m2'] == 2138.0 and f['height_m'] == 14.47
    assert 'built_up_m2' not in f                      # its cell is empty: nothing is taken from the next label


def test_document_facts_tab_aligned_note():
    text = chr(10).join([
        'Технически показатели на сградата:',
        'Застроена площ:  ',
        ' ',
        ' ',
        '   ',
        '555.00 кв. м; ',
        ' ',
        'Разгъната застоена площ по ЗУТ: ',
        ' ',
        '3424.50 кв. м; ',
        'Разгъната застроена площ със сутерен:             3979.50 кв. м; ',
        'Застроен обем: ',
        ' ',
        '           11229.54 куб .м ',
        'Брой етажи:  ',
        'седем, от които 6 надземни и 1 полуподземен ',
        ' ',
        'Oписание на сградата: ',
        'В сградата има общо 22 отделни обекта.',
    ])
    f = R.document_facts(text)
    assert f['built_up_m2'] == 555.0 and f['gfa_m2'] == 3424.5 and f['gfa_with_basement_m2'] == 3979.5
    assert f['volume_m3'] == 11229.54 and f['floors_above_ground'] == 6 and f['units'] == 22


if __name__ == '__main__':
    for n, f in list(globals().items()):
        if n.startswith('test_'):
            f()
            print('ok', n)
