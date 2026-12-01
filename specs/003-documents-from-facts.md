# 003 — Documents from the facts: explanatory note, door/window schedules, BOQ (КС)

Spec 001 "Later: B". Built on Path 1: the merged fact sheet (`tools/project_facts.py`) and the Revit model made by the
EE builder. Answers from the user (grill, 2026-12-01) are the design decisions below.

## Goal
From a project that has gone through Path 1 (facts) and the Revit build, produce the three documents an architect hands
in with an energy-efficiency / renovation project — an explanatory note, door and window schedules, and a bill of
quantities — as drafts the architect checks and edits, never as finished documents nobody has read.

## Design decisions
| # | Decision |
|---|---|
| D1 | **Explanatory note = Word .docx** (Q1), laid out **like the user's real note ZAPISKA_Benkovski R5** (Q2): the same sections in the same order (header with object / address / investor / part / phase, purpose, technical data table, description of the building, existing state, design measures per element, closing). |
| D2 | **Facts are filled with sources; prose is drafted from the drawings** (Q3): building description from the facts and plans, measures from the detail sheets (e.g. insulation build-up), the schedules (joinery, U-values) and the sections. Every drafted paragraph is marked "проект – моля проверете"; facts in conflict are left out and listed. Nothing is invented: a measure the drawings do not show stays an empty marked placeholder. |
| D3 | **Schedules and quantities come from the Revit model** (Q4) built by the EE builder, through the existing Revit skills (`door-schedule`, `window-schedule`, `boq-takeoff`); every total is checked against the drawings' facts (PDF/DWG schedules, opening counts) and differences are flagged. |
| D4 | **BOQ = work positions like the user's КС** (Q5): the КС of a reference project gives the list of positions (text, unit); quantities are measured from the Revit model; positions the model cannot measure (e.g. demolition of damaged plaster, scaffolding days) stay empty and marked. Output: Excel .xlsx. |
| D5 | **Acceptance on Benkovski within 5 %** (Q6): the user's real note, schedules and КС are the answer key. |
| D6 | Client data stays local (`data/`); outputs go to `data/<project>/documents/`. Free AI tiers are not used for any of it. Installing python-docx / openpyxl only after the user's OK. |

## Requirements
### R1 — Note (Word)
- [x] `tools/note_docx.py <project>`: fills the ZAPISKA structure from `merged_facts.json`; every fact with a footnote / comment naming its source; conflicts listed in an appendix "За проверка".
- [x] Drafted prose from the detail sheets (layers and thicknesses), schedules (types, U-values) and plans (floors, use); marked "проект – моля проверете".
### R2 — Schedules (Excel, from Revit)
- [x] Door and window schedules from the Revit model (type, size, count per floor and facade, area), via the existing skills.
- [x] Checked against the drawings' schedules (count per type) and the plans' type marks; differences flagged.
### R3 — BOQ / КС (Excel, from Revit)
- [x] Position list read from a reference КС (PDF/Excel) or a saved list; quantity rules per position (e.g. facade insulation m2 = outer wall area − openings, window sills m = sum of window widths).
- [x] Quantities from the Revit model; unmeasurable positions empty and marked; each quantity with its rule.
### R4 — One command
- [x] `/project-documents <project>`: note + schedules + КС into `data/<project>/documents/`, with a short report of what is drafted, what is missing, what disagrees.

## Out of scope
New design decisions (Claude drafts what the drawings show, the architect decides); prices in the КС; other parts
(structure, MEP); signing / submitting.

## Acceptance checks
1. Benkovski: every fact in the generated note equals the real ZAPISKA R5 (ЗП 555, РЗП 3424.5 / 3979.5, volume 11229.54, height 20.40, category IV, year 1938, 22 units, address, IDs) or is explained.
2. Benkovski: window / door counts per type equal the real schedules (123 windows in 25 types, 23 doors in 12 types), and the П5 discrepancy is reported.
3. Benkovski: КС quantities within 5 % of the real КС for every position the model can measure; the rest marked.
4. Nothing invented: every drafted paragraph is marked; nothing is written outside `data/<project>/documents/`.

## Status (2026-12-01)
Built: NIN-25 ... NIN-30. Benkovski: note facts 11/11 equal to the real ZAPISKA R5, drafted prose matches its measures
(condition / structure / other parts marked as gaps); windows 120 in the model vs 123 in the schedule (-2.4 %), design
types not in the survey model (split approximate); КС 30 of 68 measured, 16 within 5 % (facade from the facade sheets
1306 vs 1312, scaffold, roof, chimneys, joinery), 38 by hand, 10 positions on hold at the user's request (downpipes,
gutters, fire strips, basement ceiling, plinth). Acceptance check 3 (all measurable within 5 %) is therefore partial. The user reviewed the three Benkovski
documents on 2026-12-01: they pass. Spec 003 is complete; the held КС positions are a later follow-up.

## Open questions
- Revit model: the Benkovski model is in memory (unsaved "Project1"); building the documents needs it open or saved.
- The КС position → quantity rules: confirm with the user once the first list is read.

## Linear
Project "Drawing assistant", team Nino (created 2026-12-01):

| Ticket | What | Blocked by |
|---|---|---|
| NIN-25 | Explanatory note (.docx) from the facts (R1) | - |
| NIN-26 | Drafted prose for the note from the drawings (R1, D2) | NIN-25 |
| NIN-27 | Door and window schedules (Excel) from Revit, checked against the drawings (R2) | - |
| NIN-28 | КС positions and quantity rules (R3), rules OK'd by the user | - |
| NIN-29 | КС quantities from the Revit model (Excel) (R3) | NIN-28 |
| NIN-30 | /project-documents command + acceptance on Benkovski (R4) | NIN-25, 26, 27, 29 |
