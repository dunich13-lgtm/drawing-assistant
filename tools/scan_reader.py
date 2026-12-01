"""Path 1 / NIN-23: facts from scanned or photographed drawings (spec 001 R4).

A page with no text layer and an image on it is a scan (tools/pdf_reader.py says so). A scan cannot be read as
data, so it is READ BY AN AI and every value is marked "please check":
  - client drawings: read by Claude in the session (nothing leaves the machine except to Claude);
  - test / public drawings only could go to the free Gemini tier (CLAUDE.md: never client data). Not built yet:
    every scan so far is a client drawing, so this tool never sends anything anywhere.

Steps:
  1. tiles:   python tools/scan_reader.py tiles <project> <folder or PDF/JPG/PNG>
              -> data/<project>/scan_tiles/<page>/r<row>c<col>.png (full resolution, overlapping, blank tiles skipped)
                 + scan_tiles/index.json and an empty data/<project>/scan_readings.json to fill in
  2. read:    Claude opens the tiles and writes what is on them into scan_readings.json (format below) - only
              what is legible; anything unsure gets "unsure": true. Nothing is guessed.
  3. collect: tools/pdf_reader.py merges scan_readings.json into pdf_facts.json (confidence "please check"),
              so --compare-ee and tools/merge_facts.py treat scans like the other sources.

scan_readings.json: {"<file> p<page>": {"kind": "plan|facade|section|other", "title": "...", "level": 2.78,
   "level_marks": [...], "rooms": [{"name": "кухня", "area_m2": 8.25, "tile": "r1c2", "unsure": false}],
   "gfa_written": [{"area_m2": 214.37, "text": "..."}], "data_table": {...}, "notes": "..."}}
"""
import hashlib
import json
import os
import sys

import pymupdf

sys.stdout.reconfigure(encoding='utf-8', errors='replace')
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TILE = 1100          # px per tile side (full scan resolution: ~200 dpi on A3 -> 2 mm text is ~16 px high)
OVERLAP = 150


def fingerprint(doc, xref):
    """The scan's identity: a hash of its image bytes, so a reading follows the scan into a bundle or a renamed file."""
    return hashlib.md5(doc.xref_stream_raw(xref)).hexdigest()


def scan_pages(src):
    """(name, pixmap) of every scanned page: PDF pages with no text layer and an image, or image files."""
    files = [src] if os.path.isfile(src) else sorted(os.path.join(src, f) for f in os.listdir(src))
    for f in files:
        ext = os.path.splitext(f)[1].lower()
        if ext in ('.png', '.jpg', '.jpeg', '.tif', '.tiff'):
            yield f"{os.path.basename(f)} p1", pymupdf.Pixmap(f), hashlib.md5(open(f, 'rb').read()).hexdigest()
        elif ext == '.pdf':
            d = pymupdf.open(f)
            for i, pg in enumerate(d):
                if pg.get_text().strip() or not pg.get_images():
                    continue                                            # vector page: pdf_reader reads it as data
                xref = pg.get_images()[0][0]
                pix = pymupdf.Pixmap(d, xref)                           # the scan at its own resolution
                if pix.n - pix.alpha > 3:
                    pix = pymupdf.Pixmap(pymupdf.csRGB, pix)
                yield f"{os.path.basename(f)} p{i + 1}", pix, fingerprint(d, xref)


def ink_box(pix, step=8, white=200):
    """Bounding box of the drawing on the sheet (pixels darker or more coloured than paper), sampled."""
    w, h, n = pix.width, pix.height, pix.n
    s = pix.samples
    xs, ys = [], []
    for y in range(0, h, step):
        row = y * pix.stride
        for x in range(0, w, step):
            p = s[row + x * n: row + x * n + 3]
            if len(p) == 3 and (min(p) < white or max(p) - min(p) > 60):
                xs.append(x); ys.append(y)
    if not xs:
        return None
    # ignore the punched holes / scanner edges: the outer 2 % on each side
    xs = sorted(xs); ys = sorted(ys)
    k = max(1, len(xs) // 200)
    return max(0, xs[k] - 20), max(0, ys[k] - 20), min(w, xs[-k] + 20), min(h, ys[-k] + 20)


def tiles(project, src):
    out = os.path.join(ROOT, 'data', project, 'scan_tiles')
    os.makedirs(out, exist_ok=True)
    index = {}
    for name, pix, fp in scan_pages(src):
        box = ink_box(pix) or (0, 0, pix.width, pix.height)
        x0, y0, x1, y1 = box
        d = os.path.join(out, name.replace(' ', '_').replace('.', '_'))
        os.makedirs(d, exist_ok=True)
        ov = os.path.join(d, 'overview.png')                           # the whole sheet, 1600 px wide
        doc = pymupdf.open()
        pg = doc.new_page(width=pix.width, height=pix.height)
        pg.insert_image(pg.rect, pixmap=pix)
        pg.get_pixmap(matrix=pymupdf.Matrix(1600 / pix.width, 1600 / pix.width)).save(ov)
        names = []
        r = 0
        y = y0
        while y < y1:
            c, x = 0, x0
            while x < x1:
                clip = pymupdf.Rect(x, y, min(x + TILE, x1), min(y + TILE, y1))
                tp = pg.get_pixmap(clip=clip)
                if ink_share(tp) > 0.002:                               # skip blank paper
                    fn = f"r{r}c{c}.png"
                    tp.save(os.path.join(d, fn))
                    names.append(fn)
                x += TILE - OVERLAP
                c += 1
            y += TILE - OVERLAP
            r += 1
        index[name] = dict(fingerprint=fp, folder=os.path.relpath(d, ROOT), size_px=[pix.width, pix.height], drawing_box_px=list(box),
                           tiles=names)
        print(f"{name}: {pix.width}x{pix.height} px, drawing {x1 - x0}x{y1 - y0} px -> {len(names)} tiles in {d}")
    json.dump(index, open(os.path.join(out, 'index.json'), 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
    rp = os.path.join(ROOT, 'data', project, 'scan_readings.json')
    if not os.path.exists(rp):
        json.dump({k: {} for k in index}, open(rp, 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
        print('->', rp, '(to fill in: what each scan shows)')


def ink_share(pix, step=6):
    s, n, hits, tot = pix.samples, pix.n, 0, 0
    for y in range(0, pix.height, step):
        row = y * pix.stride
        for x in range(0, pix.width, step):
            p = s[row + x * n: row + x * n + 3]
            tot += 1
            if len(p) == 3 and (min(p) < 170 or max(p) - min(p) > 80):
                hits += 1
    return hits / max(tot, 1)


def load_readings(path):
    """{key or fingerprint: reading}: each reading under its page key and under its scan's fingerprint (from the
    tiles index next to it), so pdf_reader finds it in a bundle too."""
    if not os.path.exists(path):
        return {}
    R = json.load(open(path, encoding='utf-8'))
    ip = os.path.join(os.path.dirname(path), 'scan_tiles', 'index.json')
    for k, v in (json.load(open(ip, encoding='utf-8')) if os.path.exists(ip) else {}).items():
        if k in R and v.get('fingerprint'):
            R[v['fingerprint']] = R[k]
    return R


if __name__ == '__main__':
    if len(sys.argv) == 4 and sys.argv[1] == 'tiles':
        tiles(sys.argv[2], sys.argv[3])
    else:
        sys.exit(__doc__)
