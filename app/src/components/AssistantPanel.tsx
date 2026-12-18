import { type KeyboardEvent, useRef } from "react";
import { flushSync } from "react-dom";
import type { FailureText } from "../lib/failure";
import { type Job, type SessionState, isFinal } from "../state/session";
import { type Workspace, type WorkspaceState, openSession, shareHint, whyNotSend } from "../state/workspace";
import { failureOf } from "../lib/failure";
import type { Refusal } from "../lib/protocol";
import { planLabel, refusalText } from "../lib/usage";
import { Chat } from "./Chat";
import type { View } from "./Design";
import { ModelPicker } from "./ModelPicker";
import { Strip } from "./Strip";
import { Trouble } from "./Trouble";
import { UsageLine } from "./UsageLine";
import { useMinutes } from "./useMinutes";

interface Props {
  state: WorkspaceState;
  workspace: Workspace;
  /** What the 3D view shows. */
  view?: View | null;
  onOpenSettings: () => void;
  /** Opens the list of projects. `isNew`: to make one. */
  onProjects?: (isNew: boolean) => void;
}

/** A chat, and one block below it that holds all the user acts on. */
export function AssistantPanel({ state, workspace, view = null, onOpenSettings, onProjects }: Props) {
  const session = openSession(state);
  const failure = (job: Job) => failureOf(job, state.models, state.usage, Date.now());
  const refused = (refusal: Refusal) => refusalText(refusal, state.models, Date.now());
  const { connection, isOpening, models, model, usage } = state;
  const planOf = (job: Job) => {
    const cli = models.find(({ id }) => id === job.model)?.cli;
    return cli ? planLabel(usage, cli) : null;
  };
  return (
    <aside className="assistant" aria-labelledby="assistant">
      <h2 id="assistant">Assistant</h2>
      {session && (
        <Chat
          key={session.project.id}
          session={session}
          failure={failure}
          onBringBack={() => {
            flushSync(() => workspace.bringBack());
            document.querySelector<HTMLElement>(".dock textarea")?.focus(); // the button is gone
          }}
        />
      )}
      {connection !== "on" && !(session && isTrouble(connection)) && (
        <Connection state={state} workspace={workspace} onOpenSettings={onOpenSettings} />
      )}
      {!session && !isOpening && (
        <>
          {connection === "on" && (
            <div className="first">
              <button type="button" className="primary" onClick={() => onProjects?.(true)}>
                New project
              </button>
              <button type="button" onClick={() => onProjects?.(false)}>
                Open project
              </button>
            </div>
          )}
          <p className="quiet">The plate is only an example.</p>
        </>
      )}
      {session && (
        <Dock
          session={session}
          state={state}
          workspace={workspace}
          view={view}
          failure={failure}
          refused={refused}
          planOf={planOf}
        />
      )}
      {session && <UsageLine usage={usage} model={models.find(({ id }) => id === model)} />}
    </aside>
  );
}

const isTrouble = (connection: WorkspaceState["connection"]) => connection === "off" || connection === "no_tailscale";

/** Why there is no assistant right now. With a project open, the block tells it. */
function Connection({ state, workspace, onOpenSettings }: Pick<Props, "state" | "workspace" | "onOpenSettings">) {
  const { connection, keyProblem, nextTry } = state;
  if (connection === "on") return null;
  if (connection === "off" || connection === "no_tailscale") {
    return (
      <div className="connection trouble-box">
        <Trouble
          connection={connection}
          nextTry={nextTry}
          isRunning={false}
          isKeyUnchecked={state.isKeyUnchecked}
          onTryNow={() => workspace.tryNow()}
        />
      </div>
    );
  }
  const text = {
    none:
      keyProblem ??
      "The assistant runs on your server. Enter the server's address and this laptop's key to use it.",
    connecting: "Connecting to the server.",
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

type DockProps = {
  session: SessionState;
  view: View | null;
  failure: (job: Job) => FailureText;
  refused: (refusal: Refusal) => string;
  planOf: (job: Job) => string | null;
} & Pick<Props, "state" | "workspace">;

function Dock({ session, state, workspace, view, failure, refused, planOf }: DockProps) {
  const { draft, isSending, job, proposal } = session;
  const dock = useRef<HTMLDivElement>(null);
  const message = useRef<HTMLTextAreaElement>(null);
  const isOn = state.connection === "on";
  // Drawn again each minute, so that the hint and Send follow a window that starts again.
  const now = useMinutes(state.usage);
  const blocked = whyNotSend(state, now);
  const isRunning = !!job && !isFinal(job.state);
  const hasText = draft.trim() !== "";
  // FTC CAD's share is told before anything is typed, so that nobody types for nothing. It stays
  // while the focus goes to the model button that it points to.
  const isShare = blocked !== null && blocked === shareHint(state, now);
  // Only when somebody wants to send. Without a connection the reason is above the block.
  const hint = (hasText || isShare) && !isSending && isOn ? blocked : null;

  function sendWithEnter(event: KeyboardEvent) {
    if (event.key !== "Enter" || event.shiftKey || event.nativeEvent.isComposing) return;
    event.preventDefault();
    workspace.send();
  }

  /** The pressed button is gone, and the focus with it. */
  function backToMessage() {
    if (document.activeElement === document.body) message.current?.focus();
  }

  /** What comes next happens there. */
  function toMessage() {
    message.current?.focus();
  }

  return (
    <div className="dock" ref={dock}>
      <Strip
        session={session}
        connection={state.connection}
        nextTry={state.nextTry}
        isKeyUnchecked={state.isKeyUnchecked}
        workspace={workspace}
        seen={view?.id === session.project.id && view.source === proposal?.source ? view.step : "drawing"}
        onDecided={backToMessage}
        onToMessage={toMessage}
        failure={failure}
        refused={refused}
        planOf={planOf}
        canSend={blocked === null}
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
        onFocus={() => {
          if (isShare) void workspace.refreshUsage(); // the share may have been changed on the Jetson
        }}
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
