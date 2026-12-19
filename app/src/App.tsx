import { useEffect, useState, useSyncExternalStore } from "react";
import "./App.css";
import { AssistantPanel } from "./components/AssistantPanel";
import { Design, type ExportState, type View } from "./components/Design";
import { getCurrentWindow } from "@tauri-apps/api/window";
import { CHANGE_READY, ProjectMenu } from "./components/ProjectMenu";
import { SettingsDialog } from "./components/SettingsDialog";
import { UpdateLine } from "./components/UpdateLine";
import plate from "./lib/plate.py?raw";
import { Updates, openReleasePage } from "./lib/updates";
import { type SessionState, isBusy, shownSource } from "./state/session";
import { Workspace, openSession } from "./state/workspace";

/** Shown as long as no project is open. */
const EXAMPLE = { id: "local", name: "Example plate", source: plate };

const SERVER = {
  none: "not set up",
  connecting: "connecting",
  on: "on",
  off: "off",
  no_tailscale: "Tailscale is off",
  bad_key: "wrong key",
};

export function App() {
  const [workspace] = useState(() => new Workspace());
  const state = useSyncExternalStore(workspace.subscribe, workspace.getState);
  const [updates] = useState(() => new Updates());
  const { newer } = useSyncExternalStore(updates.subscribe, updates.getState);
  const [isSettingsOpen, setIsSettingsOpen] = useState(false);
  const [exported, setExported] = useState<ExportState | null>(null);
  const [view, setView] = useState<View | null>(null);

  useEffect(() => {
    workspace.start();
    return () => workspace.stop();
  }, [workspace]);

  useEffect(() => {
    updates.start();
    return () => updates.stop();
  }, [updates]);

  const session = openSession(state);
  const source = session && shownSource(session);
  const design = source === null ? EXAMPLE : { ...session!.project, source };
  const title = titleOf(Object.values(state.sessions));
  const isUnsaved = !!session?.proposal && source === session.proposal.source;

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
        <ProjectMenu
          title={design.name}
          version={session && shownVersion(session)}
          openId={state.openId}
          projects={state.projects.map(({ id, name }) => ({ id, name, note: noteOf(state.sessions[id]) }))}
          canUse={state.connection === "on"}
          isSetUp={state.connection !== "none"}
          onOpen={(id) => workspace.open(id)}
          onCreate={(name) => workspace.create(name)}
          onRefresh={() => void workspace.refreshProjects()}
          onCreated={focusMessage}
        />
        {/* Always there, so that screen readers read out the line when it comes. */}
        <p className="quiet" role="status">
          {newer && <UpdateLine version={newer} onDownload={download} />}
        </p>
        <p className="quiet">Server: {SERVER[state.connection]}</p>
        <button type="button" disabled={state.url === undefined} onClick={() => setIsSettingsOpen(true)}>
          Settings
        </button>
      </header>

      {state.isOpening ? (
        <Opening />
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
        onOpenSettings={() => setIsSettingsOpen(true)}
        onProjects={openProjects}
      />

      {isSettingsOpen && (
        <SettingsDialog
          settings={state}
          onSave={(...entered) => workspace.saveServer(...entered)}
          onClose={() => setIsSettingsOpen(false)}
          onCheckUpdates={() => updates.check()}
          onDownload={download}
        />
      )}
    </div>
  );
}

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
        <p className="starting" role="status">
          Opening the last project
        </p>
      </main>
      <footer className="bottom" />
    </>
  );
}
