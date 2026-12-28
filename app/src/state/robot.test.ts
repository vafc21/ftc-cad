import { beforeEach, expect, test, vi } from "vitest";
import type { EngineError, Report } from "../lib/engine";
import { type FileItem, type RobotDoc, type SubsystemItem, UNREADABLE, writeRobot } from "../lib/robot";
import type { FileReport } from "../lib/robotFiles";
import { type Project, ServerError, UNREACHABLE } from "../lib/serverClient";
import { CONFLICT } from "./session";
import { type ItemView, RobotEditor, type RobotDeps, type RobotState } from "./robot";

const PROJECT = "5d1c7a3e-9b2f-4e8a-8c6d-1f0e3b7a9c24";
const INTAKE = "c0a8e6f2-4b1d-4e3a-9f7c-2d5b8a1e6c40";
const SHA_A = "a".repeat(64);
const SHA_B = "b".repeat(64);
const NOW = 1_000_000;

const REPORT: FileReport = {
  kind: "step", units: "mm", units_from: "file", total_size: [570, 446, 376], solids: 3, parts: [], parts_cut: 0, mesh: null,
};
const STL: FileReport = { ...REPORT, kind: "stl", units_from: "assumed", mesh: { triangles: 12, left_out: null } };
const DESIGN = { total_size: [120, 80, 40] } as Report;
const GLB = new Uint8Array([1]).buffer;
const PLACED_GLB = new Uint8Array([2]).buffer;
const STOPPED: EngineError = { kind: "cancelled", message: "Stopped.", line: null };

const file = (id: string, sha: string, name = "Robot 12-20-26"): FileItem => ({
  id,
  kind: "file",
  file: sha,
  name,
  at: [0, 0, 0],
  turn: [0, 0, 0],
});
const intake = (id: string, version = 7): SubsystemItem => ({
  id,
  kind: "subsystem",
  project: INTAKE,
  version,
  name: "Intake",
  at: [0, 120, 40],
  turn: [0, 0, 90],
});
const ID_1 = "3f2b6c1e-8d4a-4e7b-9c2d-5a1f0e6b7c8d";
const ID_2 = "b7e4d2a9-1c3f-4a6e-8b5d-0f9e2c7a4b13";
const ID_3 = "d1a0f3c6-7e2b-4d9a-a5c8-3b6e0f1d2a97";
const robot = (...items: RobotDoc["items"]): RobotDoc => ({ robot: 1, items });
const version = (n: number, doc: RobotDoc) => ({ n, source: writeRobot(doc) });

function deferred<T = void>() {
  let resolve!: (value: T) => void;
  let reject!: (error: unknown) => void;
  const promise = new Promise<T>((yes, no) => ([resolve, reject] = [yes, no]));
  return { promise, resolve, reject };
}

/** Lets every promise that can go on, go on. */
const settle = () => new Promise((done) => setTimeout(done, 0));

let log: string[];
let files: Record<string, ReturnType<typeof vi.fn>>;
let deps: RobotDeps;
let editor: RobotEditor;
let states: RobotState[];

beforeEach(() => {
  log = [];
  /** Logs the call with the first 8 characters of its argument number `which`. */
  const logged =
    <T,>(name: string, answer: (...args: any[]) => T, which = 0) =>
    (...args: any[]) => {
      log.push(`${name} ${String(args[which]).slice(0, 8)}`);
      return answer(...args);
    };
  files = {
    importRobotFile: vi.fn(logged("import", async () => ({ sha256: SHA_A, name: "Robot 12-20-26", bytes: 1000, wasNew: true }))),
    robotFileInUnits: vi.fn(async (_sha: string, unit: string | null) => ({ sha256: unit ? SHA_B : SHA_A, name: "", bytes: 1016, wasNew: true })),
    robotFileState: vi.fn(logged("state", async () => "ready")),
    downloadFile: vi.fn(logged("download", async () => {})),
    convertRobotFile: vi.fn(logged("convert", async () => REPORT, 1)),
    robotFileModel: vi.fn(logged("model", async () => ({ report: REPORT, glb: GLB }))),
    placedModel: vi.fn(logged("placed", async () => ({ report: DESIGN, glb: PLACED_GLB }))),
    exportRobot: vi.fn(),
    forgetRobotFile: vi.fn(async (sha: string) => void log.push(`forget ${sha.slice(0, 8)}`)),
    serverHasFile: vi.fn(async () => true),
    uploadFile: vi.fn(async () => {}),
  };
  deps = {
    files: files as unknown as RobotDeps["files"],
    projectVersion: vi.fn(async (id: string, n?: number): Promise<Project> => {
      log.push(`project ${id.slice(0, 8)} ${n}`);
      return { id, name: "Intake 2", latest: 8, kind: "subsystem", version: { n: n ?? 8, source: `intake ${n ?? 8}` } };
    }),
    keep: vi.fn(async () => ({ n: 2 })),
    now: () => NOW,
  };
  editor = new RobotEditor(PROJECT, deps);
  states = [];
  editor.subscribe(() => states.push(editor.getState()));
});

const state = () => editor.getState();
const word = (view: ItemView) =>
  view.step === "getting"
    ? `getting ${view.done}/${view.total}`
    : view.step === "converting"
      ? `converting ${view.stage}`
      : view.step === "making"
        ? `making ${view.name}`
        : view.step;
/** Each different view the item had, in order. */
const history = (id: string) =>
  states
    .map(({ views }) => views[id])
    .filter((view): view is ItemView => view !== undefined)
    .map(word)
    .filter((text, i, all) => text !== all[i - 1]);

// ---- opening ----

test("opening gets a missing file, converts it, then shows it", async () => {
  files.robotFileState.mockImplementation(async (sha: string) => (log.push(`state ${sha.slice(0, 8)}`), "missing"));
  files.downloadFile.mockImplementation(async (sha: string, onProgress: (p: { done: number; total: number }) => void) => {
    log.push(`download ${sha.slice(0, 8)}`);
    onProgress({ done: 50, total: 100 });
  });
  files.convertRobotFile.mockImplementation(async (_project: string, sha: string, onStage: (stage: string) => void) => {
    log.push(`convert ${sha.slice(0, 8)}`);
    for (const stage of ["read", "save", "model"]) onStage(stage);
    return REPORT;
  });
  editor.open(version(1, robot(file(ID_1, SHA_A), file(ID_2, SHA_B, "Arm"))));
  expect(state()).toMatchObject({ keptVersion: 1, doc: robot(file(ID_1, SHA_A), file(ID_2, SHA_B, "Arm")) });
  expect(editor.isChanged()).toBe(false);
  await settle();
  expect(history(ID_1)).toEqual(["getting 0/0", "getting 50/100", "converting read", "converting save", "converting model", "shown"]);
  expect(state().views[ID_1]).toEqual({ step: "shown", glb: GLB, size: [570, 446, 376], isFile: true, report: REPORT });
  expect(states.find(({ views }) => views[ID_1]?.step === "converting")?.views[ID_1]).toMatchObject({ since: NOW });
  // One item at a time: the second starts once the first is shown.
  const a = SHA_A.slice(0, 8);
  const b = SHA_B.slice(0, 8);
  expect(log).toEqual([`state ${a}`, `download ${a}`, `convert ${a}`, `model ${a}`, `state ${b}`, `download ${b}`, `convert ${b}`, `model ${b}`]);
  expect(files.convertRobotFile).toHaveBeenCalledWith(PROJECT, SHA_A, expect.any(Function));
  expect(state().views[ID_2]).toMatchObject({ step: "shown" });
});

test("a file that is converted already is only loaded", async () => {
  editor.open(version(1, robot(file(ID_1, SHA_A))));
  await settle();
  expect(files.downloadFile).not.toHaveBeenCalled();
  expect(files.convertRobotFile).not.toHaveBeenCalled();
  expect(state().views[ID_1]).toMatchObject({ step: "shown" });
});

test("a subsystem is made once and its name is in the view", async () => {
  editor.open(version(1, robot(intake(ID_1), intake(ID_2))));
  await settle();
  expect(deps.projectVersion).toHaveBeenCalledTimes(1);
  expect(deps.projectVersion).toHaveBeenCalledWith(INTAKE, 7);
  expect(files.placedModel).toHaveBeenCalledTimes(1);
  expect(files.placedModel).toHaveBeenCalledWith(INTAKE, 7, "intake 7");
  // The current name of the project, for "Making Intake 2 v7".
  expect(history(ID_1)).toEqual(["making Intake 2", "shown"]);
  for (const id of [ID_1, ID_2]) {
    expect(state().views[id]).toEqual({ step: "shown", glb: PLACED_GLB, size: [120, 80, 40], isFile: false });
  }
});

test("one failed item does not stop the others", async () => {
  const noSolids: EngineError = { kind: "no_solids", message: "This STEP file has no solid parts.", line: null };
  files.robotFileModel.mockRejectedValueOnce(noSolids);
  deps.projectVersion = vi.fn().mockRejectedValueOnce(new ServerError(0, UNREACHABLE));
  editor = new RobotEditor(PROJECT, deps);
  editor.open(version(1, robot(file(ID_1, SHA_A), intake(ID_2), file(ID_3, SHA_B))));
  await settle();
  expect(state().views[ID_1]).toEqual({ step: "failed", error: noSolids });
  expect(state().views[ID_2]).toEqual({ step: "failed", error: { kind: "server", message: UNREACHABLE, line: null } });
  expect(state().views[ID_3]).toMatchObject({ step: "shown" });
});

test("retry makes it again", async () => {
  files.robotFileModel.mockRejectedValueOnce({ kind: "memory", message: "Too big.", line: null });
  editor.open(version(1, robot(file(ID_1, SHA_A))));
  await settle();
  expect(state().views[ID_1]).toMatchObject({ step: "failed" });
  editor.retry(ID_1);
  await settle();
  expect(state().views[ID_1]).toMatchObject({ step: "shown" });
  expect(files.robotFileModel).toHaveBeenCalledTimes(2);
  editor.retry(ID_1); // only a failed one is made again
  await settle();
  expect(files.robotFileModel).toHaveBeenCalledTimes(2);
});

test("a newer open drops what an older one was still making, and keeps what it shares", async () => {
  const slow = deferred<{ report: FileReport; glb: ArrayBuffer }>();
  files.robotFileModel.mockImplementationOnce(() => slow.promise);
  editor.open(version(1, robot(file(ID_1, SHA_A), file(ID_3, SHA_B))));
  await settle();
  editor.open(version(2, robot(file(ID_2, SHA_A), file(ID_3, SHA_B))));
  slow.resolve({ report: REPORT, glb: GLB });
  await settle();
  expect(state().views[ID_1]).toBeUndefined(); // not in the newest version
  expect(state().views[ID_2]).toMatchObject({ step: "shown" });
  expect(state().views[ID_3]).toMatchObject({ step: "shown" });
  // The older ID_3 was in line before the newer ID_2, and is not made twice.
  expect(files.robotFileModel.mock.calls.map(([sha]) => sha)).toEqual([SHA_A, SHA_B, SHA_A]);
});

test("the same version opened again keeps the change, and an older one is not opened", async () => {
  const doc = robot(file(ID_1, SHA_A));
  editor.open(version(2, doc));
  editor.remove(ID_1);
  editor.open(version(2, doc));
  editor.open(version(1, robot()));
  expect(state()).toMatchObject({ keptVersion: 2, doc: robot() });
  expect(editor.isChanged()).toBe(true);
});

test("an older robot's Python first version opens as an empty robot", () => {
  editor.open({ n: 1, source: "def build(s):\n    return None\n" });
  expect(state()).toMatchObject({ keptVersion: 1, kept: robot(), doc: robot(), notice: null, canKeep: true });
});

test("a later version that can't be read says so and can't be kept over", async () => {
  editor.open({ n: 3, source: '{"robot": 2, "items": []}' });
  expect(state()).toMatchObject({ keptVersion: 3, doc: robot(), notice: { text: UNREADABLE, isProblem: true }, canKeep: false });
  editor.addSubsystem({ id: INTAKE, name: "Intake", latest: 7, kind: "subsystem" });
  await editor.keep();
  expect(deps.keep).not.toHaveBeenCalled();
});

// ---- import ----

test("importing adds the file at the origin as a change that isn't kept", async () => {
  editor.open(version(1, robot()));
  const copied = deferred<{ sha256: string; name: string; bytes: number; wasNew: boolean }>();
  files.importRobotFile.mockImplementation(() => copied.promise);
  files.convertRobotFile.mockImplementation(async (_p: string, _s: string, onStage: (stage: string) => void) => {
    onStage("read");
    onStage("model");
    return REPORT;
  });
  const importing = editor.importFile("C:\\robots\\Robot 12-20-26.STEP");
  await settle();
  expect(state().importing).toEqual({ name: "Robot 12-20-26", stage: "copying", since: NOW });
  copied.resolve({ sha256: SHA_A, name: "Robot 12-20-26", bytes: 1000, wasNew: true });
  await importing;
  await settle();
  expect(states.map(({ importing }) => importing?.stage)).toContain("model");
  expect(state().importing).toBeNull();
  expect(state().doc.items).toEqual([{ id: expect.any(String), kind: "file", file: SHA_A, name: "Robot 12-20-26", at: [0, 0, 0], turn: [0, 0, 0] }]);
  expect(state().views[state().doc.items[0].id]).toMatchObject({ step: "shown", isFile: true });
  expect(state()).toMatchObject({ keptVersion: 1, kept: robot(), notice: null });
  expect(editor.isChanged()).toBe(true);
  expect(files.importRobotFile).toHaveBeenCalledWith("C:\\robots\\Robot 12-20-26.STEP");
  expect(files.convertRobotFile).toHaveBeenCalledWith(PROJECT, SHA_A, expect.any(Function), expect.any(AbortSignal));
  expect(files.forgetRobotFile).not.toHaveBeenCalled();
});

test("Cancel during import keeps nothing", async () => {
  for (const wasNew of [true, false]) {
    log = [];
    editor = new RobotEditor(PROJECT, deps);
    editor.open(version(1, robot()));
    files.importRobotFile.mockResolvedValueOnce({ sha256: SHA_A, name: "Robot", bytes: 1000, wasNew });
    const converting = deferred<FileReport>();
    files.convertRobotFile.mockImplementationOnce((_p: string, _s: string, _o: unknown, signal: AbortSignal) => {
      log.push("convert");
      signal.addEventListener("abort", () => log.push("cancel"));
      return converting.promise;
    });
    const importing = editor.importFile("/robots/Robot.step");
    await settle();
    editor.cancelImport();
    expect(state().importing).toBeNull();
    converting.reject(STOPPED);
    await importing;
    expect(log).toEqual(["convert", "cancel", ...(wasNew ? [`forget ${SHA_A.slice(0, 8)}`] : [])]);
    expect(state()).toMatchObject({ doc: robot(), notice: null, importing: null });
    expect(editor.isChanged()).toBe(false);
  }
});

test("Cancel while copying keeps nothing", async () => {
  editor.open(version(1, robot()));
  const copied = deferred<{ sha256: string; name: string; bytes: number; wasNew: boolean }>();
  files.importRobotFile.mockImplementation(() => copied.promise);
  const importing = editor.importFile("/robots/Robot.stp");
  await settle();
  editor.cancelImport();
  copied.resolve({ sha256: SHA_A, name: "Robot", bytes: 1000, wasNew: true });
  await importing;
  expect(files.convertRobotFile).not.toHaveBeenCalled(); // the engine had nothing of it yet
  expect(files.forgetRobotFile).toHaveBeenCalledWith(SHA_A);
  expect(state()).toMatchObject({ doc: robot(), notice: null, importing: null });
});

test("what to know about an imported file is said after import", async () => {
  editor.open(version(1, robot()));
  files.convertRobotFile.mockResolvedValue({ ...REPORT, units: "in" });
  await editor.importFile("/robots/Cube.step");
  expect(state().notice).toEqual({ text: "This file was in inches, so the app turned it into millimetres.", isProblem: false });
  files.convertRobotFile.mockResolvedValue(STL);
  await editor.importFile("/robots/plate.stl");
  const [, plate] = state().doc.items;
  expect(state().notice).toEqual({
    text: "An STL file says no units, so the app read it as millimetres. It is a mesh, so it is for looking at, measuring and placing.",
    isProblem: false,
    readIn: { id: plate.id, unit: "in", label: "Read it as inches" },
  });
});

test("a refused file says why, adds nothing and leaves nothing it copied", async () => {
  editor.open(version(1, robot()));
  const damaged: EngineError = { kind: "damaged", message: "This STEP file can't be read. It may be damaged or only half copied.", line: null };
  files.convertRobotFile.mockRejectedValue(damaged);
  expect(await editor.importFile("/robots/picture.step")).toBe("failed");
  expect(state()).toMatchObject({ doc: robot(), importing: null, notice: { text: damaged.message, isProblem: true } });
  expect(files.forgetRobotFile).toHaveBeenCalledWith(SHA_A);
  files.importRobotFile.mockRejectedValueOnce({ kind: "too_big", message: "This file is over 500 MB, the largest the app takes.", line: null });
  await editor.importFile("/robots/huge.step");
  expect(state().notice).toEqual({ text: "This file is over 500 MB, the largest the app takes.", isProblem: true });
});

test("another program's own file is refused at once, with where it makes a STEP file", async () => {
  editor.open(version(1, robot()));
  expect(await editor.importFile("C:\\robots\\arm.SLDPRT")).toBe("failed");
  expect(state().notice?.text).toContain("The app can't read SolidWorks files.");
  expect(files.importRobotFile).not.toHaveBeenCalled(); // also when it has 2 GB
});

test("several files are added together, at the origin, once all are open", async () => {
  editor.open(version(1, robot()));
  const second = deferred<{ sha256: string; name: string; bytes: number; wasNew: boolean }>();
  files.importRobotFile.mockImplementation((path: string) =>
    path.endsWith("arm.step") ? Promise.resolve({ sha256: SHA_A, name: "arm", bytes: 1, wasNew: true }) : second.promise,
  );
  const converting = deferred<FileReport>();
  files.convertRobotFile.mockImplementation((_p: string, sha: string) => (log.push(`convert ${sha.slice(0, 1)}`), converting.promise));
  const importing = editor.importFiles(["/robots/arm.step", "/robots/claw.stl"]);
  await settle();
  expect(state().importing).toEqual({ name: "claw", stage: "copying", since: NOW, nth: 2, of: 2 });
  expect(log).toEqual([]); // all are looked at first: a wrong one is told before minutes of work
  second.resolve({ sha256: SHA_B, name: "claw", bytes: 1, wasNew: true });
  await settle();
  expect(state().importing).toMatchObject({ name: "arm", nth: 1, of: 2 });
  expect(state().doc.items).toEqual([]);
  converting.resolve(REPORT);
  expect(await importing).toBe("added");
  expect(log.filter((line) => line.startsWith("convert"))).toEqual(["convert a", "convert b"]);
  expect(state().doc.items.map((item) => [item.name, item.at])).toEqual([["arm", [0, 0, 0]], ["claw", [0, 0, 0]]]);
});

test("one bad file among several adds none and is named", async () => {
  editor.open(version(1, robot()));
  files.importRobotFile.mockImplementation(async (path: string) =>
    path.endsWith("arm.step") ? { sha256: SHA_A, name: "arm", bytes: 1, wasNew: true } : { sha256: SHA_B, name: "claw", bytes: 1, wasNew: false },
  );
  files.convertRobotFile.mockImplementation(async (_p: string, sha: string) => {
    if (sha === SHA_B) throw { kind: "empty", message: "There is no shape in this STL file.", line: null };
    return REPORT;
  });
  expect(await editor.importFiles(["/robots/arm.step", "/robots/claw.stl"])).toBe("failed");
  expect(state()).toMatchObject({ doc: robot(), notice: { text: "claw.stl: There is no shape in this STL file. Nothing was added.", isProblem: true } });
  expect(files.forgetRobotFile).toHaveBeenCalledExactlyOnceWith(SHA_A); // the other was here before
});

test("Cancel stops all files of one import", async () => {
  editor.open(version(1, robot()));
  files.convertRobotFile.mockImplementation((_p: string, _s: string, _o: unknown, signal: AbortSignal) =>
    new Promise((_, reject) => signal.addEventListener("abort", () => reject(STOPPED))),
  );
  const importing = editor.importFiles(["/a.step", "/b.step"]);
  await settle();
  editor.cancelImport();
  expect(await importing).toBe("cancelled");
  expect(files.convertRobotFile).toHaveBeenCalledOnce();
  expect(state()).toMatchObject({ doc: robot(), notice: null, importing: null });
});

test("more files than a robot can hold are refused", async () => {
  editor.open(version(1, robot(file(ID_1, SHA_A))));
  expect(await editor.importFiles(Array.from({ length: 200 }, (_, i) => `/${i}.step`))).toBe("failed");
  expect(state().notice?.text).toBe("A robot can have at most 200 items.");
  expect(files.importRobotFile).not.toHaveBeenCalled();
});

test("a subsystem doesn't go into a full robot either", async () => {
  const full = Array.from({ length: 200 }, (_, i) => file(`3f2b6c1e-8d4a-4e7b-9c2d-${String(i).padStart(12, "0")}`, SHA_B));
  editor.open(version(1, robot(...full)));
  await editor.addSubsystem({ id: INTAKE, name: "Intake", latest: 7, kind: "subsystem" });
  expect(state().doc.items).toHaveLength(200); // the server refuses a longer list
  expect(state().notice).toEqual({ text: "A robot can have at most 200 items.", isProblem: true });
});

test("a second import while one runs is told to wait", async () => {
  editor.open(version(1, robot()));
  const converting = deferred<FileReport>();
  files.convertRobotFile.mockImplementationOnce(() => converting.promise);
  const first = editor.importFile("/arm.step");
  expect(await editor.importFile("/claw.step")).toBe("failed");
  expect(state()).toMatchObject({ notice: { text: 'Wait until "arm" is added.', isProblem: true }, importing: { name: "arm" } });
  converting.resolve(REPORT);
  expect(await first).toBe("added");
  expect(files.importRobotFile).toHaveBeenCalledOnce();
});

test("an import that no longer fits, because parts came meanwhile, adds nothing", async () => {
  const full = Array.from({ length: 199 }, (_, i) => file(`3f2b6c1e-8d4a-4e7b-9c2d-${String(i).padStart(12, "0")}`, SHA_B));
  editor.open(version(1, robot(...full)));
  await settle();
  const converting = deferred<FileReport>();
  files.convertRobotFile.mockImplementationOnce(() => converting.promise);
  const importing = editor.importFile("/arm.step");
  await settle();
  editor.addShown(file(ID_1, SHA_B), { step: "shown", glb: GLB, size: [1, 1, 1], isFile: true });
  converting.resolve(REPORT);
  expect(await importing).toBe("failed");
  expect(state().doc.items).toHaveLength(200);
  expect(state().notice).toEqual({ text: "A robot can have at most 200 items.", isProblem: true });
  expect(files.forgetRobotFile).toHaveBeenCalledExactlyOnceWith(SHA_A);
});

test("other units make a new file for the item, in the same place, and Undo goes back", async () => {
  const placed = { ...file(ID_1, SHA_A, "plate"), at: [1, 2, 3] as [number, number, number] };
  editor.open(version(1, robot(placed, file(ID_2, SHA_A, "other"))));
  await settle();
  await editor.readIn(ID_1, "in");
  expect(files.robotFileInUnits).toHaveBeenCalledExactlyOnceWith(SHA_A, "in");
  expect(state().doc.items).toEqual([{ ...placed, file: SHA_B }, file(ID_2, SHA_A, "other")]);
  expect(state().notice).toEqual({
    text: '"plate" is read as inches now. The app made a new file for that, so every laptop reads it the same way.', isProblem: false,
  });
  expect(editor.isChanged()).toBe(true);
  await settle();
  expect(files.robotFileModel).toHaveBeenLastCalledWith(SHA_B);
  expect(state().views[ID_1]).toMatchObject({ step: "shown" });
  editor.undo();
  expect(state().doc.items[0]).toEqual(placed);

  await editor.readIn(ID_1, null);
  expect(state().notice?.text).toContain("is read with the units it had at first now");
});

test("units that can't be changed say why and change nothing", async () => {
  editor.open(version(1, robot(file(ID_1, SHA_A))));
  await settle();
  files.robotFileInUnits.mockRejectedValue({ kind: "space", message: "There isn't enough space on this laptop for this file.", line: null });
  await editor.readIn(ID_1, "in");
  expect(state().notice).toEqual({ text: "There isn't enough space on this laptop for this file.", isProblem: true });
  expect(editor.isChanged()).toBe(false);
});

// ---- changes ----

test("move, remove, useNewer and undo change only the doc", async () => {
  const kept = robot(file(ID_1, SHA_A), intake(ID_2));
  editor.open(version(4, kept));
  await settle();
  editor.pick(ID_2);
  editor.move(ID_1, [10, -20, 30.5], [0, 90, -45]);
  expect(state().doc.items[0]).toMatchObject({ at: [10, -20, 30.5], turn: [0, 90, -45] });
  editor.move(ID_1, [10_001, 0, 0], [0, 0, 0]); // the server would refuse it
  editor.move(ID_1, [Number.NaN, 0, 0], [0, 0, 0]);
  expect(state().doc.items[0]).toMatchObject({ at: [10, -20, 30.5] });
  editor.useNewer(ID_2, 8);
  expect(state().doc.items[1]).toMatchObject({ kind: "subsystem", version: 8, name: "Intake" });
  await settle();
  expect(files.placedModel).toHaveBeenLastCalledWith(INTAKE, 8, "intake 8");
  expect(state().views[ID_2]).toMatchObject({ step: "shown" });
  editor.remove(ID_2);
  expect(state().doc.items.map(({ id }) => id)).toEqual([ID_1]);
  expect(Object.keys(state().views)).toEqual([ID_1]); // views only of the list's items
  expect(state().picked).toBeNull();
  expect(state()).toMatchObject({ keptVersion: 4, kept });
  expect(editor.isChanged()).toBe(true);
  editor.undo();
  await settle();
  expect(state().doc).toEqual(kept);
  expect(editor.isChanged()).toBe(false);
  expect(files.placedModel).toHaveBeenLastCalledWith(INTAKE, 7, "intake 7"); // its own version again
  expect(state().views[ID_2]).toMatchObject({ step: "shown" });
  expect(deps.keep).not.toHaveBeenCalled();
});

test("a subsystem is added at the origin with its latest version", async () => {
  editor.open(version(1, robot()));
  await editor.addSubsystem({ id: INTAKE, name: "Intake 2", latest: 8, kind: "subsystem" });
  const [item] = state().doc.items;
  expect(item).toMatchObject({ kind: "subsystem", project: INTAKE, version: 8, name: "Intake 2", at: [0, 0, 0], turn: [0, 0, 0] });
  expect(state().views[item.id]).toMatchObject({ step: "shown", isFile: false });
  editor.pick(item.id);
  expect(state().picked).toBe(item.id);
});

// ---- keep ----

async function imported() {
  editor.open(version(1, robot()));
  await editor.importFile("/robots/Robot 12-20-26.step");
}

test("keep sends the file first and keeps only after it arrived", async () => {
  await imported();
  const doc = state().doc;
  files.serverHasFile.mockResolvedValue(false);
  const sent = deferred();
  files.uploadFile.mockImplementation((_sha: string, onProgress: (p: { done: number; total: number }) => void) => {
    onProgress({ done: 45, total: 100 });
    return sent.promise;
  });
  const keeping = editor.keep();
  await settle();
  expect(files.serverHasFile).toHaveBeenCalledWith(SHA_A);
  expect(files.uploadFile).toHaveBeenCalledWith(SHA_A, expect.any(Function));
  expect(state().keeping).toEqual({ step: "sending", name: "Robot 12-20-26", done: 45, total: 100 });
  expect(deps.keep).not.toHaveBeenCalled();
  sent.resolve();
  await settle();
  expect(states.some(({ keeping }) => keeping?.step === "keeping")).toBe(true);
  await keeping;
  expect(deps.keep).toHaveBeenCalledWith(PROJECT, 1, writeRobot(doc));
  expect(state()).toMatchObject({ keptVersion: 2, kept: doc, doc, keeping: null, notice: null });
  expect(editor.isChanged()).toBe(false);
});

test("a version the screen opens during Keep does not drop the changes made meanwhile", async () => {
  await imported();
  const [item] = state().doc.items;
  const sent = state().doc;
  files.serverHasFile.mockResolvedValue(false);
  const uploaded = deferred();
  files.uploadFile.mockImplementation(() => uploaded.promise);
  // As React does: the workspace's session moves to version 2 before Keep's answer gets back here.
  deps.keep = vi.fn(async () => (editor.open(version(2, sent)), { n: 2 }));
  const keeping = editor.keep();
  await settle();
  // Changed while the file is sent, which can take minutes.
  editor.move(item.id, [5, 6, 7], [0, 0, 0]);
  editor.addSubsystem({ id: INTAKE, name: "Intake", latest: 7, kind: "subsystem" });
  uploaded.resolve();
  await keeping;
  expect(deps.keep).toHaveBeenCalledWith(PROJECT, 1, writeRobot(sent));
  expect(state().keptVersion).toBe(2);
  expect(state().kept).toEqual(sent);
  expect(state().doc.items).toHaveLength(2);
  expect(state().doc.items[0]).toMatchObject({ id: item.id, at: [5, 6, 7] });
  expect(editor.isChanged()).toBe(true);
  editor.open(version(2, sent)); // once Keep is over, the kept version still changes nothing
  expect(state().doc.items).toHaveLength(2);
});

test("an upload that fails leaves the change, says why and keeps nothing", async () => {
  await imported();
  files.serverHasFile.mockResolvedValue(false);
  files.uploadFile.mockRejectedValue({ kind: "server", message: UNREACHABLE, line: null });
  await editor.keep();
  expect(deps.keep).not.toHaveBeenCalled();
  expect(state()).toMatchObject({ keptVersion: 1, keeping: null, notice: { text: UNREACHABLE, isProblem: true } });
  expect(editor.isChanged()).toBe(true);
});

test("a file the server has is not sent again", async () => {
  await imported();
  const [item] = state().doc.items;
  editor.addSubsystem({ id: INTAKE, name: "Intake", latest: 7, kind: "subsystem" });
  await editor.keep();
  expect(files.serverHasFile).toHaveBeenCalledTimes(1);
  expect(files.uploadFile).not.toHaveBeenCalled();
  expect(deps.keep).toHaveBeenCalledTimes(1);
  // A file that is in the kept version is on the server already: it is not even asked about.
  editor.move(item.id, [1, 2, 3], [0, 0, 0]);
  deps.keep = vi.fn(async () => ({ n: 3 }));
  await editor.keep();
  expect(files.serverHasFile).toHaveBeenCalledTimes(1);
  expect(deps.keep).toHaveBeenCalledWith(PROJECT, 2, writeRobot(state().doc));
});

test("nothing is kept without a change", async () => {
  editor.open(version(1, robot()));
  await editor.keep();
  expect(deps.keep).not.toHaveBeenCalled();
});

test("a conflict keeps the change and offers Get latest", async () => {
  await imported();
  const doc = state().doc;
  deps.keep = vi.fn(async () => ({ problem: CONFLICT, isConflict: true }));
  await editor.keep();
  expect(state()).toMatchObject({ keptVersion: 1, doc, keeping: null, notice: { text: CONFLICT, isProblem: true, canGetLatest: true } });
  expect(editor.isChanged()).toBe(true);
  // Other refusals don't offer it.
  deps.keep = vi.fn(async () => ({ problem: "Mechanical leads and mentors can change the robot. Your position: Builder.", isConflict: false }));
  await editor.keep();
  expect(state().notice).toEqual({ text: "Mechanical leads and mentors can change the robot. Your position: Builder.", isProblem: true });
});

test("getLatest drops the change and opens the newest", async () => {
  await imported();
  const newest = robot(intake(ID_3));
  deps.projectVersion = vi.fn(async (id: string) => ({ id, name: "Robot", latest: 3, kind: "robot" as const, version: version(3, newest) }));
  deps.keep = vi.fn(async () => ({ problem: CONFLICT, isConflict: true }));
  await editor.keep();
  await editor.getLatest();
  expect(deps.projectVersion).toHaveBeenCalledWith(PROJECT);
  expect(state()).toMatchObject({ keptVersion: 3, kept: newest, doc: newest, notice: null });
  expect(editor.isChanged()).toBe(false);
});
