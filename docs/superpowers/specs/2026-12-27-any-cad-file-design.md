# Starting a project from any CAD file

Date: 2026-12-27. Asked for by Vlad: "have it be able to easily put in STEP / any CAD file to start there as a
project". It builds on [importing the robot STEP](2026-12-20-robot-import-design.md): the same store, the same
locked-down convert, the same robot list. Every choice here is a **[Call]** unless it quotes an earlier spec.

## 1. What the user does

- **Start from a CAD file** is in the project menu and on the first screen, when no project is open. Or a file is
  dropped on the window, at any time.
- While a file is over the window, the app says what a drop will do. With a robot open there are two places, "Add to
  <robot>" and "New project", which share the whole window. Otherwise a drop makes a new project. A drop that can't be
  taken is always answered with a sentence: during another import, behind an open dialog, or with 200 items in the robot.
- The robot's screen opens at once, named after the file, with the progress and Cancel. Several files dropped together
  become one project with an item for each.
- The project is made on the server **only when every file is open**, because the server never removes a project. So
  Cancel, a damaged file or a closed app leave nothing behind. Only a lost answer leaves it open whether the project was
  made, and then the app says just that. A file that was brought for nothing leaves the laptop too, unless any robot had
  it in its list since the app started, or another import or a library part is working with it
  (`app/src/state/laptopFiles.ts`). Files are added together or not at all, and the one
  that can't be read is named. If another project is opened meanwhile, the file goes on opening, and a line with
  **Open** says when it is ready.
- As before, the new item waits for **Keep**. Who can't make a robot project reads why, also while dragging.

## 2. What can be read

The content decides, not the ending: another laptop gets a robot's files from the server as bytes without a name.
`engine/.../kinds.py` and `app/src-tauri/src/kinds.rs` have the same rules, pinned by `protocol/fixtures/cad/kinds.json`.

| File | Read by | Units | In an exported STEP |
|---|---|---|---|
| STEP, also in a `.zip` or `.stpz` (zip or gzip) | OpenCASCADE | its own | yes |
| IGES | OpenCASCADE; loose surfaces are sewn into solids | its own | yes |
| BREP, text and binary | OpenCASCADE | none: mm | yes |
| STL, text and binary | our reader | none: mm | small closed ones |
| OBJ | our reader | none: mm | small closed ones |
| 3MF | lib3mf, as in build123d | its own | small closed ones |
| glTF binary (`.glb`) | our reader | metres, by its standard | small closed ones |

Our own readers, because OpenCASCADE's are not dependable here (measured 2026-12-27, OCP 8.0.1.1.0): its STL reader
takes a file cut in half without a word, its glTF reader leaves out compressed and striped triangles and still says it
worked, and this build has no OBJ and no PLY reader. A mesh is read whole or refused: triangles without any area are left
out, and the finished 3D model is read again and must have as many parts, and the overall size, as the report says. (Its
parts go to OpenCASCADE as binary STL, whose reader took small cubes for a text without triangles.)

**A face with a hole** is one polygon in an OBJ file, which runs to the hole over a bridge and back. `polygons.py` cuts
it and checks the cut: no triangle turned over, and the outline goes once round each. A face that crosses itself, or has
more than 5,000 corners, refuses the file and asks for triangles.

**Left out:** PLY (no reader; people export STL from the same programs), `.gltf` with its shapes in other files,
compressed glTF (Draco, meshopt), and every program's own format. For those, `app/src/lib/cadFiles.ts` says which menu
of that program makes a file the app reads.

**Zips are hostile.** One CAD file must be in it. Its names are only shown, never used as paths. At most 1,000
entries, 500 MB unpacked, and 200 times the packed size, counted while unpacking rather than believed. A zip in a zip
stays closed; so does one with a password. Other CAD files in the zip, which the app can't read, are named after the
import, because the robot would lack them. Drawings, links and texts are not.

## 3. Units

A file without units is read as mm, and the app says so, with one click for inches (glTF: for mm). The robot list's
shape is checked strictly by the server and has no place for units, so the choice goes into the file: a new file is
made of one line, `FTCCAD-UNITS in`, and then the old file's bytes. It has its own SHA-256, so every laptop and every
restart reads it the same way, and Undo gives the old file back. Going back to the first units gives the old file, not
a third one.

Laptops with an older version of the app can't open these files, nor any other new format: they say "This isn't a STEP
file." The team should update together.

## 4. Meshes

A mesh is for looking at, measuring and placing; the app says that on import and marks it "mesh" in the list.

- **At most 2 million triangles.** Measured with the app's own 3D view: at 2 million it reads a mesh in 4 to 7 s and the
  page takes 1 GB; from 3 million on it can refuse the model. The refusal says how to make a mesh simpler.
- **In a STEP file** a mesh becomes a body of flat faces if every part of it closes and it has at most 10,000 triangles.
  10,000 are 8 MB and open again in 6 s; 20,000 take twice that. Each body is checked, and its volume compared with the
  mesh's. Any other mesh is left out whole. The export dialog names those, with the reason, before the export, and the
  engine refuses to write a file that would silently lack an item.

## 5. Checked

One part (96 x 64 x 43 mm, 57,717 mm³) written by the engine in every format, converted by the worker, exported to STEP
and read again: 96 x 64 x 43 mm each time, 57,717 mm³ from solids and 57,719 mm³ from the 7,656-triangle meshes. Solids
take 0.1 s or less, meshes 1.5 s.

| Large files | Time | Memory |
|---|---|---|
| STL, 100 MB, 2.0 million triangles | 2.6 s | 1.2 GB |
| OBJ, 78 MB, 2.0 million triangles | 6.5 s | 1.2 GB |
| STL text, 306 MB, 1.9 million triangles | 9.1 s | 1.1 GB |
| STL, 497 MB, 9.9 million triangles: refused | 0.1 s | 0.35 GB |
| OBJ, 482 MB, 19.8 million triangles: refused | 24 s | 0.44 GB |

About 1.5 s and 0.4 GB of the first three are the check of the finished model.

A real X11 drag onto the built app (Linux, WebKitGTK, the strict CSP) shows the drop places and its answer. The window
needs `core:event:allow-listen` for it.

**Not checked:** a drop on Windows, the new readers inside the Windows lockdown, and files from real vendors.
