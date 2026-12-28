import { useCallback, useEffect, useRef, useState, useSyncExternalStore } from "react";
import "./App.css";
import { AssistantPanel } from "./components/AssistantPanel";
import { Design, type View } from "./components/Design";
import { Icon, Mark } from "./components/Icons";
import { DropTargets } from "./components/DropTargets";
import { FailedIcon } from "./components/FailedIcon";
import { chooseCadFiles } from "./components/ImportProgress";
import { getCurrentWindow } from "@tauri-apps/api/window";
import { JoinDialog, shownAddress } from "./components/JoinDialog";
import { CHANGE_READY, ProjectMenu } from "./components/ProjectMenu";
import { type RobotExport, RobotDesign } from "./components/RobotDesign";
import { CloseButton } from "./components/RobotItems";
import { SettingsDialog } from "./components/SettingsDialog";
import { TeamScreen } from "./components/TeamScreen";
import { UpdateLine } from "./components/UpdateLine";
import { WelcomeDialog } from "./components/WelcomeDialog";
import type { ExportState } from "./lib/engine";
import plate from "./lib/plate.py?raw";
import * as robotFiles from "./lib/robotFiles";
import { laptopNameFor } from "./lib/team";
import { Updates, openReleasePage } from "./lib/updates";
import { CadStart, OPENING } from "./state/cadStart";
import { partsOf } from "./state/parts";
import { RobotEditor, waitFor } from "./state/robot";
import { type SessionState, isBusy, shownSource } from "./state/session";
import { Workspace, openSession, whyNoServer, whyNotHere, whyNotStart } from "./state/workspace";

/** Shown as long as no project is open. */
const EXAMPLE = { id: "local", name: "Example plate", source: plate };

const SERVER = {
  none: "not set up",
  connecting: "connecting",
  on: "on",
  off: "off",
  no_tailscale: "Tailscale is off",
  bad_key: "laptop removed",
};

export function App() {
  const [workspace] = useState(() => new Workspace());
  const state = useSyncExternalStore(workspace.subscribe, workspace.getState);
  const [updates] = useState(() => new Updates());
  const { newer } = useSyncExternalStore(updates.subscribe, updates.getState);
  /** The dialog that is open. The name at the first start comes before any of them. */
  const [dialog, setDialog] = useState<"settings" | "join" | "team" | null>(null);
  /**
   * Where the join dialog was opened from. Settings and the name at the first start are gone by the time
   * it closes, so the focus would be lost: it goes to the Settings button, or to the project button.
   * From the panel, the dialog gives it back to the panel's button itself.
   */
  const joinFrom = useRef<"settings" | "start" | "panel">("panel");
  const settingsButton = useRef<HTMLButtonElement>(null);
  const openJoin = (from: "settings" | "start" | "panel") => {
    joinFrom.current = from;
    setDialog("join");
  };
  /** Who joined last, for the status line. */
  const [joined, setJoined] = useState<string | null>(null);
  const [exported, setExported] = useState<ExportState | null>(null);
  /** Each robot project's export, by its id: it is still told after another project was open. */
  const [robotExports, setRobotExports] = useState<Record<string, RobotExport | null>>({});
  const robotExported = useCallback(
    (id: string, change: (now: RobotExport | null) => RobotExport | null) =>
      setRobotExports((all) => ({ ...all, [id]: change(all[id] ?? null) })),
    [],
  );
  const [view, setView] = useState<View | null>(null);
  /** One for each robot project, for the app's life: a change that isn't kept survives opening another project. */
  const [robots] = useState(() => new Map<string, RobotEditor>());
  const [start] = useState(
    () =>
      new CadStart({
        editor: (id) => editorOf(id, workspace),
        createRobot: (name, onMade, opens) => workspace.createRobot(name, onMade, opens),
        onMade: (id, editor) => void robots.set(id, editor),
        whyNot: () => whyNotStart(workspace.getState()),
      }),
  );
  const { draft, said } = useSyncExternalStore(start.subscribe, start.getState);
  /** A robot whose files are still being opened, over whatever project is open. */
  const starting = draft?.isShown ? draft : null;

  useEffect(() => {
    workspace.start();
    return () => workspace.stop();
  }, [workspace]);

  useEffect(() => {
    updates.start();
    return () => updates.stop();
  }, [updates]);

  const session = starting ? null : openSession(state);
  const source = session && shownSource(session);
  const design = source === null ? EXAMPLE : { ...session!.project, source };
  const title = titleOf(Object.values(state.sessions));
  const isUnsaved = !!session?.proposal && source === session.proposal.source;
  const loading = state.url === undefined;
  const robotId = session && state.projects.some(({ id, kind }) => id === session.project.id && kind === "robot") ? session.project.id : null;
  const robot = robotId === null ? null : robotOf(robots, robotId, workspace);
  /** What the robot imports now. The rest of its state is only for its own screen. */
  const importing = useSyncExternalStore(robot?.subscribe ?? hearNothing, () => robot?.getState().importing?.name ?? null);
  const getLatest = useCallback(() => workspace.getLatest(), [workspace]);

  // The robot shows the kept version the workspace has, but never over a change that isn't kept: Keep then
  // tells of the newer version, and Undo opens it.
  const keptN = robot ? session!.version : null;
  const keptSource = robot ? session!.source : null;
  useEffect(() => {
    if (!robot || keptN === null || keptSource === null) return;
    const openUnchanged = () => !robot.isChanged() && robot.open({ n: keptN, source: keptSource });
    openUnchanged();
    return robot.subscribe(openUnchanged);
  }, [robot, keptN, keptSource]);

  // Its Cancel, or its whole screen, is gone when the files are open or given up: the focus goes to what is shown.
  const wasStarting = useRef(false);
  useEffect(() => {
    if (wasStarting.current && !starting && document.activeElement === document.body) {
      document.querySelector<HTMLElement>("h1 .project")?.focus();
    }
    wasStarting.current = starting !== null;
  }, [starting]);

  const openProject = (id: string) => {
    if (id === draft?.id) {
      start.show();
      return Promise.resolve(null);
    }
    start.hide();
    return workspace.open(id);
  };
  const whyNoStart = draft ? `Wait until "${draft.name}" is open.` : whyNotStart(state);
  const startFrom = (paths: string[]) => void start.from(paths).catch((error: unknown) => console.error(error));
  const pickAndStart = async () => startFrom((await chooseCadFiles("Start from a CAD file").catch(console.error)) ?? []);

  // For the taskbar, while the user is in another program.
  useEffect(() => {
    document.title = title;
    try {
      getCurrentWindow().setTitle(title).catch(() => {}); // only a sign
    } catch {
      // Outside of the app, as in a browser.
    }
  }, [title]);

  return (
    <div className="app">
      <header className="top">
        <div className="brand"><Mark /><span>FTC CAD</span></div>
        <ProjectMenu
          title={starting?.name ?? design.name}
          version={session && shownVersion(session)}
          openId={starting?.id ?? state.openId}
          projects={[
            ...(draft ? [{ id: draft.id, name: draft.name, note: "opening" }] : []),
            ...state.projects.map(({ id, name }) => ({ id, name, note: noteOf(state.sessions[id]) })),
          ]}
          canUse={state.connection === "on"}
          isSetUp={state.connection !== "none"}
          onOpen={openProject}
          onCreate={(name) => {
            start.hide();
            return workspace.create(name);
          }}
          onRefresh={() => void workspace.refreshProjects()}
          onCreated={focusMessage}
          whyNotCreate={whyNotHere(state, "make_project")}
          onNewRobot={pickAndStart}
          whyNotNewRobot={whyNotHere(state, "make_robot") ?? (draft && whyNoStart)}
        />
        {/* Always there, so that screen readers read out the line when it comes. It gives way first, cut
            with "…": the project's name and Download stay. */}
        <p className="quiet joined" role="status">
          {state.hasKey && joined}
        </p>
        <div className="notices">
          <p className="quiet release" role="status">
            {newer && <UpdateLine version={newer} onDownload={download} />}
          </p>
          <p className="server" data-connection={state.connection}>Server: {SERVER[state.connection]}</p>
        </div>
        {/* Over the 3D view. When it closes, the focus comes back to this button. */}
        <button type="button" className="tool" aria-disabled={loading || undefined}
          aria-describedby={loading ? "opening" : undefined} onClick={() => !loading && setDialog("team")}>
          <Icon name="team" size={18} />Team
        </button>
        <button
          type="button"
          ref={settingsButton}
          className="tool gear"
          title="Settings"
          aria-label="Settings"
          aria-disabled={loading || undefined}
          aria-describedby={loading ? "opening" : undefined}
          onClick={() => !loading && setDialog("settings")}
        >
          <Icon name="settings" size={18} />
        </button>
      </header>

      {starting ? (
        <RobotDesign
          key={starting.id}
          id={starting.id}
          name={starting.name}
          editor={starting.editor}
          projects={state.projects}
          whyNotChange={OPENING}
          hasViewHelp={state.url !== undefined && !state.knowsView}
          onViewTurned={workspace.viewTurned}
        />
      ) : state.isOpening ? (
        <Opening />
      ) : robot ? (
        <RobotDesign
          key={robotId}
          id={robotId!}
          name={session!.project.name}
          editor={robot}
          projects={state.projects}
          whyNotChange={whyNotHere(state, "change_robot")}
          hasViewHelp={state.url !== undefined && !state.knowsView}
          onViewTurned={workspace.viewTurned}
          onGotLatest={getLatest}
          exported={robotExports[robotId!] ?? null}
          onExported={robotExported}
          parts={partsOf(robotId!, robot, { files: robotFiles, searchParts: workspace.searchParts, fetchPart: workspace.fetchPart })}
          whyOffline={whyNoServer(state)}
        />
      ) : (
        <Design
          key={design.id}
          id={design.id}
          name={design.name}
          source={design.source}
          onMeasured={workspace.measured}
          onView={setView}
          exported={exported}
          onExported={setExported}
          hasViewHelp={state.url !== undefined && !state.knowsView}
          isUnsaved={isUnsaved}
          onAskFix={session ? () => void askFix(workspace, isUnsaved) : undefined}
          onViewTurned={workspace.viewTurned}
        />
      )}

      <AssistantPanel
        state={state}
        workspace={workspace}
        view={view}
        onJoin={() => openJoin("panel")}
        onProjects={openProjects}
        onStart={() => void pickAndStart()}
        whyNotStart={whyNoStart}
        isStarting={starting !== null}
      />

      {said && (
        <div className="message start-said" role={said.isProblem ? "alert" : "status"}>
          {said.isProblem ? <FailedIcon /> : <Icon name="check" />}
          <p>{said.text}</p>
          {said.openId !== undefined && (
            <button
              type="button"
              onClick={() => {
                start.dismiss();
                void openProject(said.openId!);
              }}
            >
              Open
            </button>
          )}
          <CloseButton onClick={() => start.dismiss()} />
        </div>
      )}
      <DropTargets
        robot={robot && { name: session!.project.name, why: whyNotHere(state, "change_robot") ?? (importing === null ? null : waitFor(importing)) }}
        whyNotNew={whyNoStart}
        onAdd={(paths) => void robot?.importFiles(paths).catch((error: unknown) => console.error(error))}
        onNew={startFrom}
        onRefused={(why) => start.tell(why)}
      />

      {state.url !== undefined && state.name === null ? (
        <WelcomeDialog
          name={state.me?.name ?? ""}
          onSave={(name) => workspace.saveName(name)}
          // A laptop that has a key from before is already on the team.
          onDone={() => (workspace.getState().hasKey ? setDialog(null) : openJoin("start"))}
        />
      ) : dialog === "join" ? (
        <JoinDialog
          address={shownAddress(state.url)}
          name={state.name}
          laptopName={state.hasKey && state.me ? state.me.laptopName : state.name ? laptopNameFor(state.name) : ""}
          canRename={!state.hasKey}
          onCheck={(address, code) => workspace.checkCode(address, code)}
          onLeaves={(address) => workspace.leavesScreen(address)}
          onJoin={(address, code, laptopName) => workspace.join(address, code, laptopName)}
          onJoined={(said) => {
            setJoined(said);
            setTimeout(() => openProjects(false)); // once the dialog is closed
          }}
          onClose={() => {
            setDialog(null);
            if (joinFrom.current === "settings") settingsButton.current?.focus();
            if (joinFrom.current === "start") document.querySelector<HTMLElement>("h1 .project")?.focus();
          }}
        />
      ) : dialog === "team" ? (
        <TeamScreen state={state} actions={workspace} onClose={() => setDialog(null)} />
      ) : (
        dialog === "settings" && (
          <SettingsDialog
            state={state}
            onSaveName={(name) => workspace.saveName(name)}
            onJoin={() => openJoin("settings")}
            onMyCode={() => workspace.myCode()}
            onCancelMyCode={() => workspace.cancelMyCode()}
            onRemoveMyLaptop={(laptopId) => workspace.removeMyLaptop(laptopId)}
            onRemoveThisLaptop={() => workspace.removeThisLaptop()}
            onClose={() => setDialog(null)}
            onCheckUpdates={() => updates.check()}
            onDownload={download}
          />
        )
      )}
    </div>
  );
}

/** The robot project's editor, made the first time it is opened. */
function robotOf(robots: Map<string, RobotEditor>, id: string, workspace: Workspace): RobotEditor {
  let robot = robots.get(id);
  if (!robot) {
    robot = editorOf(id, workspace);
    robots.set(id, robot);
  }
  return robot;
}

const editorOf = (id: string, workspace: Workspace) =>
  new RobotEditor(id, { files: robotFiles, projectVersion: workspace.projectVersion, keep: workspace.keepRobot, now: Date.now });

/** For `useSyncExternalStore`, while no robot is open. */
const hearNothing = () => () => {};

/** The release page, in the browser. */
function download(version: string): void {
  // If the page can't be opened, nothing appears and the press does nothing.
  openReleasePage(version).catch(() => {});
}

/** What waits in a project that is not on screen. */
function noteOf(session: SessionState | undefined): string | undefined {
  if (session?.proposal) return CHANGE_READY;
  return session && isBusy(session) ? "working" : undefined;
}

/** Says whether a change waits or a job runs in any project. */
function titleOf(sessions: SessionState[]): string {
  const notes = sessions.map(noteOf);
  const note = notes.includes(CHANGE_READY) ? CHANGE_READY : notes.includes("working") ? "working" : null;
  return note ? `FTC CAD · ${note}` : "FTC CAD";
}

/** The list of projects in the top bar. `isNew`: ready to type a name. */
function openProjects(isNew: boolean): void {
  const menu = document.getElementById("projects");
  menu?.showPopover();
  if (isNew) menu?.querySelector("input")?.focus();
}

/**
 * The message is the user's to send, after a look, after what they typed. A change that isn't kept
 * is undone first, or the message could not be sent; "Bring it back" still has it.
 */
async function askFix(workspace: Workspace, isUnsaved: boolean): Promise<void> {
  if (isUnsaved) await workspace.undo();
  const draft = openSession(workspace.getState())?.draft.trimEnd() ?? "";
  workspace.type(draft ? `${draft}\nFix the error in the design` : "Fix the error in the design");
  focusMessage();
}

/** Once it is there: the block appears with the project. */
function focusMessage(): void {
  requestAnimationFrame(() => document.querySelector<HTMLElement>(".dock textarea")?.focus());
}

function shownVersion({ version, proposal }: SessionState): string | null {
  if (proposal) return `version ${proposal.baseVersion}, changed`;
  return version === null ? null : `version ${version}`;
}

function Opening() {
  return (
    <>
      <div className="export" />
      <main className="middle">
        <p className="starting" role="status" id="opening">
          <Mark />
          Opening the last project
        </p>
      </main>
      <footer className="bottom" />
    </>
  );
}
