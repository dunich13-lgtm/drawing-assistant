# И4 — Day 0 course workspace

This folder holds the И4 course work (source: maitapp.com/i4/programa/day0/).

## Layout
- `CLAUDE.md` — this file; instructions Claude reads at the start of every session
- `specs/` — one spec per feature, made with the implement-spec workflow (see below)
- `Meta-brain/` — Obsidian vault, the "second brain" (Енграм idea). Claude may read and search it.
- `linear/` — notes on the Linear workspace (project name, task conventions)
- `.env` — secret keys (Gemini, OpenRouter). **Never commit it, never print it.** `.env.example` shows the variable names.
- `scripts/check-ai-keys.ps1` — checks both keys with one tiny free request each.

## Two build paths
- **Path 1: drawings → project facts → Revit.** `/project-facts <project> <folder>` (skill in
  `.claude/skills/project-facts/`): PDFs, scans, photos (+ DWG facts) → one fact sheet with sources → vault note after OK.
  `/project-documents <project>` (spec 003): the note (.docx), schedules and КС (.xlsx) from the facts + the Revit model.
  Read `docs/pipeline-project-facts.md` first. Revit: EE engine (`C:\EE_engine`) via `tools/ee_export.py --run`. Spec: `specs/001`.
- **`/build-3d <project>`** (skill in `.claude/skills/build-3d/`) runs Path 2 end to end: measures what the drawing
  contains, asks only what it can't, builds, verifies, reports. Projects so far: `venelin_r4`, `harmanli`, `benkovski`.
- **Path 2: AutoCAD drawing → SketchUp (visual model only).** Read `docs/pipeline-autocad-sketchup.md`
  before any AutoCAD or SketchUp work. Tools in `tools/acad/`, `tools/sketchup/`, `tools/*.py`.
- AutoCAD, two rules:
  - **The pipeline is READ-ONLY** (`/build-3d`, `/project-facts`, `/project-documents`, every reader in `tools/acad/`):
    never modify or save a DWG.
  - **Edits only on the user's request, only through `tools/acad/acad_edit.ps1`** (the one edit tool - new commands and
    rules go into that file): simple, clearly described changes (move, stretch, copy, rotate, offset, draw a line ...)
    in the drawing the user names. One undo step per change; Claude NEVER saves, closes or exports (the script refuses
    it). Ask first for anything bigger or unclear (deleting many objects, editing blocks, layers, xrefs). Tell the user
    what changed. A drawing edited this way has unsaved changes: before running the pipeline on it, the user undoes or saves.
- AutoCAD is reached over COM (no bridge): what is open = `tools\acad\acad_edit.ps1 -Status`. If AutoCAD is busy,
  ask the user to press Esc; don't retry in a loop.
- SketchUp: changes only through re-runnable builders (`su_build_base.rb`); don't save the model unless asked.
- `data/`, `views/`, `bridge/` hold client project data: gitignored, never commit or upload them.

## Second brain: Meta-brain (Obsidian vault)
- `Meta-brain/` is its own Obsidian vault. Claude reads/writes it as plain files in this folder.
- It is LOCAL ONLY (gitignored, user's choice): never commit, push or upload its notes.
- The Obsidian MCP tools (`mcp__obsidian__*`) are connected to a DIFFERENT vault ("Arch explanatory note", work). Don't read or change that vault for this project unless asked.

## Issue tracker: Linear
- Connected via the official Linear connector. Team **Nino** (key `NIN`), project **Drawing assistant**.
- `/to-tickets` and any new tasks go to that project, in team Nino. Don't touch NIN-1…NIN-4 (Linear welcome issues).
- Ask before deleting or bulk-changing issues.

## AI models (outside Claude) — FREE TIER ONLY, no payments
- Main: Google Gemini free tier (`GEMINI_*` in `.env`). Real free limits (checked 2026-11-26):
  - `gemini-3.5-flash-lite` — everyday/bulk: 15/min, 500/day
  - `gemini-3.8-flash` and `gemini-3.6-flash` — smart (hard drawings): 5/min, 20/day each
  - 250K tokens/min each. Daily limits reset at midnight Pacific (10:00 Bulgaria). Busy (503) calls may still count, so don't retry in tight loops; batch jobs must wait ~4 s between Lite calls. Free-tier content may be used by Google to improve products — never send confidential/client drawings to it.
- Backup: OpenRouter, `:free` models only (`OPENROUTER_*`), ~50 requests/day, 20/min.
- Never add billing, buy credits, or call a paid model. On rate-limit errors (HTTP 429), wait and retry, or fall back to the other provider.
- Both use the OpenAI-style chat API, so switching provider = changing base URL, key and model.

## Voice and images
- Voice dictation: Windows built-in voice typing (Win+H, Bulgarian + English, Win+Space to switch). Dictated text may lack punctuation; read intent, not exact wording.
- Image generation: skipped for now (no free option; kie.ai is optional per the course).

## Rules for Claude
- Ask before installing anything or signing in. Never spend money: free tiers only.
- Never commit keys or tokens. Check `git status` before every commit.
- Matt Pocock's skills workflow: ask one question at a time (grill) → write the spec (to-spec) → split into tasks (to-tickets) → build (implement).
- When I mention something I want remembered, add it to `Meta-brain/`.

## Placeholders (details to come)
- implement-spec workflow: Matt Pocock's `/implement-spec` skill (installed globally) — builds what `/to-spec` + `/to-tickets` produced. Course-specific details: TODO
- Ник's system: most likely Nick's AutoCAD → SketchUp pipeline (code came from his "Курс" folder, Linear-style FAR-xx tasks). Generic core rebuilt here as Path 2 — see `docs/pipeline-autocad-sketchup.md`. Not 100% confirmed by the course.
