import type { KeyboardEvent } from "react";
import type { Effort, JobState } from "../lib/protocol";
import { type Job, type SessionState, failureText, isFinal } from "../state/session";
import { type Workspace, type WorkspaceState, openSession, whyNotSend } from "../state/workspace";
import { FailedIcon } from "./FailedIcon";

interface Props {
  state: WorkspaceState;
  workspace: Workspace;
  onOpenSettings: () => void;
}

const SPEEDS: Record<Effort, string> = { medium: "Quick", high: "Normal", max: "Best" };

const STATES: Record<JobState, string> = {
  queued: "Waiting in line",
  running: "Working",
  waiting_laptop: "Waiting for this laptop",
  done: "Done",
  failed: "Failed",
  stopped: "Stopped",
};

export function AssistantPanel({ state, workspace, onOpenSettings }: Props) {
  const session = openSession(state);
  return (
    <aside className="assistant" aria-labelledby="assistant">
      <h2 id="assistant">Assistant</h2>
      {session && <Picks state={state} workspace={workspace} />}
      {session && <Chat session={session} />}
      {state.connection !== "on" && <Connection connection={state.connection} onOpenSettings={onOpenSettings} />}
      {!session && !state.isOpening && (
        <>
          {state.connection === "on" && <p>Open a project at the top left, or make a new one there.</p>}
          <p className="quiet">The plate is only an example.</p>
        </>
      )}
      {session && <Composer session={session} state={state} workspace={workspace} />}
    </aside>
  );
}

/** Why there is no assistant right now. */
function Connection({
  connection,
  onOpenSettings,
}: {
  connection: Exclude<WorkspaceState["connection"], "on">;
  onOpenSettings: () => void;
}) {
  const text = {
    none: "The assistant runs on your server. Enter the server's address and this laptop's key to use it.",
    connecting: "Connecting to the server.",
    off: "The server can't be reached. The app keeps trying.",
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

function Picks({ state, workspace }: Omit<Props, "onOpenSettings">) {
  const { models, model, effort } = state;
  return (
    <div className="picks">
      <label>
        Model
        <select value={model ?? ""} onChange={(event) => workspace.choose({ model: event.target.value })}>
          {/* Never another model in its place: the user picks. */}
          <option value="" disabled hidden>
            Pick a model
          </option>
          {models.map(({ id, label }) => (
            <option key={id} value={id}>
              {label}
            </option>
          ))}
        </select>
      </label>
      <label>
        Speed
        <select value={effort} onChange={(event) => workspace.choose({ effort: event.target.value as Effort })}>
          {Object.entries(SPEEDS).map(([value, label]) => (
            <option key={value} value={value}>
              {label}
            </option>
          ))}
        </select>
      </label>
      {effort === "max" && <p className="quiet">Best can take hours.</p>}
    </div>
  );
}

/** The inner box makes the outer one, which is upside down in App.css, keep its end in sight. */
function Chat({ session: { earlier, job } }: { session: SessionState }) {
  return (
    <div className="chat" role="log" aria-label="Chat" tabIndex={0}>
      <div>
        {earlier.map((job) => (
          <ChatJob key={job.id} job={job} />
        ))}
        {job && <ChatJob key={job.id} job={job} />}
      </div>
    </div>
  );
}

function ChatJob({ job }: { job: Job }) {
  return (
    <section className="job">
      {job.message !== undefined && <p className="mine">{job.message}</p>}
      {job.text && <p className="answer">{job.text}</p>}
      {job.state === "failed" ? (
        <div className="failure">
          <FailedIcon />
          <div>
            <p className="state">Failed</p>
            <p>{failureText(job.reason)}</p>
          </div>
        </div>
      ) : (
        <p className="state">{stateText(job)}</p>
      )}
    </section>
  );
}

function stateText({ state, isStopping, settled, keptAs }: Job): string {
  if (settled === "kept") return `Kept as version ${keptAs}`;
  if (settled === "undone") return "Undone";
  return isStopping ? "Stopping" : STATES[state];
}

function Composer({ session, state, workspace }: { session: SessionState } & Omit<Props, "onOpenSettings">) {
  const { draft, isSending, job, notice, proposal } = session;
  const isOn = state.connection === "on";
  const blocked = whyNotSend(state);
  const isRunning = !!job && !isFinal(job.state);

  function sendWithEnter(event: KeyboardEvent) {
    if (event.key !== "Enter" || event.shiftKey || event.nativeEvent.isComposing) return;
    event.preventDefault();
    workspace.send();
  }

  return (
    <div className="composer">
      {notice && (
        <div className="failure" role="alert">
          <FailedIcon />
          <p>{notice}</p>
        </div>
      )}
      {proposal && (
        <div className="decision">
          <p>You see the change. It isn't saved yet.</p>
          <button
            type="button"
            className="primary"
            disabled={isRunning || proposal.isKeeping}
            onClick={() => void workspace.keep()}
          >
            Keep
          </button>
          <button
            type="button"
            disabled={isRunning || proposal.isKeeping}
            onClick={() => void workspace.undo()}
          >
            Undo
          </button>
        </div>
      )}
      <textarea
        aria-label="Message"
        aria-describedby="send-hint"
        placeholder="Describe a part or a change"
        rows={3}
        value={draft}
        readOnly={isSending}
        onChange={(event) => workspace.type(event.target.value)}
        onKeyDown={sendWithEnter}
      />
      <div className="send">
        <p className="quiet" id="send-hint">
          {isSending ? "Sending" : isOn && blocked}
        </p>
        {isRunning && (
          <button type="button" disabled={!isOn || job.isStopping} onClick={() => workspace.stopJob()}>
            Stop
          </button>
        )}
        <button
          type="button"
          className={proposal ? undefined : "primary"}
          disabled={blocked !== null || !draft.trim()}
          onClick={() => workspace.send()}
        >
          Send
        </button>
      </div>
    </div>
  );
}
