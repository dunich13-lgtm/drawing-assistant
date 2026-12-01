---
name: project-facts
description: Project facts from a folder of drawings (Path 1 of the Drawing assistant) - vector PDFs, scanned PDFs, photos, plus the DWG facts if the project has them - merged into one fact sheet where every value has a source, and (after the user's OK) written as a note in the explanatory-note vault. Use when the user types /project-facts <project> <folder>, or asks for "the facts / data of this project", "read these PDFs / scans", or "make the fact sheet / vault note".
---

# /project-facts <project> <folder>

One command from a project folder to one fact sheet. Full reference: `docs/pipeline-project-facts.md`.
Spec: `specs/001-project-facts.md`.

## 1. Run
```powershell
python tools\project_facts.py <project> "<folder>" [--scale N] [--dwg-project P] [--compare-ee <EE_output>]
```
Exit 0 = done, 10 = it needs something (the STOP lines), other = error. Read `data/<project>/project_facts.md`.

## 2. When it stops (exit 10)
| STOP | What to do |
|---|---|
| scanned pages not read yet | YOU read them: open every tile in `data/<p>/scan_tiles/<page>/` (r0c0.png ...; `overview.png` for the layout), write what is legible into `data/<p>/scan_readings.json` (format in `tools/scan_reader.py`). Tiles overlap: count each room once. Unsure / overprinted values: `"unsure": true`. Never guess. Then rerun. |
| scale of a plan | ask the user (one question, 1:100 is common but never assumed); rerun with `--scale N` |
| no DWG fact sheet | only when the user wants the DWG merged: `/build-3d <dwg project>`, then `python tools\fact_sheet.py <dwg project>` |

## 3. Show the user
The sheet in short: building facts (address, plot, built-up area, GFA, floors, apartments, overall size), one line per
floor (level, rooms with written areas, doors, windows, dimensions), every **conflict** with both values and sources,
and every "please check" (values only a scan gave). Point to `data/<project>/project_facts.md`.

## 4. Vault note (only after the user's OK, each time)
```powershell
python tools\project_facts.py <project> "<folder>" ... --vault "C:\Users\Nino\Documents\Arch explanatory note" <note name>
```
It refuses while the sheet has open points, and never overwrites an existing note (`--overwrite` only when the user
says so). Fields in conflict stay empty and are named in the note.

## Rules (never break)
- Client scans are read by Claude only - never sent to Gemini / OpenRouter (CLAUDE.md: free tiers only for public data).
- `data/` is client data: never commit or upload it. DWGs are read-only.
- Nothing is guessed: a value the drawings do not hold is listed as missing; a scale no sheet gives is asked.
