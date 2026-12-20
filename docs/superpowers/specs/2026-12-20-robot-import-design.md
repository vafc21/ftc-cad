# Importing the robot STEP, and exporting it back

Date: 2026-12-20. Asked for by Vlad with the team's current robot (`Robot 12-20-26.step`): "here is the main bot we
can build off of, make sure you can import and export". Vlad left the choices to Claude ("anything you need"), so
every choice here is a **[Call]** unless it quotes an earlier spec.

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
