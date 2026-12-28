import { expect, test, vi } from "vitest";
import type { Part } from "../lib/parts";
import { type FileItem, type RobotItem, writeRobot } from "../lib/robot";
import type { FileReport } from "../lib/robotFiles";
import { laptopFilesOf } from "./laptopFiles";
import { PartsLibrary } from "./parts";
import { RobotEditor, type RobotDeps } from "./robot";

const REPORT: FileReport = {
  kind: "step", units: "mm", units_from: "file", total_size: [10, 10, 10], solids: 1, parts: [], parts_cut: 0, mesh: null,
};
const sha = (n: number) => n.toString(16).padStart(64, "0");
const ARM = sha(1);
const problem = (kind: string) => ({ kind, message: kind, line: null });
const settle = () => new Promise((done) => setTimeout(done, 5));

/**
 * One laptop's file store as Rust has it, and the server's, with a delay before and after each of their works.
 * "C:\\1.step" is the file `sha(1)`.
 */
function laptopWith(lag: () => Promise<unknown> = async () => {}) {
  const stored = new Set<string>();
  const ready = new Set<string>();
  const server = new Set<string>();
  /** Converts that wait until they are told to go on, by the file. */
  const held = new Map<string, PromiseWithResolvers<void>>();
  const copied = (to: string) => {
    const wasNew = !stored.has(to);
    stored.add(to);
    return { sha256: to, name: "", bytes: 1, wasNew };
  };
  const slowly = async <T,>(work: () => T): Promise<T> => {
    await lag();
    const done = work();
    await lag();
    return done;
  };
  const files = {
    importRobotFile: vi.fn((path: string) => slowly(() => copied(sha(Number(/\d+/.exec(path)![0]))))),
    robotFileInUnits: vi.fn((from: string, unit: string | null) => slowly(() => copied(sha((parseInt(from, 16) % 1000) + (unit ? 1000 : 0))))),
    robotFileState: vi.fn((file: string) => slowly(() => (ready.has(file) ? "ready" : stored.has(file) ? "stored" : "missing"))),
    convertRobotFile: vi.fn(async (_: string, file: string, __: unknown, signal?: AbortSignal) => {
      await lag();
      const stopped = new Promise((_, stop) => signal?.addEventListener("abort", () => stop(problem("cancelled"))));
      if (held.has(file)) await Promise.race([held.get(file)!.promise, stopped]);
      else stopped.catch(() => {});
      if (signal?.aborted) throw problem("cancelled");
      if (!stored.has(file)) throw problem("internal");
      ready.add(file);
      return REPORT;
    }),
    robotFileModel: vi.fn((file: string) => slowly(() => {
      if (!ready.has(file)) throw problem("internal");
      return { report: REPORT, glb: new ArrayBuffer(8) };
    })),
    downloadFile: vi.fn((file: string) => slowly(() => {
      if (!server.has(file)) throw problem("server");
      stored.add(file);
    })),
    forgetRobotFile: vi.fn((file: string) => slowly(() => {
      stored.delete(file);
      ready.delete(file);
    })),
    serverHasFile: vi.fn((file: string) => slowly(() => server.has(file))),
    uploadFile: vi.fn((file: string) => slowly(() => {
      if (!stored.has(file)) throw problem("internal");
      server.add(file);
    })),
    placedModel: vi.fn(),
    exportRobot: vi.fn(),
  };
  const robot = (...items: RobotItem[]) => {
    let n = 1;
    const keep = async () => (await lag(), { n: ++n });
    const editor = new RobotEditor(crypto.randomUUID(), { files: files as unknown as RobotDeps["files"], projectVersion: vi.fn(), keep, now: () => 0 });
    editor.open({ n: 1, source: writeRobot({ robot: 1, items }) });
    return editor;
  };
  const libraryOf = (editor: RobotEditor) =>
    new PartsLibrary("p", editor, {
      files: files as unknown as RobotDeps["files"], searchParts: vi.fn(), fetchPart: vi.fn(), own: { all: () => [], add: () => {} }, canPick: () => true, now: () => 0,
    });
  const hold = (file: string) => {
    held.set(file, Promise.withResolvers());
    return () => {
      held.get(file)?.resolve();
      held.delete(file);
    };
  };
  return { files, stored, ready, server, robot, libraryOf, hold };
}
const item = (file: string): FileItem => ({ id: crypto.randomUUID(), kind: "file", file, name: "arm", at: [0, 0, 0], turn: [0, 0, 0] });
const partOf = (file: string): Part => ({
  key: `gobilda:${file}`, vendor: "gobilda", name: "Part", sku: null, url: "https://www.gobilda.com/x/", files: [{ name: "a.STEP", file, bytes: 1 }],
});

test("Cancel leaves the file that another robot is opening too, and that one can be kept", async () => {
  const { robot, stored, server, hold } = laptopWith();
  const goOn = hold(ARM);
  const start = robot(); // dropped on "New project" by mistake
  const given = start.importFile("C:\\1.step");
  await settle();
  const open = robot();
  const added = open.importFile("C:\\1.step");
  await settle();
  start.cancelImport();
  expect(await given).toBe("cancelled");
  await settle();
  expect(stored.has(ARM)).toBe(true);
  goOn();
  expect(await added).toBe("added");
  await open.keep();
  expect(open.getState().notice).toBeNull();
  expect(server.has(ARM)).toBe(true);
});

test("the last import that gives a file up removes it, whichever one brought it", async () => {
  const { robot, stored, files, hold } = laptopWith();
  hold(ARM);
  const [first, second] = [robot(), robot()];
  const ends = [first.importFile("C:\\1.step")];
  await settle();
  ends.push(second.importFile("C:\\1.step"));
  await settle();
  first.cancelImport();
  await settle();
  expect(files.forgetRobotFile).not.toHaveBeenCalled();
  second.cancelImport();
  expect(await Promise.all(ends)).toEqual(["cancelled", "cancelled"]);
  await settle();
  expect(stored.size).toBe(0);
});

test("a file stays while a robot shows it, can bring it back with Undo, or is keeping it", async () => {
  for (const use of ["shown", "kept", "being kept"]) {
    const { robot, stored, files, server, hold } = laptopWith();
    hold(sha(2));
    const start = robot();
    const given = start.importFiles(["C:\\1.step", "C:\\2.step"]); // the first is ready, the second is still opened
    await vi.waitFor(() => expect(start.getState().importing).toMatchObject({ nth: 2, stage: "read" }));
    const other = robot(...(use === "kept" ? [item(ARM)] : []));
    if (use === "kept") {
      server.add(ARM);
      other.remove(other.getState().doc.items[0].id);
    } else {
      expect(await other.importFile("C:\\1.step")).toBe("added");
    }
    if (use === "being kept") {
      const sent = Promise.withResolvers<void>();
      files.uploadFile.mockReturnValueOnce(sent.promise);
      void other.keep();
      await settle();
      other.remove(other.getState().doc.items[0].id);
    }
    start.cancelImport();
    await given;
    await settle();
    expect([...stored], use).toEqual([ARM]); // not the other file, which nobody uses
  }
});

test("a part on its way from the library keeps its file", async () => {
  const { robot, stored, libraryOf, hold } = laptopWith();
  const goOn = hold(ARM);
  const start = robot();
  const given = start.importFile("C:\\1.step");
  await settle();
  const open = robot();
  libraryOf(open).add(partOf(ARM));
  await settle();
  start.cancelImport();
  await given;
  await settle();
  expect(stored.has(ARM)).toBe(true);
  goOn();
  await vi.waitFor(() => expect(open.getState().doc.items).toHaveLength(1));
});

test("while a file is copied, nobody knows yet which one it is, so nothing is removed until it is there", async () => {
  const { robot, stored, files, hold } = laptopWith();
  hold(ARM);
  const start = robot();
  void start.importFile("C:\\1.step");
  await settle();
  const copying = Promise.withResolvers<void>();
  files.importRobotFile.mockImplementationOnce(async () => (await copying.promise, { sha256: ARM, name: "", bytes: 1, wasNew: false }));
  const open = robot();
  void open.importFile("C:\\1.step");
  await settle();
  start.cancelImport();
  await settle();
  expect(files.forgetRobotFile).not.toHaveBeenCalled();
  copying.resolve();
  await settle();
  expect(files.forgetRobotFile).not.toHaveBeenCalled(); // it was that one
  expect(stored.has(ARM)).toBe(true);
});

test("while a file is being removed, an import or a part of the same file waits, and then has it", async () => {
  for (const by of ["import", "library"]) {
    const { robot, stored, ready, server, files, libraryOf, hold } = laptopWith();
    server.add(ARM);
    const goOn = hold(ARM);
    const removed = Promise.withResolvers<void>();
    files.forgetRobotFile.mockImplementationOnce(async (file: string) => {
      await removed.promise;
      stored.delete(file);
      ready.delete(file);
    });
    const start = robot();
    void start.importFile("C:\\1.step");
    await settle();
    start.cancelImport();
    await settle();
    goOn();
    const open = robot();
    if (by === "import") void open.importFile("C:\\1.step");
    else libraryOf(open).add(partOf(ARM));
    await settle();
    expect(open.getState().doc.items, by).toEqual([]);
    removed.resolve();
    await vi.waitFor(() => expect(open.getState().doc.items, by).toHaveLength(1));
    expect([...stored], by).toEqual([ARM]);
  }
});

test("a file that a robot lists stays, also when an import brings it to this laptop and is given up", async () => {
  const { files, stored } = laptopWith();
  const store = laptopFilesOf(files as unknown as RobotDeps["files"]);
  store.list(ARM); // kept on another laptop, and not here yet
  stored.add(ARM);
  await store.copy(async () => ({ sha256: ARM, name: "arm", bytes: 1, wasNew: true }));
  await store.letGo(ARM);
  expect(files.forgetRobotFile).not.toHaveBeenCalled();
});

/** Always the same numbers for one seed. */
const random = (seed: number) => () => ((seed = (seed * 48271) % 2147483647) / 2147483647);

/** Two robots, a start and a library work with four files in a random order. */
async function run(seed: number): Promise<string[]> {
  const next = random(seed);
  const pick = (n: number) => Math.floor(next() * n);
  const { robot, stored, ready, server, libraryOf } = laptopWith(async () => {
    for (let i = pick(6); i > 0; i--) await Promise.resolve();
    if (next() < 0.2) await new Promise((done) => setTimeout(done, pick(3)));
  });
  for (const n of [3, 4]) server.add(sha(n)); // the files of the library's parts, which may be imported too
  const robots = [robot(), robot(), robot()];
  const libraries = robots.map(libraryOf);
  const used = new Set<string>(); // by a list, at any time
  const noted = () => robots.forEach((editor) => editor.getState().doc.items.forEach((one) => one.kind === "file" && used.add(one.file)));
  robots.forEach((editor) => editor.subscribe(noted));
  const reading: Promise<void>[] = []; // nothing in the state tells of it
  for (let i = 0; i < 40; i++) {
    const which = pick(robots.length);
    const editor = robots[which];
    const { items } = editor.getState().doc;
    const one = items[pick(items.length)];
    const what = pick(10);
    if (what < 3) void editor.importFiles(Array.from({ length: 1 + pick(2) }, () => `C:\\${1 + pick(4)}.step`));
    else if (what < 6) editor.cancelImport();
    else if (what === 6) libraries[which].add(partOf(sha(3 + pick(2))));
    else if (what === 7) void editor.keep();
    else if (what === 8) editor.undo();
    else if (one && next() < 0.5) editor.remove(one.id);
    else if (one) reading.push(editor.readIn(one.id, next() < 0.5 ? "in" : null));
    if (next() < 0.5) await new Promise((done) => setTimeout(done, pick(3)));
  }
  await Promise.all(reading);
  const isIdle = () =>
    robots.every((editor) => {
      const { importing, keeping, doc, views } = editor.getState();
      return !importing && !keeping && doc.items.every(({ id }) => ["shown", "failed"].includes(views[id]?.step));
    }) && libraries.every((library) => library.getState().jobs.every(({ step }) => step.at === "failed"));
  await vi.waitFor(() => expect(isIdle()).toBe(true), { timeout: 5000, interval: 2 });
  // Nothing in the state tells of a removal either.
  const left = () => [...stored].filter((file) => !used.has(file));
  await vi.waitFor(() => expect(left()).toEqual([]), { timeout: 5000, interval: 2 }).catch(() => {});
  const wrong: string[] = [];
  for (const editor of robots) {
    const { doc, kept, views } = editor.getState();
    for (const one of [...doc.items, ...kept.items] as FileItem[]) if (!stored.has(one.file)) wrong.push(`seed ${seed}: a robot's file is gone`);
    // Only what is in the list: a file read in other units, kept and changed again at once was never shown.
    for (const one of doc.items as FileItem[]) if (!ready.has(one.file)) wrong.push(`seed ${seed}: a robot's file isn't converted`);
    for (const { id } of doc.items) if (views[id].step === "failed") wrong.push(`seed ${seed}: an item failed`);
  }
  for (const library of libraries) for (const { step } of library.getState().jobs) wrong.push(`seed ${seed}: a part ${JSON.stringify(step)}`);
  for (const _ of left()) wrong.push(`seed ${seed}: a file is left that nobody ever used`);
  return wrong;
}

test("in any order, no robot loses a file and no given up file stays", { timeout: 60_000 }, async () => {
  const wrong = await Promise.all(Array.from({ length: 200 }, (_, i) => run(i + 1)));
  expect(wrong.flat()).toEqual([]);
});
