import { type KeyboardEvent, useRef } from "react";
import { flushSync } from "react-dom";
import { NO_TAILSCALE } from "../lib/serverClient";
import { type SessionState, isFinal } from "../state/session";
import { type Workspace, type WorkspaceState, openSession, whyNotSend } from "../state/workspace";
import { Chat } from "./Chat";
import type { View } from "./Design";
import { ModelPicker } from "./ModelPicker";
import { Strip } from "./Strip";
import { UsageLine } from "./UsageLine";

interface Props {
  state: WorkspaceState;
  workspace: Workspace;
  /** What the 3D view shows. */
  view?: View | null;
  onOpenSettings: () => void;
}

/** A chat, and one block below it that holds all the user acts on. */
export function AssistantPanel({ state, workspace, view = null, onOpenSettings }: Props) {
  const session = openSession(state);
  const { connection, isOpening, models, model, usage } = state;
  return (
    <aside className="assistant" aria-labelledby="assistant">
      <h2 id="assistant">Assistant</h2>
      {session && (
        <Chat
          key={session.project.id}
          session={session}
          onBringBack={() => {
            flushSync(() => workspace.bringBack());
            document.querySelector<HTMLElement>(".dock textarea")?.focus(); // the button is gone
          }}
        />
      )}
      {connection !== "on" && (
        <Connection connection={connection} keyProblem={state.keyProblem} onOpenSettings={onOpenSettings} />
      )}
      {!session && !isOpening && (
        <>
          {connection === "on" && <p>Open a project at the top left, or make a new one there.</p>}
          <p className="quiet">The plate is only an example.</p>
        </>
      )}
      {session && <Dock session={session} state={state} workspace={workspace} view={view} />}
      {session && <UsageLine usage={usage} model={models.find(({ id }) => id === model)} />}
    </aside>
  );
}

/** Why there is no assistant right now. */
function Connection({
  connection,
  keyProblem,
  onOpenSettings,
}: {
  connection: Exclude<WorkspaceState["connection"], "on">;
  keyProblem: string | null;
  onOpenSettings: () => void;
}) {
  const text = {
    none:
      keyProblem ??
      "The assistant runs on your server. Enter the server's address and this laptop's key to use it.",
    connecting: "Connecting to the server.",
    off: "The server can't be reached. The app keeps trying.",
    no_tailscale: NO_TAILSCALE,
    bad_key: "The server doesn't know this laptop's key. Enter a new one in the settings.",
  }[connection];
  return (
    <div className="connection" role="status">
      <p>{text}</p>
      {(connection === "none" || connection === "bad_key") && (
        <button type="button" onClick={onOpenSettings}>
          Open settings
        </button>
      )}
    </div>
  );
}

type DockProps = { session: SessionState; view: View | null } & Pick<Props, "state" | "workspace">;

function Dock({ session, state, workspace, view }: DockProps) {
  const { draft, isSending, job, proposal } = session;
  const dock = useRef<HTMLDivElement>(null);
  const message = useRef<HTMLTextAreaElement>(null);
  const isOn = state.connection === "on";
  const blocked = whyNotSend(state);
  const isRunning = !!job && !isFinal(job.state);
  const hasText = draft.trim() !== "";
  // Only when somebody wants to send. Without a connection the reason is above the block.
  const hint = hasText && !isSending && isOn ? blocked : null;

  function sendWithEnter(event: KeyboardEvent) {
    if (event.key !== "Enter" || event.shiftKey || event.nativeEvent.isComposing) return;
    event.preventDefault();
    workspace.send();
  }

  /** The pressed button is gone, and the focus with it. */
  function backToMessage() {
    if (document.activeElement === document.body) message.current?.focus();
  }

  return (
    <div className="dock" ref={dock}>
      <Strip
        session={session}
        isOn={isOn}
        workspace={workspace}
        seen={view?.id === session.project.id && view.source === proposal?.source ? view.step : "drawing"}
        onDecided={backToMessage}
      />
      <textarea
        ref={message}
        aria-label="Message"
        aria-describedby={hint ? "send-hint" : undefined}
        placeholder="Describe a part or a change"
        value={draft}
        readOnly={isSending}
        onChange={(event) => workspace.type(event.target.value)}
        onKeyDown={sendWithEnter}
      />
      {hint && (
        <p className="hint" id="send-hint">
          {hint}
        </p>
      )}
      {state.effort === "max" && <p className="hint quiet">Best can take hours.</p>}
      <div className="send">
        <ModelPicker
          state={state}
          workspace={workspace}
          running={isRunning ? job : undefined}
          dock={dock}
          message={message}
        />
        <button
          type="button"
          className={proposal ? undefined : "primary"}
          disabled={blocked !== null || !hasText}
          onClick={() => workspace.send()}
        >
          Send
        </button>
      </div>
    </div>
  );
}
