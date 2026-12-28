import { expect, test } from "vitest";
import { CAD_ENDINGS, NOT_CAD, isMesh, leftOutWhy, noticeOf, projectNameOf, refusalOf, unitsOf, whyUnreadable } from "./cadFiles";
import type { FileReport } from "./robotFiles";

const report = (more: Partial<FileReport>): FileReport => ({
  kind: "step", units: "mm", units_from: "file", total_size: [60, 40, 6], solids: 1, parts: [], parts_cut: 0, mesh: null, ...more,
});
const mesh = { triangles: 12, left_out: null };

test("a file that only its own program reads is told where that program makes a STEP file", () => {
  for (const [path, program, how] of [
    ["C:\\robots\\Arm.SLDPRT", "SolidWorks", "File > Save As"],
    ["/home/me/robot.sldasm", "SolidWorks", "File > Save As"],
    ["claw.f3d", "Fusion", "File > Export"],
    ["claw.f3z", "Fusion", "File > Export"],
    ["part.ipt", "Inventor", "File > Export > CAD Format"],
    ["robot.iam", "Inventor", "File > Export > CAD Format"],
    ["part.prt", "Creo", "File > Save As > Save a Copy"],
    ["part.prt.12", "Creo", "File > Save As > Save a Copy"], // Creo numbers its files
    ["robot.asm.3", "Creo", "File > Save As > Save a Copy"],
    ["part.CATPart", "CATIA", "File > Save As"],
    ["Claw.url", "Onshape", "Export"],
    ["part.x_t", "Parasolid", "STEP"],
    ["part.x_b", "Parasolid", "STEP"],
    ["house.skp", "SketchUp", "File > Export > 3D Model"],
    ["mount.blend", "Blender", "File > Export"],
    ["plate.dxf", "drawing", "STEP"],
    ["plate.dwg", "drawing", "STEP"],
  ]) {
    const said = whyUnreadable(path);
    expect(said, path).toContain(program);
    expect(said, path).toContain(how);
    expect(said, path).toMatch(/drop (that|it) here|drop the file here/);
  }
});

test("files the app reads, and unknown ones, are left to their content", () => {
  for (const ending of CAD_ENDINGS) expect(whyUnreadable(`/home/me/part.${ending}`), ending).toBeNull();
  for (const path of ["Robot.STEP", "robot", "my.sldprt.step", "/home/v1.prt/arm.step", "photo.png", "C:\\x.f3d\\arm.stl"]) {
    expect(whyUnreadable(path), path).toBeNull();
  }
});

test("a refused file keeps the reason, and one that is no CAD file is told what the app opens", () => {
  const problem = (kind: string, message: string) => ({ kind, message, line: null });
  expect(refusalOf("a.png", problem("not_cad", "This isn't a CAD file the app can read."))).toBe(NOT_CAD);
  for (const name of ["STEP", "IGES", "BREP", "STL", "OBJ", "3MF", "glTF", "zip"]) expect(NOT_CAD).toContain(name);
  expect(refusalOf("folder", problem("not_cad", "This is a folder. Drop the CAD file that is in it."))).toBe(
    "This is a folder. Drop the CAD file that is in it.",
  );
  expect(refusalOf("a.step", problem("too_big", "This file is over 500 MB, the largest the app takes."))).toBe(
    "This file is over 500 MB, the largest the app takes.",
  );
});

test("a project is named after its file, without the ending of any CAD file", () => {
  expect(projectNameOf("C:\\robots\\Robot 12-20-26.STEP")).toBe("Robot 12-20-26");
  expect(projectNameOf("/home/me/arm.v2.stl")).toBe("arm.v2");
  expect(projectNameOf("/home/me/vendor part.stpz")).toBe("vendor part");
  expect(projectNameOf("/home/me/plate.step.zip")).toBe("plate");
  expect(projectNameOf("noending")).toBe("noending");
  expect(projectNameOf("/home/me/REV-41-1300 rev.B")).toBe("REV-41-1300 rev.B"); // no ending the app knows
  expect(projectNameOf("/home/me/.step")).toBe("CAD file");
  expect([...projectNameOf(`/x/${"é".repeat(300)}.stl`)]).toHaveLength(100); // as much as the server takes
});

test("units that the file says are only told when they were turned", () => {
  expect(unitsOf(report({}))).toBeNull();
  expect(unitsOf(report({ units: "in" }))).toEqual({ said: "This file was in inches, so the app turned it into millimetres.", other: null });
  expect(unitsOf(report({ kind: "3mf", units: "cm", mesh }))).toEqual({
    said: "This file was in centimetres, so the app turned it into millimetres.", other: null,
  });
});

test("a file without units is read as mm, and can be read as inches and back", () => {
  for (const [kind, name] of [["stl", "An STL file"], ["obj", "An OBJ file"], ["brep", "A BREP file"]]) {
    expect(unitsOf(report({ kind, units_from: "assumed" }))).toEqual({
      said: `${name} says no units, so the app read it as millimetres.`,
      other: { unit: "in", label: "Read it as inches" },
    });
  }
  expect(unitsOf(report({ kind: "stl", units: "in", units_from: "picked", mesh }))).toEqual({
    said: "This file is read as inches, as your team picked.",
    other: { unit: null, label: "Read it as millimetres" },
  });
});

test("glTF is in metres by its standard, and can be read as mm and back", () => {
  expect(unitsOf(report({ kind: "glb", units: "m", units_from: "standard", mesh }))).toEqual({
    said: "A glTF file is in metres, so the app turned it into millimetres.",
    other: { unit: "mm", label: "Read it as millimetres" },
  });
  expect(unitsOf(report({ kind: "glb", units: "mm", units_from: "picked", mesh }))).toEqual({
    said: "This file is read as millimetres, as your team picked.",
    other: { unit: null, label: "Read it as metres" },
  });
});

test("a report of an app from before other formats says nothing of units or meshes", () => {
  const old = { units: "mm", total_size: [1, 1, 1], solids: 1, parts: [], parts_cut: 0 } as unknown as FileReport;
  expect(unitsOf(old)).toBeNull();
  expect(isMesh(old)).toBe(false);
  expect(leftOutWhy(old)).toBeNull();
  expect(noticeOf([["a", old]])).toBeNull();
});

test("the notice after an import says units and mesh, with one click for the other units", () => {
  expect(noticeOf([["a", report({})]])).toBeNull();
  expect(noticeOf([["a", report({ kind: "stl", units_from: "assumed", mesh })]])).toEqual({
    text: "An STL file says no units, so the app read it as millimetres. It is a mesh, so it is for looking at, measuring and placing.",
    isProblem: false,
    readIn: { id: "a", unit: "in", label: "Read it as inches" },
  });
  expect(noticeOf([["a", report({ units: "in" })]])).toEqual({
    text: "This file was in inches, so the app turned it into millimetres.", isProblem: false,
  });
});

test("the notice after several files has one sentence for each thing to know", () => {
  const stl = report({ kind: "stl", units_from: "assumed", mesh });
  expect(noticeOf([["a", stl], ["b", report({})], ["c", stl]])).toEqual({
    text: "2 files say no units, so the app read them as millimetres. Pick one in the list to read it as inches. 2 files are meshes, so they are for looking at, measuring and placing.",
    isProblem: false,
  });
  expect(noticeOf([["a", report({})], ["b", report({})]])).toBeNull();
});

test("CAD files in a zip that were left out are named first, and other files are not", () => {
  const zip = (...beside: string[]) => report({ beside });
  const said = (...beside: string[]) => noticeOf([["a", zip(...beside)]])?.text;
  expect(noticeOf([["a", zip("claw.step", "read me.txt", "photo.png")]])).toEqual({
    text: 'The app can\'t read "claw.step" in the zip, so it was left out.', isProblem: false,
  });
  expect(said("claw.STL", "arm.sldprt")).toBe("The app can't read 2 files in the zip, so they were left out: claw.STL and arm.sldprt.");
  expect(said("a.step", "b.x_t", "c.zip", "d.3mf", "e.stl")).toBe(
    "The app can't read 5 files in the zip, so they were left out: a.step, b.x_t, c.zip and 2 more.",
  );
  // No part is in a drawing or a link, and vendors put them beside the part.
  expect(said("read me.txt", "drawing.pdf", "plate.dwg", "plate.dxf", "Shop.url", "noending")).toBeUndefined();
  const stl = report({ kind: "stl", units_from: "assumed", mesh, beside: ["claw.stl"] });
  expect(noticeOf([["a", stl]])?.text).toMatch(/^The app can't read "claw.stl" in the zip, so it was left out. An STL file says no units/);
  expect(noticeOf([["a", stl], ["b", zip("d.step")], ["c", report({})]])?.text).toMatch(
    /^The app can't read 2 files in the zips, so they were left out: claw.stl and d.step. 1 file says no units/,
  );
  expect(noticeOf([["a", zip("d.step")], ["b", report({})]])?.text).toBe('The app can\'t read "d.step" in the zip, so it was left out.');
});

test("why a mesh stays out of a STEP file", () => {
  expect(leftOutWhy(report({ kind: "stl", mesh: { triangles: 12, left_out: "open" } }))).toBe("the mesh has gaps, so it isn't a solid part");
  expect(leftOutWhy(report({ kind: "stl", mesh: { triangles: 20_000, left_out: "big" } }))).toBe(
    "the mesh has 20,000 triangles, too many for a STEP file",
  );
  expect(leftOutWhy(report({ kind: "stl", mesh }))).toBeNull();
  expect(leftOutWhy(report({}))).toBeNull();
});
