import { useMemo, useRef, useState } from "react";
import { flushSync } from "react-dom";
import { whatChanged } from "../lib/changes";
import { count, minutes } from "../lib/format";
import type { JobState, Refusal } from "../lib/protocol";
import { type FailureText, NOT_STARTED, STILL_IN_BOX } from "../lib/failure";
import { type Job, type Proposal, type SessionState, baseReport, isFinal, isStillInBox } from "../state/session";
import type { Workspace, WorkspaceState } from "../state/workspace";
import type { View } from "./Design";
import { FailedIcon } from "./FailedIcon";
import { Icon } from "./Icons";
import { Trouble } from "./Trouble";
import { useMinutes } from "./useMinutes";

interface Props {
  session: SessionState;
  connection: WorkspaceState["connection"];
  nextTry: WorkspaceState["nextTry"];
  workspace: Workspace;
  /** How far the 3D view is with the change. */
  seen: View["step"];
  /** The user pressed a button that goes away. */
  onDecided: () => void;
  /** Puts the focus in the message box. */
  onToMessage: () => void;
  /** How a failed job reads. */
  failure: (job: Job) => FailureText;
  /** A refusal at FTC CAD's share in words, at the time it is read. */
  refused: (refusal: Refusal) => string;
  /** The plan that a job runs on, such as "Claude". `null` if it is not known. */
  planOf: (job: Job) => string | null;
  /** Same description as Send when a retry is blocked. */
  retryWhy?: string;
  /** Why this person's position can't keep a change, or `null`. */
  whyNoKeep: string | null;
}

const RUNNING: Partial<Record<JobState, string>> = {
  queued: "Waiting in line behind another job on the server",
  running: "Working",
  waiting_laptop: "Waiting for this laptop",
};

/** What a job that has not ended does now. */
function runningText(job: Job, planOf: Props["planOf"]): string | undefined {
  if (job.isStopping) return "Stopping";
  // The server waits for a reading of the plan before the job may start.
  if (job.state === "checking") return `Checking FTC CAD's share of ${planOf(job) ?? "the plan"}...`;
  // So that a long wait is explained. Helpers are not runs.
  const helpers = job.helpers.filter(({ state }) => state === "working").length;
  if (job.state === "running" && helpers > 0) return `Working · ${count(helpers, "helper")}`;
  return RUNNING[job.state];
}

/** The top of the block: what happens now, and all that the user can do about it. */
const SEEN = {
  drawing: "The 3D view is still drawing it.",
  shown: "You see it in the 3D view.",
  failed: "",
};

export function Strip(props: Props) {
  const { session, connection, nextTry, workspace, seen, onDecided, onToMessage, failure, refused, planOf } =
    props;
  const { retryWhy, whyNoKeep } = props;
  const { isSending, job, proposal, newer, draft, canRetry, refusal } = session;
  // Drawn again each minute, so that a refusal whose time has passed says that its share started again.
  useMinutes(refusal ?? job?.refusal);
  const notice = refusal && session.notice ? `${NOT_STARTED} ${refused(refusal)} ${STILL_IN_BOX}` : session.notice;
  const isOn = connection === "on";
  const trouble = connection === "off" || connection === "no_tailscale" ? connection : null;
  const isRunning = !isSending && !!job && !isFinal(job.state);
  const isReady = !isSending && !isRunning && !!proposal;
  // A newer refusal of the same message says it again, so the older one goes.
  const hasFailed = !isSending && !isRunning && !proposal && job?.state === "failed" && !(notice && failure(job).isShare);
  const isOffered = !proposal && !!newer && !isSending && !isRunning; // the running job is based on this one
  const isUnchecked = isOn && session.isUnchecked;
  const isEmpty = ![trouble, isSending, isRunning, isReady, hasFailed, notice, isOffered, isUnchecked].some(Boolean);
  const state = isSending ? "Sending" : isRunning ? runningText(job, planOf) : null;

  return (
    <div className={isEmpty ? "strip empty" : "strip"} data-ready={isReady || undefined}>
      {trouble && (
        <Trouble
          connection={trouble}
          nextTry={nextTry}
          isRunning={isRunning}
          onTryNow={() => workspace.tryNow()}
          id={TROUBLE_WHY}
        />
      )}
      <div className="line">
        {/* It is always there, so that screen readers notice what changes in it. */}
        <p role="status" id="job-state">
          {state && <><Icon name="clock" /><strong>{state}</strong></>}
          {isReady && <Icon name={seen === "failed" ? "alert" : "layers"} />}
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
              aria-disabled={!isOn || job.isStopping || undefined}
              aria-describedby={trouble ? TROUBLE_WHY : !isOn ? "connection-why" : job.isStopping ? "job-state" : undefined}
              onClick={() => {
                if (!isOn || job.isStopping) return;
                workspace.stopJob();
                onToMessage(); // the button is disabled now
              }}
            >
              <Icon name="stop" size={14} />Stop
            </button>
          </>
        )}
      </div>
      {isReady && <Facts session={session} />}
      {notice && (
        <Failure>
          {notice.startsWith(`${NOT_STARTED} `) ? (
            <>
              <strong>{NOT_STARTED}</strong> {notice.slice(NOT_STARTED.length + 1)}
            </>
          ) : (
            notice
          )}
        </Failure>
      )}
      {isReady && proposal.conflict && (
        <Conflict
          key={proposal.conflict.n}
          proposal={proposal}
          workspace={workspace}
          onDecided={onDecided}
          whyNoKeep={whyNoKeep}
        />
      )}
      {isReady && !proposal.conflict && (
        <div className="decide">
          <button
            type="button"
            className="primary"
            {...greyed(proposal.isKeeping, whyNoKeep)}
            onClick={() => !proposal.isKeeping && whyNoKeep === null && void workspace.keep().then(onDecided)}
          >
            <Icon name="check" />Keep
          </button>
          <button
            type="button"
            {...greyed(proposal.isKeeping)}
            onClick={() => !proposal.isKeeping && void workspace.undo().then(onDecided)}
          >
            <Icon name="undo" />Undo
          </button>
        </div>
      )}
      {isReady && !proposal.conflict && <Why why={whyNoKeep} />}
      {hasFailed && (
        <Failure>
          <strong>{failure(job).lead}</strong> {failure(job).text}
          {isStillInBox(session) && ` ${STILL_IN_BOX}`}
        </Failure>
      )}
      {canRetry && !isSending && !isRunning && (
        <button
          type="button"
          aria-disabled={!!retryWhy || undefined}
          aria-describedby={retryWhy}
          onClick={() => {
            if (retryWhy) return;
            workspace.send();
            onToMessage(); // the button is gone
          }}
        >
          <Icon name="refresh" />Try again
        </button>
      )}
      {hasFailed && job.message !== undefined && !draft && (
        <button
          type="button"
          onClick={() => {
            workspace.type(job.message!);
            onToMessage();
          }}
        >
          <Icon name="undo" />Use this message again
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
function Conflict({
  proposal,
  workspace,
  onDecided,
  whyNoKeep,
}: {
  proposal: Proposal;
  workspace: Workspace;
  onDecided: () => void;
  whyNoKeep: string | null;
}) {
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
              {...greyed(isBusy, whyNoKeep)}
              onClick={() => !isBusy && whyNoKeep === null && then(workspace.keepMine())}
            >
              Keep mine
            </button>
            <button
              type="button"
              {...greyed(isBusy)}
              onClick={() => !isBusy && ask(false)}
            >
              Cancel
            </button>
          </div>
        </>
      ) : (
        <div className="decide wrap">
          <button type="button" className="primary" {...greyed(isBusy)} onClick={() => !isBusy && then(workspace.askAgain())}>
            Ask again on version {n}
          </button>
          <button
            type="button"
            ref={anyway}
            {...greyed(isBusy, whyNoKeep)}
            onClick={() => !isBusy && whyNoKeep === null && ask(true)}
          >
            Keep mine anyway
          </button>
          <button type="button" {...greyed(isBusy)} onClick={() => !isBusy && then(workspace.useTheirs())}>
            Use theirs
          </button>
        </div>
      )}
      <Why why={whyNoKeep} />
    </>
  );
}

const KEEP_WHY = "keep-why";
/** The line that says why the server can't be reached, which Send points to. */
export const TROUBLE_WHY = "trouble-why";

/** Greyed out while busy, or for Keep by the position: it keeps the focus. The position's reason is its
 *  description; while busy the buttons say nothing more, as before. */
const greyed = (busy: boolean, why: string | null = null) =>
  busy || why ? { "aria-disabled": true, "aria-describedby": why ? KEEP_WHY : undefined } : {};

/** The reason, said once below the buttons that it greys out. */
const Why = ({ why }: { why: string | null }) =>
  why === null ? null : (
    <p className="quiet" id={KEEP_WHY}>
      {why}
    </p>
  );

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
