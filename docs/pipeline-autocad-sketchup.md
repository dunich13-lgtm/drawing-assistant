# Path 2: AutoCAD drawing → SketchUp visual model

How Claude reads a drawing open in AutoCAD and builds and checks a visual model in SketchUp.
Generic version of Nick's pipeline (the "Ник's system" from the И4 course); the metro-project
code it came from is not part of this repo. Free tools only. (Path 1, PDF/DXF → Revit, uses the EE engine.)

```
AutoCAD (open DWG, READ-ONLY) ──COM (PowerShell) / inline AutoLISP──► data/*.tsv
      ──Python (tools/*.py)──► data/*.json  (build data in metres, every value with its DWG source)
      ──bridge (bridge/inbox → tools/sketchup/*.rb)──► SketchUp geometry
      ──renders (tools/sketchup/su_shots.rb)──► views/*.png ──► Claude looks, compares with the DWG, reports
```

The DWG is never written. Every SketchUp change is a re-runnable builder that erases its own named
root group and rebuilds it, as one undo step.

**Normally you just type `/build-3d <project>`** — the skill runs `tools\build_3d.ps1` (all stages below), stops
only for what the drawing can't tell, and reports. The sections below are the manual reference.

## Setup on this PC

| Needed | Status (checked 2026-12-02) |
|---|---|
| AutoCAD 2021 or newer (COM + `open ... "utf8"` in LISP) | **AutoCAD 2026** (25.1) - the tools reach whichever AutoCAD runs (ProgID `AutoCAD.Application`): don't run 2022 and 2026 at the same time. SECURELOAD=1 does not matter: LISP is sent inline, never loaded from a file |
| SketchUp with Ruby console | **SketchUp 2026** (26.2, Ruby 3.2.2): bridge + all builders load; the bridge starts with SketchUp (Plugins loader) |
| Revit (Path 1, EE builder via the Revit MCP) | **Revit 2026** |
| Python 3 (stdlib only for the core tools) | Python 3.12 |
| Windows PowerShell 5.1 | yes |

1. **Bridge: starts by itself.** `tools/sketchup/drawing_assistant_bridge.rb` is installed in SketchUp 2026's Plugins
   folder (`%APPDATA%\SketchUp\SketchUp 2026\SketchUp\Plugins\`): every time SketchUp opens it loads the bridge
   (2 s after start; never twice). To turn it off, delete that copy. By hand, if ever needed: Extensions › Developer ›
   Ruby Console → `load 'C:/Users/Nino/Drawing assistant/tools/sketchup/su_bridge.rb'`.
   Running when `bridge/outbox/_bridge_started.out` is fresh. Then
   `tools\sketchup\su_query.ps1 -Code 'Sketchup.version'` answers `OK`.
2. **AutoCAD reachability.** Open the drawing, then run `tools\acad\acad_list_docs.ps1`.
   Done when it lists the drawing. "AutoCAD is busy" = the user is in a command: ask them to finish
   or press Esc. Never retry in a loop.

## Editing on request: `tools/acad/acad_edit.ps1` (the only tool that changes a drawing)
Outside the pipeline, simple edits the user asks for in a prompt. One file holds every command and rule.
```powershell
& toolscadcad_edit.ps1 -Status                                          # open drawings, unsaved changes
& toolscadcad_edit.ps1 -Selection                                       # what the user selected
& toolscadcad_edit.ps1 -Command '_.STRETCH _C 9990,-10 10010,10  0,0 5000,0 '   # any command, exact values
& toolscadcad_edit.ps1 -Lisp '(command "_.MOVE" (handent "7C") "" "0,0" "0,1200")'
& toolscadcad_edit.ps1 -Undo                                            # take back the last change
```
- The command is sent exactly as typed: a space / newline is Enter, so the text must end the command itself
  (`'_.LINE 0,0 100,0  '`). No extra Enter is added - on an empty prompt it would repeat the last command.
- One change = one undo step; it never saves, closes or exports (refused); it reports objects before / after and new
  objects. A command still waiting for input -> "WAITING": the user presses Esc, `-Undo` removes any part done.
- Tested 2026-12-02 on AutoCAD 2026 (a scratch drawing): line, stretch 5 m, undo, QSAVE / vla-save refused.

## Reading the DWG: two channels (both read-only)

| Channel | Use for | Tools |
|---|---|---|
| **COM from PowerShell** | Targeted reads: one layer, a window, texts, blocks by name, block definitions | `tools/acad/acad_*.ps1` (all take `-DocName`; with one drawing open it's used automatically) |
| **Inline AutoLISP via SendCommand** | Bulk dumps: every entity in the drawing (seconds instead of minutes), hatch boundaries, raw block geometry | `tools/acad/acad_run_lisp.ps1` + `dwg_inventory.lsp`, `dwg_block_geom.lsp`, `hatchloops.lsp` |

No PDF plotting: dimensions come from DIMENSION entities (`D` rows / `dims.csv`), and the model is
checked visually with SketchUp renders.

**Project setup (NIN-6) — do this first for every project:**
```powershell
& tools\acad\acad_inventory_all.ps1 -Project <name>          # dumps every open drawing (plan + section DWGs)
python tools\project_setup.py <name>                          # proposes layermap.json + project.json + questions
python tools\project_setup.py <name> --layer "A-WALL=object" --layer "SKULPT=object:3.2" --profile building --zero 0
python tools\project_setup.py <name> --confirm                # only after the user said yes
```
Output in `data/<name>/`: `layermap.json` (role per layer, reason, confidence, optional height rule),
`project.json` (units, scale to m, ±0.00 + source, gap tolerance, profile), `setup_summary.md`.
Unknown layers block the confirmation. Never confirm on the user's behalf.

**Closed areas (NIN-7) — after the setup is confirmed:**
```powershell
& tools\acad\acad_geo_dump.ps1 -Project <name>               # geometry of the object layers (curves, hatches, mirrored OCS)
python tools\areas.py <name> --plot                           # -> data\<name>\areas.json + views\<name>\areas_overview.png
python tools\areas.py <name> --plot-view V24                  # one view, with the too-big gaps circled in red
python tests\test_areas.py                                    # acceptance check 1: every drawing style
```
`areas.json`: views (plan / section / elevation / unknown, named by the nearest title) and every closed area
(explicit = drawn closed; cell = closed by loose linework) with view, layers, parent, area, perimeter, mean width,
holes, outline in metres; report: gaps joined, gaps too big (5–50 mm, ask), dangling ends, overlapping lines.

**Heights (NIN-8) and build (NIN-10):**
```powershell
python tools\heights.py <name>                                # resolve + questions (labels, rules, proposals)
python tools\heights.py <name> --accept V15,V12 --skip V1     # only after the user said yes
python tools\sections.py <name> [--plot S4]                   # level scales from sections/facades = height source 2 (NIN-9)
python tools\build_data.py <name>                             # build.json; stacks floors (shapes, else footprint = PLEASE CHECK)
python tools\openings.py <name> [--plot V15]                  # openings = facing wall ends; door/window/passage from blocks (NIN-11)
python tools\openings.py <name> --set window.sill=0.9 --set window.head=2.13 --set door.sill=0 --set door.head=2.13 --set passage.sill=0 --set passage.head=2.13
python tools\build_data.py <name> --confirm-placement V16,V3 --slab 0.2   # + sill/lintel infill + slabs (values the user confirmed)
& tools\sketchup\su_query.ps1 -Code "SuBridge.use('su_objects'); SuObjects.run('<name>')" -TimeoutSec 900
& tools\sketchup\su_query.ps1 -Code "SuObjects.verify('<name>')"     # every element vs its outline/levels (must be <= 1 cm)
python tools\build_report.py <name> "<verify line>"           # data\<name>\build_report.md
```

**First look at an unknown drawing (manual):**
```powershell
& tools\acad\acad_run_lisp.ps1 -Lisp dwg_inventory.lsp -Call '(di-dump "{OUT}")' -Out dwg_inventory.tsv
python tools\dwg_inventory.py data\dwg_inventory.tsv
```
→ `data/inventory/layers.csv, blocks.csv, texts.csv, dims.csv`: which layers hold walls, doors,
windows, levels and room names. From this Claude proposes a **layer map** for the project and the
user confirms it once.

Writing inline LISP: plain AutoLISP only (no `vl-*`), comments on their own lines only, no literal
tabs (use `\t` in strings), every prompt answered. Output files are opened with `(open path "w" "utf8")`.

## Driving SketchUp: the bridge

- **Protocol.** `su_query.ps1` writes `bridge/inbox/qNNNN.rb`; the bridge runs it once a second at top
  level and writes `bridge/outbox/qNNNN.out`: `OK` + result, or `ERROR …` + backtrace.
- **Load a tool in a query:** `SuBridge.use('su_inspect'); SuInspect.summary`
- **Builders** use `tools/sketchup/su_build_base.rb` (`SuBuild.run(root_name) { |b| ... }`): one
  operation, abort on any error, named root group erased and rebuilt, tags + materials, report string.
- **Inspecting:** `su_inspect.rb` — summary, element list, tag list, user's selection, faces, and
  `probe_down(x, y)` (raytest) to measure floors/ceilings. Hide the builder's own group first, and
  remember a ray hits faces from both sides (normal_z > 0.5 = floor, < −0.5 = ceiling).
- **Renders:** `su_shots.rb` — perspective, plan (temporary section plane) and section shots.
- **Camera rule.** `view.camera` is the live camera: copy it before a render and restore the copy
  after. The user works in the same window.
- **Textures.** Give a textured material only a texture; setting `.color` on it tints it.

## Task loop (each request)

1. **Read the request** (and screenshots). Name the objects; find them in the model (render or probe).
2. **Check the DWG**: the layers/blocks from the layer map, texts, dimensions. Done when every size,
   height and position has a DWG source, or is listed as an assumption.
3. **Data step** (`tools/<topic>.py` → `data/<topic>.json`): metres, source cited per value.
4. **Builder** (`tools/sketchup/su_<topic>.rb`): re-runnable, named root group, tag, report numbers.
5. **Verify**: renders from the user's angle and one or two others; numbers vs the DWG; camera restored.
6. **Report**: what was built, from where, every DWG/model mismatch, every assumption. The model is not
   saved and nothing is committed unless the user asks.

## Gotchas

**AutoCAD**
- A SendCommand that waits for input blocks COM until the user presses Esc.
- "Busy" / `RPC_E_CALL_REJECTED`: stop and ask the user; don't retry in a loop.
- PowerShell 5.1 scripts with non-ASCII text need a UTF-8 BOM. Keep the tool scripts ASCII.
- PowerShell unrolls COM collections: return one item with `,$x`. Write `[double]$v.Center[0] + 100`
  (the plain form fails on variant arrays).
- The same plan can exist several times in one drawing (block copies for floor, ceiling, overlays):
  find which copy you need before mapping coordinates.
- Drawing units: check INSUNITS (`acad_list_docs.ps1`); convert to metres in the data step.

**SketchUp**
- Move complex meshes rigidly (instance transform), never by shearing vertices.
- `make_unique` before editing nested instances.
- Inside one method, don't reuse a variable name that holds a path.

## Files

| Folder | Role |
|---|---|
| `tools/acad/` | AutoCAD readers: `AcadCommon.ps1` (shared), `acad_*.ps1` (COM), `*.lsp` + `acad_run_lisp.ps1` |
| `tools/sketchup/` | `su_bridge.rb`, `su_query.ps1`, `su_build_base.rb`, `su_inspect.rb`, `su_shots.rb` |
| `tools/*.py` | `geom.py` (parse dumps, hatch loops, bulges), `dwg_inventory.py` (drawing summary), `massing_from_labels.py` (closed shapes + "H=..m" labels → extrusion data) |

## Recipe: massing model from height labels (tested 2026-11-27)
```powershell
& tools\acad\acad_list_docs.ps1                                   # note the drawing units
& tools\acad\acad_layer_dump.ps1 -Layers '*' -Out massing_src      # or only the massing layers
python tools\massing_from_labels.py data\massing_src.tsv data\massing.json --units cm
& tools\sketchup\su_query.ps1 -Code "SuBridge.use('su_massing'); SuMassing.run"
```
Then verify: `SuInspect.probe_down(x, y, 100)` at each label (top = labelled height) and renders.
| `data/`, `views/`, `bridge/` | Working data, renders, bridge queues — gitignored, never pushed (client data) |

## Facade elements (NIN-15, `tools/facade.py`, runner stage 7c)
Runs after `build_data.py`, adds its elements to `build.json` (re-runnable), asks nothing:
- **Roof over a lower part:** a floor's filled outline minus the floor above (pieces narrower than 1.2 m are outline
  noise and dropped); flat slab at the upper floor level, floor-slab thickness.
- **Eaves overhang:** outline from the roof plan (plan titled покрив / roof / Dach…, its elevation linework), placed by
  the top floor's offset + k sheet steps (best overlap). Eave band = lowest long horizontal line pair above the top
  floor in the facades (median over all facades). If the roof outline is consistently wider than the facade eave
  lines (gutter line), it is inset to match the facades. Only the ring outside the top-floor walls is built.
- **Canopies:** a thin shape sticking out from a wall edge in a facade (side view) gives depth and levels; plan
  posts / hangers along that wall (steel / canopy layers, dumped to `geometry_facade.tsv` even with role 'ignore')
  give width and position, accepted only when the width matches a line at the canopy edge in the front facade.
  Facade sides from the titles (север / north ...), plan north = +y. Sloping canopies are built flat at the mean.
- **Cladding (ventilated facade):** only when `building_answers.json` has `cladding` (`sides: all`, `thickness_m`):
  the drawings rarely mark where it goes. Ring of that thickness outside every floor at or above ground (outline gaps
  up to 3 m bridged), cut in front of openings (kept under the sill and over the head).
- **Sloping roof (NIN-16):** pitch, roof edge and ridge levels from the sloping lines in the facades (median over
  all facades); uniform-pitch roof shell (0.25 m) over the eave outline, flat at the ridge. Height inwards measured
  like a roof grows (mitred inward offsets: sharp valleys, hips); faces = merged roof planes, triangulated, crease
  cells refined to 12.5 cm. Top-floor elements end under it; pieces above the roof surface are dropped.
  Chimneys: rectangles in the roof plan, top = most common vertical top above the ridge in the facades.
  No roof plan: flat roof slab at the section level mark 0.05-0.8 m under the top of the walls (parapet above).
- **Gutters / downpipes (NIN-17):** gutter-layer lines in the facades (plans rarely show them). Gutter = long line
  pair at the eave, as wide as it runs past the eave line. Downpipes = vertical line pairs reaching the eave
  (spacing = diameter); facade x mapped to the plan through the eave line (= roof outline), against the outer wall.
- **Window sill boards:** every window with a sill: from the frame's outer face to 4 cm past the outer face /
  cladding, top right under the frame, 3 cm thick (typical sizes, assumed - reported). Outside the frame the wall
  piece and the cladding under the window end under the board, so the board sits on them.
- **Openings, glazing and sill labels (openings.py):** windows drawn only as two parallel lines in a wall gap
  (glazing on a view-line layer, also corner windows) are found when the strip is wall-thick (0.2-0.8 m), up to
  3.3 m long, starts at a wall end of the same thickness, AND has a sill label within 1.5 m or window/door evidence
  within 0.6 m. The glazing lines often span the whole drawn wall incl. its outer insulation zone (not on a
  wall layer): the window is trimmed to the masonry it sits in, so cladding added outside stays flush. Two glazing
  runs at right angles (corner window) get an L-shaped corner post between them, inside both wall faces (built as
  wall, full height): the post is usually drawn on other layers and would leave the outline open.
  'ПП=68' labels next to a window set its sill (label beats the typical value; noted).
- **Cladding as per detail:** the section view titled 'вентилируема фасада' is dumped with its surroundings
  (`detail_cladding.tsv`); wall face -> insulation/membrane -> air gap -> panel measured from the layer lines;
  built as insulation + panel layers with the air gap empty.
- Left out and reported: no roof plan, no eave band, a canopy without matching plan posts and front width.
