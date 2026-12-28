import { beforeEach, expect, test, vi } from "vitest";
import type { FileReport } from "../lib/robotFiles";
import { CadStart, OPENING, type StartDeps } from "./cadStart";
import { RobotEditor, type RobotDeps } from "./robot";

const REPORT: FileReport = {
  kind: "step", units: "mm", units_from: "file", total_size: [60, 40, 6], solids: 1, parts: [], parts_cut: 0, mesh: null,
};
const SHA = "a".repeat(64);
const ROBOT = "5d1c7a3e-9b2f-4e8a-8c6d-1f0e3b7a9c24";

let files: Record<string, ReturnType<typeof vi.fn>>;
let createRobot: ReturnType<typeof vi.fn<StartDeps["createRobot"]>>;
let made: Record<string, RobotEditor>;
let whyNot: string | null;
let start: CadStart;
/** Whether the project may take the screen, as the workspace asks while it makes it. */
let opened: boolean | null;
let converted: PromiseWithResolvers<FileReport>;

beforeEach(() => {
  converted = Promise.withResolvers();
  files = {
    importRobotFile: vi.fn(async () => ({ sha256: SHA, name: "x", bytes: 1, wasNew: true })),
    convertRobotFile: vi.fn((_p: string, _s: string, _o: unknown, signal: AbortSignal) => {
      signal.addEventListener("abort", () => converted.reject({ kind: "cancelled", message: "Stopped.", line: null }));
      return converted.promise;
    }),
    robotFileState: vi.fn(async () => "ready"),
    robotFileModel: vi.fn(async () => ({ report: REPORT, glb: new ArrayBuffer(1) })),
    forgetRobotFile: vi.fn(async () => {}),
  };
  made = {};
  whyNot = null;
  opened = null;
  createRobot = vi.fn<StartDeps["createRobot"]>(async (_name, onMade, opens) => {
    onMade(ROBOT);
    opened = opens();
    return { id: ROBOT };
  });
  const deps = { files, projectVersion: vi.fn(), keep: vi.fn(), now: () => 0 } as unknown as RobotDeps;
  start = new CadStart({
    editor: (id) => new RobotEditor(id, deps),
    createRobot,
    onMade: (id, editor) => void (made[id] = editor),
    whyNot: () => whyNot,
  });
});

const settle = () => new Promise((done) => setTimeout(done, 0));
const state = () => start.getState();

test("the file opens on a robot's screen at once, and becomes a project when it is open", async () => {
  const starting = start.from(["C:\\robots\\Robot 12-20-26.STEP"]);
  expect(state()).toMatchObject({ draft: { name: "Robot 12-20-26", isShown: true }, said: null });
  const { editor } = state().draft!;
  await settle();
  expect(editor.getState().importing).toMatchObject({ name: "Robot 12-20-26" });
  expect(createRobot).not.toHaveBeenCalled(); // nothing is on the server while the file may still fail
  converted.resolve(REPORT);
  await starting;
  expect(createRobot).toHaveBeenCalledExactlyOnceWith("Robot 12-20-26", expect.any(Function), expect.any(Function));
  expect(state()).toEqual({ draft: null, said: null });
  expect(made).toEqual({ [ROBOT]: editor }); // the same one, with the file in it
  expect(editor.getState()).toMatchObject({ keptVersion: 1, doc: { items: [{ name: "Robot 12-20-26", file: SHA }] } });
  expect(editor.isChanged()).toBe(true);
});

test("Cancel leaves no project and no file", async () => {
  const starting = start.from(["/robots/arm.step"]);
  await settle();
  state().draft!.editor.cancelImport();
  await starting;
  expect(state()).toEqual({ draft: null, said: null });
  expect(createRobot).not.toHaveBeenCalled();
  expect(files.forgetRobotFile).toHaveBeenCalledExactlyOnceWith(SHA);
});

test("the engine knows all starts by one id, so that they leave one job folder and one lock-down profile", async () => {
  for (const path of ["/robots/arm.step", "/robots/claw.step"]) {
    const starting = start.from([path]);
    await settle();
    state().draft!.editor.cancelImport();
    await starting;
    converted = Promise.withResolvers();
  }
  expect(files.convertRobotFile.mock.calls.map(([projectId]) => projectId)).toEqual(["start", "start"]);
});

test("a file that can't be read leaves no project and says why", async () => {
  const starting = start.from(["/robots/arm.step"]);
  await settle();
  converted.reject({ kind: "damaged", message: "This STEP file can't be read. It may be damaged or only half copied.", line: null });
  await starting;
  expect(state()).toEqual({
    draft: null,
    said: { text: "arm.step: This STEP file can't be read. It may be damaged or only half copied. No project was made.", isProblem: true },
  });
  expect(createRobot).not.toHaveBeenCalled();
  start.dismiss();
  expect(state().said).toBeNull();
});

test("another program's file never opens the robot's screen", async () => {
  await start.from(["/robots/arm.sldprt"]);
  expect(state().draft).toBeNull();
  expect(state().said).toMatchObject({ isProblem: true, text: expect.stringContaining("The app can't read SolidWorks files.") });
  expect(files.importRobotFile).not.toHaveBeenCalled();
});

test("several files become one project, named after the first", async () => {
  const starting = start.from(["/robots/arm.step", "/robots/claw.stl"]);
  converted.resolve(REPORT);
  await starting;
  expect(createRobot).toHaveBeenCalledExactlyOnceWith("arm", expect.any(Function), expect.any(Function));
  expect(made[ROBOT].getState().doc.items.map(({ name }) => name)).toEqual(["arm", "claw"]);
});

test("a server that can't make the project says so, and the opened file is kept for the next try", async () => {
  createRobot.mockResolvedValue({ problem: "The server can't be reached." });
  const starting = start.from(["/robots/arm.step"]);
  converted.resolve(REPORT);
  await starting;
  expect(state()).toEqual({
    draft: null,
    said: { text: "The server can't be reached. No project was made. The file opens fast when you try again.", isProblem: true },
  });
  expect(files.forgetRobotFile).not.toHaveBeenCalled();
});

test("when nobody knows whether the project was made, that is all that is said", async () => {
  const problem = "The server can't be reached. The project may have been made, so look at the list before you try again.";
  createRobot.mockResolvedValue({ problem, mayBeMade: true });
  const starting = start.from(["/robots/arm.step"]);
  converted.resolve(REPORT);
  await starting;
  expect(state()).toEqual({ draft: null, said: { text: problem, isProblem: true } });
});

test("while another project is on screen the file goes on opening, and it is told when it is ready", async () => {
  const starting = start.from(["/robots/arm.step"]);
  start.hide();
  expect(state().draft).toMatchObject({ name: "arm", isShown: false });
  converted.resolve(REPORT);
  await starting;
  expect(opened).toBe(false); // it doesn't take the screen
  expect(state()).toEqual({ draft: null, said: { text: '"arm" is ready.', isProblem: false, openId: ROBOT } });
});

test("shown again before it is done, it opens", async () => {
  const starting = start.from(["/robots/arm.step"]);
  start.hide();
  start.show();
  expect(state().draft).toMatchObject({ isShown: true });
  converted.resolve(REPORT);
  await starting;
  expect(opened).toBe(true);
  expect(state()).toEqual({ draft: null, said: null });
});

test("one at a time, and only for those who may", async () => {
  whyNot = "Mechanical leads and mentors can make a robot project.";
  await start.from(["/robots/arm.step"]);
  expect(state()).toEqual({ draft: null, said: { text: whyNot, isProblem: true } });

  whyNot = null;
  void start.from(["/robots/arm.step"]);
  await start.from(["/robots/claw.step"]);
  expect(state()).toMatchObject({ draft: { name: "arm" }, said: { text: 'Wait until "arm" is open.', isProblem: true } });
  expect(OPENING).toBe("You can change and export the robot once its file is open.");
});
