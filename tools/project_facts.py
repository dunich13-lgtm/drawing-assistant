"""Path 1 (spec 001 R1-R6): one command from a project folder to one fact sheet.

    python tools/project_facts.py <project> <folder> [--scale N] [--dwg-project P] [--compare-ee DIR]
    python tools/project_facts.py <project> <folder> ... --vault <vault folder> <note name>   (after the user's OK)

1. Inventory: every file in the folder (and below), its type, pages, and which reader handles it.
2. Readers:
   - vector PDF pages -> tools/pdf_reader.py (text, SHX texts, rooms, levels, doors, windows, dimensions, size);
   - scanned PDF pages and photos (JPG/PNG/TIF) -> tools/scan_reader.py: tiles for Claude to read; the readings
     (data/<project>/scan_readings.json) give their facts, all "please check";
   - DWG: read in AutoCAD by Path 2 (/build-3d) + tools/fact_sheet.py -> data/<dwg project>/fact_sheet.json, used
     when it exists (--dwg-project, default <project>); DXF: the EE engine's input, listed only.
3. Combine: tools/merge_facts.py -> one sheet; values that agree once with every source, conflicts with both.
4. Stops (exit 10) only for what it cannot know: a scale no sheet gives, scans not read yet.
Output: data/<project>/project_facts.md (+ pdf_facts.*, merged_facts.*). Nothing goes to the vault without --vault.
"""
import argparse
import collections
import hashlib
import json
import os
import sys

import pymupdf

sys.stdout.reconfigure(encoding='utf-8', errors='replace')
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, 'tools'))
import merge_facts  # noqa: E402
import pdf_reader  # noqa: E402
import scan_reader  # noqa: E402

IMAGES = ('.png', '.jpg', '.jpeg', '.tif', '.tiff')


def inventory(folder):
    """[(path, kind, pages, reader, note)] for every file under folder."""
    out = []
    for dp, _, fs in os.walk(folder):
        for f in sorted(fs):
            p = os.path.join(dp, f)
            ext = os.path.splitext(f)[1].lower()
            if ext == '.pdf':
                d = pymupdf.open(p)
                scans = sum(1 for pg in d if not pg.get_text().strip() and pg.get_images())
                kind = 'PDF' + (' (scanned)' if scans == d.page_count else f' ({scans} scanned pages)' if scans else ' (vector)')
                out.append((p, kind, d.page_count, 'pdf_reader' + (' + scan_reader' if scans else ''), ''))
            elif ext in IMAGES:
                out.append((p, 'image (scan / photo)', 1, 'scan_reader', ''))
            elif ext == '.dwg':
                out.append((p, 'DWG', None, 'Path 2 + fact_sheet', 'open it in AutoCAD: /build-3d, then tools/fact_sheet.py'))
            elif ext == '.dxf':
                out.append((p, 'DXF', None, 'EE engine', 'EE engine input (tools/ee_export.py --run); not read here'))
            else:
                out.append((p, ext or 'file', None, '-', 'not a drawing: skipped'))
    return out


def read_all(inv, scale, readings):
    """Pages of every PDF and image, in folder order (vector pages read as data, scans from the readings)."""
    pages, unread = [], []
    for p, kind, n, reader, _ in inv:
        ext = os.path.splitext(p)[1].lower()
        if ext == '.pdf':
            d = pymupdf.open(p)
            for i, pg in enumerate(d):
                page = pdf_reader.read_page(p, i, pg, scale, readings)
                pages.append(page)
                if page['kind'] == 'scan':
                    unread.append(f"{os.path.basename(p)} p{i + 1}")
        elif ext in IMAGES:
            fp = hashlib.md5(open(p, 'rb').read()).hexdigest()
            r = readings.get(f"{os.path.basename(p)} p1") or readings.get(fp)
            page = pdf_reader.scan_page(p, 0, None, r)
            pages.append(page)
            if page['kind'] == 'scan':
                unread.append(f"{os.path.basename(p)} p1")
    return pages, unread


def main():
    ap = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    ap.add_argument('project')
    ap.add_argument('folder')
    ap.add_argument('--scale', type=int, help='the scale for sheets that do not say it (the user\'s answer)')
    ap.add_argument('--dwg-project', help='the project whose DWG fact sheet to merge (default: <project>, if it has one)')
    ap.add_argument('--compare-ee', help='EE engine output of the same building: check every value against it')
    ap.add_argument('--vault', nargs=2, metavar=('VAULT', 'NAME'), help='write the note (only after the user\'s OK)')
    ap.add_argument('--overwrite', action='store_true', help='replace an existing vault note (only after the user\'s OK)')
    a = ap.parse_args()
    pdir = os.path.join(ROOT, 'data', a.project)
    if not os.path.isdir(a.folder):
        sys.exit(f'ERROR no such folder: {a.folder} - nothing written')
    inv = inventory(a.folder)
    if not any(r for _, _, _, r, _ in inv if r not in ('-',)):
        sys.exit(f'ERROR no drawings in {a.folder} - nothing written')
    os.makedirs(pdir, exist_ok=True)
    print(f'=== inventory: {len(inv)} files in {a.folder}')
    for p, kind, n, reader, note in inv:
        print(f"  {os.path.relpath(p, a.folder):45} {kind:28} {n if n else '':>3}  -> {reader} {note}")

    readings = scan_reader.load_readings(os.path.join(pdir, 'scan_readings.json'))
    pages, unread = read_all(inv, a.scale, readings)
    stops = []
    if unread:
        scan_reader.tiles(a.project, a.folder)          # tiles for every scan; readings already made are kept
        stops.append(f"{len(unread)} scanned page(s) not read yet ({', '.join(unread)}): Claude reads the tiles in "
                     f"data/{a.project}/scan_tiles/ and fills data/{a.project}/scan_readings.json, then rerun")
    ask = sorted({f"{p['file']} p.{p['page']}" for p in pages if p['kind'] == 'plan'        # only plans are measured
                  and p.get('facts', {}).get('scale', {}).get('confidence') == 'ask'})
    if ask:
        stops.append(f"scale of {', '.join(ask)}: no sheet says it - ask the user, rerun with --scale N")

    out = dict(project=a.project, folder=a.folder, pages=pages, questions=stops)
    json.dump(out, open(os.path.join(pdir, 'pdf_facts.json'), 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
    pdf_reader.write_md(pdir, out, a.compare_ee)
    dwg = a.dwg_project or (a.project if os.path.exists(os.path.join(pdir, 'fact_sheet.json')) else None)
    if dwg and not os.path.exists(os.path.join(ROOT, 'data', dwg, 'fact_sheet.json')):
        stops.append(f'no DWG fact sheet in data/{dwg}: run /build-3d and tools/fact_sheet.py {dwg} first')
        dwg = None
    M = merge_facts.merge(dwg, a.project, a.project)

    # ---- the one sheet: inventory + the merged facts
    L = [f'# Project facts: {a.project}', '', f'Folder: `{a.folder}`' + (f' · DWG facts: `data/{dwg}`' if dwg else ''), '',
         '## Files and readers', '', '| File | Type | Pages | Reader | Note |', '|---|---|---|---|---|']
    L += [f"| {os.path.relpath(p, a.folder)} | {k} | {n or ''} | {r} | {note} |" for p, k, n, r, note in inv]
    kinds = collections.Counter(p['kind'] for p in pages)
    L += ['', f"Pages read: {', '.join(f'{v} {k}' for k, v in sorted(kinds.items()))}." +
          (f" Scans read by AI: {sum(1 for p in pages if p.get('scan'))} (all their values: please check)." if any(p.get('scan') for p in pages) else '')]
    if stops:
        L += ['', '## Open - needed before the sheet is complete', ''] + [f'- {s}' for s in stops]
    merged = open(os.path.join(pdir, 'merged_facts.md'), encoding='utf-8').read().split('\n')
    L += [''] + ['#' + x if x.startswith('## ') else x for x in merged[1:]]
    L += ['', f'Details: `pdf_facts.md` (every page), `merged_facts.md`' + (', `fact_sheet.md` (DWG)' if dwg else '') + '.']
    open(os.path.join(pdir, 'project_facts.md'), 'w', encoding='utf-8').write('\n'.join(L) + '\n')
    n_conf = sum(r['status'] == 'conflict' for r in M['building']) + sum(r['status'] == 'conflict' for f in M['floors'] for r in f['rows'])
    print(f"=== pages: {dict(kinds)}; floors: {len(M['floors'])}; conflicts: {n_conf}")
    for s in stops:
        print('STOP', s)
    print('->', os.path.join(pdir, 'project_facts.md'))
    if a.vault and not stops:
        print('vault note:', merge_facts.vault_note(a.project, a.vault[0], a.vault[1], overwrite=a.overwrite))
    elif a.vault:
        print('vault note NOT written: the sheet still has open points')
    sys.exit(10 if stops else 0)


if __name__ == '__main__':
    main()
