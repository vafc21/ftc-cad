# Importing the robot STEP, and exporting it back

Date: 2026-12-20. Asked for by Vlad with the team's current robot (`Robot 12-20-26.step`): "here is the main bot we
can build off of, make sure you can import and export". Vlad left the choices to Claude ("anything you need"), so
every choice here is a **[Call]** unless it quotes an earlier spec.

Since 2026-12-27 other CAD files are taken too, and "New robot from a STEP file" is "Start from a CAD file": see
[any CAD file](2026-12-27-any-cad-file-design.md), which goes before this where they differ.

## 1. Why

The team builds its robot in Onshape. FTC CAD should take that robot in as the base, so that new subsystems (an
intake, a claw) are designed and placed on it, and the result goes back to Onshape as STEP. The main design already
plans this: a *robot project* "places subsystems and imported STEP files together" (`ftc-cad-design.md`), and its
stage 2 target is that "Vlad's current robot file (184 MB STEP) opens ... First open shows progress; later opens take
under 10 seconds".

**Goals:** import a big STEP once; open it again in seconds on any team laptop; see it in 3D, measure it, place
subsystems on it; export only the new parts, or the whole robot with them; keep all of it on the Jetson like any
other version.

**Non-goals now:** the AI designing a part against the robot (it needs pictures and measurements of the robot as
tools: the next step, section 9); editing the robot's own parts; STL, 3MF and `.py` import (same route later);
the Overlap and Attached checks on a robot; dragging parts with the mouse.

**Anti-goals:** an import that freezes the app or a school laptop; a robot file that is opened again on every
change; a file from disk that a design's code can read.

## 2. What the file is like (measured on Vlad's Mac, 2026-12-20)

`Robot 12-20-26.step`: 184 MB, Onshape export (AP242), millimetres, 801 solids (157 different bodies, 829
occurrences: mecanum rollers, goBILDA hubs, bearings, screws), 570 x 446 x 376 mm.

| With the app's engine (build123d 0.14) | Time | Memory |
|---|---|---|
| Open the STEP (`import_step`) | 165-168 s | ~3.0-3.5 GB |
| Save the shapes in OpenCASCADE's own format (BREP) | 6.7 s, 398 MB | |
| Open that BREP again | **2.2 s** | |
| Make the 3D model (glTF, C++ writer) | 18 s, 111 MB, 4.4 M triangles | |
| Make it with build123d's Python tessellation | 648 s | 8.3 GB peak |
| Read it as an assembly (OpenCASCADE XCAF: names, colours, repeats kept) | 163 s | |
| Save that assembly in OpenCASCADE's own document format (XBF) | **1.1 s, 194 MB** | |
| 3D model from the assembly (repeated parts stored once) | 95 MB | |
| STEP written from the assembly | names and repeats kept (841 occurrences, 157 bodies); 767 MB because the test also wrote display triangles | |
| STEP written from the flat BREP | 56 s, **1,992 MB**, no names | |

So: the STEP is opened **once**, at import, as an assembly. Everything after that uses what import saved. The flat
BREP (`import_step`) is not enough for export: it loses the names and stores every repeat in full.

## 3. Approaches considered

- **A. Convert once at import; the robot is a list item, not code (chosen).** Import opens the STEP once in the
  engine and keeps three files: the STEP itself, its BREP, and its 3D model with a short report. A robot project's
  version is a list of items with positions, as the saving design planned. Fast after the first open, and a design's
  code never reads files.
- B. A design line such as `robot = import_file("robot")`, run on every change. Simple to explain, but the engine
  would load 398 MB on every run, and the lockdown would have to let designs read files. Dropped.
- C. Turn the robot into a light stand-in (boxes and cylinders). Fast, but loses the real shape you design
  against. Dropped; a lighter 3D model may come later if the full one is too slow to turn (section 8).

## 4. How import works

1. **Where:** an **Import** button in the top bar of a robot project (and "New robot from a STEP file" next to New
   project). Windows' open dialog, filtered to `.step` and `.stp`. Largest file: 500 MB (saving design, section 7).
2. The laptop copies the file into its own file store, computing its SHA-256 while copying:
   `<app data>/files/<sha256>.step`. The name the user sees is the file name without `.step`.
3. **Convert:** a new engine request, `convert`, runs in the same locked-down engine as designs, with the STEP put
   into the job folder. Its limits are its own: **15 minutes and 6 GB** (a design run keeps 2 minutes and 4 GB).
   It reads the file **as an assembly** (XCAF: names, colours, repeated parts kept once with their placements) and
   writes:
   - **the assembly copy**, which must reopen in a few seconds with its names, colours and repeats. XBF saves in
     about 1 s (194 MB); reopening an XBF from Python returned an empty document in the test (the Python binding
     doesn't hand back the opened document), so the builder either makes that work or saves the same tree its own
     way (each different body once as BREP, plus a JSON tree of names, colours and placements) and rebuilds the
     assembly from it. Either must pass the export checks in section 10;
   - `model.glb` from the assembly with the C++ glTF writer (linear deflection 0.3 mm, angular 0.5), repeats kept
     as instances;
   - a report: units found, total size, number of solids, and the parts list (name, size, how many), cut short the
     same way `run_design`'s report is.
4. **Progress:** the engine tells the app its stage: "Reading the STEP file", "Saving a fast copy", "Making the 3D
   model". The app shows the stage, the time so far, and that the first open of a big file takes a few minutes.
   Cancel stops the engine and keeps nothing.
5. **Units:** the report says the units the file declares. If they are inches, the app says so; the engine converts
   to millimetres as build123d does today.
6. The three outputs go into `<app data>/files/<sha256>/`. Opening the robot later reads only those: under 10
   seconds, as the main design asks.
7. **Robot project:** the imported file becomes the first item of the project's list, at the origin.

## 5. What a robot project stores

A version of a robot project is JSON instead of build123d code, in the same `versions` table (its `kind` already
allows `robot`):

```json
{ "robot": 1,
  "items": [
    { "id": "<uuid>", "kind": "file", "file": "<sha256>", "name": "Robot 12-20-26", "at": [0, 0, 0], "turn": [0, 0, 0] },
    { "id": "<uuid>", "kind": "subsystem", "project": "<id>", "version": 7, "name": "Intake",
      "at": [0, 120, 40], "turn": [0, 0, 90] } ] }
```

- **Every entry has a permanent `id`** from the start, as the people and approval design asks ("every robot-list
  entry has a permanent ID"). Versions can never be edited, so this can't be added later.
- `at` is millimetres; `turn` is degrees about the fixed X, then Y, then Z axes (extrinsic X-Y-Z). A test pins it.
- A subsystem entry points at a kept version number, so the robot doesn't change when someone keeps a new intake.
  When the subsystem has a later kept version, the robot says "Intake has a newer kept version" with "Use it".
  (The fingerprint of the version the saving design mentions comes with Share; the entry gets it then.)
- **A new robot project's first version** is `{"robot": 1, "items": []}`, not build123d starter code.

**Who may change a robot.** The people and approval design says a robot's main line changes only through an
approved request, and that plain Keep is refused there. Requests aren't built yet, so until they are: **only a
Mechanical lead or a Mentor may Import into, Add to, move items of, or Keep a robot project** (the same people who
may make one today). Builders and No position yet see these greyed out with the reason, as other greyed controls do:
"Mechanical leads and mentors can change the robot. Your position: Builder." When requests come, Keep becomes "Ask
for approval" as that design says; the stored versions stay as they are.

**Where a placed subsystem's shape comes from.** Its kept version's code is run by this laptop's engine once, and the
result (3D model, report, and its STEP for export) is kept in the laptop's cache under the project and version. Later
opens use the cache, so a robot with several subsystems still opens in seconds; a laptop that has never run that
version runs it once, with "Making Intake v7" shown. Share's stored STEPs (saving design) replace this when Share is
built.

## 6. The Jetson keeps the files

- New routes: `PUT /files/{sha256}` (streamed, up to 500 MB, checked against the hash, refused below 5 GB free as
  the saving design says) and `GET /files/{sha256}`. Files are stored once per hash. Both need a laptop key, like
  every route but `/join`.
- A STEP is sent with the first Keep that uses it, once. Keep waits for the upload, with its progress shown.
- Another laptop that opens the robot downloads the STEP, checks the hash, and converts it itself (the Jetson does
  no geometry). The converted files are never uploaded: each laptop makes its own.

## 7. Placing and exporting

- **Place a subsystem:** "Add a subsystem" lists the team's subsystem projects; it is placed at the origin with the
  latest kept version. Its position is set with numbers: X, Y, Z in mm and a turn about each axis (an "At" panel when
  the item is picked in the list). The 3D view shows every item at its place.
- **Measure:** the size of the whole robot, and of each item, in the status bar and the item list, as today.
- **Export STEP** in a robot project asks:
  - **Only my new parts** (the default): the placed subsystems, each as an assembly named after it, moved to their
    place on the robot, so Onshape lines them up with the robot when inserted at its origin. Seconds.
  - **The whole robot with my new parts:** the imported robot from its assembly copy, with its own names, colours and
    sub-assemblies, plus the subsystems, each item one assembly with its name. No display triangles are written into
    the STEP. It says it can take a few minutes, with the stage shown.
- Export in a subsystem project stays as it is.

## 8. Risks and how they're checked

- **A 4.4 M-triangle model in the 3D view.** Check on the Mac and on a Windows laptop: opening the robot, turning it.
  If turning is slower than about 20 frames a second, the 3D model is made at a coarser setting for the view (a
  second, lighter GLB), and that is recorded here.
- **Memory:** a laptop with 8 GB opens it (peak ~3.5 GB). If conversion fails for memory, the app says so in plain
  words and keeps nothing.
- **A different engine version** makes a different BREP: the files folder notes the engine version, and a laptop
  with another one converts again.

## 9. Next, not in this work

The AI designs against the robot: tools that give it the robot's pictures and measurements and the place where the
new part goes, and a subsystem that is placed on the robot when kept. That needs this work first.

## 10. Done means

- `Robot 12-20-26.step` imports on the Mac and on a Windows laptop: progress shows, it finishes, the report says
  801 solids, millimetres, 570 x 446 x 376 mm (within 0.5 mm).
- Opening that robot project again takes under 10 seconds.
- A subsystem placed at X 100 and turned 90° about Z shows there, and "Only my new parts" exports it there: the
  exported STEP's bounding box equals the placed one within 0.1 mm.
- "The whole robot with my new parts" exports a STEP that opens again in the engine with 801 + the subsystem's solids,
  keeps the robot's part names (for example "LimelightV3A") and its repeats (157 different bodies), and is at most
  1.5 times the original file's size.
- Keep uploads the STEP once; a second laptop opens the project, downloads and converts it, and shows the same.
- A file over 500 MB, a file that isn't STEP, and a STEP with no solids are refused with one sentence each.

## 11. Results on Vlad's Mac (2026-12-20)

`Robot 12-20-26.step` (184,422,052 bytes) on Vlad's Mac (Apple M4, 10 cores, 16 GB). The app's own Rust code (file
store, convert, model, export) drove the real engine with `FTCCAD_DEV_UNSAFE=1`, so the Mac had no lock-down and no
memory limit; peak memory was measured instead. The 3D view is the app's `Viewer` in headless Chrome, once on the
Mac's graphics card (Metal) and once in SwiftShader, which the app's tests use and which draws in software.

| Check | Measured | Needed | Result |
|---|---|---|---|
| Import (copy into the file store, with SHA-256) | 0.3 s | | pass |
| Convert | 235 s: worker start 4 s, read 163 s, fast copy 1 s, 3D model and report 68 s | progress shown, 15 min | pass |
| Convert memory | worker peak 2.5 GB | 6 GB | pass |
| Report | 801 solids, mm, 570.18 x 446.05 x 375.67 mm, 110 parts (none cut) | 801, mm, 570 x 446 x 376 ± 0.5 | pass |
| Converted files | `model.glb` 88.5 MB, `assembly.xbf` 193.6 MB, `report.json` 8.6 kB | | |
| Reopen: model and report from the store | 0.01-0.02 s | | |
| Reopen: model read into the 3D view | 6.5 s, all on the page's main thread; with the first frame 7.6 s | | |
| Reopen in all | about 8 s, plus sending the 88.5 MB from Rust to the page, which only the app can time | under 10 s | pass here, close to the limit; the app check below confirms it |
| Turning the view (1100 x 700 at pixel ratio 1) | 50 frames/s (Metal); SwiftShader 0.1 frames/s | about 20 | pass (Metal only) |
| Memory of the page after the robot is shown | 1.8 GB of JavaScript memory (1.3 GB after the read alone) | | noted |
| View box of the robot | 570.17 x 446.05 x 375.23 mm (from its triangles); the plate placed at X 100, turned 90° about Z: [80, -30, -3] to [120, 30, 3] | | pass |
| Robot turned by a turn that isn't a quarter (Z 30°) | its box in 0.07-0.13 s | | pass |
| Engine reopens the fast copy (`open_copy`) | 2.7 s, 0.8 GB | | |
| Export "Only my new parts" (the plate as "Intake", at X 100, turned 90° about Z) | 1.3 s, 12 kB, 1 solid, box [80, -30, -3] to [120, 30, 3] | box as placed ± 0.1 mm | pass (0.0 mm off) |
| Export "The whole robot with my new parts" | 25 s (open 3 s, place 0.1 s, write 21 s) | a few minutes | pass |
| Whole export memory | worker peak 2.4 GB | 6 GB | pass |
| Whole export size | 197.3 MB, 1.07 x the original | at most 1.5 x | pass |
| Whole export read back in the engine | 802 solids (801 + the plate), mm, names kept ("LimelightV3A <1>", "Intake", "Robot 12-20-26"); read in 190 s | 801 + the plate | pass |
| Repeats kept | 158 `MANIFOLD_SOLID_BREP` (157 + the plate); 111 different bodies read back (the report's 110 + the plate) | 157 different bodies | pass |
| No display triangles | 0 `TRIANGULATED`, 0 `TESSELLATED`, 0 `PCURVE` | none | pass |
| A text file named `.step` | "This isn't a STEP file." at once; nothing kept | one sentence | pass |
| A file over 500 MB (501 MiB) | "This file is over 500 MB, the largest the app takes." before copying | one sentence | pass |
| A file with a STEP header but no STEP inside | taken in; the convert says "This isn't a STEP file." after 4.5 s; no converted folder | one sentence | pass |
| A STEP with only a face | "This STEP file has no solid parts." | one sentence | pass |
| Cancel 30 s into reading the real file | "Stopped." 0.1 s after Cancel; no half folder, an empty job folder, no worker left. The STEP stays until the app forgets a new file (Task 8) | keeps nothing | pass |

**What this means.** Every check that the Mac can do passes. Two numbers are close to their limits and are why
the Windows laptop matters: reopening takes about 8 s here, almost all of it the 6.5 s read of the 3D model in the
page (merging the faces and finding the edges), so a slower laptop may take more than 10 s; and the page holds about
1.8 GB while the robot is shown, which an 8 GB laptop must have free beside the engine. No lighter view model is
needed on this Mac (50 frames/s), so section 8 is unchanged.

**Not yet checked; needs Vlad:**

- **The dev app, end to end.** Start the dev app with a test server, sign in as a Mechanical lead, "New robot from
  a STEP file", pick `Robot 12-20-26.step`: watch the stages and the report (801 solids, mm, 570 x 446 x 376). Quit,
  start again, open the robot: time from the click to the model shown (under 10 s), and turn it.
- **Keep on the Jetson.** Update the Jetson's server with Tasks 5 and 6, then Keep the robot project: note the upload
  time, and that the server's files folder holds one `<sha256>.gz` for this file.
- **A second laptop, and Windows.** On a Windows laptop (8 GB if there is one): open the robot project; the STEP
  downloads with progress, converts and shows the same report; time the convert, the reopen (under 10 s) and the
  turning (about 20 frames/s or more); export both ways; and run `cargo test --test lockdown` in `app/src-tauri`.
- **Onshape.** Export both ways from the app, insert each STEP into an Onshape assembly at the origin: the plate sits
  at X 100 turned 90° about Z on the robot, and the whole robot keeps its part names.
