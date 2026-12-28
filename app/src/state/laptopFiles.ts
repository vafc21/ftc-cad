/**
 * Which files of this laptop's store may be removed. All robots share the store, and one file can be in several of
 * them, so this one place decides it: a file goes only if an import brought it, no robot ever listed it since the app
 * started, and no import or library part is working with it.
 */
import type { Imported } from "../lib/robotFiles";
import type { RobotDeps } from "./robot";

export class LaptopFiles {
  #files: RobotDeps["files"];
  /** Also those that a robot doesn't list any more: Undo, Keep or an export may still need them. */
  #listed = new Set<string>();
  /** Brought by an import, and not removed or listed yet. */
  #brought = new Set<string>();
  /** How many imports and library parts are working with a file. */
  #held = new Map<string, number>();
  /** Copies that aren't done. Which files they are is known only then. */
  #copying = 0;
  #removing: Promise<unknown> = Promise.resolve();

  constructor(files: RobotDeps["files"]) {
    this.#files = files;
  }

  /** A robot has the file in its list. It stays from now on. */
  list(file: string): void {
    this.#listed.add(file);
    this.#brought.delete(file);
  }

  /** Copies a file into the store. It is held, as after `hold`. */
  async copy(work: () => Promise<Imported>): Promise<Imported> {
    this.#copying += 1;
    try {
      await this.#removing;
      const copied = await work();
      if (copied.wasNew && !this.#listed.has(copied.sha256)) this.#brought.add(copied.sha256);
      this.#count(copied.sha256, 1);
      return copied;
    } finally {
      this.#copying -= 1;
      this.#clear();
    }
  }

  /** The file stays until `letGo`. Await it: the same file may just be going. */
  async hold(file: string): Promise<void> {
    this.#count(file, 1);
    await this.#removing;
  }

  /** The file isn't needed any more by who held it. Ends when what nobody needs is removed. */
  async letGo(file: string): Promise<void> {
    this.#count(file, -1);
    this.#clear();
    await this.#removing;
  }

  /** Until no file is on its way out. One that is listed or held by now then stays. */
  async settled(): Promise<void> {
    await this.#removing;
  }

  #count(file: string, by: 1 | -1): void {
    const count = (this.#held.get(file) ?? 0) + by;
    if (count > 0) this.#held.set(file, count);
    else this.#held.delete(file);
  }

  /** Decides for all files at once, with nothing awaited in between. */
  #clear(): void {
    if (this.#copying > 0) return; // it may be the same file, which is then not new
    const unused = [...this.#brought].filter((file) => !this.#held.has(file));
    if (unused.length === 0) return;
    for (const file of unused) this.#brought.delete(file);
    this.#removing = Promise.all([this.#removing, ...unused.map((file) => this.#files.forgetRobotFile(file).catch(() => {}))]);
  }
}

const stores = new WeakMap<RobotDeps["files"], LaptopFiles>();

/** The one for this store: the same for all robots, the start of a project and the parts library. */
export function laptopFilesOf(files: RobotDeps["files"]): LaptopFiles {
  let store = stores.get(files);
  if (!store) stores.set(files, (store = new LaptopFiles(files)));
  return store;
}
