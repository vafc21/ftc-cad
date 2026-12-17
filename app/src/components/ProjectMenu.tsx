import { type SubmitEvent, useRef, useState } from "react";

interface Props {
  title: string;
  /** Such as "version 3". */
  version: string | null;
  openId: string | null;
  /** `note`: what waits there, such as "working". */
  projects: { id: string; name: string; note?: string }[];
  /** Whether the server can be reached. */
  canUse: boolean;
  /** Both return what is wrong, in words. */
  onOpen: (id: string) => Promise<string | null>;
  onCreate: (name: string) => Promise<string | null>;
  onRefresh: () => void;
}

/** The name of the open project. It opens a list of all projects, where a new one can be made. */
export function ProjectMenu({ title, version, openId, projects, canUse, onOpen, onCreate, onRefresh }: Props) {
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
    setIsCreating(true);
    const problem = await onCreate(name);
    setIsCreating(false);
    setProblem(problem);
    if (problem !== null) return;
    setName("");
    menu.current?.hidePopover();
  }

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
            {canUse ? "There are no projects yet." : "The list of projects is on the server, which can't be reached."}
          </p>
        )}
        <form onSubmit={create}>
          <label>
            New project
            <input
              value={name}
              onChange={(event) => setName(event.target.value)}
              placeholder="Claw"
              maxLength={100}
              disabled={!canUse}
            />
          </label>
          <button type="submit" disabled={!canUse || isCreating || !name.trim()}>
            Create
          </button>
        </form>
        {problem && (
          <p className="problem" role="alert">
            {problem}
          </p>
        )}
      </div>
    </>
  );
}
