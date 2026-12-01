---
name: project-documents
description: The project documents from its facts and Revit model (spec 003 of the Drawing assistant) - the explanatory note (.docx, the user's layout), the door / window schedules (.xlsx, model vs drawings) and the КС / bill of quantities (.xlsx, positions of a reference КС, quantities by agreed rules), plus a report of what is drafted, missing or disagrees. Use when the user types /project-documents <project>, or asks for "the note", "записка", "спецификации", "КС", "количествена сметка" or "the documents" of a project.
---

# /project-documents <project>

Full reference: `docs/pipeline-project-facts.md` ("Documents from the facts"). Spec: `specs/003-documents-from-facts.md`.

## 0. Before
- The project's facts exist: `/project-facts <project> <folder>` (data/<project>/merged_facts.json).
- The office details exist once: `python tools\note_docx.py --office-from "<a real note of the office>.pdf"`.
- For schedules and КС: the project's Revit model is open (EE build). Export it through the Revit bridge
  (`revit_execute_python`), PROJECT and DOC_TITLE set in the file first:
  `from System.IO import File; exec(File.ReadAllText(r"C:\Users\Nino\Drawing assistant\tools\revit\export_for_documents.py"))`

## 1. Run
```powershell
python tools\project_documents.py <project> [--ks-reference "<reference КС>.pdf"]
```
Exit 0 = done, 10 = it needs something (STOP lines), else error. Read `data/<project>/documents/<project>_документи.md`.

## 2. When it stops (exit 10)
| STOP | What to do |
|---|---|
| no facts | `/project-facts` first |
| no Revit export | open the model in Revit, run the export above, rerun |
| no КС positions | ask the user for a reference КС (one of the office's), rerun with `--ks-reference`; show `ks_rules.md` and get the user's OK on the rules first (answers in `data/<p>/ks_rules_answers.json`: `{"<№>": {"rule": "...", "note": "..."}}`) |

## 3. Show the user
The three files (send them), and from the report: the note's points to check, the schedules' totals model vs
drawings, the КС: measured / by hand / more than 5 % off (with why) / on hold. Never present a drafted paragraph or a
measured quantity as final: they are marked for the architect to check.

## Rules
- Facts only from the drawings / documents; drafted prose marked "[проект – моля проверете]"; nothing invented.
- The model is the surveyed building: its opening sizes are the openings, the design types are not in it.
- A file open in Word / Excel is never overwritten (saved as _v2). Nothing outside `data/<project>/documents/`.
- Client data stays local; no free AI tier; Revit is not saved unless the user says so.
