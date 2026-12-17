import { useEffect, useState, useSyncExternalStore } from "react";
import "./App.css";
import { AssistantPanel } from "./components/AssistantPanel";
import { Design } from "./components/Design";
import { ProjectMenu } from "./components/ProjectMenu";
import { SettingsDialog } from "./components/SettingsDialog";
import plate from "./lib/plate.py?raw";
import { type SessionState, shownSource } from "./state/session";
import { Workspace, openSession } from "./state/workspace";

/** Shown as long as no project is open. */
const EXAMPLE = { id: "local", name: "Example plate", source: plate };

const SERVER = {
  none: "not set up",
  connecting: "connecting",
  on: "on",
  off: "off",
  no_tailscale: "off",
  bad_key: "wrong key",
};

export function App() {
  const [workspace] = useState(() => new Workspace());
  const state = useSyncExternalStore(workspace.subscribe, workspace.getState);
  const [isSettingsOpen, setIsSettingsOpen] = useState(false);

  useEffect(() => {
    workspace.start();
    return () => workspace.stop();
  }, [workspace]);

  const session = openSession(state);
  const source = session && shownSource(session);
  const design = source === null ? EXAMPLE : { ...session!.project, source };

  return (
    <div className="app">
      <header className="top">
        <ProjectMenu
          title={design.name}
          version={session && shownVersion(session)}
          openId={state.openId}
          projects={state.projects}
          canUse={state.connection === "on"}
          onOpen={(id) => workspace.open(id)}
          onCreate={(name) => workspace.create(name)}
          onRefresh={() => void workspace.refreshProjects()}
        />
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
        />
      )}

      <AssistantPanel state={state} workspace={workspace} onOpenSettings={() => setIsSettingsOpen(true)} />

      {isSettingsOpen && (
        <SettingsDialog
          settings={state}
          onSave={(address, key) => workspace.saveServer(address, key)}
          onClose={() => setIsSettingsOpen(false)}
        />
      )}
    </div>
  );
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
