/**
 * What the app says about the CAD files it is given. The one place that knows other programs' files: the kinds it
 * reads are told by their content (src-tauri/src/kinds.rs), so an ending here only picks words.
 */
import type { EngineError } from "./engine";
import { count } from "./format";
import type { FileReport, Unit } from "./robotFiles";

/** For the file dialog. */
export const CAD_ENDINGS = ["step", "stp", "stpz", "iges", "igs", "brep", "brp", "stl", "obj", "3mf", "glb", "zip"];

export const NOT_CAD =
  "The app can't read this file. It opens STEP, IGES, BREP, STL, OBJ, 3MF and glTF (.glb) files, also one of them in a zip. " +
  "Export one from the program this file comes from. STEP is the best.";

/** What a file that the app can't read needs: where its own program makes one that it can. */
const UNREADABLE: { endings: string[]; why: string }[] = [
  {
    endings: ["sldprt", "sldasm", "slddrw"],
    why: "The app can't read SolidWorks files. Open it in SolidWorks, choose File > Save As, pick STEP as the type, then drop that here.",
  },
  {
    endings: ["f3d", "f3z"],
    why: "The app can't read Fusion files. Open it in Fusion, choose File > Export, pick STEP as the type, then drop that here.",
  },
  {
    endings: ["ipt", "iam"],
    why: "The app can't read Inventor files. Open it in Inventor, choose File > Export > CAD Format, pick STEP, then drop that here.",
  },
  {
    endings: ["prt", "asm"],
    why:
      "The app can't read Creo and NX files. In Creo, choose File > Save As > Save a Copy, pick STEP as the type, then drop that here. " +
      "In NX, choose File > Export > STEP.",
  },
  {
    endings: ["catpart", "catproduct"],
    why: "The app can't read CATIA files. Open it in CATIA, choose File > Save As, pick stp as the type, then drop that here.",
  },
  {
    endings: ["par", "psm"],
    why: "The app can't read Solid Edge files. Open it in Solid Edge, choose File > Save As, pick STEP as the type, then drop that here.",
  },
  {
    endings: ["x_t", "x_b", "xmt_txt", "xmt_bin", "sat", "sab"],
    why:
      "The app can't read Parasolid and ACIS files. Onshape can: import the file there, right-click its tab, choose Export, pick STEP, then drop that here.",
  },
  {
    endings: ["url", "webloc", "desktop"],
    why: "This is a link, not a CAD file. In Onshape, right-click the part's tab, choose Export, pick STEP, then drop the file here.",
  },
  {
    endings: ["fcstd"],
    why: "The app can't read FreeCAD files. Open it in FreeCAD, pick the part, choose File > Export, pick STEP, then drop that here.",
  },
  {
    endings: ["3dm"],
    why: "The app can't read Rhino files. Open it in Rhino, choose File > Save As, pick STEP as the type, then drop that here.",
  },
  {
    endings: ["skp"],
    why: "The app can't read SketchUp files. Open it in SketchUp, choose File > Export > 3D Model, pick STL, then drop that here.",
  },
  {
    endings: ["blend"],
    why: "The app can't read Blender files. Open it in Blender, choose File > Export, pick STL, then drop that here.",
  },
  {
    endings: ["scad"],
    why: "The app can't read OpenSCAD files. Open it in OpenSCAD, press F6, choose File > Export > Export as STL, then drop that here.",
  },
  {
    endings: ["ply"],
    why: "The app can't read PLY files. Open it in MeshLab or Blender, export it as STL, then drop that here.",
  },
  {
    endings: ["gltf"],
    why: "This glTF file keeps its shapes in other files. Export it as glTF Binary (.glb), which has all in one, then drop that here.",
  },
  {
    endings: ["dxf", "dwg"],
    why: "This is a flat drawing, not a 3D part. Export the part itself as a STEP file, then drop that here.",
  },
  {
    endings: ["7z", "rar", "tar"],
    why: "The app can only look into zip files. Unpack this one, then drop the CAD file here.",
  },
];

const baseOf = (path: string) => path.split(/[\\/]/).pop() ?? path;

/** Why this file can't be read, by its ending alone, or `null`: then its content decides. */
export function whyUnreadable(path: string): string | null {
  // Creo adds a number for each save: "arm.prt.12".
  const ending = /\.([^.]+?)(?:\.\d+)?$/.exec(baseOf(path).toLowerCase())?.[1];
  return UNREADABLE.find(({ endings }) => ending !== undefined && endings.includes(ending))?.why ?? null;
}

/** What Rust says of a file that is no CAD file at all (src-tauri/src/files.rs) is short; the app knows more. */
const RUST_NOT_CAD = "This isn't a CAD file the app can read.";
export const refusalOf = (path: string, { message }: EngineError): string =>
  message === RUST_NOT_CAD ? (whyUnreadable(path) ?? NOT_CAD) : message;

const KNOWN = new RegExp(`\\.(${CAD_ENDINGS.join("|")})$`, "i");

/** "Robot 12-20-26" for "C:\robots\Robot 12-20-26.STEP"; at most 100 characters, as the server takes. */
export function projectNameOf(path: string): string {
  let name = baseOf(path);
  while (KNOWN.test(name)) name = name.replace(KNOWN, ""); // "plate.step.zip"
  return [...name.trim()].slice(0, 100).join("").trim() || "CAD file";
}

// ---- what a converted file is like ----

const FULL: Record<string, string> = { mm: "millimetres", cm: "centimetres", m: "metres", in: "inches", ft: "feet", µm: "micrometres" };
const full = (units: string) => FULL[units] ?? units;
const KINDS: Record<string, string> = { stl: "An STL file", obj: "An OBJ file", brep: "A BREP file", glb: "A glTF file" };

/** How a file's units came to be mm, and the other units it can be read in (`unit`: for `robotFileInUnits`). */
export interface FileUnits {
  said: string;
  other: { unit: Unit | null; label: string } | null;
}

/** `null` when there is nothing to say: the file is in mm and says so. */
export function unitsOf({ kind, units, units_from: from }: FileReport): FileUnits | null {
  switch (from) {
    case "assumed":
      return {
        said: `${KINDS[kind] ?? "This file"} says no units, so the app read it as ${full(units)}.`,
        other: { unit: "in", label: "Read it as inches" },
      };
    case "standard":
      return {
        said: `A glTF file is in ${full(units)}, so the app turned it into millimetres.`,
        other: { unit: "mm", label: "Read it as millimetres" },
      };
    case "picked":
      return {
        said: `This file is read as ${full(units)}, as your team picked.`,
        other: { unit: null, label: `Read it as ${kind === "glb" ? "metres" : "millimetres"}` },
      };
    default:
      return units in FULL && units !== "mm"
        ? { said: `This file was in ${full(units)}, so the app turned it into millimetres.`, other: null }
        : null;
  }
}

export const isMesh = (report: FileReport): boolean => !!report.mesh;

const grouped = new Intl.NumberFormat("en");

/** Why a mesh can't go into an exported STEP file, as the end of a sentence. `null`: it can, as flat faces. */
export function leftOutWhy({ mesh }: FileReport): string | null {
  if (!mesh || mesh.left_out === null) return null;
  return mesh.left_out === "big"
    ? `the mesh has ${grouped.format(mesh.triangles)} triangles, too many for a STEP file`
    : "the mesh has gaps, so it isn't a solid part";
}

export interface ImportNotice {
  text: string;
  isProblem: false;
  /** One click reads the item in other units. */
  readIn?: { id: string; unit: Unit | null; label: string };
}

/** Vendors put these beside the part: there is no part in them that could be missing. */
const NO_PART = /\.(dwg|dxf|url|webloc|desktop)$/i;
const NAMES_SHOWN = 3;

/** The CAD files that stayed in a zip because the app can't read them. `null`: there are none. */
function leftInZip(reports: FileReport[]): string | null {
  const names = reports.map(({ beside = [] }) =>
    beside.filter((name) => (KNOWN.test(name) || whyUnreadable(name) !== null) && !NO_PART.test(name)),
  );
  const all = names.flat();
  if (all.length === 0) return null;
  const where = names.filter(({ length }) => length > 0).length === 1 ? "in the zip" : "in the zips";
  if (all.length === 1) return `The app can't read "${all[0]}" ${where}, so it was left out.`;
  const more = all.length > NAMES_SHOWN ? `${all.length - NAMES_SHOWN} more` : all[all.length - 1];
  const first = all.slice(0, Math.min(NAMES_SHOWN, all.length - 1)).join(", ");
  return `The app can't read ${all.length} files ${where}, so they were left out: ${first} and ${more}.`;
}

/** What to know about the files that were just added, by the ids of their items. `null`: nothing. */
export function noticeOf(added: [id: string, report: FileReport][]): ImportNotice | null {
  const meshes = added.filter(([, report]) => isMesh(report)).length;
  const left = leftInZip(added.map(([, report]) => report));
  if (added.length === 1) {
    const [id, report] = added[0];
    const units = unitsOf(report);
    const text = [left, units?.said, meshes && "It is a mesh, so it is for looking at, measuring and placing."].filter(Boolean).join(" ");
    if (!text) return null;
    return { text, isProblem: false, ...(units?.other && { readIn: { id, ...units.other } }) };
  }
  const assumed = added.filter(([, { units_from }]) => units_from === "assumed").length;
  const text = [
    left,
    assumed &&
      `${count(assumed, "file")} ${assumed === 1 ? "says" : "say"} no units, so the app read ${assumed === 1 ? "it" : "them"} as millimetres. ` +
        "Pick one in the list to read it as inches.",
    meshes &&
      `${count(meshes, "file")} ${meshes === 1 ? "is a mesh, so it is" : "are meshes, so they are"} for looking at, measuring and placing.`,
  ]
    .filter(Boolean)
    .join(" ");
  return text ? { text, isProblem: false } : null;
}
