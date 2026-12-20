# Robot Import and Export: Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A Mechanical lead or Mentor imports the team's 184 MB robot STEP into a robot project once, every laptop then opens it in seconds, subsystems are placed on it with numbers, and Export STEP gives either only the new parts or the whole robot with them, ready for Onshape.

**Architecture:** The engine gets two new one-shot ops in the same locked-down worker: `convert` reads a STEP as an XCAF assembly once and writes an assembly copy (XBF), a GLB and a report, telling its stage on the reply stream; `export_robot` writes a STEP from assembly copies and subsystem STEPs placed at their `at`/`turn`. Rust runs these with their own limits (15 min, 6 GB), cancel and stage events, keeps a content-addressed file store under app data (SHA-256 while copying, engine stamp per converted folder, a cache of placed subsystem runs), and moves files to and from the Jetson's new `/files/{sha256}` routes. The server stores files once per hash (gzip), validates robot versions (JSON with permanent entry ids) and lets only Mechanical leads and Mentors change a robot. The app parses the robot list, shows every item at its place in one 3D view, and adds the Import flow, the item list with an "At" panel, and the two-choice Export dialog in the redesign's look.

**Tech Stack:** Python 3.12, build123d 0.14 / OCP (OpenCASCADE XCAF: `STEPCAFControl_Reader/Writer`, `BinXCAFDrivers`, `RWGltf_CafWriter`, `XCAFDoc_Editor`), pytest (`engine/tests`); Rust (Tauri 2, `sha2`, `tauri-plugin-http`'s reqwest, `tauri-plugin-dialog`), `cargo test` in `app/src-tauri`; Python FastAPI + stdlib `gzip`/`hashlib`/`shutil`, pytest (`server/tests`); React 19, TypeScript, three.js, Vitest 4 `plain` and `chrome` projects (`app/vite.config.ts`).

**Spec:** [2026-12-20-robot-import-design.md](../specs/2026-12-20-robot-import-design.md). Also binding where they touch this work: [people, roles and approval](../specs/2026-12-19-people-roles-and-approval-design.md) (rights, greyed controls, permanent entry ids), [saving and sharing](../specs/2026-12-17-saving-and-sharing-design.md) section 7 (file store), `ftc-cad-design.md` in the main checkout (stage 2 target), and [the new look](../specs/2026-12-20-ui-redesign-design.md) (screens, words, keyboard, themes).

## Global Constraints

- **Largest file:** 500 MB = `500_000_000` bytes, checked on the laptop before and while copying, and on the server before and while receiving.
- **Server free space:** a new file is refused while the server's data folder has less than 5 GB = `5_000_000_000` bytes free (checked before reading, with the incoming length added). Keep of everything else still works.
- **Convert limits:** 15 minutes (`900 s`) and 6 GB (`6 * 1024^3` bytes, as the 4 GB design limit is `4 * 1024^3`). A design run keeps 2 minutes and 4 GB. `export_robot` with the whole robot uses the convert limits; "Only my new parts" and placed subsystem runs use the design limits.
- **3D model of an imported file:** `RWGltf_CafWriter`, binary, linear deflection `0.3` mm, angular deflection `0.5` rad, repeated parts kept as instances; in metres with Y up, exactly like `run`'s GLB (the app's `glb.ts` turns it into mm with Z up).
- **Opening a robot project again takes under 10 seconds** (main design, stage 2). Opening reads only `model.glb` and `report.json` of each converted file and the placed-subsystem cache; the assembly copy is read only by Export.
- **Robot version JSON**, exactly this shape, no other top-level keys, items in list order:
  `{"robot": 1, "items": [{"id": "<uuid>", "kind": "file", "file": "<sha256>", "name": "...", "at": [x, y, z], "turn": [a, b, c]}, {"id": "<uuid>", "kind": "subsystem", "project": "<id>", "version": 7, "name": "...", "at": [...], "turn": [...]}]}`.
  `id` is a lowercase UUID, permanent, unique in the list, never reused or changed. `file` is 64 lowercase hex. `at` is mm, each in [-10000, 10000]; `turn` is degrees, each in [-360, 360], about the fixed X, then Y, then Z axes (extrinsic X-Y-Z: `p' = Rz(c)·Ry(b)·Rx(a)·p + at`). At most 200 items. `name` 1 to 100 characters. A new robot project's first version is exactly `{"robot": 1, "items": []}`. Pinned by the shared fixtures `protocol/fixtures/robot/docs.json` and `protocol/fixtures/robot/turns.json`, tested by engine, server and app.
- **Who may change a robot:** only a Mechanical lead or a Mentor may Import into, Add to, move items of, remove items of, or Keep a robot project. Right `change_robot`, least position `lead`. Others see these controls greyed (focusable, `aria-disabled="true"`, reason as `aria-describedby`) with exactly: "Mechanical leads and mentors can change the robot. Your position: Builder." (the position word varies). The server refuses the same with the same sentence. Opening, getting files, converting them locally and Export stay open to everyone.
- **Export STEP in a robot project** asks: "Only my new parts" (the default) and "The whole robot with my new parts". Export in a subsystem project stays as it is.
- **Whole-robot export:** at most 1.5 times the original STEP's size (plus the subsystems'); the robot's own names, colours, sub-assemblies and repeats kept; **no display triangles** in the STEP (`write.step.tessellated` = 0, and the copy is never meshed before writing; no `TRIANGULATED`/`TESSELLATED` entity in the file).
- **Engine version noted in the cache:** every converted folder and every placed-subsystem cache folder holds `engine.txt` with `files::engine_stamp()`; a folder with another stamp counts as not converted and is made again.
- **The Jetson does no geometry.** Converted files are never uploaded; each laptop makes its own. Only the original STEP goes to the server, with the first Keep that uses it.
- **The words** listed below are copied exactly. Existing words stay as they are (redesign rule); new words only where listed. No "commit", "merge", "pull request", "push" on screen.
- **The look:** new screens reuse `App.css` tokens, `Icons.tsx` icons (add new inline SVG paths there if needed), the `.export` toolbar, `.message`, `.parts` list and `dialog.dialog` patterns. Fits 911 x 480 (1366 x 768 at 150 %) and 1366 x 768, dark and light, keyboard only, visible focus, colour never the only sign. Dialogs keep focus inside and close with Escape.
- **No new packages** (npm or crates). Turning on the `blocking` feature of the existing `tauri-plugin-http` dependency is allowed; if it adds crates to `Cargo.lock`, list them in that task's commit message.
- **Untrusted worker output:** everything the worker writes or replies is checked as `engine.rs` does today (real folders, no links, size caps, header checks, only known reply fields). Paths in replies are never opened.
- Tests never depend on `~/Downloads/Robot 12-20-26.step`; they build small fixture assemblies. The real file is used only in Task 12.
- Commit only your task's files, by path (`git commit -- <paths>`); never `git add -A`, stash, reset or rebase. Every commit message ends with a blank line and `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.

### Words (new, exact)

| Where | Text |
|---|---|
| Stages (convert) | `read` "Reading the STEP file" · `save` "Saving a fast copy" · `model` "Making the 3D model" |
| Stage before convert | "Copying the file" |
| Stages (whole export) | `open` "Opening the robot's fast copy" · `place` "Adding your new parts" · `write` "Saving the STEP file" (existing words) |
| Import note | "The first open of a big file takes a few minutes." |
| Elapsed time | `m:ss`, e.g. "2:14", after the stage with " · " |
| Units | "This file was in inches, so the app turned it into millimetres." |
| Refusals (laptop) | "This file is over 500 MB, the largest the app takes." · "This isn't a STEP file." · "This STEP file has no solid parts." · "There isn't enough space on this laptop for this file." · "The app can't read that file. Check that it isn't open in another program." |
| Convert stopped | timeout: "Opening this file took longer than 15 minutes and was stopped." · memory: "Opening this file needs more memory than this laptop could give. Close other programs and try again." |
| Export stopped | timeout: "The export took longer than 15 minutes and was stopped." · memory: "The export needs more memory than this laptop could give. Close other programs and try again." · not ready: "Wait until every part of the robot is shown, then export again." · empty: "There is nothing to export." |
| Server | "This file is over 500 MB, the largest the server takes." · "The server is almost full, so it can't take new files. Ask Vlad to make room." · "The file was damaged on the way. Try again." · "Send the file's length." · "That is not a file's SHA-256." · "The robot's STEP file isn't on the server yet. Press Keep again to send it." · "A placed subsystem version isn't on the server." · "The server can't read this robot list. Update the app." · "The assistant can't change a robot yet." |
| Transfer | "Sending {name} to the server: {p} %" · "Getting {name} from the server: {p} %" · "Keeping" |
| Placed subsystem | "Making {name} v{n}" |
| Right | "Mechanical leads and mentors can change the robot." + " Your position: {word}." |
| Buttons and labels | "Import" · "New robot from a STEP file" · "Add a subsystem" · "Cancel" · "Keep" · "Undo" · "Use it" · "Remove from the robot" · "Try again" · "Export" · "Get latest" |
| At panel | heading "At" · fields "X", "Y", "Z" (unit "mm"), "Turn X", "Turn Y", "Turn Z" (unit "°") · "Type a number." · "Use a number from -10000 to 10000." · "Use a number from -360 to 360." |
| Newer version | "{name} has a newer kept version" + "Use it" |
| Export dialog | title "Export STEP" · "Only my new parts" + "The subsystems you placed, at their places on the robot." · "The whole robot with my new parts" + "This can take a few minutes." · "Add a subsystem first." (reason "Only my new parts" is greyed) |
| Lists | `count(n, "item")` ("1 item", "3 items") · "There are no subsystem projects yet." · file dialog title "Import a STEP file", filter name "STEP file" |

Robot keep conflicts reuse `session.ts`'s `CONFLICT` ("This project changed on another laptop. Your change was not saved over it."); a kept export reuses "Saved to {path}"; a lost server reuses `UNREACHABLE`.

## Review Focus

Most likely to bite a student, each pinned to the task that owns the code:

1. **A file that isn't STEP, renamed `.step`** (a PNG, or text with a STEP header but nothing readable): refused with "This isn't a STEP file.", nothing left in the store. Task 4 `a_file_that_is_not_step_is_refused_and_nothing_is_kept`; Task 1 `test_convert_of_a_broken_step_is_not_step`.
2. **A STEP in inches:** sizes come out in millimetres and the app says so once after import. Task 1 `test_inch_step_reports_inches_and_millimetre_sizes`; Task 10 `an inch file says so after import`.
3. **Cancel during convert:** the worker is stopped, no converted folder or part folder is left, a STEP copied by this import is forgotten, no item is added; a cancel pressed while the engine was still busy with another run is honoured when the convert starts. Task 3 `a_cancelled_convert_stops_the_worker_and_leaves_no_files`, `a_cancel_before_the_convert_starts_is_honoured`; Task 4 `a_cancelled_convert_leaves_no_folder_and_forgets_a_new_step`; Task 10 `Cancel during import keeps nothing and adds no item`.
4. **Upload cut off and tried again** (Wi-Fi drops at 60 %): the server keeps nothing from the broken try, a second try stores the file, the Keep is sent only after the upload succeeded. Task 5 `test_upload_cut_off_leaves_nothing_and_a_retry_stores_it`; Task 7 `an_upload_cut_off_is_an_error_and_a_second_try_works`; Task 8 `keep sends the file first and keeps only after it arrived`.
5. **Two laptops with the same file at once** (both upload, both convert): one stored file on the server, both uploads answered 200; on one laptop a second convert of a file that is ready does nothing. Task 5 `test_two_uploads_of_one_file_at_once_store_it_once`; Task 4 `a_ready_file_is_not_converted_again`.
6. **A robot whose subsystem project was renamed:** the list, "Making ... v7", the newer-version notice and the exported assembly use the project's current name; the stored `name` is only a fallback. Task 8 `itemName uses the current project name`; Task 9 `a renamed subsystem shows its new name`; Task 11 `export sends current names`.
7. **Disk full** on the laptop while copying or converting, and on the Jetson while receiving: one plain sentence, no half file anywhere. Task 4 `copy_hashing_on_a_full_disk_says_so`; Task 5 `test_full_disk_while_writing_keeps_nothing`, `test_below_5gb_free_refuses_before_reading`.
8. **A laptop with another engine version:** its old converted folder is ignored and the file is converted again with progress. Task 4 `a_folder_from_another_engine_counts_as_not_converted`.

## Needed from Vlad

- Task 12: the Mac with `~/Downloads/Robot 12-20-26.step`; a Windows laptop for the same check if one is at hand (otherwise Task 12 records "Windows not yet checked"); the Jetson updated with Tasks 5 and 6 (Vlad types the sudo lines of the usual update).

## Decisions where the specs are silent or differ

- **Files on the Jetson are gzip-compressed** (saving design section 7 says "compressed"; the import spec's section 6 doesn't mention it). Python's stdlib `gzip`, no new package. The hash is of the original bytes.
- **`HEAD /files/{sha256}` is added** to the spec's `PUT` and `GET`, so that Keep sends a file only once without sending 184 MB to find out.
- **The convert report is cut, not refused** (spec 4.3 says "cut short the same way `run_design`'s report is", but `run_design` refuses an over-limit report): at most 5,000 parts with `parts_cut` counting the rest, names cut to 100 characters with "…".
- **Removing an item and undoing unkept robot changes** ("Remove from the robot", "Undo") are added; the spec lists only adding and moving.
- **The assistant is refused in robot projects** ("The assistant can't change a robot yet."), by the server and greyed in the app: the AI against the robot is spec section 9's next step, and today a job would run the robot JSON as Python.
- **A renamed subsystem project shows its current name**; the entry's stored `name` is only a fallback.
- **Robot Keep is a direct Keep** (no AI proposal); a conflict reuses `CONFLICT` with "Get latest", which drops the unkept change.
- **Whole-robot export uses the convert limits** (15 min, 6 GB); the spec gives limits only for convert. "Only my new parts" uses the design limits.
- **The app's 3D model limits** (1,000,000 triangles today) can't show the 4.4 M-triangle robot; imported files get their own limits (`FILE_LIMITS`, Task 9), checked against the real file in Task 12.
- **Convert outputs may be up to 2 GiB each** (the XBF of the robot is 194 MB, next to today's 200 MiB cap for designs); a robot GLB read into the view may be up to 512 MiB.
- **"6 GB" is `6 * 1024^3` bytes**, as the existing "4 GB" is `4 * 1024^3`; "500 MB" and "5 GB" are decimal, as the spec's file sizes are.

## Files

| File | Responsibility | Task |
|---|---|---|
| `engine/src/ftccad_engine/assembly.py` (new) | XCAF documents: read STEP, units, save/open the assembly copy, GLB, STEP without triangles, report, placements | 1, 2 |
| `engine/src/ftccad_engine/convert.py` (new) | the `convert` op | 1 |
| `engine/src/ftccad_engine/export_robot.py` (new) | the `export_robot` op | 2 |
| `engine/src/ftccad_engine/worker.py` | op table, stage lines, new error kinds, `run` with `with_step` | 1, 2 |
| `engine/tests/assemblies.py` (new), `test_convert.py` (new), `test_export_robot.py` (new), `test_worker.py` | fixtures and tests | 1, 2 |
| `protocol/fixtures/robot/docs.json`, `turns.json` (new) | shared robot list and turn cases | 1 (turns), 6 (docs) |
| `app/src-tauri/src/sandbox/mod.rs` | `Cancelled`, `Limits::CONVERT`, `request_with_stages` | 3 |
| `app/src-tauri/src/engine.rs` | long requests: own limits, stages, cancel, inputs into the run folder, `convert`, `run_placed`, `export_robot` | 3 |
| `app/src-tauri/src/files.rs` (new) | file store, `copy_hashing`, engine stamp, converted folders, placed cache | 4 |
| `app/src-tauri/src/robot.rs` (new) | Tauri commands for robot files, models and export | 4 |
| `app/src-tauri/src/transfer.rs` (new) | upload, download, has-file, with progress | 7 |
| `app/src-tauri/src/lib.rs`, `settings.rs`, `capabilities/main.json`, `Cargo.toml` | wiring, server address and key for Rust, `dialog:allow-open`, `blocking` feature | 3, 4, 7 |
| `server/src/ftccad_server/files.py` (new) | file store on the Jetson | 5 |
| `server/src/ftccad_server/robots.py` (new) | robot list validation | 6 |
| `server/src/ftccad_server/app.py`, `store.py`, `people.py`, `jobs.py`, `config.py` | routes, gate limit, robot keep, empty robot, `change_robot`, no AI on robots, `files_dir` | 5, 6 |
| `app/src/lib/robot.ts` (new) | robot list types, parse, write, edits | 8 |
| `app/src/lib/robotFiles.ts` (new) | `invoke` wrappers for Task 3/4/7 commands | 8 |
| `app/src/state/robot.ts` (new) | `RobotEditor`: open, import, place, keep | 8 |
| `app/src/lib/serverClient.ts`, `lib/team.ts`, `state/workspace.ts` | `kind`, robot creation and keep, `change_robot`, no assistant on robots | 8 |
| `app/src/view/placement.ts` (new), `Viewer.ts`, `glb.ts`, `scene.ts`, `ModelView.tsx` | several models at their places; file limits | 9 |
| `app/src/components/RobotDesign.tsx`, `RobotItems.tsx`, `AddSubsystem.tsx` (new), `App.tsx`, `App.css` | robot screen | 9 |
| `app/src/components/ImportProgress.tsx` (new), `ProjectMenu.tsx`, `App.tsx` | Import flow | 10 |
| `app/src/components/ExportDialog.tsx` (new), `lib/format.ts`, `Design.tsx` | Export dialog | 11 |

---

### Task 1: Engine `convert`: read the STEP once, keep a fast copy, a 3D model and a report

**Files:**
- Create: `engine/src/ftccad_engine/assembly.py`, `engine/src/ftccad_engine/convert.py`, `engine/tests/assemblies.py`, `engine/tests/test_convert.py`, `protocol/fixtures/robot/turns.json`
- Modify: `engine/src/ftccad_engine/worker.py` (`_parse`, `_handle`, `main`), `engine/tests/test_worker.py` (harness reads stage lines; unknown-op message)
- Modify: `.superpowers/sdd/2026-12-20-step-import/notes.md` in the main checkout (spike result; not committed with the branch)

**Interfaces:**
- Produces (engine request): `{"op": "convert", "step": "<run dir>/input.step", "out_dir": "<run dir>"}`. Before the reply, zero or more lines `{"stage": "read"}`, `{"stage": "save"}`, `{"stage": "model"}` in that order on the reply stream. Reply `{"ok": true, "report": {"units": "mm", "total_size": [x, y, z], "solids": 3, "parts": [{"name": "Base plate", "size": [100, 60, 5], "count": 1}, ...]}}`; files `out_dir/assembly.xbf` (the copy; `assembly.COPY_FILES == ("assembly.xbf",)`) and `out_dir/model.glb`. Errors `{"ok": false, "error": {"kind": "not_step" | "no_solids" | "export" | "internal", "message": ..., "line": null}}`.
- Produces (Python): `assembly.read_step(path: str) -> tuple[TDocStd_Document, str]` (doc, units; raises `assembly.ImportProblem(kind, message)`), `assembly.save_copy(doc, folder: str) -> None`, `assembly.open_copy(folder: str) -> TDocStd_Document`, `assembly.COPY_FILES: tuple[str, ...]`, `assembly.write_glb(doc, path: str) -> None`, `assembly.report(doc, units: str) -> dict`, `assembly.LINEAR_DEFLECTION = 0.3`, `assembly.ANGULAR_DEFLECTION = 0.5`, `convert.convert(step: str, out_dir: str, stage: Callable[[str], None]) -> dict` (the report).
- Produces (fixtures, `engine/tests/assemblies.py`): `write_three_part_step(path)`: assembly "Test robot" with "Base plate" (Box 100 x 60 x 5 centred at the origin, colour red) once and "Wheel" (Cylinder r 20, h 10) as **one** shape label used twice, at (40, 0, 15) and (-40, 0, 15); `write_inch_cube(path)` (a 25.4 mm cube written with `write.step.unit` = `INCH`); `write_no_solids(path)` (one planar face only); `write_broken_step(path)` (`b"ISO-10303-21;\nHEADER;\nthis is not STEP\n"`). Built with OCP `XCAFDoc_ShapeTool` (`AddShape`, `NewShape`, `AddComponent`), `TDataStd_Name`, `XCAFDoc_ColorTool`, written with `STEPCAFControl_Writer`.

- [ ] **Step 1: Spike the assembly copy, and record which way works.** In a scratch script (not committed), build `write_three_part_step`, read it with `STEPCAFControl_Reader` (name and colour modes on) into a `BinXCAF` document, save with `XCAFApp_Application.SaveAs(doc, path)`, then in a **new process** reopen into a fresh `TDocStd_Document("BinXCAF")` with `BinXCAFDrivers_DocumentRetrievalDriver().Read(TCollection_ExtendedString(path), doc, app)`. The planner tried this on 2026-12-20 with a 3-part assembly: status `PCDM_RS_OK`, all 4 shape labels and their names back, STEP written from it with 3 `NEXT_ASSEMBLY_USAGE_OCCURRENCE`, names kept and no triangles (`app.Open(path, doc)` gave `PCDM_RS_AlreadyRetrieved` and an empty doc, as in the notes). Confirm on the fixture that the Wheel's two components still point at **one** shape label and the red colour is back. If it holds: `COPY_FILES = ("assembly.xbf",)`. If not: fall back to `COPY_FILES = ("assembly.brep", "assembly.json")` (each different body once as BREP in one compound, plus a JSON tree of names, colours, components and 4 x 3 placement matrices, rebuilt with `XCAFDoc_ShapeTool`) behind the same `save_copy`/`open_copy`. Write the result, with timings, under a new heading "Assembly copy (Task 1 spike)" in `notes.md`, and in the docstring of `COPY_FILES`.

- [ ] **Step 2: Write the failing tests in `engine/tests/test_convert.py`** (they call `convert.convert` directly with a list-collecting `stage`, and through the worker where noted):

```python
def test_three_parts_report_counts_repeats_once(tmp_path):
    report = convert(str(step), str(out), stages.append)
    assert report["units"] == "mm"
    assert report["solids"] == 3
    assert report["total_size"] == pytest.approx([120, 60, 22.5], abs=1e-3)
    assert report["parts"] == [{"name": "Base plate", "size": [100, 60, 5], "count": 1},
                               {"name": "Wheel", "size": [40, 40, 10], "count": 2}]   # sorted by name
    assert stages == ["read", "save", "model"]

def test_the_copy_reopens_with_names_colours_and_one_wheel_body(tmp_path): ...
    # open_copy(out): shape labels named "Test robot", "Base plate", "Wheel"; the two wheel components
    # reference one label; Base plate's colour is (1, 0, 0) within 1e-3

def test_glb_is_in_metres_y_up_with_instances(tmp_path): ...
    # glTF JSON of model.glb: union of POSITION accessor min/max over all nodes, with node transforms,
    # spans x 0.12, y 0.0225 (Z became Y), z 0.06, within 1e-4; the Wheel mesh index appears in two nodes

def test_inch_step_reports_inches_and_millimetre_sizes(tmp_path):
    assert report["units"] == "in" and report["total_size"] == pytest.approx([25.4] * 3, abs=1e-3)

def test_convert_of_a_broken_step_is_not_step(tmp_path):       # ImportProblem kind "not_step"
def test_a_step_without_solids_is_no_solids(tmp_path):         # kind "no_solids", message "This STEP file has no solid parts."
def test_the_copy_has_no_triangles(tmp_path):
    # every face of open_copy(out)'s free shapes has no triangulation (BRep_Tool.Triangulation_s(face, loc) is None)

def test_worker_convert_sends_stages_then_one_reply(worker, tmp_path):
    stages, reply = worker().request_with_stages({"op": "convert", "step": str(step), "out_dir": str(tmp_path)})
    assert stages == ["read", "save", "model"] and reply["ok"] is True
    assert sorted(os.listdir(tmp_path)) == sorted(["input.step", "model.glb", *COPY_FILES])
```

Also add to `protocol/fixtures/robot/turns.json` the turn cases used by Tasks 2 and 9: `[{"at": [0,0,0], "turn": [0,0,90], "point": [1,0,0], "expected": [0,1,0]}, {"at": [0,0,0], "turn": [90,0,90], "point": [0,0,1], "expected": [1,0,0]}, {"at": [100,0,0], "turn": [0,0,90], "point": [30,20,3], "expected": [80,30,3]}, {"at": [5,-6,7], "turn": [0,90,0], "point": [1,0,0], "expected": [5,-6,6]}]` with an `"about"` line explaining extrinsic X-Y-Z (the second case tells it apart from intrinsic order).

In `test_worker.py`: add `Worker.request_with_stages(payload) -> tuple[list[str], dict]` (reads `{"stage": ...}` lines until the reply line, then `finish()` rules); update the unknown-op assertion to the new message.

- [ ] **Step 3: Run `cd engine && .venv/bin/pytest tests/test_convert.py tests/test_worker.py -v`.** Expected: new tests FAIL (module not found / unknown op).

- [ ] **Step 4: Implement `assembly.py` and `convert.py`, and the worker op.**
  - `read_step`: `STEPCAFControl_Reader` with `SetNameMode(True)`, `SetColorMode(True)`, `SetLayerMode(False)`; `ReadFile` not `IFSelect_RetDone` or `Transfer` false → `ImportProblem("not_step", "This isn't a STEP file.")`; no `TopAbs_SOLID` in any free shape → `ImportProblem("no_solids", ...)`. Units from `reader.Reader().FileUnits(lengths, angles, solid_angles)` (`TColStd_SequenceOfAsciiString`): `MILLIMETRE`→`"mm"`, `INCH`→`"in"`, `METRE`→`"m"`, otherwise the name in lower case; several different ones joined with `", "`. Geometry comes out in mm (OCCT's `xstep.cascade.unit` default), as build123d's import does.
  - `convert`: `stage("read")`, `read_step`; `stage("save")`, `save_copy` **before any meshing**; `stage("model")`, `write_glb` (`BRepMesh_IncrementalMesh(shape, 0.3, False, 0.5, True)` on each free shape, then `RWGltf_CafWriter(path, True)` with the same converter settings build123d's `export_gltf` uses, `Perform(doc, IndexedDataMap..., Message_ProgressRange())`); `report`. Report rules: `solids` counts `TopAbs_SOLID` met by `TopExp_Explorer` over each free shape (every repeat counts); `parts` one entry per simple (non-assembly) shape label that is used, `name` from its `TDataStd_Name` (else "Unnamed part"), `size` its own bounding box rounded as `measure._vec`, `count` how many times it appears in the expanded tree; sorted by name then size; `total_size` of all free shapes.
  - `worker.py`: request fields per op, `{"run": (source, sizes, out_dir), "export_step": (source, sizes, path), "convert": (step, out_dir)}`; unknown op message "Unknown request: op must be 'run', 'export_step', 'convert' or 'export_robot'."; `_handle(request, stage)` where `stage(name)` calls `_send(reply, {"stage": name})`; `ImportProblem` becomes `_error(kind, message)`. OCCT prints to descriptor 1, which the worker already points at stderr; keep it so.

- [ ] **Step 5: Run `cd engine && .venv/bin/pytest -v`.** Expected: PASS, all old tests unchanged apart from the unknown-op message.

- [ ] **Step 6: Commit**

```bash
git commit -m "feat(engine): convert a STEP once into an assembly copy, a 3D model and a report" -- engine/src/ftccad_engine/assembly.py engine/src/ftccad_engine/convert.py engine/src/ftccad_engine/worker.py engine/tests/assemblies.py engine/tests/test_convert.py engine/tests/test_worker.py protocol/fixtures/robot/turns.json
```

---

### Task 2: Engine `export_robot`, and `run` that also writes the STEP

**Files:**
- Create: `engine/src/ftccad_engine/export_robot.py`, `engine/tests/test_export_robot.py`
- Modify: `engine/src/ftccad_engine/assembly.py` (`write_step`, `placement`), `engine/src/ftccad_engine/worker.py`, `engine/tests/test_worker.py`

**Interfaces:**
- Consumes: Task 1's `open_copy`, `read_step`, `COPY_FILES`, fixtures, `turns.json`.
- Produces (engine request): `{"op": "export_robot", "name": "<robot project name>", "path": "<run dir>/robot.step", "items": [{"kind": "file", "name": "...", "copy": "<run dir>/file-1", "at": [x,y,z], "turn": [a,b,c]}, {"kind": "subsystem", "name": "Intake", "step": "<run dir>/sub-2.step", "at": [...], "turn": [...]}]}`. Stage lines `open` (once, before the first file item), `place` (before the subsystems), `write` (before writing). Reply `{"ok": true}`. Empty `items` → `_error("export", "There is nothing to export.")`. The engine writes exactly the items it is given; Rust decides which (Task 3).
- Produces (engine request): `run` takes optional `"with_step": true`, then also writes `out_dir/model.step` exactly as `export_step` would (same `to_compound`).
- Produces (Python): `assembly.placement(at, turn) -> TopLoc_Location` (`gp_Trsf` = translation(at) · Rz(c) · Ry(b) · Rx(a), degrees), `assembly.write_step(doc, path) -> None`, `export_robot.export_robot(name: str, items: list[dict], path: str, stage) -> None`.

- [ ] **Step 1: Write the failing tests** in `engine/tests/test_export_robot.py`:

```python
@pytest.mark.parametrize("case", TURNS["cases"])
def test_placement_matches_the_shared_turn_cases(case):
    p = gp_Pnt(*case["point"]).Transformed(placement(case["at"], case["turn"]).Transformation())
    assert [p.X(), p.Y(), p.Z()] == pytest.approx(case["expected"], abs=1e-9)

def test_new_parts_only_puts_the_subsystem_at_its_place(tmp_path):
    # plate.step from the export_step op with tests/designs.PLATE (60 x 40 x 6, centred)
    export_robot("Test robot", [{"kind": "subsystem", "name": "Intake", "step": plate, "at": [100, 0, 0], "turn": [0, 0, 90]}], out, stages.append)
    box = import_step(out).bounding_box()
    assert [box.min.X, box.min.Y, box.min.Z, box.max.X, box.max.Y, box.max.Z] == pytest.approx([80, -30, -3, 120, 30, 3], abs=0.1)
    assert "Intake" in names_in(out) and stages == ["place", "write"]

def test_whole_robot_keeps_names_repeats_and_adds_the_subsystem(tmp_path):
    # convert(three_part) into conv/, then export file item (copy=conv) + Intake as above
    text = out.read_text()
    assert text.count("MANIFOLD_SOLID_BREP") == 2 + 1          # Base plate, Wheel once, plate once
    assert len(import_step(out).solids()) == 3 + 1
    assert {"Test robot", "Base plate", "Wheel", "Intake"} <= names_in(out)
    assert stages == ["open", "place", "write"]

def test_whole_robot_has_no_display_triangles(tmp_path):
    assert not re.search(r"TRIANGULATED|TESSELLATED", out.read_text())

def test_whole_robot_is_at_most_one_and_a_half_times_the_original(tmp_path):
    assert out.stat().st_size <= 1.5 * (three_part.stat().st_size + plate.stat().st_size)

def test_a_moved_file_item_moves_its_whole_tree(tmp_path):   # file item at [0, 0, 100]: bbox z grows by 100 within 0.1

def test_nothing_to_export(tmp_path):                         # worker reply error kind "export", message as in Words

def test_run_with_step_writes_model_step_too(worker, tmp_path):   # in test_worker.py: model.step reopens 60 x 40 x 6
```

`names_in(path)` reads the STEP with `STEPCAFControl_Reader` and returns every `TDataStd_Name` of its shape labels.

- [ ] **Step 2: Run `cd engine && .venv/bin/pytest tests/test_export_robot.py tests/test_worker.py -v`.** Expected: FAIL.

- [ ] **Step 3: Implement.** `export_robot` makes a fresh `BinXCAF` document with length unit mm (`XCAFDoc_DocumentTool.SetLengthUnit_s(doc, 0.001)`), a top assembly label named `name`, and for each item: open the source (`open_copy(copy)` for a file, `read_step(step)` for a subsystem), make a wrapper assembly named after the item containing each free shape of the source, copied with `XCAFDoc_Editor.CloneShapeLabel_s` (keeps names, colours and shared bodies), and add the wrapper to the top assembly as a component at `placement(at, turn)`. `write_step`: call `STEPCAFControl_Controller.Init_s()` first, set `write.step.tessellated` to 0 with `Interface_Static.SetIVal_s` (it only exists after `Init_s`), `write.step.unit` "MM", name and colour modes on, `Transfer(doc, STEPControl_AsIs)`, `Write`; a write status other than `IFSelect_RetDone` raises the worker's `_Export`. Never mesh in this op.

- [ ] **Step 4: Run `cd engine && .venv/bin/pytest -v`.** Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git commit -m "feat(engine): export placed subsystems, or the whole robot with them, as STEP" -- engine/src/ftccad_engine/export_robot.py engine/src/ftccad_engine/assembly.py engine/src/ftccad_engine/worker.py engine/tests/test_export_robot.py engine/tests/test_worker.py
```

---

### Task 3: Rust engine: long requests with their own limits, stages and cancel

**Files:**
- Modify: `app/src-tauri/src/sandbox/mod.rs`, `app/src-tauri/src/engine.rs`, `app/src-tauri/src/lib.rs` (`Engine::new` call only)
- Create: `app/src-tauri/tests/common/mod.rs` (the fake-worker bench moved out of `tests/engine.rs`, taking both limits, so Task 4 can use it)
- Test: `app/src-tauri/tests/engine.rs` (fake workers), `app/src-tauri/tests/lockdown.rs` (Windows only)

**Interfaces:**
- Consumes: Task 1/2 engine requests and stage names; `COPY_FILES` (from Task 1's result; default `["assembly.xbf"]`).
- Produces (`sandbox`): `SandboxError::Cancelled`; `impl Limits { pub const CONVERT: Limits = Limits { memory_bytes: 6 * GIB, wall_time: 900 s } }`; `LockedWorker::request_with_stages(self, json: &str, cancel: &AtomicBool, on_stage: &mut dyn FnMut(&str)) -> Result<String, SandboxError>`: `wall_time` is one deadline for the whole request; lines that parse as `{"stage": "<text>"}` go to `on_stage`, the first other line is the reply; checks `cancel` at least every 250 ms and then kills the worker. `request` is unchanged.
- Produces (`engine`):
  ```rust
  #[derive(Serialize, Clone, Copy)] #[serde(rename_all = "lowercase")]
  pub enum Stage { Read, Save, Model, Open, Place, Write }
  #[derive(Serialize, Deserialize)] pub struct FileReport { pub units: String, pub total_size: [f64; 3], pub solids: u64, pub parts: Vec<FilePart>, #[serde(default)] pub parts_cut: u64 }
  #[derive(Serialize, Deserialize)] pub struct FilePart { pub name: String, pub size: [f64; 3], pub count: u64 }
  pub enum ExportItem { File { name: String, copy: PathBuf, at: [f64; 3], turn: [f64; 3] }, Subsystem { name: String, step: PathBuf, at: [f64; 3], turn: [f64; 3] } }
  pub const COPY_FILES: &[&str] = &["assembly.xbf"];
  impl Engine {
      pub fn new(files: EngineFiles, limits: Limits, long_limits: Limits) -> Engine;
      /// Copies `step` into the run folder, converts, checks and moves model.glb, the copy and report.json into `into` (an existing empty folder).
      pub fn convert(&self, project_id: &str, step: &Path, into: &Path, on_stage: &mut dyn FnMut(Stage)) -> Result<FileReport, EngineError>;
      /// `run` with `with_step`; moves model.glb and model.step into `into`, writes report.json there.
      pub fn run_placed(&self, project_id: &str, source: &str, into: &Path) -> Result<Report, EngineError>;
      /// Copies each item's files into the run folder, exports, saves to `dest` (.step/.stp). `whole` picks the long limits.
      pub fn export_robot(&self, project_id: &str, name: &str, items: &[ExportItem], whole: bool, dest: &Path, on_stage: &mut dyn FnMut(Stage)) -> Result<(), EngineError>;
      /// Stops the convert or export that runs or waits now. Does nothing to designs.
      pub fn cancel(&self);
  }
  ```

- [ ] **Step 1: Write the failing tests** in `tests/engine.rs`'s fake-worker module (scripts in the style of the existing `bench(script)`; bench gets `Limits` for both):
  - `convert_passes_known_stages_on_in_order` — fake prints `{"stage":"read"}`, `{"stage":"bogus"}`, `{"stage":"model"}`, then a good convert reply after writing `model.glb` (copy `plate.glb` bytes) and `assembly.xbf`; `on_stage` saw `[Read, Model]`; `into` holds exactly `model.glb`, `assembly.xbf`, `report.json`.
  - `the_input_step_is_in_the_run_folder` — fake checks `os.path.getsize(request["step"])` equals the source's size and that the path is inside `out_dir`, else replies an error.
  - `convert_gets_its_own_limits_and_designs_keep_theirs` — design limit 1 s, long limit 4 s: a convert fake sleeping 2 s succeeds; a design fake sleeping 2 s gives kind `timeout`.
  - `stage_lines_do_not_stretch_the_time_limit` — fake prints a stage every 200 ms forever; long limit 1 s → kind `timeout`, message "Opening this file took longer than 15 minutes and was stopped."
  - `a_cancelled_convert_stops_the_worker_and_leaves_no_files` — fake prints `read` then sleeps; `cancel()` from another thread after the stage; result kind `cancelled`, message "Stopped."; the fake's pid is gone within 5 s; `into` is empty; the next `run_design` works.
  - `a_cancel_before_the_convert_starts_is_honoured` — hold the engine busy with a slow design on one thread, start a convert on another, `cancel()` while it waits; the convert returns `cancelled` without starting a worker (count starts as the existing tests do).
  - `a_link_in_place_of_a_convert_output_is_refused` and `a_convert_model_that_is_not_glb_is_refused` (as the existing `links_in_place_of_results_are_refused`).
  - `convert_reports_over_the_limits_are_cut` — 5,001 parts and a 150-character name: `parts.len() == 5000`, `parts_cut == 1`, the name has 100 characters ending in "…".
  - `export_robot_copies_its_inputs_and_saves_the_step` — fake checks every `copy`/`step` path exists inside the run folder and writes `ISO-10303-21;...` to `path`; `dest` has it; a reply file without the STEP prefix is refused as today.
  - `memory_and_timeout_words_for_convert_and_export` — map `SandboxError::OutOfMemory`/`TimedOut` to the Words table's sentences, kinds `memory`/`timeout`.
  - In `tests/lockdown.rs` (Windows): `a_file_put_in_the_run_folder_by_the_app_is_readable_by_the_design` — the app writes a file into the run folder after the first worker started (as `convert` does), a design reads it; and a file in the store folder next to `jobs` is still unreadable.

- [ ] **Step 2: Run `cd app/src-tauri && cargo test --test engine`.** Expected: new tests FAIL to compile.

- [ ] **Step 3: Implement.** `handle` gains the limits to use, a `prepare` step that may copy inputs into the run folder (`FnOnce(&Path) -> Result<Value, Failure>`), and an optional stage sink; it takes the waiting worker only when the limits are the usual ones (a waiting worker was started with the design limits; otherwise drop it and spawn with `long_limits`), and still prepares a usual waiting worker afterwards. Copy inputs with `io::copy` between `File`s (not `fs::copy`), so that on Windows the new file takes the run folder's inherited rights. `cancel` is an `AtomicBool` that `convert`/`export_robot` clear **before** taking the lock and check right after taking it. Outputs: the same checks as `read_result` (real folders, real file, no link) with a cap of 2 GiB each for convert outputs, `is_glb` for `model.glb`, then `fs::rename` into `into`; `report.json` is written by Rust from the checked `FileReport` (cut to `MAX_LIST` parts, names shortened to `MAX_NAME_CHARS` with `shorten`). `export_robot` sends file items only when `whole` is true; with no items left it returns the "There is nothing to export." error without starting a worker. `lib.rs`: `Engine::new(engine_files(app)?, Limits::default(), Limits::CONVERT)`.

- [ ] **Step 4: Run `cd app/src-tauri && cargo test`.** Expected: PASS (lockdown tests run on Windows only).

- [ ] **Step 5: Commit**

```bash
git commit -m "feat(app): long engine requests with their own limits, stages and cancel" -- app/src-tauri/src/sandbox/mod.rs app/src-tauri/src/engine.rs app/src-tauri/src/lib.rs app/src-tauri/tests/common/mod.rs app/src-tauri/tests/engine.rs app/src-tauri/tests/lockdown.rs
```

---

### Task 4: Rust file store and the robot commands

**Files:**
- Create: `app/src-tauri/src/files.rs`, `app/src-tauri/src/robot.rs`, `app/src-tauri/tests/files.rs`, `app/src-tauri/tests/fixtures/three-parts.step` (written once by `engine/tests/assemblies.py`'s `write_three_part_step`, about 2 KB, committed)
- Modify: `app/src-tauri/src/lib.rs` (modules, `FileStore` managed state, commands), `app/src-tauri/capabilities/main.json` (`"dialog:allow-open"`)

**Interfaces:**
- Consumes: Task 3's `Engine::convert`, `run_placed`, `export_robot`, `cancel`, `Stage`, `FileReport`, `ExportItem`, `Model::into_bytes` layout.
- Produces (`files`):
  ```rust
  pub const MAX_IMPORT_BYTES: u64 = 500_000_000;
  pub fn engine_stamp() -> &'static str;   // SHA-256 hex of include_bytes! of engine assembly.py, convert.py, export_robot.py and engine/requirements-windows.lock, computed once
  pub fn is_sha256(text: &str) -> bool;    // 64 lowercase hex
  pub fn copy_hashing(from: &mut impl Read, to: &mut impl Write, limit: u64) -> Result<(String, u64), EngineError>;
  #[derive(Serialize)] #[serde(rename_all = "camelCase")] pub struct Imported { pub sha256: String, pub name: String, pub bytes: u64, pub was_new: bool }
  #[derive(Serialize, PartialEq, Debug)] #[serde(rename_all = "lowercase")] pub enum FileState { Ready, Stored, Missing }
  pub struct FileStore { /* root = <app local data>/files, cache = <app local data>/cache/placed */ }
  impl FileStore {
      pub fn new(app_local_data: &Path) -> FileStore;
      pub fn import(&self, from: &Path) -> Result<Imported, EngineError>;
      pub fn receive(&self, sha256: &str, from: &mut impl Read, limit: u64) -> Result<(), EngineError>; // download target; hash must match
      pub fn state(&self, sha256: &str) -> FileState;
      pub fn step(&self, sha256: &str) -> Option<PathBuf>;
      pub fn converted(&self, sha256: &str) -> Option<PathBuf>;       // <root>/<sha256>/ with matching engine.txt
      pub fn start_convert(&self, sha256: &str) -> io::Result<PartFolder>;  // <root>/<sha256>.part-N
      pub fn forget(&self, sha256: &str);                              // removes the STEP and its folders
      pub fn placed(&self, project_id: &str, version: u32, source: &str) -> Option<PathBuf>; // cache hit: stamp and source SHA-256 match
      pub fn placed_folder(&self, project_id: &str, version: u32) -> Option<PathBuf>;        // stamp matches; for export, which has no source
      pub fn start_placed(&self, project_id: &str, version: u32) -> io::Result<PartFolder>;
  }
  impl PartFolder { pub fn path(&self) -> &Path; pub fn finish(self, extra: &[(&str, &str)]) -> io::Result<PathBuf>; } // writes engine.txt (+ extra files), renames into place; Drop removes an unfinished one
  ```
- Produces (Tauri commands in `robot.rs`, all errors as `EngineError`):
  `import_robot_file(path: PathBuf) -> Imported` · `robot_file_state(sha256: String) -> FileState` · `convert_robot_file(project_id: String, sha256: String, on_stage: Channel<Stage>) -> FileReport` · `robot_file_model(sha256: String) -> Response` (4-byte length, report JSON, GLB, as `Model::into_bytes`) · `placed_model(project_id: String, version: u32, source: String) -> Response` (same layout with a design `Report`) · `export_robot(project_id: String, name: String, items: Vec<RobotItem>, whole: bool, dest_path: PathBuf, on_stage: Channel<Stage>) -> ()` · `cancel_engine()` · `forget_robot_file(sha256: String)`.
  `RobotItem` (from the app, `#[serde(tag = "kind", rename_all = "camelCase")]`): `File { sha256, name, at, turn }` | `Subsystem { project_id, version, name, at, turn }`.
  Each command is a thin wrapper around a plain `pub fn` in `robot.rs` that takes `&Engine`, `&FileStore` and a `&mut dyn FnMut(Stage)` (`convert_file`, `file_model`, `placed_model_bytes`, `export`), so `tests/files.rs` calls them without Tauri. A bad `sha256` or project id gives `EngineError::internal()` ("Something went wrong in the app. Try again."): only the app's own code sends these.

- [ ] **Step 1: Write the failing tests** in `tests/files.rs` (store in a `TempDir`; convert tests use the fake-worker bench of `tests/common/mod.rs` from Task 3):
  - `import_hashes_while_copying_and_names_the_file` — `tests/fixtures/three-parts.step`: `sha256` equals `sha2` of the bytes, `name` is "three-parts", `was_new` true, then false on a second import, and `<root>/<sha>.step` exists once.
  - `a_file_that_is_not_step_is_refused_and_nothing_is_kept` — a PNG renamed `.step`: "This isn't a STEP file."; no file and no `.part` left in the root.
  - `a_file_over_500_mb_is_refused_before_copying` — a sparse file of 500,000,001 bytes (`set_len`): the sentence from Words; nothing written.
  - `copy_hashing_stops_at_the_limit` and `copy_hashing_on_a_full_disk_says_so` — a writer that fails with `ErrorKind::StorageFull`: "There isn't enough space on this laptop for this file."
  - `only_absolute_step_paths_are_taken` — relative path, `.txt`, a folder, a link: refused.
  - `a_ready_file_is_not_converted_again` — after a converted folder with the current stamp exists, `convert_robot_file`'s helper returns its `report.json` without a worker start.
  - `a_folder_from_another_engine_counts_as_not_converted` — `engine.txt` "old": `state` is `Stored`, `converted` is `None`.
  - `a_cancelled_convert_leaves_no_folder_and_forgets_a_new_step` — the command helper with `was_new` semantics: after `cancelled`, no `<sha>/` and no `.part-*`; `forget` removes the STEP.
  - `receive_checks_the_hash_and_keeps_nothing_on_a_mismatch`.
  - `the_placed_cache_is_used_for_the_same_source_and_engine` — second `placed_model` with the same source starts no worker; another source runs again.
  - `bad_sha256_strings_are_refused` — upper case, 63 characters, `../`: every plain function refuses with kind `internal` and touches no file.

- [ ] **Step 2: Run `cd app/src-tauri && cargo test --test files`.** Expected: FAIL to compile.

- [ ] **Step 3: Implement.** `import`: `is_step_path`-style check (absolute, `.step`/`.stp`, a real file, not a link), size from metadata against `MAX_IMPORT_BYTES`, first 13 bytes must be `ISO-10303-21;` (else NOT_STEP), copy with `copy_hashing` into `<root>/.import-<random>.part` (`tempfile::Builder` in `root`), then rename to `<sha>.step` unless it exists (then drop the part, `was_new` false). `name` is the file stem. Reading errors other than size give "The app can't read that file. Check that it isn't open in another program." `convert_robot_file`: `converted` → read its `report.json`; else `start_convert`, `Engine::convert(project_id, step, part.path(), ...)` sending each `Stage` on the channel, `part.finish(&[])`. `robot_file_model` reads `model.glb` (cap 512 MiB, `is_glb`) and `report.json` from `converted`. `placed_model`: cache hit or `run_placed` into `start_placed`, `finish(&[("source.sha256", hash)])`. `export_robot`: map items to `ExportItem` with paths from the store (`converted(sha)` for files, `placed_folder(project, version)`'s `model.step` for subsystems); a missing one gives "Wait until every part of the robot is shown, then export again." All long commands run on `spawn_blocking` like `in_background`.

- [ ] **Step 4: Run `cd app/src-tauri && cargo test`.** Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git commit -m "feat(app): file store with SHA-256, converted folders per engine, robot commands" -- app/src-tauri/src/files.rs app/src-tauri/src/robot.rs app/src-tauri/src/lib.rs app/src-tauri/capabilities/main.json app/src-tauri/tests/files.rs app/src-tauri/tests/fixtures/three-parts.step
```

---

### Task 5: Server file store: `PUT`/`GET`/`HEAD /files/{sha256}`

**Files:**
- Create: `server/src/ftccad_server/files.py`, `server/tests/test_files.py`
- Modify: `server/src/ftccad_server/app.py` (gate limit for file uploads, routes), `server/src/ftccad_server/config.py` (`Settings.files_dir` = `data_dir / "files"`)

**Interfaces:**
- Produces (HTTP): `PUT /files/{sha256}` with `Content-Length` and the raw bytes → `200 {"sha256": ..., "size": n}`; `GET /files/{sha256}` → `200` raw bytes (decompressed), `Content-Length` the original size, `application/octet-stream`; `HEAD /files/{sha256}` → `200` or `404`. Errors `{"error": sentence}`: `400` not a hash or damaged, `403` (`people.refusal(position, "keep")`) for PUT, `404` unknown, `411` no length, `413` too big, `507` below 5 GB free or disk full. Every route needs a laptop key (the gate).
- Produces (Python): `files.MAX_FILE_BYTES = 500_000_000`, `files.MIN_FREE_BYTES = 5_000_000_000`, `class FileStore(root: Path)` with `has(sha256) -> bool`, `size(sha256) -> int | None`, `async receive(sha256: str, length: int, chunks: AsyncIterator[bytes]) -> int`, `read(sha256) -> Iterator[bytes]`, `class FileRefused(Exception)` with `status` and the sentence; `FileStore.has` is used by Task 6.

- [ ] **Step 1: Write the failing tests** (`server/tests/test_files.py`, with the existing API test client and a builder and a "none" laptop):

```python
def test_upload_then_download_gives_the_same_bytes(api): ...       # PUT 200, HEAD 200, GET bytes equal; stored as <files>/<sha>.gz, smaller than the bytes for STEP-like text
def test_a_wrong_hash_is_damaged_and_keeps_nothing(api): ...        # 400 "The file was damaged on the way. Try again."; no file, no .part
def test_no_position_cannot_upload_but_can_download(api): ...       # PUT 403 with people.refusal("none", "keep"); GET by any key works
def test_upload_without_key_gets_401(api): ...
def test_over_500_mb_is_refused_before_reading(api): ...           # Content-Length 500_000_001 → 413 sentence, body never read
def test_a_lying_length_is_stopped_while_reading(api): ...          # header says 10, sends 20 → 413/400, nothing stored
def test_below_5gb_free_refuses_before_reading(api, monkeypatch):   # shutil.disk_usage → free 5_000_000_000 - 1 + length: 507 sentence
def test_full_disk_while_writing_keeps_nothing(api, monkeypatch):   # gzip write raises OSError(ENOSPC): 507, no .part left
def test_upload_cut_off_leaves_nothing_and_a_retry_stores_it(api):  # client disconnect mid-body (ASGI http.disconnect): no file; second PUT 200
def test_two_uploads_of_one_file_at_once_store_it_once(api):        # two concurrent PUTs: both 200, one <sha>.gz, no .part files
def test_bad_hash_strings_are_400(api): ...                         # "ABC", 63 hex, upper-case: "That is not a file's SHA-256."
def test_other_routes_keep_the_2_mb_limit(api): ...                 # POST /projects with 2_000_001 bytes still 413
```

- [ ] **Step 2: Run `pytest server/tests/test_files.py -v`.** Expected: FAIL.

- [ ] **Step 3: Implement.** The gate passes `MAX_FILE_BYTES` to `_limited` for `PUT` on paths under `/files/`, `MAX_BODY` otherwise. `receive`: refuse a bad hash, a missing length (411), a length over the cap (413), `shutil.disk_usage(root).free - length < MIN_FREE_BYTES` (507) before reading; then stream into `<root>/.<sha>.<uuid4>.part` through `gzip.open(..., "wb", compresslevel=6)` in a worker thread (`anyio.to_thread`/`run_in_threadpool`, never blocking the event loop), hashing the raw bytes and counting them; on any exception or disconnect delete the part; on a hash or length mismatch 400; else `os.replace` to `<sha>.gz` (a file already there is the same content). `read` streams decompressed chunks from a thread; `Content-Length` from the size kept at upload (gzip `ISIZE` trailer). `HEAD` and `GET` share one route.

- [ ] **Step 4: Run `pytest server/tests -v`.** Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git commit -m "feat(server): file store for imported STEP files, once per SHA-256" -- server/src/ftccad_server/files.py server/src/ftccad_server/app.py server/src/ftccad_server/config.py server/tests/test_files.py
```

---

### Task 6: Server robot projects: empty first version, checked versions, who may change them

**Files:**
- Create: `server/src/ftccad_server/robots.py`, `server/tests/test_robots.py`, `protocol/fixtures/robot/docs.json`
- Modify: `server/src/ftccad_server/store.py` (`create_project` start source for robots; `project_kind`), `server/src/ftccad_server/people.py` (right `change_robot`), `server/src/ftccad_server/app.py` (`keep_version` robot branch), `server/src/ftccad_server/jobs.py` (no AI jobs on robots), `server/tests/test_people.py`, `server/tests/test_api.py`

**Interfaces:**
- Consumes: Task 5's `FileStore.has`.
- Produces (Python): `robots.EMPTY_ROBOT = '{"robot": 1, "items": []}'`, `robots.check_robot(source: str) -> dict` (raises `robots.BadRobot` with "The server can't read this robot list. Update the app."), `robots.files_of(doc) -> list[str]`, `robots.subsystems_of(doc) -> list[tuple[str, int]]`; `Store.project_kind(project_id: str) -> str`; `people.Right` gains `"change_robot"` with `LEAST["change_robot"] = "lead"` and `_REFUSALS["change_robot"] = "Mechanical leads and mentors can change the robot."`; `jobs.ROBOT_NO_AI = "The assistant can't change a robot yet."`.
- Produces (fixture `protocol/fixtures/robot/docs.json`): `{"about": ..., "valid": [docs], "invalid": [{"why": ..., "doc": <JSON value or raw text>}]}` with at least: the spec's example; the empty robot; one subsystem twice with different ids. Invalid: `"robot": 2`; extra top-level key; duplicate `id`; upper-case or non-UUID `id`; `file` of 63 characters; `at` with 2 numbers, a string, `NaN`/`1e999` text, 10000.5; `turn` 361; `version` 0 or 1.5; `name` empty or 101 characters; 201 items; unknown `kind`; a `subsystem` with a `file` field; not JSON; a JSON list.

- [ ] **Step 1: Write the failing tests:**
  - `test_robots.py`: `test_every_valid_fixture_passes` and `test_every_invalid_fixture_is_refused` (parametrized over the fixture), `test_empty_robot_is_exact`.
  - `test_people.py`: `test_change_robot_is_for_leads_and_mentors` (`may("builder", "change_robot")` false, `"lead"` and `"mentor"` true) and `refusal("builder", "change_robot") == "Mechanical leads and mentors can change the robot. Your position: Builder."`.
  - `test_api.py`:
    - `test_a_new_robot_starts_with_an_empty_list` — lead makes a robot: version 1 source is `EMPTY_ROBOT`.
    - `test_a_builder_cannot_keep_a_robot` — 403 with the sentence; a lead can.
    - `test_a_robot_version_must_be_a_valid_list` — 400 sentence; nothing stored.
    - `test_a_robot_keep_needs_its_files_on_the_server` — 400 "The robot's STEP file isn't on the server yet. Press Keep again to send it."; after a PUT of that file it is 200.
    - `test_a_placed_subsystem_must_be_a_kept_subsystem_version` — unknown project, a robot project, version 99: 400 "A placed subsystem version isn't on the server."
    - `test_a_robot_keep_cannot_name_a_job` — `job_id` set: 400 "That job is not from this project and laptop."
    - `test_subsystem_keeps_are_unchanged` — a builder still keeps Python source in a subsystem.
    - `test_the_assistant_is_refused_on_a_robot` — `job.start` on a robot project answers an error message `ROBOT_NO_AI`.

- [ ] **Step 2: Run `pytest server/tests/test_robots.py server/tests/test_people.py server/tests/test_api.py -v`.** Expected: FAIL.

- [ ] **Step 3: Implement.** `check_robot` parses with `json.loads(source, parse_constant=<refuse>)`, checks the exact shape of Global Constraints (`bool` is not a number; ids by `uuid.UUID(x)` and `str(UUID) == x`). In `keep_version`: if `store.project_kind(project_id) == "robot"`: `need("change_robot")`, refuse `job_id`, `check_robot`, every `files_of` hash `files.has`, every `subsystems_of` pair is a kept version of a `subsystem` project; then `store.keep_version` as today. Otherwise unchanged (`need("keep")`). `create_project` uses `EMPTY_ROBOT` for `kind == "robot"`. `jobs.start` raises `Refused(ROBOT_NO_AI)` when the project's kind is robot. No database layout change: `LAYOUT` stays 3, because files live on disk by hash.

- [ ] **Step 4: Run `pytest server/tests -v`.** Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git commit -m "feat(server): robot projects keep checked lists, changed only by leads and mentors" -- server/src/ftccad_server/robots.py server/src/ftccad_server/store.py server/src/ftccad_server/people.py server/src/ftccad_server/app.py server/src/ftccad_server/jobs.py server/tests/test_robots.py server/tests/test_people.py server/tests/test_api.py protocol/fixtures/robot/docs.json
```

---

### Task 7: Rust transfer: send and get files with progress

**Files:**
- Create: `app/src-tauri/src/transfer.rs`, `app/src-tauri/tests/transfer.rs`
- Modify: `app/src-tauri/src/settings.rs` (`pub(crate) fn server_and_key(&self) -> Option<(String, String)>`), `app/src-tauri/src/lib.rs` (commands), `app/src-tauri/Cargo.toml` (`tauri-plugin-http` features `["rustls-tls", "blocking"]`)

**Interfaces:**
- Consumes: Task 4's `FileStore::step`, `FileStore::receive`, `is_sha256`; Task 5's routes and statuses; `settings::is_way_safe`.
- Produces:
  ```rust
  #[derive(Serialize, Clone, Copy)] pub struct Progress { pub done: u64, pub total: u64 }
  pub fn has_file(url: &str, key: &str, sha256: &str) -> Result<bool, EngineError>;
  pub fn upload(url: &str, key: &str, file: &Path, sha256: &str, on_progress: &mut dyn FnMut(Progress)) -> Result<(), EngineError>;
  pub fn download(url: &str, key: &str, sha256: &str, store: &FileStore, on_progress: &mut dyn FnMut(Progress)) -> Result<(), EngineError>;
  // commands: server_has_file(sha256) -> bool; upload_file(sha256, on_progress: Channel<Progress>); download_file(sha256, on_progress: Channel<Progress>)
  ```
  Errors: kind `server`; no answer → "The server can't be reached."; a server `{"error": ...}` answer → its sentence (shortened to 300 characters); a GET body whose hash differs → "The file was damaged on the way. Try again." The key goes only in `Authorization: Bearer`, never into an error or a log. No proxy, no redirects, as `updates.rs`; connect timeout 20 s, no total timeout (a 500 MB file on school Wi-Fi takes minutes); a read stall of 60 s ends it.

- [ ] **Step 1: Write the failing tests** with a one-thread HTTP server on `127.0.0.1:0` in the test (plain `TcpListener`, answering by hand):
  - `upload_sends_the_key_the_length_and_the_bytes` — the fake records method, path `/files/<sha>`, `authorization`, `content-length`, and the body; progress ends at `done == total == len`.
  - `an_upload_cut_off_is_an_error_and_a_second_try_works` — the fake closes after half the body the first time.
  - `a_server_refusal_brings_its_sentence` — 507 with the Words sentence.
  - `download_checks_the_hash_and_keeps_nothing_when_damaged` — wrong bytes: error; store has no STEP and no part file; right bytes: `FileState::Stored`.
  - `a_download_cut_off_leaves_nothing`.
  - `has_file_reads_200_and_404`.
  - `the_key_is_never_in_an_error` — every error's `message` lacks the key.
  - `no_server_set_up_is_unreachable` — `server_and_key()` `None`: "The server can't be reached." without a request.

- [ ] **Step 2: Run `cd app/src-tauri && cargo test --test transfer`.** Expected: FAIL to compile.

- [ ] **Step 3: Implement** with `tauri_plugin_http::reqwest::blocking::Client` on the blocking thread pool (`spawn_blocking`): upload body `Body::sized(CountingReader(File), len)` where `CountingReader` reports progress at most every 1 MiB; download reads the response in 64 KiB chunks into `FileStore::receive` through a reader that counts. Each command checks `is_sha256`, gets `server_and_key()`, and refuses with `UNREACHABLE` unless `is_way_safe(url)`.

- [ ] **Step 4: Run `cd app/src-tauri && cargo test`.** Expected: PASS.

- [ ] **Step 5: Commit** (list any crates that `blocking` added to `Cargo.lock` in the message body)

```bash
git commit -m "feat(app): send and get imported files with progress" -- app/src-tauri/src/transfer.rs app/src-tauri/src/settings.rs app/src-tauri/src/lib.rs app/src-tauri/Cargo.toml app/src-tauri/Cargo.lock app/src-tauri/tests/transfer.rs
```

---

### Task 8: App robot data model, client and editor state

**Files:**
- Create: `app/src/lib/robot.ts`, `app/src/lib/robot.test.ts`, `app/src/lib/robotFiles.ts`, `app/src/lib/robotFiles.test.ts`, `app/src/state/robot.ts`, `app/src/state/robot.test.ts`
- Modify: `app/src/lib/serverClient.ts` (`ProjectInfo.kind`, `createProject(name, kind)`), `app/src/lib/team.ts` (`change_robot`), `app/src/state/workspace.ts` (`createRobot`, `keepRobot`, `projectVersion`, assistant refused on robots), their tests

**Interfaces:**
- Consumes: Task 4/7 command names and payloads; Task 6 rights and sentences; `protocol/fixtures/robot/docs.json`.
- Produces (`lib/robot.ts`):
  ```ts
  export type Vec3 = [number, number, number];
  export interface FileItem { id: string; kind: "file"; file: string; name: string; at: Vec3; turn: Vec3 }
  export interface SubsystemItem { id: string; kind: "subsystem"; project: string; version: number; name: string; at: Vec3; turn: Vec3 }
  export type RobotItem = FileItem | SubsystemItem;
  export interface RobotDoc { robot: 1; items: RobotItem[] }
  export const LIMIT_MM = 10_000, LIMIT_DEG = 360, MAX_ITEMS = 200;
  export const EMPTY_ROBOT: RobotDoc;
  export function parseRobot(source: string): RobotDoc;           // throws Error("The server can't read this robot list. Update the app.")
  export function writeRobot(doc: RobotDoc): string;               // keys in the spec's order
  export function fileItem(sha256: string, name: string): FileItem;               // crypto.randomUUID(), at/turn zero
  export function subsystemItem(project: ProjectInfo): SubsystemItem;            // version = project.latest
  export function itemName(item: RobotItem, projects: ProjectInfo[]): string;    // current project name for a subsystem, else item.name
  ```
- Produces (`lib/robotFiles.ts`, each rejects with `EngineError` via `toEngineError`): `type Stage = "read" | "save" | "model" | "open" | "place" | "write"`, `STAGE_WORDS: Record<Stage, string>`, `interface FileReport { units: string; total_size: Vec3; solids: number; parts: { name: string; size: Vec3; count: number }[]; parts_cut: number }`, `importRobotFile(path)`, `robotFileState(sha256)`, `convertRobotFile(projectId, sha256, onStage)`, `robotFileModel(sha256): Promise<{ report: FileReport; glb: ArrayBuffer }>`, `placedModel(projectId, version, source): Promise<{ report: Report; glb: ArrayBuffer }>`, `exportRobot(projectId, name, items: ExportItem[], whole, destPath, onStage)`, `cancelEngine()`, `forgetRobotFile(sha256)`, `serverHasFile(sha256)`, `uploadFile(sha256, onProgress)`, `downloadFile(sha256, onProgress)`; `type ExportItem = { kind: "file"; sha256; name; at; turn } | { kind: "subsystem"; projectId; version; name; at; turn }`.
- Produces (`state/robot.ts`):
  ```ts
  export type ItemView =
    | { step: "getting"; done: number; total: number }
    | { step: "converting"; stage: Stage | "copying"; since: number }
    | { step: "making" }
    | { step: "shown"; glb: ArrayBuffer; size: Vec3; isFile: boolean }
    | { step: "failed"; error: EngineError };
  export interface RobotState {
    keptVersion: number | null; kept: RobotDoc; doc: RobotDoc; picked: string | null;
    views: Record<string, ItemView>;                       // by item id
    importing: { name: string; stage: Stage | "copying"; since: number } | null;
    keeping: { step: "sending"; name: string; done: number; total: number } | { step: "keeping" } | null;
    notice: { text: string; isProblem: boolean; canGetLatest?: boolean } | null;
  }
  export interface RobotDeps {
    files: typeof import("../lib/robotFiles");
    projectVersion(id: string, n?: number): Promise<Project>;
    keep(projectId: string, base: number, source: string): Promise<{ n: number } | { problem: string; isConflict: boolean }>;
    now(): number;
  }
  export class RobotEditor {
    constructor(projectId: string, deps: RobotDeps);
    subscribe(listener: () => void): () => void; getState(): RobotState;
    open(version: { n: number; source: string }): void;   // parse, then make each item's view one after the other
    importFile(path: string): Promise<void>; cancelImport(): void;
    addSubsystem(project: ProjectInfo): Promise<void>;
    move(id: string, at: Vec3, turn: Vec3): void; remove(id: string): void; useNewer(id: string, latest: number): void;
    pick(id: string | null): void; undo(): void; getLatest(): Promise<void>;
    keep(): Promise<void>; isChanged(): boolean; retry(id: string): void;
  }
  ```
- Produces (`workspace.ts`): `createRobot(name: string): Promise<string | null>`; `keepRobot(projectId, base, source)` matching `RobotDeps.keep` (409 → `{ problem: CONFLICT, isConflict: true }`, then a `lookedUp` of that project); `projectVersion(id, n?)`; `whyNotSend` returns `ROBOT_NO_AI` ("The assistant can't change a robot yet.") when the open project's `kind` is `"robot"`. `team.ts`: `Right` gains `"change_robot"` (least `lead`, sentence as the server's).

- [ ] **Step 1: Write the failing tests** (plain project; Tauri mocked with `mockIPC` as `engine.test.ts` does):
  - `robot.test.ts`: `every valid fixture parses and writes back the same JSON`, `every invalid fixture throws the sentence`, `itemName uses the current project name` (renamed project "Intake 2" → "Intake 2"; unknown project → stored name), `subsystemItem takes the latest kept version`, `fileItem ids are uuids and differ`.
  - `robotFiles.test.ts`: `convert passes stages from the channel in order`, `a model answer is split into report and glb` (same 4-byte layout as `runDesign`), `errors become EngineErrors`.
  - `state/robot.test.ts` (fake `deps`):
    - `opening gets a missing file, converts it, then shows it` — views go `getting` → `converting` (`read`, `save`, `model`) → `shown`, one item at a time.
    - `a subsystem is made once and its name is in the view` — `projectVersion(project, 7)` then `placedModel(project, 7, source)`.
    - `one failed item does not stop the others` and `retry makes it again`.
    - `importing adds the file at the origin as a change that isn't kept` — `doc.items[0]` is `{kind: "file", at: [0,0,0], turn: [0,0,0]}`, `isChanged()` true.
    - `Cancel during import keeps nothing` — `cancelImport` calls `cancelEngine`; the convert rejects `cancelled`; `forgetRobotFile` called only when `wasNew`; no item; no notice.
    - `an inch file says so after import` — notice text from Words.
    - `keep sends the file first and keeps only after it arrived` — `serverHasFile` false → `uploadFile` with progress in `keeping` → then `keep(projectId, base, writeRobot(doc))`; an upload that fails leaves `doc` changed, shows the error and never calls `keep`.
    - `a file the server has is not sent again`.
    - `a conflict keeps the change and offers Get latest` and `getLatest drops the change and opens the newest`.
    - `move, remove, useNewer and undo change only the doc`.
  - `workspace.test.ts`: `createRobot asks for kind robot`, `the assistant can't be asked in a robot project`.
  - `team.test.ts`: `change_robot greys builders with the server's sentence`.

- [ ] **Step 2: Run `cd app && npx vitest run --project plain src/lib/robot.test.ts src/lib/robotFiles.test.ts src/state`.** Expected: FAIL.

- [ ] **Step 3: Implement** the modules above. `RobotEditor` runs item work strictly one at a time (the engine does too) and drops results of an `open` that a newer `open` replaced. Elapsed time is `deps.now() - since`, read by the screen.

- [ ] **Step 4: Run `cd app && npm run check && npx vitest run --project plain`.** Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git commit -m "feat(app): robot list, robot file commands and the robot editor state" -- app/src/lib/robot.ts app/src/lib/robot.test.ts app/src/lib/robotFiles.ts app/src/lib/robotFiles.test.ts app/src/state/robot.ts app/src/state/robot.test.ts app/src/lib/serverClient.ts app/src/lib/serverClient.test.ts app/src/lib/team.ts app/src/lib/team.test.ts app/src/state/workspace.ts app/src/state/workspace.test.ts
```

---

### Task 9: App robot view: every item at its place, the item list, "At", Add a subsystem

**Files:**
- Create: `app/src/view/placement.ts`, `app/src/view/placement.test.ts`, `app/src/components/RobotDesign.tsx`, `app/src/components/RobotItems.tsx`, `app/src/components/AddSubsystem.tsx`, `app/src/components/RobotDesign.test.tsx`
- Modify: `app/src/view/Viewer.ts` (`show`), `app/src/view/glb.ts` and `app/src/view/scene.ts` (limits parameter), `app/src/view/ModelView.tsx` (`items` prop), `app/src/view/Viewer.test.ts`, `app/src/App.tsx` (robot branch), `app/src/App.css`, `app/src/components/Icons.tsx` (icons if needed)
- Fixture: `app/src/view/fixtures/three-parts.glb` made by `make.py` from `engine/tests/assemblies.py`'s assembly through `convert`

**Interfaces:**
- Consumes: Task 8's `RobotEditor`, `RobotState`, `itemName`, `subsystemItem`; `whyNotHere(state, "change_robot")`.
- Produces:
  ```ts
  // view/placement.ts
  export function placement(at: Vec3, turn: Vec3): THREE.Matrix4;   // Euler(rad(a), rad(b), rad(c), "ZYX") = Rz·Ry·Rx, then translate by at
  // view/glb.ts
  export interface Limits { triangles: number; pieces: number; jsonBytes: number }
  export const DESIGN_LIMITS: Limits;                                // today's 1_000_000 / 100_000 / 24 MiB
  export const FILE_LIMITS: Limits = { triangles: 8_000_000, pieces: 1_000_000, jsonBytes: 128 * 1024 * 1024 };
  export function readGlb(glb: ArrayBuffer, limits?: Limits): Part[];
  // view/scene.ts:  readModel(glb, limits = DESIGN_LIMITS)
  // view/Viewer.ts
  export interface ViewItem { key: string; glb: ArrayBuffer; isFile: boolean; at: Vec3; turn: Vec3 }
  show(items: ViewItem[]): Promise<{ box: THREE.Box3 | null; boxes: Record<string, THREE.Box3> }>;
  ```
  `show` keeps read models by `glb` (a `WeakMap`), so moving an item only changes its matrix; it fits the view the first time and when the whole box grows or shrinks more than twice, as `load` does; the grid sits under the whole box. `ModelView` takes either `glb` (as today) or `items` + `onPlaced(result)`.
  `RobotDesign` props: `{ id: string; name: string; editor: RobotEditor; projects: ProjectInfo[]; whyNotChange: string | null; hasViewHelp: boolean; onViewTurned: () => void }`. It owns its toolbar: Import (Task 10 opens the file dialog from here) and Export STEP (Task 11's dialog lives here).

- [ ] **Step 1: Write the failing tests:**
  - `placement.test.ts` (plain): parametrized over `protocol/fixtures/robot/turns.json`, `point.applyMatrix4(placement(at, turn))` equals `expected` within 1e-9.
  - `Viewer.test.ts` (chrome): `show places each item and returns the whole box` — plate GLB at `[100,0,0]` turned `[0,0,90]` gives box min `[80,-30,-3]`, max `[120,30,3]` within 0.01; `moving an item reuses its model` (no second `readModel` call); `a file model above the design limits is shown with file limits` (a synthetic GLB of 1,200,000 triangles: `isFile: true` shows, `isFile: false` refuses `TOO_BIG`); `three-parts.glb shows 120 x 60 x 22.5`.
  - `RobotDesign.test.tsx` (chrome, fake editor state):
    - `the list shows each item with its size and version` — "Robot 12-20-26 · 570 × 446 × 376 mm", "Intake v7".
    - `a renamed subsystem shows its new name`.
    - `picking an item opens At with its numbers` — X "100", Turn Z "90"; typing "abc" and Enter shows "Type a number." and changes nothing; "20000" shows "Use a number from -10000 to 10000."; "25" + Enter calls `editor.move`.
    - `a builder sees every change control greyed with the reason` — Import, Add a subsystem, Keep, Undo, Remove from the robot, the six fields: focusable, `aria-disabled="true"`, description "Mechanical leads and mentors can change the robot. Your position: Builder."; Export STEP stays usable.
    - `Add a subsystem lists subsystem projects only` and with none: "There are no subsystem projects yet."
    - `a newer kept version is offered` — "Intake has a newer kept version" + "Use it" calls `editor.useNewer(id, 9)`.
    - `item progress is shown in words` — "Getting Robot 12-20-26 from the server: 45 %", "Making Intake v7", "Reading the STEP file · 0:05"; a failed item shows its sentence and "Try again".
    - `the status bar shows the whole size and the item count` — "Size: ... mm", "2 items".
    - `keeping shows sending progress` — "Sending Robot 12-20-26 to the server: 45 %", then "Keeping".
    - `fits 911 x 480 in light and dark, and works by keyboard alone` — as the existing layout tests do (list scrolls, At panel reachable with Tab, Escape closes Add a subsystem).

- [ ] **Step 2: Run `cd app && npx vitest run src/view src/components/RobotDesign.test.tsx`.** Expected: FAIL.

- [ ] **Step 3: Implement.** `App.tsx` renders `RobotDesign` instead of `Design` when the open project's `kind` is `"robot"`, with one `RobotEditor` per robot project kept in a `Map` for the app's life (so an unkept change survives switching projects), `editor.open(version)` whenever the workspace's kept version of that project changes. The robot toolbar (`.export`) holds Import, Add a subsystem, Keep, Undo and Export STEP, in the redesign's button styles (Import and Export STEP are placed and greyed by the rights here; Tasks 10 and 11 give them their actions); the item list reuses the `.parts` list pattern on the left with `Icon` "cube"/"layers"; the At panel is a labelled panel on the right like the redesign's settings panel; the status bar reuses `Numbers`' look. The 3D view keeps its keyboard help and Fit.

- [ ] **Step 4: Run `cd app && npm run check && npm test`.** Expected: PASS, every existing test unchanged.

- [ ] **Step 5: Commit**

```bash
git commit -m "feat(app): robot view with every item at its place, the item list and At" -- app/src/view/placement.ts app/src/view/placement.test.ts app/src/view/Viewer.ts app/src/view/Viewer.test.ts app/src/view/glb.ts app/src/view/scene.ts app/src/view/ModelView.tsx app/src/view/fixtures/make.py app/src/view/fixtures/three-parts.glb app/src/components/RobotDesign.tsx app/src/components/RobotItems.tsx app/src/components/AddSubsystem.tsx app/src/components/RobotDesign.test.tsx app/src/components/Icons.tsx app/src/App.tsx app/src/App.css
```

---

### Task 10: App Import flow: button, new robot from a STEP file, progress, cancel, units, errors

**Files:**
- Create: `app/src/components/ImportProgress.tsx`, `app/src/components/ImportProgress.test.tsx`
- Modify: `app/src/components/ProjectMenu.tsx` (+ test), `app/src/components/RobotDesign.tsx`, `app/src/App.tsx`, `app/src/App.css`

**Interfaces:**
- Consumes: Task 8's `RobotEditor.importFile`, `cancelImport`, `RobotState.importing/notice`, `Workspace.createRobot`, `whyNotHere(state, "make_robot")`, `whyNotHere(state, "change_robot")`; `open` from `@tauri-apps/plugin-dialog` with `{ title: "Import a STEP file", multiple: false, directory: false, filters: [{ name: "STEP file", extensions: ["step", "stp"] }] }`.
- Produces: `ProjectMenu` prop `onNewRobot: () => void` and `whyNotNewRobot: string | null`; `ImportProgress` props `{ importing: NonNullable<RobotState["importing"]>; now: number; onCancel: () => void }`.

- [ ] **Step 1: Write the failing tests** (chrome):
  - `ImportProgress.test.tsx`: `shows the stage, the time and the note` — "Saving a fast copy · 2:14" and "The first open of a big file takes a few minutes."; the time ticks each second (fake timers); `Cancel calls onCancel`; `the stage is a polite status, not read out every second` (`role="status"` on the stage only).
  - `ProjectMenu.test.tsx`: `New robot from a STEP file is greyed for builders with the make_robot reason`, `offline it says why as New project does`, `it calls onNewRobot for a lead`.
  - `RobotDesign.test.tsx` additions: `Import opens the file dialog and imports the chosen file`; `Cancel during import keeps nothing and adds no item` (with the fake editor the list stays empty, no notice); `an inch file says so after import`; `a refused file shows one sentence` for each of "This isn't a STEP file.", "This file is over 500 MB, the largest the app takes.", "This STEP file has no solid parts." and the convert memory sentence; `closing the dialog without a file does nothing`.
  - `App.test.tsx`: `New robot from a STEP file makes a robot named after the file and imports it` — dialog returns `C:\\robots\\Robot 12-20-26.step`; `createRobot("Robot 12-20-26")`, then `importFile` with that path.

- [ ] **Step 2: Run `cd app && npx vitest run src/components/ImportProgress.test.tsx src/components/ProjectMenu.test.tsx src/components/RobotDesign.test.tsx src/App.test.tsx`.** Expected: FAIL.

- [ ] **Step 3: Implement.** The progress block appears over the 3D view where "Starting the CAD engine" appears today (`.starting` look, with the `.progress` bar); the elapsed time is `m:ss`. The units notice and refusals use the `.message` pattern (`role="status"` / `role="alert"`) with the close button as in `Design.tsx`. The file name without its extension (`.step`/`.stp`, any case) is the robot's name.

- [ ] **Step 4: Run `cd app && npm run check && npm test`.** Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git commit -m "feat(app): import a robot STEP with progress, cancel and plain refusals" -- app/src/components/ImportProgress.tsx app/src/components/ImportProgress.test.tsx app/src/components/ProjectMenu.tsx app/src/components/ProjectMenu.test.tsx app/src/components/RobotDesign.tsx app/src/components/RobotDesign.test.tsx app/src/App.tsx app/src/App.test.tsx app/src/App.css
```

---

### Task 11: App Export dialog for robots

**Files:**
- Create: `app/src/components/ExportDialog.tsx`, `app/src/components/ExportDialog.test.tsx`
- Modify: `app/src/lib/format.ts` (move `fileName` here from `Design.tsx`), `app/src/components/Design.tsx` (import it), `app/src/components/RobotDesign.tsx`, `app/src/App.css`

**Interfaces:**
- Consumes: Task 8's `exportRobot`, `ExportItem`, `itemName`, `STAGE_WORDS`; `save` from the dialog plugin as `Design.tsx` uses it.
- Produces: `ExportDialog` props `{ robotName: string; hasSubsystems: boolean; onExport: (whole: boolean) => void; onClose: () => void }`; `RobotDesign` runs the export with the state `ExportState` of `Design.tsx` plus `stage?: Stage`.

- [ ] **Step 1: Write the failing tests** (chrome):
  - `the two choices with Only my new parts first and chosen` — radio group named "Export STEP", descriptions as in Words.
  - `whole robot says it takes a few minutes`.
  - `Only my new parts is greyed without subsystems, with "Add a subsystem first."`, and then the whole robot is chosen.
  - `Escape and Cancel close it and the focus goes back to Export STEP`; `the focus stays inside`; `arrow keys move between the choices and change nothing until Export`.
  - In `RobotDesign.test.tsx`: `export sends current names` (renamed project), `only my new parts sends subsystems only with whole false`, `whole robot shows each stage` ("Opening the robot's fast copy", "Adding your new parts", "Saving the STEP file"), `Saved to {path}` after it, `Export STEP waits until every item is shown` (greyed with "Wait until every part of the robot is shown, then export again."), and `a Builder can export`.
  - Existing `Design.test.tsx` passes unchanged (subsystem export stays as it is).

- [ ] **Step 2: Run `cd app && npx vitest run src/components/ExportDialog.test.tsx src/components/RobotDesign.test.tsx src/components/Design.test.tsx`.** Expected: FAIL.

- [ ] **Step 3: Implement** as a `dialog.dialog` (440 px, `showModal`, `aria-labelledby`) with two radio inputs and the buttons "Export" (primary) and "Cancel"; after a choice, the save dialog (`title: "Export STEP"`, `defaultPath: \`${fileName(robotName)}.step\``, STEP filter), then `exportRobot(id, robotName, items, whole, path, onStage)` with `items` from `editor.getState().doc` using `itemName(item, projects)`.

- [ ] **Step 4: Run `cd app && npm run check && npm test`.** Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git commit -m "feat(app): export only the new parts or the whole robot" -- app/src/components/ExportDialog.tsx app/src/components/ExportDialog.test.tsx app/src/lib/format.ts app/src/components/Design.tsx app/src/components/RobotDesign.tsx app/src/components/RobotDesign.test.tsx app/src/App.css
```

---

### Task 12: Manual check with the real robot, and the results in the spec

**Files:**
- Modify: `docs/superpowers/specs/2026-12-20-robot-import-design.md` (new section "11. Checked on the real robot", and section 8 if a lighter GLB is needed), `.superpowers/sdd/2026-12-20-step-import/notes.md` in the main checkout (raw timings; not committed with the branch)

**Interfaces:**
- Consumes: everything above; `~/Downloads/Robot 12-20-26.step` (184 MB). Never copy that file into the repository.

- [ ] **Step 1: Run every suite** — `cd engine && .venv/bin/pytest`, `pytest server/tests`, `cd app/src-tauri && cargo test`, `cd app && npm run check && npm test`. Expected: all PASS.
- [ ] **Step 2: On the Mac, in the dev app with a test server, as a Mechanical lead:** New robot from a STEP file → the robot file. Record: time per stage, total, peak memory of the worker (Activity Monitor), the report (expected 801 solids, millimetres, 570 x 446 x 376 mm within 0.5 mm), sizes of `model.glb` and the assembly copy, and the engine reopen time of the copy (`open_copy` timed in a scratch script).
- [ ] **Step 3: Keep.** Record the upload time and that the server holds one `<sha>.gz` (its size). Quit the app, start it again, open the robot: time from the click to the model shown, **under 10 s**. Turn the view: frames per second (Chrome devtools FPS meter in the dev build); if below about 20, write it in section 8 and stop here for a coarser view GLB decision (report to the caller instead of building it).
- [ ] **Step 4: Place a subsystem** (a plate project): Add a subsystem, At X 100, Turn Z 90. Export "Only my new parts": reopen the STEP in the engine; its bounding box equals the placed one within 0.1 mm. Export "The whole robot with my new parts": record time and size (at most 1.5 x 184 MB plus the plate), reopen in the engine: 801 + the plate's solids, the names include "LimelightV3A", 157 different bodies (`MANIFOLD_SOLID_BREP` count), no `TRIANGULATED`/`TESSELLATED`. Import both files into Onshape if Vlad's account is at hand (Vlad does that part); otherwise write "Onshape not yet checked".
- [ ] **Step 5: Second laptop:** on another laptop (or the Mac with the app data's `files` and `cache` folders moved aside), open the project: the STEP downloads with progress, converts, and shows the same report. On a Windows laptop if available: Steps 2-5 again, plus `cargo test --test lockdown`; otherwise write "Windows not yet checked".
- [ ] **Step 6: Write section 11 of the spec** with the measured numbers, what passed, what was not checked yet and why, and any change to the spec's own numbers (for example the GLB file limits of Task 9, if the real model needed others).
- [ ] **Step 7: Commit**

```bash
git commit -m "docs: robot import checked on the real robot" -- docs/superpowers/specs/2026-12-20-robot-import-design.md
```
