/**
 * The parts library of one robot project: the search, and the parts on their way into the robot. It lives as long
 * as the robot's editor, so closing the window, or opening another project, stops no part. The screen reads the
 * state with `useSyncExternalStore` and calls the methods.
 */
import { toEngineError } from "../lib/engine";
import {
  type Box,
  type Catalogue,
  type Part,
  type PartAsk,
  type PartFile,
  type PartSearch,
  VENDOR_LABELS,
  type Vendor,
  asked,
  beside,
  isAsked,
  isPart,
  matchesWords,
  partItemName,
  searchText,
} from "../lib/parts";
import { MAX_ITEMS, type Vec3, fileItem } from "../lib/robot";
import { STAGE_WORDS, type Stage } from "../lib/robotFiles";
import { ServerError } from "../lib/serverClient";
import { list } from "../lib/shape";
import { boxOf } from "../view/glb";
import { placement } from "../view/placement";
import { type LaptopFiles, laptopFilesOf } from "./laptopFiles";
import type { ItemView, RobotEditor, RobotDeps } from "./robot";

/** What the list shows. */
export type PartsList =
  | { step: "none" }
  /** For this text and vendor, which may be older than what is typed now. */
  | { step: "found"; text: string; vendor: Vendor | null; parts: Part[]; total: number }
  /** The server is from before the parts library. */
  | { step: "old" }
  /** The server can't be reached, and `why`: only parts that this laptop has. */
  | { step: "offline"; why: string; parts: Part[] }
  | { step: "failed"; message: string };

export type PartStep =
  | { at: "starting" }
  /** For another part, or for the engine. */
  | { at: "waiting" }
  | { at: "asking"; vendor: Vendor }
  | { at: "choosing"; files: PartFile[] }
  | { at: "getting"; done: number; total: number }
  | { at: "converting"; stage: Stage }
  | { at: "failed"; message: string };

/** One part on its way into the robot. It goes once the part is there, or is dismissed. */
export interface PartJob {
  id: string;
  /** The part's name; until the server told it, the number or link that was typed. */
  name: string;
  vendor: Vendor;
  /** What was asked for, and what is known of it by now. */
  ask: PartAsk;
  part: Part | null;
  file: PartFile | null;
  step: PartStep;
  /** When this step began, by this computer's clock. */
  since: number;
}

/** The part that came last, for the words that say where it is. */
export interface PlacedPart {
  id: string;
  name: string;
  at: Vec3;
  /** Beside what was there; else it is the robot's first item. */
  isBeside: boolean;
}

export interface PartsState {
  /** As it is typed. */
  text: string;
  vendor: Vendor | null;
  list: PartsList;
  /** An answer for what is typed now is on its way. */
  isAsking: boolean;
  catalogue: Catalogue[];
  jobs: PartJob[];
  placed: PlacedPart | null;
}

/** The parts whose files this laptop has, newest first: what can be used without the server. */
export interface OwnParts {
  all(): Part[];
  add(part: Part): void;
}

export interface PartsDeps {
  files: RobotDeps["files"];
  searchParts(typed: string, vendor: Vendor | null): Promise<PartSearch>;
  fetchPart(ask: PartAsk): Promise<Part>;
  own: OwnParts;
  /** False while someone types a place in At, which picking another item would take away. */
  canPick(): boolean;
  now(): number;
}

/** After the last key, before the server is asked. */
export const SEARCH_WAIT_MS = 250;

/** A part that goes on sooner doesn't say that it waits. */
const WAITS_MS = 300;

export const ROBOT_FULL = `This robot has ${MAX_ITEMS} items, the most it can have. Remove one first.`;
const NO_FILE = "The server has no STEP file of this part.";

/** What the screen says of a part on its way. */
export function partWords(step: PartStep): string {
  switch (step.at) {
    case "starting":
      return "Adding it to the robot";
    case "waiting":
      return "Waiting for its turn";
    case "asking":
      return `Getting it from ${VENDOR_LABELS[step.vendor]}`;
    case "choosing":
      return `This part has ${step.files.length} files. Which one?`;
    case "getting":
      return `Getting it from the server: ${step.total > 0 ? Math.min(100, Math.floor((step.done * 100) / step.total)) : 0} %`;
    case "converting":
      return STAGE_WORDS[step.stage];
    case "failed":
      return step.message;
  }
}

export class PartsLibrary {
  #state: PartsState = { text: "", vendor: null, list: { step: "none" }, isAsking: false, catalogue: [], jobs: [], placed: null };
  #listeners = new Set<() => void>();
  #projectId: string;
  #editor: RobotEditor;
  #deps: PartsDeps;
  #laptop: LaptopFiles;
  /** Why the server can't be reached, as far as the app knows. */
  #whyOffline: string | null = null;
  #timer: ReturnType<typeof setTimeout> | undefined;
  /** Counts the searches, so that an old answer never overwrites a newer one. */
  #searches = 0;
  /** The vendors are asked for one part at a time: the server asks them slowly, and each part has its own time limit. */
  #asking: Promise<unknown> = Promise.resolve();
  /** The box of a model never changes, and the robot's description is long. */
  #boxes = new WeakMap<ArrayBuffer, ReturnType<typeof boxOf>>();

  constructor(projectId: string, editor: RobotEditor, deps: PartsDeps) {
    this.#projectId = projectId;
    this.#editor = editor;
    this.#deps = deps;
    this.#laptop = laptopFilesOf(deps.files);
  }

  subscribe = (listener: () => void): (() => void) => {
    this.#listeners.add(listener);
    return () => void this.#listeners.delete(listener);
  };

  getState = (): PartsState => this.#state;

  // ---- searching ----

  /** The window opened, or the way to the server came or went: `whyOffline` says why there is none. */
  open(whyOffline: string | null): void {
    this.#whyOffline = whyOffline;
    this.search();
  }

  type(text: string): void {
    this.#set({ text });
    clearTimeout(this.#timer);
    this.#timer = setTimeout(() => this.search(), SEARCH_WAIT_MS);
  }

  choose(vendor: Vendor | null): void {
    this.#set({ vendor });
    this.search();
  }

  /** For what is typed, at once. */
  search(): void {
    clearTimeout(this.#timer);
    const search = ++this.#searches;
    const text = this.#state.text.trim();
    const { vendor } = this.#state;
    if (this.#whyOffline !== null) return this.#set({ isAsking: false, list: this.#onLaptop(this.#whyOffline) });
    // The server fetches from two shops only; the screen says so.
    if (asked(text).kind === "other_link") return this.#set({ isAsking: false, list: { step: "found", text, vendor, parts: [], total: 0 } });
    this.#set({ isAsking: true });
    this.#deps.searchParts(searchText(text), vendor).then(
      ({ results, total, catalogue }) => {
        if (search === this.#searches) this.#set({ isAsking: false, list: { step: "found", text, vendor, parts: results, total }, catalogue });
      },
      (error: unknown) => {
        if (search !== this.#searches) return;
        const status = error instanceof ServerError ? error.status : null;
        const message = messageOf(error);
        const list: PartsList = status === 404 ? { step: "old" } : status === 0 ? this.#onLaptop(message) : { step: "failed", message };
        this.#set({ isAsking: false, list });
      },
    );
  }

  #onLaptop(why: string): PartsList {
    const { text, vendor } = this.#state;
    const parts = this.#deps.own.all().filter((part) => (vendor === null || part.vendor === vendor) && matchesWords(part, text.trim()));
    return { step: "offline", why, parts };
  }

  // ---- adding ----

  /** The part that is on its way already, for this part or for what was typed. */
  jobOf(what: Part | string): PartJob | undefined {
    const by = typeof what === "string" ? asked(what) : null;
    return this.#state.jobs.find(({ part, ask }) => {
      if (typeof what !== "string") return part?.key === what.key || ("text" in ask && isAsked(what, asked(ask.text)));
      if (part && by && isAsked(part, by)) return true;
      const other = "text" in ask ? asked(ask.text) : null;
      return by !== null && "is" in by && other !== null && "is" in other && by.is === other.is;
    });
  }

  /** A part of the list, or a part number or product link as it was typed. Once while it is on its way. */
  add(what: Part | string): void {
    const same = this.jobOf(what);
    if (same) return this.retry(same.id); // if it failed
    let job: Pick<PartJob, "name" | "vendor" | "ask" | "part">;
    if (typeof what === "string") {
      const by = asked(what);
      if (!("vendor" in by)) return; // words can mean many parts
      job = { name: by.text, vendor: by.vendor, ask: { text: by.text }, part: null };
    } else {
      job = { name: what.name, vendor: what.vendor, ask: { key: what.key }, part: what };
    }
    const id = crypto.randomUUID();
    this.#set({ jobs: [...this.#state.jobs, { ...job, id, file: null, step: { at: "starting" }, since: this.#deps.now() }] });
    void this.#run(id);
  }

  /** The one of several files that is meant. */
  pickFile(id: string, file: PartFile): void {
    if (this.#job(id)?.step.at !== "choosing") return;
    this.#change(id, { file });
    this.#step(id, { at: "starting" });
    void this.#run(id);
  }

  /** Goes on where it failed. */
  retry(id: string): void {
    if (this.#job(id)?.step.at !== "failed") return;
    this.#step(id, { at: "starting" });
    void this.#run(id);
  }

  /** Forgets a part that failed, or whose file isn't chosen. */
  dismiss(id: string): void {
    const at = this.#job(id)?.step.at;
    if (at === "failed" || at === "choosing") this.#set({ jobs: this.#state.jobs.filter((job) => job.id !== id) });
  }

  async #run(id: string): Promise<void> {
    try {
      const { ask, part: known, file: chosen } = this.#job(id)!;
      const part = known && known.files.length > 0 ? known : await this.#fetch(id, ask);
      if (part.files.length === 0) throw new ServerError(404, NO_FILE);
      if (!chosen && part.files.length > 1) return this.#step(id, { at: "choosing", files: part.files });
      const file = chosen ?? part.files[0];
      try {
        await this.#laptop.hold(file.file);
        this.#place(part, file, await this.#view(id, file));
      } finally {
        void this.#laptop.letGo(file.file);
      }
      this.#deps.own.add(part);
      this.#set({ jobs: this.#state.jobs.filter((job) => job.id !== id) });
    } catch (error) {
      this.#step(id, { at: "failed", message: messageOf(error) });
    }
  }

  /** The part with its files, which the server gets from the vendor if it is the first to ask for it. */
  async #fetch(id: string, ask: PartAsk): Promise<Part> {
    const goesOn = this.#mayWait(id);
    const answer = this.#asking.then(() => {
      goesOn();
      this.#step(id, { at: "asking", vendor: this.#job(id)!.vendor });
      return this.#deps.fetchPart(ask);
    });
    this.#asking = answer.catch(() => {});
    const part = await answer;
    this.#change(id, { part, name: part.name });
    const { list } = this.#state;
    if (list.step === "found") {
      const isListed = list.parts.some(({ key }) => key === part.key);
      if (isListed) this.#set({ list: { ...list, parts: list.parts.map((shown) => (shown.key === part.key ? part : shown)) } });
      else if (isAsked(part, asked(list.text))) this.#set({ list: { ...list, parts: [part, ...list.parts], total: list.total + 1 } });
    }
    return part;
  }

  /** Says that the part waits, unless it goes on soon. */
  #mayWait(id: string): () => void {
    const timer = setTimeout(() => this.#step(id, { at: "waiting" }), WAITS_MS);
    return () => clearTimeout(timer);
  }

  /** The file's 3D model: at once if the robot shows it or this laptop converted it, else after what the engine does now. */
  async #view(id: string, { file }: PartFile): Promise<ItemView & { step: "shown" }> {
    const { files } = this.#deps;
    const { doc, views } = this.#editor.getState();
    for (const item of doc.items) {
      const view = views[item.id];
      if (item.kind === "file" && item.file === file && view?.step === "shown") return view;
    }
    if ((await files.robotFileState(file)) !== "ready") {
      const goesOn = this.#mayWait(id);
      await this.#editor.whenFree(async () => {
        goesOn();
        const state = await files.robotFileState(file); // again: what was in line may have been the same file
        if (state === "missing") {
          this.#step(id, { at: "getting", done: 0, total: 0 });
          await files.downloadFile(file, ({ done, total }) => this.#step(id, { at: "getting", done, total }));
        }
        if (state === "ready") return;
        this.#step(id, { at: "converting", stage: "read" });
        await files.convertRobotFile(this.#projectId, file, (stage) => this.#step(id, { at: "converting", stage }));
      });
    }
    const { report, glb } = await files.robotFileModel(file);
    return { step: "shown", glb, size: report.total_size, isFile: true, report };
  }

  /** Into the robot, where it is seen, and picked, so that its place can be typed. */
  #place(part: Part, file: PartFile, view: ItemView & { step: "shown" }): void {
    const { doc, views } = this.#editor.getState();
    if (doc.items.length >= MAX_ITEMS) throw new ServerError(400, ROBOT_FULL);
    const there = doc.items.flatMap((item): Box[] => {
      const shown = views[item.id];
      const box = shown?.step === "shown" ? this.#boxOf(shown.glb) : null;
      return box ? [asBox(box.clone().applyMatrix4(placement(item.at, item.turn)))] : [];
    });
    const half = view.size.map((mm) => mm / 2) as Vec3; // for a model that doesn't tell its box: around its origin
    const box = this.#boxOf(view.glb);
    const at = beside(there, box ? asBox(box) : { min: half.map((mm) => -mm) as Vec3, max: half });
    const item = { ...fileItem(file.file, partItemName(part, file)), at };
    this.#editor.addShown(item, view);
    if (this.#deps.canPick()) this.#editor.pick(item.id);
    this.#set({ placed: { id: item.id, name: part.name, at, isBeside: doc.items.length > 0 } });
  }

  #boxOf(glb: ArrayBuffer): ReturnType<typeof boxOf> {
    if (!this.#boxes.has(glb)) this.#boxes.set(glb, boxOf(glb));
    return this.#boxes.get(glb)!;
  }

  // ---- the state ----

  #job(id: string): PartJob | undefined {
    return this.#state.jobs.find((job) => job.id === id);
  }

  #change(id: string, change: Partial<PartJob>): void {
    this.#set({ jobs: this.#state.jobs.map((job) => (job.id === id ? { ...job, ...change } : job)) });
  }

  /** The time runs from the first moment of what is said: a download's percents don't start it again. */
  #step(id: string, step: PartStep): void {
    const before = this.#job(id)?.step.at;
    this.#change(id, { step, ...(before !== step.at && { since: this.#deps.now() }) });
  }

  #set(change: Partial<PartsState>): void {
    this.#state = { ...this.#state, ...change };
    for (const listener of [...this.#listeners]) listener();
  }
}

const asBox = ({ min, max }: { min: { toArray(): number[] }; max: { toArray(): number[] } }): Box => ({
  min: min.toArray() as Vec3,
  max: max.toArray() as Vec3,
});

/** The server's and the engine's sentences are made for the user. */
const messageOf = (error: unknown): string => (error instanceof ServerError ? error.message : toEngineError(error).message);

// ---- for the app ----

const STORED_AS = "ftccad.parts";
const MAX_OWN = 300;

/** In the window's own storage: names, numbers and fingerprints, nothing secret. The files are in the file store. */
export const partsOnThisLaptop: OwnParts = {
  all() {
    try {
      const stored: unknown = JSON.parse(localStorage.getItem(STORED_AS) ?? "[]");
      return list(isPart)(stored) ? stored : [];
    } catch {
      return [];
    }
  },
  add(part) {
    const all = [part, ...this.all().filter(({ key }) => key !== part.key)].slice(0, MAX_OWN);
    try {
      localStorage.setItem(STORED_AS, JSON.stringify(all));
    } catch {
      // Full or switched off: the part is only not offered without the server.
    }
  },
};

const libraries = new WeakMap<RobotEditor, PartsLibrary>();

/** The robot's library, made the first time it is asked for. */
export function partsOf(id: string, editor: RobotEditor, deps: Pick<PartsDeps, "files" | "searchParts" | "fetchPart">): PartsLibrary {
  let library = libraries.get(editor);
  if (!library) {
    const canPick = () => !document.activeElement?.closest(".at");
    library = new PartsLibrary(id, editor, { ...deps, own: partsOnThisLaptop, canPick, now: Date.now });
    libraries.set(editor, library);
  }
  return library;
}
