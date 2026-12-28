/**
 * One robot project on screen: its kept list, the unkept change, and the 3D view of each item. The screen
 * reads the state with `useSyncExternalStore` and calls the methods.
 *
 * Item work (getting, converting, loading, making a subsystem) and imports run strictly one at a time, as
 * the engine does: a big file can take minutes, and the next item waits rather than slowing it down.
 */
import { type ImportNotice, noticeOf, projectNameOf, refusalOf, whyUnreadable } from "../lib/cadFiles";
import { type EngineError, toEngineError } from "../lib/engine";
import {
  EMPTY_ROBOT,
  LIMIT_DEG,
  LIMIT_MM,
  type RobotDoc,
  type RobotItem,
  UNREADABLE,
  type Vec3,
  fileItem,
  parseRobot,
  subsystemItem,
  whyNoRoom,
  writeRobot,
} from "../lib/robot";
import type { FileReport, Imported, Stage, Unit } from "../lib/robotFiles";
import { type Project, type ProjectInfo, ServerError } from "../lib/serverClient";
import { type LaptopFiles, laptopFilesOf } from "./laptopFiles";

export type ItemView =
  | { step: "getting"; done: number; total: number }
  | { step: "converting"; stage: Stage | "copying"; since: number }
  /** `name` is the subsystem project's current name, for "Making {name} v{n}". */
  | { step: "making"; name: string }
  /** `report`: of an imported file. */
  | { step: "shown"; glb: ArrayBuffer; size: Vec3; isFile: boolean; report?: FileReport }
  | { step: "failed"; error: EngineError };

export interface RobotState {
  keptVersion: number | null;
  kept: RobotDoc;
  doc: RobotDoc;
  picked: string | null;
  /** By item id. An item without one waits for its turn. */
  views: Record<string, ItemView>;
  /** `nth` and `of` only when several files are imported together. */
  importing: { name: string; stage: Stage | "copying"; since: number; nth?: number; of?: number } | null;
  keeping: { step: "sending"; name: string; done: number; total: number } | { step: "keeping" } | null;
  /** `readIn`: one click reads that item in other units. */
  notice: { text: string; isProblem: boolean; canGetLatest?: boolean; readIn?: ImportNotice["readIn"] } | null;
  /** False while the kept version can't be read: Keep would put a list this app knows over one it doesn't. */
  canKeep: boolean;
}

export interface RobotDeps {
  files: typeof import("../lib/robotFiles");
  projectVersion(id: string, n?: number): Promise<Project>;
  keep(projectId: string, base: number, source: string): Promise<{ n: number } | { problem: string; isConflict: boolean }>;
  now(): number;
}

/** How an import ended. After "failed", the notice says why. */
export type ImportEnd = "added" | "cancelled" | "failed";

const UNIT_NAMES: Record<Unit, string> = { mm: "millimetres", in: "inches", m: "metres" };

/** What a view shows: the same for two items of one file, or of one subsystem version. */
const keyOf = (item: RobotItem) => (item.kind === "file" ? `file ${item.file}` : `subsystem ${item.project} ${item.version}`);

const isPlace = (values: Vec3, limit: number) =>
  values.length === 3 && values.every((n) => Number.isFinite(n) && -limit <= n && n <= limit);

const nameWithEnding = (path: string) => path.split(/[\\/]/).pop() ?? path;

/** Why nothing else can be added while a file of this name is imported. */
export const waitFor = (name: string) => `Wait until "${name}" is added.`;

/** Errors of the server's requests are told in its words. */
const asEngineError = (error: unknown): EngineError =>
  error instanceof ServerError ? { kind: "server", message: error.message, line: null } : toEngineError(error);

/** One import, from Import until its item is added or it is given up. */
interface ImportRun {
  isCancelled: boolean;
  /** Stops its convert, and only that. */
  stop: AbortController;
}

export class RobotEditor {
  #state: RobotState = {
    keptVersion: null,
    kept: EMPTY_ROBOT,
    doc: EMPTY_ROBOT,
    picked: null,
    views: {},
    importing: null,
    keeping: null,
    notice: null,
    canKeep: true,
  };
  #listeners = new Set<() => void>();
  #projectId: string;
  #deps: RobotDeps;
  #laptop: LaptopFiles;
  /** The work in line; each piece starts when the one before has ended. */
  #queue: Promise<void> = Promise.resolve();
  /** What each item's view is of (`keyOf`), shown or still being made. */
  #viewOf = new Map<string, string>();
  #import: ImportRun | null = null;

  constructor(projectId: string, deps: RobotDeps) {
    this.#projectId = projectId;
    this.#deps = deps;
    this.#laptop = laptopFilesOf(deps.files);
  }

  subscribe = (listener: () => void): (() => void) => {
    this.#listeners.add(listener);
    return () => void this.#listeners.delete(listener);
  };

  getState = (): RobotState => this.#state;

  /** This robot's project on the server, made after its files were opened (state/cadStart.ts). */
  belongTo(projectId: string): void {
    this.#projectId = projectId;
  }

  /**
   * Shows this kept version, dropping an unkept change, and makes each item's view one after the other. The
   * version that is open, or an older one, changes nothing, so a change survives the screen opening it again.
   * Nor does any version during Keep: the screen hears of the kept version before Keep's answer comes back
   * here, and the editor takes that version itself, without dropping changes made while the files were sent.
   */
  open(version: { n: number; source: string }): void {
    const { keptVersion, keeping } = this.#state;
    if (keeping === null && (keptVersion === null || version.n > keptVersion)) this.#open(version);
  }

  #open({ n, source }: { n: number; source: string }): void {
    let doc: RobotDoc;
    let canKeep = true;
    try {
      doc = parseRobot(source);
    } catch {
      // A robot made before robot lists has the old starter design as its version 1.
      doc = EMPTY_ROBOT;
      canKeep = n === 1;
    }
    const notice = canKeep ? null : { text: UNREADABLE, isProblem: true };
    this.#set({ keptVersion: n, kept: doc, notice, canKeep, ...this.#withDoc(doc) });
  }

  importFile(path: string): Promise<ImportEnd> {
    return this.importFiles([path]);
  }

  /**
   * Copies CAD files into this laptop's store, converts them and adds them at the origin, unkept: all of them, or
   * none if one can't be read. One import at a time: a second one is told to wait.
   */
  importFiles(paths: string[]): Promise<ImportEnd> {
    if (paths.length === 0) return Promise.resolve("cancelled");
    const refused = paths.find((path) => whyUnreadable(path) !== null);
    if (refused !== undefined) return this.#refuse(paths, refused, whyUnreadable(refused)!);
    const { importing, doc } = this.#state;
    const why = importing ? waitFor(importing.name) : whyNoRoom(doc.items, paths.length);
    if (why !== null) {
      this.#set({ notice: { text: why, isProblem: true } });
      return Promise.resolve("failed");
    }
    const run: ImportRun = { isCancelled: false, stop: new AbortController() };
    this.#import = run;
    const since = this.#deps.now();
    const tell = (nth: number, stage: Stage | "copying") => {
      if (this.#import !== run || run.isCancelled) return;
      const several = paths.length > 1 && { nth: nth + 1, of: paths.length };
      this.#set({ importing: { name: projectNameOf(paths[nth]), stage, since, ...several } });
    };
    this.#set({ notice: null });
    tell(0, "copying");
    let end: ImportEnd = "cancelled";
    return this.#inLine(async () => void (end = await this.#runImport(run, paths, tell))).then(() => end);
  }

  /** With the file's name, if it is one of several. */
  async #refuse(paths: string[], path: string, why: string): Promise<ImportEnd> {
    const text = paths.length === 1 ? why : `${nameWithEnding(path)}: ${why} Nothing was added.`;
    this.#set({ notice: { text, isProblem: true } });
    return "failed";
  }

  async #runImport(run: ImportRun, paths: string[], tell: (nth: number, stage: Stage | "copying") => void): Promise<ImportEnd> {
    const { files } = this.#deps;
    const copied: Imported[] = [];
    let nth = 0;
    try {
      // All are copied and looked at before the first one is converted, which can take minutes.
      for (nth = 0; nth < paths.length; nth++) {
        if (run.isCancelled) return "cancelled";
        tell(nth, "copying");
        copied.push(await this.#laptop.copy(() => files.importRobotFile(paths[nth])));
      }
      const added: [id: string, report: FileReport][] = [];
      const items: RobotItem[] = [];
      for (nth = 0; nth < paths.length; nth++) {
        if (run.isCancelled) return "cancelled";
        const { sha256 } = copied[nth];
        if (paths.length > 1) tell(nth, "read"); // the next file's name, before the engine says something
        const report = await files.convertRobotFile(this.#projectId, sha256, (stage) => tell(nth, stage), run.stop.signal);
        const item = fileItem(sha256, projectNameOf(paths[nth]));
        items.push(item);
        added.push([item.id, report]);
      }
      if (run.isCancelled) return "cancelled";
      const why = whyNoRoom(this.#state.doc.items, items.length); // parts came from the library meanwhile
      if (why !== null) {
        this.#set({ notice: { text: why, isProblem: true } });
        return "failed";
      }
      this.#set({ notice: noticeOf(added), ...this.#withDoc({ ...this.#state.doc, items: [...this.#state.doc.items, ...items] }) });
      return "added";
    } catch (thrown) {
      const error = asEngineError(thrown);
      if (run.isCancelled || error.kind === "cancelled") return "cancelled";
      return this.#refuse(paths, paths[nth], refusalOf(paths[nth], error));
    } finally {
      // Those that aren't in a robot now would only take space.
      await Promise.all(copied.map(({ sha256 }) => this.#laptop.letGo(sha256)));
      if (this.#import === run) {
        this.#import = null;
        this.#set({ importing: null });
      }
    }
  }

  /**
   * Reads a file without units in others (`null`: as when it was imported), in the same place, unkept. That is a new
   * file: the robot's list has no field for units, and other laptops get only the file.
   */
  async readIn(id: string, unit: Unit | null): Promise<void> {
    const item = this.#state.doc.items.find((item) => item.id === id);
    if (item?.kind !== "file") return;
    this.#set({ notice: null });
    try {
      const { sha256 } = await this.#laptop.copy(() => this.#deps.files.robotFileInUnits(item.file, unit));
      this.#change(id, (now) => (now.kind === "file" && now.file === item.file ? { ...now, file: sha256 } : now));
      void this.#laptop.letGo(sha256); // it goes if the item went meanwhile
      const text = unit
        ? `"${item.name}" is read as ${UNIT_NAMES[unit]} now. The app made a new file for that, so every laptop reads it the same way.`
        : `"${item.name}" is read with the units it had at first now.`;
      this.#set({ notice: { text, isProblem: false } });
    } catch (error) {
      this.#set({ notice: { text: asEngineError(error).message, isProblem: true } });
    }
  }

  /** Nothing of the import is kept. Only its own convert is stopped, if it began. */
  cancelImport(): void {
    const run = this.#import;
    if (!run || run.isCancelled) return;
    run.isCancelled = true;
    run.stop.abort();
    this.#set({ importing: null });
  }

  /** At the origin, with the project's latest kept version. */
  addSubsystem(project: ProjectInfo): Promise<void> {
    const why = whyNoRoom(this.#state.doc.items);
    if (why !== null) this.#set({ notice: { text: why, isProblem: true } });
    else this.#set(this.#withDoc({ ...this.#state.doc, items: [...this.#state.doc.items, subsystemItem(project)] }));
    return this.#queue;
  }

  /** Adds an item whose view is made already, as the parts library does (parts.ts), unkept. */
  addShown(item: RobotItem, view: ItemView): void {
    this.#viewOf.set(item.id, keyOf(item)); // so that it isn't made again
    const { doc, views } = this.#withDoc({ ...this.#state.doc, items: [...this.#state.doc.items, item] });
    this.#set({ doc, views: { ...views, [item.id]: view } });
  }

  /** Runs work for the engine after everything in line before it, and passes on how it ends. */
  whenFree<T>(work: () => Promise<T>): Promise<T> {
    return new Promise((resolve, reject) => void this.#inLine(() => work().then(resolve, reject)));
  }

  /** A place outside the limits, which the server would refuse, is not taken. */
  move(id: string, at: Vec3, turn: Vec3): void {
    if (!isPlace(at, LIMIT_MM) || !isPlace(turn, LIMIT_DEG)) return;
    this.#change(id, (item) => ({ ...item, at: [...at], turn: [...turn] }));
  }

  remove(id: string): void {
    const { doc, picked } = this.#state;
    this.#set({ ...this.#withDoc({ ...doc, items: doc.items.filter((item) => item.id !== id) }), picked: picked === id ? null : picked });
  }

  /** The subsystem's newer kept version, in the same place. */
  useNewer(id: string, latest: number): void {
    if (Number.isInteger(latest) && latest >= 1) this.#change(id, (item) => (item.kind === "subsystem" ? { ...item, version: latest } : item));
  }

  pick(id: string | null): void {
    this.#set({ picked: id });
  }

  /** Back to the kept version. */
  undo(): void {
    this.#set({ ...this.#withDoc(this.#state.kept), notice: null });
  }

  /** Drops the change and opens the newest kept version, after another laptop kept one. */
  async getLatest(): Promise<void> {
    try {
      const { version } = await this.#deps.projectVersion(this.#projectId);
      this.#open(version);
    } catch (error) {
      this.#set({ notice: { text: asEngineError(error).message, isProblem: true } });
    }
  }

  /**
   * Sends each new file the server doesn't have yet, then keeps the list on top of the kept version.
   * Nothing is kept unless every file arrived.
   */
  async keep(): Promise<void> {
    const { keptVersion: base, kept, doc, keeping, canKeep } = this.#state;
    if (keeping || base === null || !canKeep || !this.isChanged()) return;
    const { files } = this.#deps;
    this.#set({ keeping: { step: "keeping" }, notice: null });
    // A file in the kept version is on the server: the server checked that when it was kept.
    const onServer = new Set(kept.items.flatMap((item) => (item.kind === "file" ? [item.file] : [])));
    const sent = new Set<string>();
    try {
      for (const item of doc.items) {
        if (item.kind !== "file" || onServer.has(item.file) || sent.has(item.file)) continue;
        sent.add(item.file);
        if (await files.serverHasFile(item.file)) continue;
        const sending = (done: number, total: number) => this.#set({ keeping: { step: "sending", name: item.name, done, total } });
        sending(0, 0);
        await files.uploadFile(item.file, ({ done, total }) => sending(done, total));
      }
      this.#set({ keeping: { step: "keeping" } });
      const answer = await this.#deps.keep(this.#projectId, base, writeRobot(doc));
      if ("n" in answer) {
        this.#set({ keptVersion: answer.n, kept: doc, keeping: null });
      } else {
        const notice = { text: answer.problem, isProblem: true, ...(answer.isConflict && { canGetLatest: true }) };
        this.#set({ keeping: null, notice });
      }
    } catch (error) {
      this.#set({ keeping: null, notice: { text: asEngineError(error).message, isProblem: true } });
    }
  }

  isChanged(): boolean {
    return writeRobot(this.#state.doc) !== writeRobot(this.#state.kept);
  }

  /** Makes a failed item's view again. */
  retry(id: string): void {
    if (this.#state.views[id]?.step !== "failed") return;
    this.#viewOf.delete(id);
    this.#set(this.#withDoc(this.#state.doc));
  }

  // ---- the views ----

  #change(id: string, change: (item: RobotItem) => RobotItem): void {
    const { doc } = this.#state;
    this.#set(this.#withDoc({ ...doc, items: doc.items.map((item) => (item.id === id ? change(item) : item)) }));
  }

  /**
   * The doc, with views only of its items, and each item whose view is missing or of something else put in
   * line. The picked item stays picked while it is there.
   */
  #withDoc(doc: RobotDoc): Pick<RobotState, "doc" | "views" | "picked"> {
    const ids = new Set(doc.items.map(({ id }) => id));
    const views = Object.fromEntries(Object.entries(this.#state.views).filter(([id]) => ids.has(id)));
    for (const id of [...this.#viewOf.keys()]) if (!ids.has(id)) this.#viewOf.delete(id);
    for (const item of doc.items) {
      if (item.kind === "file") this.#laptop.list(item.file);
      const key = keyOf(item);
      if (this.#viewOf.get(item.id) === key) continue;
      this.#viewOf.set(item.id, key);
      delete views[item.id];
      void this.#inLine(() => this.#make(item.id, key, item));
    }
    const { picked } = this.#state;
    return { doc, views, picked: doc.items.some(({ id }) => id === picked) ? picked : null };
  }

  /** Whether this item still wants a view of `key`: it is in the list, as the same thing. */
  #wants(id: string, key: string): boolean {
    return this.#viewOf.get(id) === key;
  }

  async #make(id: string, key: string, item: RobotItem): Promise<void> {
    const { files, projectVersion, now } = this.#deps;
    const show = (view: ItemView) => {
      if (this.#wants(id, key)) this.#set({ views: { ...this.#state.views, [id]: view } });
    };
    if (!this.#wants(id, key)) return;
    // Another item of the same thing is shown already.
    for (const [other, otherKey] of this.#viewOf) {
      const view = this.#state.views[other];
      if (other !== id && otherKey === key && view?.step === "shown") return show(view);
    }
    try {
      if (item.kind === "file") {
        await this.#laptop.settled();
        const state = await files.robotFileState(item.file);
        if (!this.#wants(id, key)) return;
        if (state === "missing") {
          show({ step: "getting", done: 0, total: 0 });
          await files.downloadFile(item.file, ({ done, total }) => show({ step: "getting", done, total }));
          if (!this.#wants(id, key)) return;
        }
        if (state !== "ready") {
          const since = now();
          show({ step: "converting", stage: "read", since });
          await files.convertRobotFile(this.#projectId, item.file, (stage) => show({ step: "converting", stage, since }));
          if (!this.#wants(id, key)) return;
        }
        const { report, glb } = await files.robotFileModel(item.file);
        show({ step: "shown", glb, size: report.total_size, isFile: true, report });
      } else {
        const project = await projectVersion(item.project, item.version);
        if (!this.#wants(id, key)) return;
        show({ step: "making", name: project.name });
        const { report, glb } = await files.placedModel(item.project, item.version, project.version.source);
        show({ step: "shown", glb, size: report.total_size, isFile: false });
      }
    } catch (error) {
      show({ step: "failed", error: asEngineError(error) });
    }
  }

  /** Runs `work` after everything in line before it. */
  #inLine(work: () => Promise<void>): Promise<void> {
    const done = this.#queue.then(work).catch((error) => console.error(error)); // work tells its own failures
    this.#queue = done;
    return done;
  }

  #set(change: Partial<RobotState>): void {
    this.#state = { ...this.#state, ...change };
    for (const listener of [...this.#listeners]) listener();
  }
}
