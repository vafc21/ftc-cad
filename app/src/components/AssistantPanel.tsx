import { type KeyboardEvent, useRef } from "react";
import { flushSync } from "react-dom";
import type { FailureText } from "../lib/failure";
import { type Job, type SessionState, isFinal } from "../state/session";
import {
  NOT_JOINED,
  REMOVED_HERE,
  ROBOT_NO_AI,
  type Workspace,
  type WorkspaceState,
  openSession,
  shareHint,
  whyNotHere,
  whyNotSend,
} from "../state/workspace";
import { failureOf } from "../lib/failure";
import type { Refusal } from "../lib/protocol";
import { planLabel, refusalText } from "../lib/usage";
import { Chat } from "./Chat";
import { Icon, PlateSketch } from "./Icons";
import type { View } from "./Design";
import { ModelPicker } from "./ModelPicker";
import { START_HELP } from "./ProjectMenu";
import { Strip, TROUBLE_WHY } from "./Strip";
import { Trouble } from "./Trouble";
import { UsageLine } from "./UsageLine";
import { useMinutes } from "./useMinutes";

interface Props {
  state: WorkspaceState;
  workspace: Workspace;
  /** What the 3D view shows. */
  view?: View | null;
  /** Opens the dialog for joining the team with a code. */
  onJoin: () => void;
  /** Opens the list of projects. `isNew`: to make one. */
  onProjects?: (isNew: boolean) => void;
  /** Asks for CAD files and starts a robot project from them. */
  onStart?: () => void;
  /** Why that can't be done now, or `null`. */
  whyNotStart?: string | null;
  /** A robot whose files are still being opened is on screen: there is no project yet. */
  isStarting?: boolean;
}

/** A chat, and one block below it that holds all the user acts on. */
export function AssistantPanel({ state, workspace, view = null, onJoin, onProjects, onStart, whyNotStart = null, isStarting = false }: Props) {
  const session = isStarting ? null : openSession(state);
  const failure = (job: Job) => failureOf(job, state.models, state.usage, Date.now());
  const refused = (refusal: Refusal) => refusalText(refusal, state.models, Date.now());
  const { connection, isOpening, models, model, usage } = state;
  const planOf = (job: Job) => {
    const cli = models.find(({ id }) => id === job.model)?.cli;
    return cli ? planLabel(usage, cli) : null;
  };
  const whyNoProject = whyNotHere(state, "make_project");
  const connectionMessage = connection !== "on" && !(session && isTrouble(connection)) && (
    <Connection state={state} workspace={workspace} onJoin={onJoin} />
  );
  return (
    <>
      <aside className="assistant" aria-labelledby="assistant">
        <h2 id="assistant"><Icon name="assistant" size={19} />Assistant</h2>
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
        {isStarting ? (
          <div className="intro">
            <p>{ROBOT_NO_AI}</p>
          </div>
        ) : !session && !isOpening ? (
          <div className="intro">
            <PlateSketch />
            {connection === "on" ? (
              <>
                <div className="first">
                  <button
                    type="button"
                    className="primary"
                    aria-disabled={whyNoProject !== null || undefined}
                    aria-describedby={whyNoProject === null ? undefined : "first-why"}
                    onClick={() => whyNoProject === null && onProjects?.(true)}
                  >
                    <Icon name="plus" />New project
                  </button>
                  <button type="button" onClick={() => onProjects?.(false)}>
                    <Icon name="folder" />Open project
                  </button>
                </div>
                {whyNoProject && (
                  <p className="quiet" id="first-why">
                    {whyNoProject}
                  </p>
                )}
                <button
                  type="button"
                  aria-disabled={whyNotStart !== null || undefined}
                  aria-describedby="first-start"
                  onClick={() => whyNotStart === null && onStart?.()}
                >
                  <Icon name="import" />Start from a CAD file
                </button>
                <p className="quiet" id="first-start">
                  {whyNotStart ?? START_HELP}
                </p>
              </>
            ) : connectionMessage}
            <p className="quiet">The plate is only an example.</p>
          </div>
        ) : connectionMessage}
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
      </aside>
      {session && (
        <section className="usage-line" aria-labelledby="assistant">
          <UsageLine usage={usage} model={models.find(({ id }) => id === model)} />
        </section>
      )}
    </>
  );
}

/** What the message box says while it is empty. */
const PLACEHOLDER = "Describe a part or a change";

const isTrouble = (connection: WorkspaceState["connection"]) => connection === "off" || connection === "no_tailscale";

/** Why there is no assistant right now. With a project open, the block tells it. */
function Connection({ state, workspace, onJoin }: Pick<Props, "state" | "workspace" | "onJoin">) {
  const { connection, keyProblem, nextTry } = state;
  if (connection === "on") return null;
  if (connection === "off" || connection === "no_tailscale") {
    return (
      <div className="connection trouble-box">
        <Trouble
          connection={connection}
          nextTry={nextTry}
          isRunning={false}
          onTryNow={() => workspace.tryNow()}
        />
      </div>
    );
  }
  // Without a key there is no server to reach: the laptop joins with a code, also after it was removed.
  const text = { none: keyProblem ?? NOT_JOINED, connecting: "Connecting to the server.", bad_key: REMOVED_HERE }[connection];
  return (
    <div className="connection" role="status">
      <p id="connection-why">{text}</p>
      {(connection === "none" || connection === "bad_key") && (
        <button type="button" className="primary" onClick={onJoin}>
          <Icon name="key" />Join with a code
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
  // The position or the AI switch is said before anything is typed, as long as it holds; it is not a
  // wait. A laptop that is not on the team is told that instead.
  const whyNoAi = whyNotHere(state, "use_ai");
  const isRunning = !!job && !isFinal(job.state);
  const hasText = draft.trim() !== "";
  // FTC CAD's share is told before anything is typed, so that nobody types for nothing. It stays
  // while the focus goes to the model button that it points to.
  const isShare = blocked !== null && blocked === shareHint(state, now);
  // Only when somebody wants to send. Without a connection the reason is above the block.
  const hint = (hasText || isShare) && !isSending && isOn && blocked !== whyNoAi ? blocked : null;
  const connectionWhy = isOn ? undefined : isTrouble(state.connection) ? TROUBLE_WHY : "connection-why";
  const describedBy = [connectionWhy, whyNoAi && "ai-why", hint && "send-hint"].filter(Boolean).join(" ") || undefined;
  // Send is greyed out, but keeps the focus, with the reason that the panel already gives.
  const isUnavailable = whyNoAi !== null || blocked !== null || !hasText;
  let sendWhy: string | undefined;
  if (connectionWhy) sendWhy = connectionWhy;
  else if (whyNoAi !== null) sendWhy = "ai-why";
  else if (hint !== null) sendWhy = "send-hint";
  else if (isUnavailable) sendWhy = "send-why";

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
        workspace={workspace}
        seen={view?.id === session.project.id && view.source === proposal?.source ? view.step : "drawing"}
        onDecided={backToMessage}
        onToMessage={toMessage}
        failure={failure}
        refused={refused}
        planOf={planOf}
        retryWhy={blocked === null ? undefined : sendWhy}
        whyNoKeep={whyNotHere(state, "keep")}
      />
      {whyNoAi && (
        <p className="permission" id="ai-why">
          <Icon name="lock" />{whyNoAi}
        </p>
      )}
      <textarea
        ref={message}
        aria-label="Message"
        aria-describedby={describedBy}
        placeholder={PLACEHOLDER}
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
          aria-disabled={isUnavailable || undefined}
          aria-describedby={sendWhy}
          onClick={() => !isUnavailable && workspace.send()}
        >
          Send<Icon name="send" />
        </button>
        {/* Use the placeholder only when the empty draft is the sole reason Send is unavailable. */}
        {sendWhy === "send-why" && (
          <span hidden id="send-why">
            {blocked ?? PLACEHOLDER}
          </span>
        )}
      </div>
    </div>
  );
}
