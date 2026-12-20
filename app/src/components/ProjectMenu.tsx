import { type SubmitEvent, useRef, useState } from "react";

/** The note of a project whose change waits for Keep or Undo. */
export const CHANGE_READY = "change ready";

interface Props {
  title: string;
  /** Such as "version 3". */
  version: string | null;
  openId: string | null;
  /** `note`: what waits there, such as "working". */
  projects: { id: string; name: string; note?: string }[];
  /** Whether the server can be reached. */
  canUse: boolean;
  /** Whether the server's address and the key are there. */
  isSetUp: boolean;
  /** Both return what is wrong, in words. */
  onOpen: (id: string) => Promise<string | null>;
  onCreate: (name: string) => Promise<string | null>;
  onRefresh: () => void;
  /** A new project was made and is open. */
  onCreated?: () => void;
  /** Why this person's position can't make a project, or `null`. */
  whyNotCreate?: string | null;
}

/** The name of the open project. It opens a list of all projects, where a new one can be made. */
export function ProjectMenu(props: Props) {
  const { title, version, openId, projects, canUse, isSetUp, onOpen, onCreate, onRefresh, onCreated } = props;
  const why = props.whyNotCreate ?? null;
  /** Greyed out by the position: it keeps the focus, and its reason is its description. */
  const greyed = why === null ? {} : { "aria-disabled": true, "aria-describedby": "new-project-why" };
  const menu = useRef<HTMLDivElement>(null);
  const [name, setName] = useState("");
  const [problem, setProblem] = useState<string | null>(null);
  const [isCreating, setIsCreating] = useState(false);

  async function open(id: string) {
    const problem = await onOpen(id);
    setProblem(problem);
    if (problem === null) menu.current?.hidePopover();
  }

  async function create(event: SubmitEvent<HTMLFormElement>) {
    event.preventDefault();
    if (why !== null) return;
    setIsCreating(true);
    const problem = await onCreate(name);
    setIsCreating(false);
    setProblem(problem);
    if (problem !== null) return;
    setName("");
    menu.current?.hidePopover();
    onCreated?.();
  }

  /** Changes that wait in projects that are not open, which the user would not see. */
  const ready = projects.filter(({ id, note }) => id !== openId && note === CHANGE_READY);

  return (
    <>
      <h1>
        <button type="button" className="project" popoverTarget="projects">
          <span className="name">{title}</span>
          {version !== null && <span className="quiet"> {version}</span>}
          <svg viewBox="0 0 10 6" width="10" height="6" aria-hidden="true">
            <path d="m1 1 4 4 4-4" />
          </svg>
        </button>
      </h1>
      {ready.length > 0 && (
        <button
          type="button"
          className="elsewhere"
          title={ready.map(({ name }) => name).join(", ")}
          onClick={() => (ready.length === 1 ? void open(ready[0].id) : menu.current?.showPopover())}
        >
          <span className="dot" aria-hidden="true" />
          {ready.length === 1 ? "1 change ready" : `${ready.length} changes ready`}
        </button>
      )}
      <div
        className="menu"
        id="projects"
        popover="auto"
        role="dialog"
        aria-label="Projects"
        ref={menu}
        onToggle={(event) => {
          if (event.newState !== "open") return;
          setProblem(null);
          onRefresh();
        }}
      >
        {projects.length > 0 ? (
          <ul>
            {projects.map(({ id, name, note }) => (
              <li key={id}>
                <button type="button" aria-current={id === openId || undefined} onClick={() => void open(id)}>
                  {name}
                  {note && <span className="quiet"> {note}</span>}
                </button>
              </li>
            ))}
          </ul>
        ) : (
          <p className="quiet">
            {!isSetUp
              ? "Set up the server in Settings to see your projects."
              : canUse
                ? "There are no projects yet."
                : "The list of projects is on the server, which can't be reached."}
          </p>
        )}
        <form onSubmit={create}>
          <label>
            New project
            <input
              value={name}
              onChange={(event) => setName(event.target.value)}
              placeholder="Name, for example Intake bracket"
              maxLength={100}
              disabled={!canUse && why === null}
              readOnly={why !== null}
              {...greyed}
            />
          </label>
          <button type="submit" disabled={why === null && (!canUse || isCreating || !name.trim())} {...greyed}>
            Create
          </button>
        </form>
        {why && (
          <p className="quiet" id="new-project-why">
            {why}
          </p>
        )}
        {problem && (
          <p className="problem" role="alert">
            {problem}
          </p>
        )}
      </div>
    </>
  );
}
