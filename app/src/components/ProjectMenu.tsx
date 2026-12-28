import { type SubmitEvent, useRef, useState } from "react";
import { Icon } from "./Icons";

/** The note of a project whose change waits for Keep or Undo. */
export const CHANGE_READY = "change ready";

/** Beside "Start from a CAD file", also on the first screen. */
export const START_HELP = "A robot project from a STEP, IGES, STL, OBJ, 3MF or other CAD file. You can also drop the file on this window.";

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
  /** Asks for CAD files and starts a robot project from them. Resolves once they are picked, or not. */
  onNewRobot: () => Promise<void>;
  /** Why no robot project can be started now, or `null`: this person's position, or another start. */
  whyNotNewRobot: string | null;
}

/** The name of the open project. It opens a list of all projects, where a new one can be made. */
export function ProjectMenu(props: Props) {
  const { title, version, openId, projects, canUse, isSetUp, onOpen, onCreate, onRefresh, onCreated, onNewRobot, whyNotNewRobot } = props;
  const why = props.whyNotCreate ?? null;
  const menu = useRef<HTMLDivElement>(null);
  const [name, setName] = useState("");
  const [problem, setProblem] = useState<string | null>(null);
  const [isCreating, setIsCreating] = useState(false);
  const [isMakingRobot, setIsMakingRobot] = useState(false);
  const blocked = !canUse || why !== null;
  const listSaid = !isSetUp
    ? "Set up the server in Settings to see your projects."
    : canUse
      ? "There are no projects yet."
      : "The list of projects is on the server, which can't be reached.";
  const reason = why ? "new-project-why" : !canUse ? "projects-offline" : null;
  const cannotCreate = blocked || isCreating || !name.trim();
  const robotReason = whyNotNewRobot ? "new-robot-why" : !canUse ? "projects-offline" : isMakingRobot ? "new-robot-making" : null;
  const cannotMakeRobot = robotReason !== null;

  async function open(id: string) {
    const problem = await onOpen(id);
    setProblem(problem);
    if (problem === null) menu.current?.hidePopover();
  }

  async function create(event: SubmitEvent<HTMLFormElement>) {
    event.preventDefault();
    if (cannotCreate) return;
    setIsCreating(true);
    const problem = await onCreate(name);
    setIsCreating(false);
    setProblem(problem);
    if (problem !== null) return;
    setName("");
    menu.current?.hidePopover();
    onCreated?.();
  }

  async function newRobot() {
    if (cannotMakeRobot) return;
    setIsMakingRobot(true);
    await onNewRobot();
    setIsMakingRobot(false);
    menu.current?.hidePopover();
  }

  /** Changes that wait in projects that are not open, which the user would not see. */
  const ready = projects.filter(({ id, note }) => id !== openId && note === CHANGE_READY);

  return (
    <>
      <h1>
        <button type="button" className="project tool" popoverTarget="projects" title={title}>
          <Icon name="folder" size={17} />
          <span className="name">{title}</span>
          {version !== null && <span className="quiet"> {version}</span>}
          <Icon name="down" size={14} />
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
        {projects.length > 0 && (
          <ul>
            {projects.map(({ id, name, note }) => (
              <li key={id}>
                <button type="button" aria-current={id === openId || undefined} onClick={() => void open(id)}>
                  <Icon name="cube" />
                  <span>{name}</span>
                  {note && <span className="quiet"> {note}</span>}
                  {id === openId && <Icon name="check" />}
                </button>
              </li>
            ))}
          </ul>
        )}
        {/* With projects from before, only a list that can't be refreshed is told about. */}
        {(projects.length === 0 || !canUse) && (
          <p className="quiet" id="projects-offline">
            {listSaid}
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
              readOnly={blocked}
              aria-disabled={blocked || undefined}
              aria-describedby={reason ?? undefined}
            />
          </label>
          <button type="submit" className="primary" aria-disabled={cannotCreate || undefined}
            aria-describedby={(cannotCreate && reason) || undefined}>
            <Icon name="plus" />Create
          </button>
        </form>
        {why && (
          <p className="quiet" id="new-project-why">
            {why}
          </p>
        )}
        <button type="button" className="new-robot" aria-disabled={cannotMakeRobot || undefined}
          aria-describedby={robotReason ?? "new-robot-help"} onClick={() => void newRobot()}>
          <Icon name="import" />Start from a CAD file
        </button>
        {!cannotMakeRobot && (
          <p className="quiet" id="new-robot-help">
            {START_HELP}
          </p>
        )}
        {whyNotNewRobot && (
          <p className="quiet" id="new-robot-why">
            {whyNotNewRobot}
          </p>
        )}
        {/* The file dialog is open. */}
        {isMakingRobot && (
          <p className="quiet" id="new-robot-making">
            Pick a CAD file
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
