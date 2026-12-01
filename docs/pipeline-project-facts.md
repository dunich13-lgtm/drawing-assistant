# Path 1: project facts from drawings (PDF, scans, DWG)

Spec: `specs/001-project-facts.md`. Skill: `/project-facts` (`.claude/skills/project-facts/SKILL.md`).
Revit from the DWG is a separate route: `tools/ee_export.py --run` (EE engine) + the EE builder via the Revit MCP.

## One command
`python tools/project_facts.py <project> <folder> [--scale N] [--dwg-project P] [--compare-ee DIR] [--vault VAULT NAME]`

| Step | Tool | What it does |
|---|---|---|
| 1. Inventory | `project_facts.inventory` | every file: type, pages (vector / scanned), reader |
| 2a. Vector PDFs | `tools/pdf_reader.py` | per page, see below; one PDF or a bundle of many sheets |
| 2b. Scans, photos | `tools/scan_reader.py` | full-resolution tiles; Claude reads them into `scan_readings.json`; all values "please check" |
| 2c. DWG | `/build-3d` + `tools/fact_sheet.py` | `data/<p>/fact_sheet.json` (title block, ЗП/РЗП texts, levels, openings, rooms via the EE engine) |
| 3. Combine | `tools/merge_facts.py` | one sheet: agree / conflict (both values) / one source only |
| 4. Vault note | `merge_facts.vault_note` | only with `--vault`, after the user's OK; never overwrites; refused while points are open |

Output: `data/<p>/project_facts.md` (inventory + merged facts), `pdf_facts.md` (every page), `merged_facts.md`.
Exit 10 = it needs the user or Claude: scans to read, a plan's scale (asked, never assumed; facades need none).

## What the PDF reader reads (vector pages)
- **Text:** the text layer (TrueType) and the SHX texts AutoCAD stores as hidden comments (PDFSHX). Broken font maps
  are decoded (Cyrillic shifted by 0x1D6, digits by 0x1D).
- **Title and kind:** the largest line with a title word (план / етаж / кота / фасада / разрез ...); a grid bubble is
  never the title. Level from the title or the SHX level mark next to it.
- **Scale:** "М 1:N" on the sheet, else asked (`--scale`).
- **Rooms:** each written area with the nearest room name; apartment totals (> 40 m2 next to an "Ап" label); РЗП texts.
- **Doors:** swing arcs (quarter circles, radius 0.55-1.3 m at the scale).
- **Windows:** tags (two numbers split by a window-layer leader) as the count; window-layer drawings grouped into
  windows as the check (tag leaders that join two windows are dropped first). Disagreement = "please check".
- **Dimensions:** numbers on dimension layers, each measured against its own line between the extension lines:
  gives the unit (cm / mm) and lists typed-over dimensions (written != drawn).
- **Overall size:** the longest written dimension chains; the wall-layer extents as the fallback (medium).
- **Level marks** on facades and sections; the building data table (address, ПИ, ЗП, floors, apartments).
- **Text documents** (explanatory note, specifications, КС: few lines, much text) are not taken for plans. Their
  building data is read as label + value (table, 'LABEL: value', or tab-aligned with blank lines): address, IDs,
  year built, ownership, sections, floors (residential / above ground), apartments / units, ЗП, РЗП with / without
  basement, volume, height, category, object, investor, part, phase ("застоена" typo and "кв. м" / "куб. м" included).
- **Schedules** ('СПЕЦИФИКАЦИЯ НА ДОГРАМА / ВРАТИ'): read by position - per type (П1, В2; Latin P/B too) the count per
  column, total, unit / total area, size. Inner check: columns that do not add up to the total. The type marks on the
  plans are checked against the schedules (a marked type no schedule lists). A schedule lists the project's joinery,
  so its total is not compared with all openings in the plans.
- **Scale** also from the title block ('МАЩАБ:' + '1:75').

## Scans (spec R4)
`scan_reader.py tiles` cuts each scan (a PDF page with only an image, or JPG/PNG/TIF) into 1100 px tiles with
150 px overlap, blank paper skipped, plus `overview.png`. Claude reads them in the session; readings are keyed by file
+ page and by an md5 of the image, so they follow the scan into a bundle. Client scans never go to Gemini.
Checked on 6 Venelin127 scans: room areas 48/48, 52/52, 52/52 equal to the vector PDFs (the misses were left out as
unsure: faint WC areas, one overprinted balcony label).

## Checks done (2026-12-01)
- Venelin127 (10 vector PDFs, one bundle): doors 55/52/52/52/0, windows 33/30/30/28/20 = the DXF via the EE engine.
- Benkovski (13 sheets plotted from the engine copies): levels 7/7; overall size 29.36 x 30.11 written vs
  29.45 x 30.2 from the DWG; ~80 % of dimensions agree with their lines.
- Benkovski real set (drawings + note + 2 schedules + КС): levels 8/8 and scales; ЗП 555 / РЗП 3424.5 / 3979.5 agree
  DWG = note; schedules 123 windows (25 types), 23 doors (12 types), one inner mismatch (П5: 16 vs 17).
- Venelin R4 real set: levels, 1:75, rooms, windows 2 floors equal / others close, overall size equal, 16 note facts.
- Door counts from swing arcs run above the DWG on real sheets (other arcs, double counting): both kept, "please check".

## Test PDFs
`tools/acad/acad_plot_pdf.ps1 -Drawing <copy> -Out <pdf> [-Scale 100] [-Window x0,y0,x1,y1]` plots a drawing copy (closed
without saving). Use `-Window` when the extents are wrong (a stray point far away). The PDF viewer may open each
plotted file and lock it: write to a new name then.

## Revit build (EE builder via the Revit MCP) - notes from the Benkovski rebuild (2026-12-01)
- New project: `revit.create_new_document` with the template
  `C:\Users\Nino\Downloads\CAB_Revit_Templates\CAB_Revit_Templates\Template_EE_Revit.rte` (newest). Not saved unless
  the user says so. The bridge's `doc` is the ACTIVE document: pick the target by title
  (`[x for x in doc.Application.Documents if x.Title == "Project1" and not x.PathName][0]`) and pass it to `Stage`.
- Stages in order: levels, walls_outer, slabs, walls_inner, columns, openings, roofs, attach, chimneys, stairs, rooms,
  verify. A few levels per call (the bridge times out after 30 s; stages are idempotent, so a rerun is safe).
- **Stairs raise a warning that blocks Revit** ("The Actual Run Width ... is less than the Minimum Run Width"): wrap
  the stairs (and rooms) calls in an `Application.FailuresProcessing` handler that calls
  `FailuresAccessor.DeleteAllWarnings()` (warnings only - errors still stop), and remove the handler afterwards.
- Benkovski result: walls 1250/1254, doors+windows 359/373, rooms 130/130, roof + 73 attached walls, 25 chimneys,
  17 stairs.

## Documents from the facts (spec 003)
One command: `python tools/project_documents.py <p> [--ks-reference <КС.pdf>]` (skill `/project-documents`) runs the
steps below and writes `<p>_документи.md` (made / to check / КС differences / on hold / open).

| Step | Tool | Output (data/<p>/documents/) |
|---|---|---|
| Note (.docx) | `tools/note_docx.py <p>` (office details once: `--office-from <real note.pdf>` -> data/_office/office.json) | `<p>_записка.docx` + `<p>_записка_източници.md` (checks, value -> source) |
| Revit export | in the bridge: `from System.IO import File; exec(File.ReadAllText(r"...\tools\revit\export_for_documents.py"))` (set PROJECT, DOC_TITLE) | `revit_openings / walls / roofs / floors.tsv` |
| Schedules | `tools/revit_schedules.py <p>` | `<p>_спецификации.xlsx` (model per size and floor; check against the PDF schedule) |
| КС rules | `tools/ks_rules.py <p> <reference КС.pdf>` (user answers: data/<p>/ks_rules_answers.json) | `ks_rules.md / .json` |
| КС quantities | `tools/ks_measure.py <p>` | `<p>_КС.xlsx` (ours, reference, difference; blue rows by hand) |

What the model can and cannot say (Benkovski, 2026-12-01):
- The model is the SURVEYED building: opening sizes are the openings, not the new frames, and the design's types
  (П1, П2 ...) are not in it. Schedules are compared by totals (windows 120 vs 123, -2.4 %); the type split is
  approximate (nearest size).
- Outer walls include party walls (калкан), which are not insulated: facade quantities come from the FACADE SHEETS
  (silhouette ±0.00 to the top floor level, minus the schedule's joinery): 1306 vs 1312 m2 (-0.5 %); scaffold to the
  height in the КС text (18 m): 1717 vs 1770 (-3.0 %). Roof 701 vs 685 (+2.4 %), chimneys 24 = 24.
- Not reliable yet: fire strips (+21 %), gutters (all eave sides vs the КС's), downpipes (only those drawn), the
  basement ceiling (+60 %), the plinth (no terrain mark).
