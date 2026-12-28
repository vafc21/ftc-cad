import { beforeEach, expect, test, vi } from "vitest";
import type { Part, PartAsk, PartSearch, Vendor } from "../lib/parts";
import { type FileItem, MAX_ITEMS, type RobotDoc, writeRobot } from "../lib/robot";
import { ServerError, UNREACHABLE } from "../lib/serverClient";
import { CHANNEL, CORE_HEX, type FakePart } from "../testingServer";
import { type OwnParts, PartsLibrary, SEARCH_WAIT_MS, partWords } from "./parts";
import { RobotEditor, type RobotDeps } from "./robot";

const PROJECT = "5d1c7a3e-9b2f-4e8a-8c6d-1f0e3b7a9c24";
const NOW = 1_000_000;
const ROBOT_SHA = "a".repeat(64);
const plain = ({ offers: _, ...part }: FakePart): Part => part;
const channel = plain(CHANNEL);
const hex = plain(CORE_HEX);
const fetched = (part: FakePart): Part => ({ ...plain(part), files: part.offers });
const CATALOGUE = [
  { vendor: "gobilda", label: "goBILDA", count: 2422 },
  { vendor: "rev", label: "REV", count: 1090 },
] as const;

/** A model file whose description says that it is a box of these sides in mm, around its origin. */
function boxGlb(x: number, y: number, z: number): ArrayBuffer {
  const half = [x, z, y].map((mm) => mm / 2000); // metres with Y up
  const gltf = {
    scenes: [{ nodes: [0] }],
    nodes: [{ mesh: 0 }],
    meshes: [{ primitives: [{ attributes: { POSITION: 0 }, indices: 1 }] }],
    accessors: [{ count: 3, componentType: 5126, bufferView: 0, min: half.map((n) => -n), max: half }, { count: 3, componentType: 5123, bufferView: 1 }],
    bufferViews: [{ buffer: 0 }, { buffer: 0 }],
  };
  const text = new TextEncoder().encode(JSON.stringify(gltf));
  const bytes = new Uint8Array(20 + text.length);
  new DataView(bytes.buffer).setUint32(12, text.length, true);
  bytes.set(text, 20);
  return bytes.buffer;
}
const MODELS: Record<string, { glb: ArrayBuffer; size: [number, number, number] }> = {
  [ROBOT_SHA]: { glb: boxGlb(400, 300, 200), size: [400, 300, 200] },
  [CHANNEL.offers[0].file]: { glb: boxGlb(288, 48, 48), size: [288, 48, 48] },
  [CORE_HEX.offers[0].file]: { glb: boxGlb(70, 40, 40), size: [70, 40, 40] },
};
const robotItem: FileItem = { id: "3f2b6c1e-8d4a-4e7b-9c2d-5a1f0e6b7c8d", kind: "file", file: ROBOT_SHA, name: "Robot", at: [0, 0, 0], turn: [0, 0, 0] };

/** Lets every promise that can go on, go on. */
const settle = () => vi.advanceTimersByTimeAsync(0);
function deferred<T = void>() {
  let resolve!: (value: T) => void;
  let reject!: (error: unknown) => void;
  const promise = new Promise<T>((yes, no) => ([resolve, reject] = [yes, no]));
  return { promise, resolve, reject };
}

let onLaptop: Set<string>;
let files: Record<string, ReturnType<typeof vi.fn>>;
let searchParts: ReturnType<typeof vi.fn<(typed: string, vendor: Vendor | null) => Promise<PartSearch>>>;
let fetchPart: ReturnType<typeof vi.fn<(ask: PartAsk) => Promise<Part>>>;
let kept: Part[];
let canPick: boolean;
let editor: RobotEditor;
let library: PartsLibrary;

beforeEach(async () => {
  vi.useFakeTimers();
  onLaptop = new Set([ROBOT_SHA]);
  files = {
    robotFileState: vi.fn(async (sha: string) => (onLaptop.has(sha) ? "ready" : "missing")),
    downloadFile: vi.fn(async (_: string, onProgress: (p: { done: number; total: number }) => void) => onProgress({ done: 45, total: 100 })),
    convertRobotFile: vi.fn(async (_: string, sha: string, onStage: (stage: string) => void) => {
      onStage("read");
      onStage("model");
      onLaptop.add(sha);
    }),
    robotFileModel: vi.fn(async (sha: string) => ({ glb: MODELS[sha].glb, report: { total_size: MODELS[sha].size } })),
    importRobotFile: vi.fn(),
    forgetRobotFile: vi.fn(async () => {}),
  };
  searchParts = vi.fn(async () => ({ results: [channel, hex], total: 2, catalogue: [...CATALOGUE] }));
  fetchPart = vi.fn(async (ask: PartAsk) => fetched("key" in ask && ask.key === hex.key ? CORE_HEX : CHANNEL));
  kept = [];
  const own: OwnParts = { all: () => kept, add: (part) => (kept = [part, ...kept.filter(({ key }) => key !== part.key)]) };
  canPick = true;
  const deps = { files: files as unknown as RobotDeps["files"], projectVersion: vi.fn(), keep: vi.fn(), now: () => NOW };
  editor = new RobotEditor(PROJECT, deps);
  const doc: RobotDoc = { robot: 1, items: [robotItem] };
  editor.open({ n: 1, source: writeRobot(doc) });
  await settle();
  library = new PartsLibrary(PROJECT, editor, { files: deps.files, searchParts, fetchPart, own, canPick: () => canPick, now: () => NOW });
  return () => vi.useRealTimers();
});

const state = () => library.getState();
const items = () => editor.getState().doc.items as FileItem[];
const words = () => state().jobs.map(({ step }) => partWords(step));
/** Every different thing that was said of the only job, in order. */
function listen() {
  const said: string[] = [];
  library.subscribe(() => {
    const [now] = words();
    if (now !== undefined && now !== said.at(-1)) said.push(now);
  });
  return said;
}

// ---- searching ----

test("opening shows the team's parts and how many can be searched", async () => {
  searchParts.mockResolvedValue({ results: [fetched(CHANNEL)], total: 1, catalogue: [...CATALOGUE] });
  library.open(null);
  expect(state().isAsking).toBe(true);
  await settle();
  expect(searchParts).toHaveBeenCalledExactlyOnceWith("", null);
  expect(state()).toMatchObject({ isAsking: false, list: { step: "found", text: "", parts: [fetched(CHANNEL)], total: 1 }, catalogue: CATALOGUE });
});

test("typing asks once, after a pause", async () => {
  library.open(null);
  await settle();
  for (const text of ["c", "ch", "cha", " chan "]) {
    library.type(text);
    await vi.advanceTimersByTimeAsync(SEARCH_WAIT_MS / 2);
  }
  expect(searchParts).toHaveBeenCalledTimes(1);
  await vi.advanceTimersByTimeAsync(SEARCH_WAIT_MS);
  expect(searchParts).toHaveBeenCalledTimes(2);
  expect(searchParts).toHaveBeenLastCalledWith("chan", null);
  library.choose("rev"); // at once
  await settle();
  expect(searchParts).toHaveBeenLastCalledWith("chan", "rev");
  expect(state().list).toMatchObject({ step: "found", text: "chan", vendor: "rev" });
});

test("an old answer never overwrites a newer one", async () => {
  library.open(null);
  await settle();
  const answers = { slow: deferred<PartSearch>(), quick: deferred<PartSearch>() };
  searchParts.mockImplementation((typed) => answers[typed as "slow" | "quick"].promise);
  library.type("slow");
  await vi.advanceTimersByTimeAsync(SEARCH_WAIT_MS);
  library.type("quick");
  await vi.advanceTimersByTimeAsync(SEARCH_WAIT_MS);
  answers.quick.resolve({ results: [hex], total: 1, catalogue: [...CATALOGUE] });
  await settle();
  answers.slow.resolve({ results: [channel], total: 1, catalogue: [...CATALOGUE] });
  await settle();
  expect(state()).toMatchObject({ isAsking: false, list: { text: "quick", parts: [hex] } });
  // Nor does an old failure.
  const failing = deferred<PartSearch>();
  searchParts.mockImplementationOnce(() => failing.promise);
  library.type("slow");
  await vi.advanceTimersByTimeAsync(SEARCH_WAIT_MS);
  library.type("quick");
  await vi.advanceTimersByTimeAsync(SEARCH_WAIT_MS);
  failing.reject(new ServerError(500, "The server had a problem. Try again."));
  await settle();
  expect(state().list).toMatchObject({ step: "found", text: "quick" });
});

test("an older server is told apart from a problem", async () => {
  searchParts.mockRejectedValueOnce(new ServerError(404, "There is nothing at this address."));
  library.open(null);
  await settle();
  expect(state().list).toEqual({ step: "old" });
  searchParts.mockRejectedValueOnce(new ServerError(500, "The server had a problem. Try again."));
  library.search();
  await settle();
  expect(state().list).toEqual({ step: "failed", message: "The server had a problem. Try again." });
  library.search();
  await settle();
  expect(state().list).toMatchObject({ step: "found" });
});

test("a pasted link finds its part in the list, as the server knows it by its words", async () => {
  library.open(null);
  await settle();
  library.type(channel.url);
  await vi.advanceTimersByTimeAsync(SEARCH_WAIT_MS);
  expect(searchParts).toHaveBeenLastCalledWith("1120 series u channel 11 hole 288mm length", null);
  expect(state().list).toMatchObject({ text: channel.url, parts: [channel, hex] });
});

test("another shop's link is not sent to the server", async () => {
  library.open(null);
  await settle();
  library.type("https://www.andymark.com/products/x");
  await vi.advanceTimersByTimeAsync(SEARCH_WAIT_MS);
  expect(searchParts).toHaveBeenCalledTimes(1);
  expect(state()).toMatchObject({ isAsking: false, list: { step: "found", parts: [], total: 0 } });
});

test("without the server only the parts on this laptop are listed, and they are searched here", async () => {
  kept = [fetched(CHANNEL), fetched(CORE_HEX)];
  library.open(UNREACHABLE);
  await settle();
  expect(searchParts).not.toHaveBeenCalled();
  expect(state().list).toEqual({ step: "offline", why: UNREACHABLE, parts: kept });
  library.type("channel");
  await vi.advanceTimersByTimeAsync(SEARCH_WAIT_MS);
  expect(state().list).toMatchObject({ parts: [{ key: CHANNEL.key }] });
  library.choose("rev");
  await settle();
  expect(state().list).toMatchObject({ parts: [] });
  library.open(null); // the server is back
  await settle();
  expect(searchParts).toHaveBeenCalledExactlyOnceWith("channel", "rev");
  // A request that got no answer says the same.
  searchParts.mockRejectedValueOnce(new ServerError(0, UNREACHABLE));
  library.choose(null);
  await settle();
  expect(state().list).toMatchObject({ step: "offline", why: UNREACHABLE, parts: [{ key: CHANNEL.key }] });
});

// ---- adding ----

test("a new part is fetched, downloaded, converted, and stands beside the robot, picked", async () => {
  library.open(null);
  await settle();
  const said = listen();
  library.add(channel);
  await settle();
  expect(said).toEqual([
    "Adding it to the robot",
    "Getting it from goBILDA",
    "Getting it from the server: 0 %",
    "Getting it from the server: 45 %",
    "Reading the file",
    "Making the 3D model",
  ]);
  expect(fetchPart).toHaveBeenCalledExactlyOnceWith({ key: channel.key });
  expect(files.convertRobotFile).toHaveBeenCalledExactlyOnceWith(PROJECT, CHANNEL.offers[0].file, expect.any(Function));
  expect(items()).toHaveLength(2);
  const [, item] = items();
  expect(item).toMatchObject({ kind: "file", file: CHANNEL.offers[0].file, name: `${channel.name} ${channel.sku}`, turn: [0, 0, 0] });
  expect(item.at[0] - 144).toBeGreaterThan(200); // the robot reaches to 200
  expect(item.at[2] - 24).toBeCloseTo(-100, 2); // on its ground
  expect(editor.getState().picked).toBe(item.id);
  expect(editor.getState().views[item.id]).toMatchObject({ step: "shown", size: [288, 48, 48], isFile: true, report: { total_size: [288, 48, 48] } });
  expect(files.robotFileModel).toHaveBeenCalledTimes(2); // the robot's and the part's, each once
  expect(editor.isChanged()).toBe(true);
  expect(state()).toMatchObject({ jobs: [], placed: { id: item.id, name: channel.name, isBeside: true } });
  expect(kept).toEqual([fetched(CHANNEL)]);
  // The list knows now that the team has it.
  expect(state().list).toMatchObject({ parts: [{ key: channel.key, files: CHANNEL.offers }, { key: hex.key, files: [] }] });
});

test("the same part again is there at once, even while the engine works on something else", async () => {
  library.add(channel);
  await settle();
  const converting = deferred();
  files.importRobotFile.mockResolvedValue({ sha256: "f".repeat(64), name: "Big", bytes: 1, wasNew: true });
  files.convertRobotFile.mockImplementation(() => converting.promise);
  void editor.importFile("C:\\Big.step");
  await settle();
  library.add(fetched(CHANNEL));
  await settle();
  expect(items()).toHaveLength(3);
  expect(fetchPart).toHaveBeenCalledTimes(1);
  expect(files.downloadFile).toHaveBeenCalledTimes(1);
  const [, first, second] = items();
  expect(second.file).toBe(first.file);
  expect(second.at).not.toEqual(first.at);
  const { views } = editor.getState();
  expect((views[second.id] as any).glb).toBe((views[first.id] as any).glb); // one model in the 3D view
  // A part converted for another robot needs only its model.
  onLaptop.add(CORE_HEX.offers[0].file);
  library.add(fetched(CORE_HEX));
  await settle();
  expect(items()).toHaveLength(4);
});

test("a part that the engine has to convert waits for what is in line before it", async () => {
  const converting = deferred();
  files.importRobotFile.mockResolvedValue({ sha256: "f".repeat(64), name: "Big", bytes: 1, wasNew: true });
  files.convertRobotFile.mockImplementationOnce(() => converting.promise);
  const importing = editor.importFile("C:\\Big.step");
  await settle();
  library.add(channel);
  await vi.advanceTimersByTimeAsync(1000);
  expect(words()).toEqual(["Waiting for its turn"]); // no longer "Getting it from goBILDA"
  expect(files.downloadFile).not.toHaveBeenCalled();
  editor.cancelImport();
  converting.resolve();
  await importing;
  await settle();
  expect(items()).toHaveLength(2);
});

test("two new parts are asked of the vendors one after the other, so each has its whole time", async () => {
  const first = deferred<Part>();
  fetchPart.mockImplementationOnce(() => first.promise);
  library.add(channel);
  library.add(hex);
  await vi.advanceTimersByTimeAsync(1000);
  expect(words()).toEqual(["Getting it from goBILDA", "Waiting for its turn"]);
  expect(fetchPart).toHaveBeenCalledTimes(1);
  first.reject(new ServerError(502, "goBILDA doesn't answer. Try again later."));
  await settle();
  expect(fetchPart).toHaveBeenLastCalledWith({ key: hex.key });
  expect(items().map(({ name }) => name)).toEqual(["Robot", "Core Hex Motor REV-41-1300"]);
});

test("a part on its way isn't started twice", async () => {
  fetchPart.mockImplementation(() => new Promise(() => {}));
  library.add(channel);
  library.add(channel);
  library.add("1120-0011-0288");
  library.add(" 1120 0011 0288 ");
  await settle();
  expect(state().jobs).toHaveLength(1);
});

test("a number or link is fetched as it was typed, and names its vendor", async () => {
  const said = listen();
  library.add(" REV-41-1300 ");
  fetchPart.mockResolvedValueOnce(fetched(CORE_HEX));
  await settle();
  expect(fetchPart).toHaveBeenCalledExactlyOnceWith({ text: "REV-41-1300" });
  expect(said[1]).toBe("Getting it from REV");
  expect(items().at(-1)!.name).toBe("Core Hex Motor REV-41-1300");
});

test("a part with several files asks which one", async () => {
  const files2 = [
    { name: "Left.STEP", file: CHANNEL.offers[0].file, bytes: 10 },
    { name: "Right.STEP", file: CORE_HEX.offers[0].file, bytes: 20 },
  ];
  fetchPart.mockResolvedValue({ ...hex, files: files2 });
  library.add(hex);
  await settle();
  const [job] = state().jobs;
  expect(job.step).toEqual({ at: "choosing", files: files2 });
  expect(partWords(job.step)).toBe("This part has 2 files. Which one?");
  expect(items()).toHaveLength(1);
  library.pickFile(job.id, files2[1]);
  await settle();
  expect(items().at(-1)).toMatchObject({ file: files2[1].file, name: "Core Hex Motor, Right REV-41-1300" });
  // Or none of them.
  library.add({ ...hex, files: files2 });
  await settle();
  library.dismiss(state().jobs[0].id);
  expect(state().jobs).toEqual([]);
  expect(items()).toHaveLength(2);
});

test("a refusal is told as the server says it, and Try again goes on where it stopped", async () => {
  fetchPart.mockRejectedValueOnce(new ServerError(502, "goBILDA doesn't answer. Try again later."));
  library.add(channel);
  await settle();
  const [job] = state().jobs;
  expect(job.step).toEqual({ at: "failed", message: "goBILDA doesn't answer. Try again later." });
  files.downloadFile.mockRejectedValueOnce({ kind: "server", message: UNREACHABLE, line: null });
  library.retry(job.id);
  await settle();
  expect(state().jobs).toMatchObject([{ id: job.id, step: { at: "failed", message: UNREACHABLE } }]);
  library.retry(job.id);
  await settle();
  expect(fetchPart).toHaveBeenCalledTimes(2); // the files were known already
  expect(items()).toHaveLength(2);
  expect(state().jobs).toEqual([]);
});

test("a part without a file, and a full robot, are told", async () => {
  fetchPart.mockResolvedValueOnce(channel);
  library.add(channel);
  await settle();
  expect(state().jobs[0].step).toEqual({ at: "failed", message: "The server has no STEP file of this part." });
  library.dismiss(state().jobs[0].id);

  const many = Array.from({ length: MAX_ITEMS }, (_, i) => ({ ...robotItem, id: crypto.randomUUID(), at: [i, 0, 0] as FileItem["at"] }));
  editor.open({ n: 2, source: writeRobot({ robot: 1, items: many }) });
  await settle();
  library.add(fetched(CHANNEL));
  await settle();
  expect(items()).toHaveLength(MAX_ITEMS);
  expect(state().jobs[0].step).toEqual({ at: "failed", message: "This robot has 200 items, the most it can have. Remove one first." });
});

test("a part that arrives while a place is typed is not picked over it", async () => {
  editor.pick(robotItem.id);
  canPick = false;
  library.add(channel);
  await settle();
  expect(items()).toHaveLength(2);
  expect(editor.getState().picked).toBe(robotItem.id);
});

test("in an empty robot the part stands at its own origin", async () => {
  editor.remove(robotItem.id);
  library.add(channel);
  await settle();
  expect(items()[0].at).toEqual([0, 0, 0]);
  expect(state().placed).toMatchObject({ isBeside: false });
});
