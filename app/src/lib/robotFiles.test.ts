import { beforeEach, expect, test, vi } from "vitest";
import { answer } from "../testing";
import {
  type ExportItem,
  type FileReport,
  STAGE_WORDS,
  cancelEngine,
  convertRobotFile,
  downloadFile,
  exportRobot,
  forgetRobotFile,
  importRobotFile,
  placedModel,
  robotFileModel,
  robotFileState,
  serverHasFile,
  uploadFile,
} from "./robotFiles";

/** Stands in for Tauri's channel: the fake commands below send on it as Rust would. */
const { FakeChannel, invoke } = vi.hoisted(() => ({
  FakeChannel: class<T> {
    constructor(public onmessage: (message: T) => void = () => {}) {}
  },
  invoke: vi.fn(),
}));
type FakeChannel<T> = InstanceType<typeof FakeChannel<T>>;
vi.mock("@tauri-apps/api/core", () => ({ invoke, Channel: FakeChannel }));

const SHA = "9f86d081884c7d659a2feaa0c55ad015a3bf4f1b2b0b822cd15d6c15b0f00a08";
const PROJECT = "0b7e9c3a-52d1-4f8e-a6b4-7c2d9e1f3a85";
const PLAIN = { kind: "internal", message: "Something went wrong in the app. Try again.", line: null };
const REPORT: FileReport = {
  kind: "step",
  units: "mm",
  units_from: "file",
  total_size: [100, 60, 30],
  solids: 3,
  parts: [{ name: "Wheel", size: [40, 40, 10], count: 2 }],
  parts_cut: 0,
  mesh: null,
};

beforeEach(() => void invoke.mockReset());

test("the stage words are the spec's", () => {
  expect(STAGE_WORDS).toEqual({
    read: "Reading the file",
    save: "Saving a fast copy",
    model: "Making the 3D model",
    open: "Opening the robot's fast copy",
    place: "Adding your new parts",
    write: "Saving the STEP file",
    copying: "Copying the file",
  });
});

test("convert passes stages from the channel in order", async () => {
  invoke.mockImplementation(async (_command, { onStage }) => {
    for (const stage of ["read", "save", "model"]) onStage.onmessage(stage);
    return REPORT;
  });
  const stages: string[] = [];
  expect(await convertRobotFile(PROJECT, SHA, (stage) => stages.push(stage))).toEqual(REPORT);
  expect(stages).toEqual(["read", "save", "model"]);
  expect(invoke).toHaveBeenCalledWith("convert_robot_file", {
    projectId: PROJECT,
    sha256: SHA,
    cancelId: expect.any(String),
    onStage: expect.any(FakeChannel),
  });
});

test("a model answer is split into report and glb", async () => {
  invoke.mockResolvedValue(answer(JSON.stringify(REPORT), new Uint8Array([1, 2, 3]).buffer));
  const file = await robotFileModel(SHA);
  expect(file.report).toEqual(REPORT);
  expect([...new Uint8Array(file.glb)]).toEqual([1, 2, 3]);
  expect(invoke).toHaveBeenLastCalledWith("robot_file_model", { sha256: SHA });

  const design = { sizes: {}, total_size: [60, 40, 6], parts: [], holes: [], poses: [], connections: 0 };
  invoke.mockResolvedValue(answer(JSON.stringify(design), new Uint8Array([4]).buffer));
  const placed = await placedModel(PROJECT, 7, "def build(s): ...");
  expect(placed.report).toEqual(design);
  expect([...new Uint8Array(placed.glb)]).toEqual([4]);
  expect(invoke).toHaveBeenLastCalledWith("placed_model", { projectId: PROJECT, version: 7, source: "def build(s): ..." });
});

test("the other commands are called with Tauri's names for their arguments", async () => {
  invoke.mockResolvedValue({ sha256: SHA, name: "Robot 12-20-26", bytes: 1234, wasNew: true });
  expect(await importRobotFile("C:\\robots\\Robot 12-20-26.step")).toEqual({ sha256: SHA, name: "Robot 12-20-26", bytes: 1234, wasNew: true });
  expect(invoke).toHaveBeenLastCalledWith("import_robot_file", { path: "C:\\robots\\Robot 12-20-26.step" });

  invoke.mockResolvedValue("stored");
  expect(await robotFileState(SHA)).toBe("stored");
  expect(invoke).toHaveBeenLastCalledWith("robot_file_state", { sha256: SHA });

  invoke.mockResolvedValue(true);
  expect(await serverHasFile(SHA)).toBe(true);
  expect(invoke).toHaveBeenLastCalledWith("server_has_file", { sha256: SHA });

  invoke.mockResolvedValue(null);
  await cancelEngine("4c1d0a6e-2b7f-4e9a-8d3c-5f6e7a8b9c0d");
  expect(invoke).toHaveBeenLastCalledWith("cancel_engine", { id: "4c1d0a6e-2b7f-4e9a-8d3c-5f6e7a8b9c0d" });
  await forgetRobotFile(SHA);
  expect(invoke).toHaveBeenLastCalledWith("forget_robot_file", { sha256: SHA });

  const items: ExportItem[] = [
    { kind: "file", sha256: SHA, name: "Robot", at: [0, 0, 0], turn: [0, 0, 0] },
    { kind: "subsystem", projectId: PROJECT, version: 7, name: "Intake 2", at: [0, 120, 40], turn: [0, 0, 90] },
  ];
  invoke.mockImplementation(async (_command, { onStage }) => void ["open", "place", "write"].forEach((s) => onStage.onmessage(s)));
  const stages: string[] = [];
  await exportRobot(PROJECT, "Robot", items, true, "/a/robot.step", (stage) => stages.push(stage));
  expect(stages).toEqual(["open", "place", "write"]);
  expect(invoke).toHaveBeenLastCalledWith("export_robot", {
    projectId: PROJECT,
    name: "Robot",
    items,
    whole: true,
    destPath: "/a/robot.step",
    cancelId: expect.any(String),
    onStage: expect.any(FakeChannel),
  });
});

test("transfers tell their progress", async () => {
  invoke.mockImplementation(async (_command, { onProgress }) => {
    onProgress.onmessage({ done: 0, total: 200 });
    onProgress.onmessage({ done: 200, total: 200 });
  });
  for (const [send, command] of [
    [uploadFile, "upload_file"],
    [downloadFile, "download_file"],
  ] as const) {
    const told: unknown[] = [];
    await send(SHA, (progress) => told.push(progress));
    expect(told).toEqual([
      { done: 0, total: 200 },
      { done: 200, total: 200 },
    ]);
    expect(invoke).toHaveBeenLastCalledWith(command, { sha256: SHA, onProgress: expect.any(FakeChannel) });
  }
});

test("a second convert or placed run of the same thing joins the one that runs", async () => {
  let finish!: (report: FileReport) => void;
  let channel!: FakeChannel<string>;
  invoke.mockImplementation((_command, { onStage }) => {
    channel = onStage;
    return new Promise((resolve) => (finish = resolve));
  });
  const [first, second]: string[][] = [[], []];
  const one = convertRobotFile(PROJECT, SHA, (stage) => first.push(stage));
  channel.onmessage("read");
  const two = convertRobotFile("another project", SHA, (stage) => second.push(stage));
  channel.onmessage("save");
  finish(REPORT);
  expect(await one).toEqual(REPORT);
  expect(await two).toEqual(REPORT);
  expect(invoke).toHaveBeenCalledTimes(1);
  expect(first).toEqual(["read", "save"]);
  expect(second).toEqual(["save"]);
  // Once it is over, the next one runs again, also after a failure.
  invoke.mockRejectedValueOnce({ kind: "timeout", message: "Opening this file took longer than 15 minutes and was stopped.", line: null });
  await expect(convertRobotFile(PROJECT, SHA, () => {})).rejects.toMatchObject({ kind: "timeout" });
  invoke.mockResolvedValueOnce(REPORT);
  await convertRobotFile(PROJECT, SHA, () => {});
  expect(invoke).toHaveBeenCalledTimes(3);

  invoke.mockReset();
  let place!: (answer: ArrayBuffer) => void;
  invoke.mockImplementation(() => new Promise((resolve) => (place = resolve)));
  const placed = [placedModel(PROJECT, 7, "s"), placedModel(PROJECT, 7, "s"), placedModel(PROJECT, 8, "s")];
  expect(invoke).toHaveBeenCalledTimes(2);
  expect(invoke.mock.calls.map(([, args]) => args.version)).toEqual([7, 8]);
  place(answer("{}", new Uint8Array([9]).buffer)); // the last one asked; the others wait
  expect((await placed[2]).report).toEqual({});
});

test("errors become EngineErrors", async () => {
  const notCad = { kind: "not_cad", message: "This isn't a CAD file the app can read.", line: null };
  invoke.mockRejectedValue(notCad);
  await expect(convertRobotFile(PROJECT, SHA, () => {})).rejects.toEqual(notCad);
  const unreachable = { kind: "server", message: "The server can't be reached.", line: null };
  invoke.mockRejectedValue(unreachable);
  await expect(uploadFile(SHA, () => {})).rejects.toEqual(unreachable);

  vi.spyOn(console, "error").mockReturnValue(); // where the details go
  invoke.mockRejectedValue("invalid args `sha256` for command");
  for (const call of [
    () => importRobotFile("/a.step"),
    () => robotFileState(SHA),
    () => robotFileModel(SHA),
    () => placedModel(PROJECT, 1, ""),
    () => exportRobot(PROJECT, "R", [], false, "/a.step", () => {}),
    () => cancelEngine("an id"),
    () => forgetRobotFile(SHA),
    () => serverHasFile(SHA),
    () => downloadFile(SHA, () => {}),
  ]) {
    await expect(call()).rejects.toEqual(PLAIN);
  }
  // An answer that can't be split is the app's own problem too.
  for (const broken of [answer("{", new ArrayBuffer(0)), new ArrayBuffer(2), null]) {
    invoke.mockResolvedValue(broken);
    await expect(robotFileModel(SHA)).rejects.toEqual(PLAIN);
  }
});

/** Commands that wait until the test answers them; cancel_engine answers at once. */
function waitingCommands() {
  const asked = new Map<string, { args: Record<string, unknown>; resolve: (answer: unknown) => void; reject: (error: unknown) => void }>();
  invoke.mockImplementation((command: string, args: Record<string, unknown>) =>
    command === "cancel_engine" ? Promise.resolve(null) : new Promise((resolve, reject) => asked.set(command, { args, resolve, reject })),
  );
  const cancels = () => invoke.mock.calls.filter(([command]) => command === "cancel_engine").map(([, args]) => args.id);
  return { asked, cancels };
}
const STOPPED = { kind: "cancelled", message: "Stopped.", line: null };

test("cancelling an import's convert stops only it, not an export that runs meanwhile", async () => {
  const { asked, cancels } = waitingCommands();
  const exporting = exportRobot(PROJECT, "Robot", [], true, "/a/robot.step", () => {});
  const stop = new AbortController();
  const converting = convertRobotFile(PROJECT, SHA, () => {}, stop.signal);
  const [exportId, convertId] = [asked.get("export_robot")?.args.cancelId, asked.get("convert_robot_file")?.args.cancelId];
  expect(typeof convertId).toBe("string");
  expect(convertId).not.toBe(exportId);
  expect(cancels()).toEqual([]);
  stop.abort();
  expect(cancels()).toEqual([convertId]);
  asked.get("convert_robot_file")?.reject(STOPPED);
  await expect(converting).rejects.toEqual(STOPPED);
  asked.get("export_robot")?.resolve(null);
  await expect(exporting).resolves.toBeNull();
  expect(cancels()).toEqual([convertId]);
  // Each convert has its own id.
  const again = convertRobotFile(PROJECT, SHA, () => {});
  expect(asked.get("convert_robot_file")?.args.cancelId).not.toBe(convertId);
  asked.get("convert_robot_file")?.resolve(REPORT);
  await again;
});

test("a shared convert is stopped only once nobody wants it", async () => {
  const { asked, cancels } = waitingCommands();
  const [first, second] = [new AbortController(), new AbortController()];
  const heard: string[] = [];
  const one = convertRobotFile(PROJECT, SHA, (stage) => heard.push(`one ${stage}`), first.signal);
  const two = convertRobotFile(PROJECT, SHA, (stage) => heard.push(`two ${stage}`), second.signal);
  const { args } = asked.get("convert_robot_file")!;
  first.abort();
  expect(cancels()).toEqual([]); // the second still wants it
  (args.onStage as FakeChannel<string>).onmessage("save");
  expect(heard).toEqual(["two save"]); // the first hears no more
  second.abort();
  expect(cancels()).toEqual([args.cancelId]);
  // An ask from now on starts a new run rather than join the one that stops.
  const stopping = asked.get("convert_robot_file")!;
  const fresh = convertRobotFile(PROJECT, SHA, () => {});
  const restarted = asked.get("convert_robot_file")!;
  expect(restarted.args.cancelId).not.toBe(args.cancelId);
  stopping.reject(STOPPED);
  await expect(Promise.allSettled([one, two])).resolves.toMatchObject([{ status: "rejected" }, { status: "rejected" }]);
  // The old run's end leaves the new one in place: a later ask joins it.
  const joining = convertRobotFile(PROJECT, SHA, () => {});
  expect(invoke.mock.calls.filter(([command]) => command === "convert_robot_file")).toHaveLength(2);
  restarted.resolve(REPORT);
  expect(await fresh).toEqual(REPORT);
  expect(await joining).toEqual(REPORT);

  // One that can't be cancelled (an item's view) keeps it going; a signal aborted already leaves at once.
  invoke.mockClear();
  const view = convertRobotFile(PROJECT, SHA, () => {});
  const late = convertRobotFile(PROJECT, SHA, () => {}, AbortSignal.abort());
  expect(cancels()).toEqual([]);
  asked.get("convert_robot_file")!.resolve(REPORT);
  expect(await view).toEqual(REPORT);
  expect(await late).toEqual(REPORT);
  const alone = convertRobotFile(PROJECT, SHA, () => {}, AbortSignal.abort());
  expect(cancels()).toEqual([asked.get("convert_robot_file")!.args.cancelId]);
  asked.get("convert_robot_file")!.reject(STOPPED);
  await expect(alone).rejects.toEqual(STOPPED);
});
