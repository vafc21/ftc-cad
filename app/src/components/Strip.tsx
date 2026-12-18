import { useMemo, useRef, useState } from "react";
import { flushSync } from "react-dom";
import { whatChanged } from "../lib/changes";
import { minutes } from "../lib/format";
import type { JobState } from "../lib/protocol";
import type { FailureText } from "../lib/failure";
import { type Job, type Proposal, type SessionState, baseReport, isFinal } from "../state/session";
import type { Workspace, WorkspaceState } from "../state/workspace";
import type { View } from "./Design";
import { FailedIcon } from "./FailedIcon";
import { Trouble } from "./Trouble";
import { useMinutes } from "./useMinutes";

interface Props {
  session: SessionState;
  connection: WorkspaceState["connection"];
  nextTry: WorkspaceState["nextTry"];
  isKeyUnchecked: boolean;
  workspace: Workspace;
  /** How far the 3D view is with the change. */
  seen: View["step"];
  /** The user pressed a button that goes away. */
  onDecided: () => void;
  /** Puts the focus in the message box. */
  onToMessage: () => void;
  /** How a failed job reads. */
  failure: (job: Job) => FailureText;
}

const RUNNING: Partial<Record<JobState, string>> = {
  queued: "Waiting in line behind another job on the server",
  running: "Working",
  waiting_laptop: "Waiting for this laptop",
};

/** The top of the block: what happens now, and all that the user can do about it. */
const SEEN = {
  drawing: "The 3D view is still drawing it.",
  shown: "You see it in the 3D view.",
  failed: "",
};

export function Strip(props: Props) {
  const { session, connection, nextTry, isKeyUnchecked, workspace, seen, onDecided, onToMessage, failure } = props;
  const { isSending, job, proposal, notice, newer, draft } = session;
  const isOn = connection === "on";
  const trouble = connection === "off" || connection === "no_tailscale" ? connection : null;
  const isRunning = !isSending && !!job && !isFinal(job.state);
  const isReady = !isSending && !isRunning && !!proposal;
  const hasFailed = !isSending && !isRunning && !proposal && job?.state === "failed";
  const isOffered = !proposal && !!newer && !isSending && !isRunning; // the running job is based on this one
  const isUnchecked = isOn && session.isUnchecked;
  const isEmpty = ![trouble, isSending, isRunning, isReady, hasFailed, notice, isOffered, isUnchecked].some(Boolean);
  const state = isSending ? "Sending" : isRunning ? (job.isStopping ? "Stopping" : RUNNING[job.state]) : null;

  return (
    <div className={isEmpty ? "strip empty" : "strip"}>
      {trouble && (
        <Trouble
          connection={trouble}
          nextTry={nextTry}
          isRunning={isRunning}
          isKeyUnchecked={isKeyUnchecked}
          onTryNow={() => workspace.tryNow()}
        />
      )}
      <div className="line">
        {/* It is always there, so that screen readers notice what changes in it. */}
        <p role="status">
          {state && <strong>{state}</strong>}
          {isReady && seen !== "failed" && (
            <>
              <strong>Change ready.</strong> {SEEN[seen]} It isn't saved yet.
            </>
          )}
          {isReady && seen === "failed" && (
            <>
              <strong>Change ready,</strong> but the 3D view can't show it. It isn't saved yet.
            </>
          )}
        </p>
        {isRunning && (
          <>
            <Minutes job={job} />
            <button
              type="button"
              disabled={!isOn || job.isStopping}
              onClick={() => {
                workspace.stopJob();
                onToMessage(); // the button is disabled now
              }}
            >
              Stop
            </button>
          </>
        )}
      </div>
      {isReady && <Facts session={session} />}
      {notice && <Failure>{notice}</Failure>}
      {isReady && proposal.conflict && (
        <Conflict key={proposal.conflict.n} proposal={proposal} workspace={workspace} onDecided={onDecided} />
      )}
      {isReady && !proposal.conflict && (
        <div className="decide">
          <button
            type="button"
            className="primary"
            disabled={proposal.isKeeping}
            onClick={() => void workspace.keep().then(onDecided)}
          >
            Keep
          </button>
          <button
            type="button"
            disabled={proposal.isKeeping}
            onClick={() => void workspace.undo().then(onDecided)}
          >
            Undo
          </button>
        </div>
      )}
      {hasFailed && (
        <Failure>
          <strong>{failure(job).lead}</strong> {failure(job).text}
        </Failure>
      )}
      {hasFailed && job.message !== undefined && !draft && (
        <button
          type="button"
          onClick={() => {
            workspace.type(job.message!);
            onToMessage();
          }}
        >
          Use this message again
        </button>
      )}
      {isUnchecked && (
        <p className="quiet" role="status">
          Could not check for a newer version.
        </p>
      )}
      {isOffered && (
        <div className="line">
          <p className="minutes" role="status">
            Version {newer.n} is available.
          </p>
          <button type="button" onClick={() => workspace.getLatest()}>
            Get latest
          </button>
        </div>
      )}
    </div>
  );
}

/** Another laptop saved a version while the job ran on an older one. Each way out is one press. */
function Conflict({ proposal, workspace, onDecided }: { proposal: Proposal; workspace: Workspace; onDecided: () => void }) {
  const [isAsking, setIsAsking] = useState(false);
  const anyway = useRef<HTMLButtonElement>(null);
  const mine = useRef<HTMLButtonElement>(null);
  /** The pressed button goes away. */
  const ask = (is: boolean) => {
    flushSync(() => setIsAsking(is));
    (is ? mine : anyway).current?.focus();
  };
  const { n } = proposal.conflict!;
  const isBusy = proposal.isKeeping;
  const then = (done: Promise<void>) => void done.then(onDecided);
  return (
    <>
      <Failure>
        Another laptop saved version {n} while this ran. This change was made on version {proposal.baseVersion}.
      </Failure>
      {isAsking ? (
        <>
          <p>Version {n} stays saved, but yours becomes the newest and leaves out its changes.</p>
          <div className="decide">
            <button
              type="button"
              className="primary"
              ref={mine}
              disabled={isBusy}
              onClick={() => then(workspace.keepMine())}
            >
              Keep mine
            </button>
            <button
              type="button"
              disabled={isBusy}
              onClick={() => ask(false)}
            >
              Cancel
            </button>
          </div>
        </>
      ) : (
        <div className="decide wrap">
          <button type="button" className="primary" disabled={isBusy} onClick={() => then(workspace.askAgain())}>
            Ask again on version {n}
          </button>
          <button type="button" ref={anyway} disabled={isBusy} onClick={() => ask(true)}>
            Keep mine anyway
          </button>
          <button type="button" disabled={isBusy} onClick={() => then(workspace.useTheirs())}>
            Use theirs
          </button>
        </div>
      )}
    </>
  );
}

function Failure({ children }: { children: React.ReactNode }) {
  return (
    <div className="failure" role="alert">
      <FailedIcon />
      <p>{children}</p>
    </div>
  );
}

/** They are the sign of life of a long job. Outside of the state, or they would be read out each time. */
function Minutes({ job }: { job: Job }) {
  const now = useMinutes(job.startedAt);
  return <span className="minutes quiet">{job.startedAt !== undefined && minutes(now - job.startedAt)}</span>;
}

function Facts({ session }: { session: SessionState }) {
  const before = baseReport(session);
  const after = session.proposal!.report;
  const { intro, lines, more } = useMemo(() => whatChanged(before, after), [before, after]);
  return (
    <>
      {intro && <p>{intro}</p>}
      {lines.length > 0 && (
        <dl className="facts">
          {lines.map(({ what, how }, i) => (
            <FactLine key={i} what={what} how={how} />
          ))}
        </dl>
      )}
      {more > 0 && <p className="quiet">and {more} more</p>}
    </>
  );
}

const FactLine = ({ what, how }: { what: string; how: string }) => (
  <>
    <dt title={what}>{what}</dt>
    <dd>{how}</dd>
  </>
);
