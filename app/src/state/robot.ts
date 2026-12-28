/**
 * One robot project on screen: its kept list, the unkept change, and the 3D view of each item. The screen
 * reads the state with `useSyncExternalStore` and calls the methods.
 *
 * Item work (getting, converting, loading, making a subsystem) and imports run strictly one at a time, as
 * the engine does: a big file can take minutes, and the next item waits rather than slowing it down.
 */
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
  writeRobot,
} from "../lib/robot";
import type { Imported, Stage } from "../lib/robotFiles";
import { type Project, type ProjectInfo, ServerError } from "../lib/serverClient";

export type ItemView =
  | { step: "getting"; done: number; total: number }
  | { step: "converting"; stage: Stage | "copying"; since: number }
  /** `name` is the subsystem project's current name, for "Making {name} v{n}". */
  | { step: "making"; name: string }
  | { step: "shown"; glb: ArrayBuffer; size: Vec3; isFile: boolean }
  | { step: "failed"; error: EngineError };

export interface RobotState {
  keptVersion: number | null;
  kept: RobotDoc;
  doc: RobotDoc;
  picked: string | null;
  /** By item id. An item without one waits for its turn. */
  views: Record<string, ItemView>;
  importing: { name: string; stage: Stage | "copying"; since: number } | null;
  keeping: { step: "sending"; name: string; done: number; total: number } | { step: "keeping" } | null;
  notice: { text: string; isProblem: boolean; canGetLatest?: boolean } | null;
  /** False while the kept version can't be read: Keep would put a list this app knows over one it doesn't. */
  canKeep: boolean;
}

export interface RobotDeps {
  files: typeof import("../lib/robotFiles");
  projectVersion(id: string, n?: number): Promise<Project>;
  keep(projectId: string, base: number, source: string): Promise<{ n: number } | { problem: string; isConflict: boolean }>;
  now(): number;
}

export const INCHES = "This file was in inches, so the app turned it into millimetres.";

/** What a view shows: the same for two items of one file, or of one subsystem version. */
const keyOf = (item: RobotItem) => (item.kind === "file" ? `file ${item.file}` : `subsystem ${item.project} ${item.version}`);

const isPlace = (values: Vec3, limit: number) =>
  values.length === 3 && values.every((n) => Number.isFinite(n) && -limit <= n && n <= limit);

/** "Robot 12-20-26" for "C:\robots\Robot 12-20-26.STEP". */
export const fileStem = (path: string) => (path.split(/[\\/]/).pop() ?? path).replace(/\.(step|stp)$/i, "");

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
  /** The work in line; each piece starts when the one before has ended. */
  #queue: Promise<void> = Promise.resolve();
  /** What each item's view is of (`keyOf`), shown or still being made. */
  #viewOf = new Map<string, string>();
  #import: ImportRun | null = null;

  constructor(projectId: string, deps: RobotDeps) {
    this.#projectId = projectId;
    this.#deps = deps;
  }

  subscribe = (listener: () => void): (() => void) => {
    this.#listeners.add(listener);
    return () => void this.#listeners.delete(listener);
  };

  getState = (): RobotState => this.#state;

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

  /** Copies a STEP file into this laptop's store, converts it and adds it at the origin, unkept. */
  importFile(path: string): Promise<void> {
    if (this.#import && !this.#import.isCancelled) return Promise.resolve(); // one at a time
    const run: ImportRun = { isCancelled: false, stop: new AbortController() };
    this.#import = run;
    const name = fileStem(path);
    const since = this.#deps.now();
    this.#set({ importing: { name, stage: "copying", since }, notice: null });
    return this.#inLine(() => this.#runImport(run, path, name, since));
  }

  async #runImport(run: ImportRun, path: string, name: string, since: number): Promise<void> {
    const { files } = this.#deps;
    let copied: Imported | null = null;
    try {
      if (run.isCancelled) return;
      copied = await files.importRobotFile(path);
      if (run.isCancelled) return;
      const report = await files.convertRobotFile(
        this.#projectId,
        copied.sha256,
        (stage) => {
          if (this.#import === run && !run.isCancelled) this.#set({ importing: { name, stage, since } });
        },
        run.stop.signal,
      );
      if (run.isCancelled) return;
      const item = fileItem(copied.sha256, copied.name);
      copied = null; // it is in the robot now
      const notice = report.units === "in" ? { text: INCHES, isProblem: false } : null;
      this.#set({ notice, ...this.#withDoc({ ...this.#state.doc, items: [...this.#state.doc.items, item] }) });
    } catch (error) {
      const { kind, message } = asEngineError(error);
      if (!run.isCancelled && kind !== "cancelled") this.#set({ notice: { text: message, isProblem: true } });
    } finally {
      // A file that this import brought and that isn't in the robot would only take space.
      if (copied?.wasNew) await files.forgetRobotFile(copied.sha256).catch(() => {});
      if (this.#import === run) {
        this.#import = null;
        this.#set({ importing: null });
      }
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
    this.#set(this.#withDoc({ ...this.#state.doc, items: [...this.#state.doc.items, subsystemItem(project)] }));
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
   * Sends each new STEP file the server doesn't have yet, then keeps the list on top of the kept version.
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
        show({ step: "shown", glb, size: report.total_size, isFile: true });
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
