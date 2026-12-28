/**
 * Starting a robot project from CAD files. The robot's screen opens at once with the import's progress, but the
 * project is made on the server only when every file is open: the server can't remove a project, so a file that is
 * cancelled or can't be read would leave an empty one behind.
 */
import { projectNameOf, whyUnreadable } from "../lib/cadFiles";
import { EMPTY_ROBOT, writeRobot } from "../lib/robot";
import type { RobotEditor } from "./robot";
import type { NotMade } from "./workspace";

/**
 * The id of every robot until its project is made. Only this laptop's engine sees it, which keeps a job folder, and on
 * Windows a lock-down profile, for each id it ever saw. Starts can share one: there is one at a time, and the engine
 * empties the folder between requests.
 */
const STARTING = "start";

/** Why nothing can be changed in a project that isn't made yet. */
export const OPENING = "You can change and export the robot once its file is open.";

/** A robot whose files are still being opened. */
export interface Draft {
  id: string;
  name: string;
  editor: RobotEditor;
  /** Whether it is on screen, rather than another project that was opened meanwhile. */
  isShown: boolean;
}

export interface StartState {
  draft: Draft | null;
  /** How a start ended, or why it can't begin. `openId`: a project that is ready but not on screen. */
  said: { text: string; isProblem: boolean; openId?: string } | null;
}

export interface StartDeps {
  editor(id: string): RobotEditor;
  /** `onMade` hears the id before the screen can show the project; `opens` is asked whether it opens. */
  createRobot(name: string, onMade: (id: string) => void, opens: () => boolean): Promise<{ id: string } | NotMade>;
  onMade(id: string, editor: RobotEditor): void;
  /** Why this person can't make a robot project now, or `null`. */
  whyNot(): string | null;
}

export class CadStart {
  #state: StartState = { draft: null, said: null };
  #listeners = new Set<() => void>();
  #deps: StartDeps;

  constructor(deps: StartDeps) {
    this.#deps = deps;
  }

  subscribe = (listener: () => void): (() => void) => {
    this.#listeners.add(listener);
    return () => void this.#listeners.delete(listener);
  };

  getState = (): StartState => this.#state;

  /** Opens the files on a robot's screen, then makes the project, named after the first one. */
  async from(paths: string[]): Promise<void> {
    if (paths.length === 0) return;
    const { draft: other } = this.#state;
    const refused = paths.find((path) => whyUnreadable(path) !== null);
    const why = other
      ? `Wait until "${other.name}" is open.`
      : (this.#deps.whyNot() ?? (refused === undefined ? null : named(paths, refused, whyUnreadable(refused)!)));
    if (why !== null) return this.tell(why);

    const editor = this.#deps.editor(STARTING);
    // A new robot's version 1 is the empty list. Opened here, not when the project is on screen: another project
    // opened meanwhile would leave the editor without a kept version, and Keep would do nothing.
    editor.open({ n: 1, source: writeRobot(EMPTY_ROBOT) });
    const name = projectNameOf(paths[0]);
    this.#set({ draft: { id: STARTING, name, editor, isShown: true }, said: null });
    const end = await editor.importFiles(paths);
    if (end !== "added") {
      const why = editor.getState().notice?.text;
      const text = why && `${paths.length === 1 ? named([], paths[0], why) : why.replace(/ Nothing was added\.$/, "")} No project was made.`;
      return this.#set({ draft: null, said: end === "failed" && text ? { text, isProblem: true } : null });
    }
    const opens = () => this.#state.draft?.isShown ?? false;
    const made = await this.#deps.createRobot(
      name,
      (madeId) => {
        editor.belongTo(madeId);
        this.#deps.onMade(madeId, editor);
      },
      opens,
    );
    if ("problem" in made) {
      const text = made.mayBeMade ? made.problem : `${made.problem} No project was made. The file opens fast when you try again.`;
      return this.#set({ draft: null, said: { text, isProblem: true } });
    }
    this.#set({ draft: null, said: opens() ? null : { text: `"${name}" is ready.`, isProblem: false, openId: made.id } });
  }

  /** Another project is on screen now. The files go on opening. */
  hide(): void {
    this.#show(false);
  }

  show(): void {
    this.#show(true);
  }

  /** A problem in words, where the end of a start is told. */
  tell(text: string): void {
    this.#set({ said: { text, isProblem: true } });
  }

  dismiss(): void {
    this.#set({ said: null });
  }

  #show(isShown: boolean): void {
    const { draft } = this.#state;
    if (draft && draft.isShown !== isShown) this.#set({ draft: { ...draft, isShown } });
  }

  #set(change: Partial<StartState>): void {
    this.#state = { ...this.#state, ...change };
    for (const listener of [...this.#listeners]) listener();
  }
}

/** With the file's name in front, unless it is the only one: then it is known which one is meant. */
const named = (paths: string[], path: string, why: string) =>
  paths.length === 1 ? why : `${path.split(/[\\/]/).pop()}: ${why}`;
