/**
 * What the app knows about each project: its design, the chat and the change that is offered.
 *
 * Each project has a session of its own, because a job goes on while the user looks at another
 * project. The server sends the newest job of every project again after each reconnect, so every
 * message here can come twice.
 */
import type { Report } from "../lib/engine";
import type { JobProposal, JobState, JobStateMessage, JobText } from "../lib/protocol";

export interface Job {
  id: string;
  /** What the user asked for. Unknown if the app was restarted since. */
  message?: string;
  state: JobState;
  text: string;
  reason?: string;
  /** Stop was pressed, and the job has not ended yet. */
  isStopping: boolean;
  /** What the user did with the finished job. */
  settled?: "kept" | "undone" | "read";
  /** The number of the version that its change became. */
  keptAs?: number;
}

/** A change that waits for Keep or Undo. */
export interface Proposal {
  source: string;
  report: Report;
  baseVersion: number;
  isKeeping: boolean;
  /** Keep was tried and got no answer, so the server may have kept it. */
  isUnsure?: boolean;
}

export interface SessionState {
  project: { id: string; name: string };
  /** The newest kept version. `null` until it was looked up. */
  version: number | null;
  source: string | null;
  /** Jobs before the newest one, oldest first. */
  earlier: Job[];
  job?: Job;
  proposal?: Proposal;
  /** The text in the message box. */
  draft: string;
  /** The message is on its way: the server has neither started a job nor refused it. */
  isSending: boolean;
  /** The last message that was sent, until its job shows up. */
  sent?: string;
  /** Why the last step did not work, for the user. */
  notice?: string;
}

/** By project id. */
export type Sessions = Readonly<Record<string, SessionState>>;

export type SessionEvent =
  | { type: "message"; message: JobStateMessage | JobText | JobProposal }
  /** The newest version was looked up. */
  | { type: "opened"; project: { id: string; name: string }; version: { n: number; source: string } }
  | { type: "typed"; projectId: string; text: string }
  | { type: "sent"; projectId: string }
  /** The server did not take the message that is on its way, or did not answer it. */
  | { type: "refused" | "unanswered"; notice: string }
  | { type: "stopping"; projectId: string }
  | { type: "disconnected" }
  | { type: "keeping"; projectId: string }
  | { type: "kept"; projectId: string; n: number }
  | { type: "notKept"; projectId: string; notice: string; isUnsure: boolean }
  | { type: "undone"; projectId: string }
  | { type: "read"; projectId: string };

export const isFinal = (state: JobState) => state === "done" || state === "failed" || state === "stopped";

/** A message is on its way or a job has not ended yet. */
export const isBusy = ({ job, isSending }: SessionState) => isSending || (!!job && !isFinal(job.state));

/** The design on screen: the offered change, or else the newest version. */
export const shownSource = ({ proposal, source }: SessionState) => proposal?.source ?? source;

export function failureText(reason: string | undefined): string {
  const text = reason?.trim() || "The job failed";
  return `${text}${/[.!?…]$/.test(text) ? "" : "."} Pick another model or try again.`;
}

export function reduce(sessions: Sessions, event: SessionEvent): Sessions {
  const change = (projectId: string, next: (session: SessionState) => SessionState): Sessions => {
    const session = sessions[projectId] ?? empty(projectId);
    const changed = next(session);
    return changed === session ? sessions : { ...sessions, [projectId]: changed };
  };
  const changeAll = (next: (session: SessionState) => SessionState): Sessions =>
    Object.fromEntries(Object.entries(sessions).map(([id, session]) => [id, next(session)]));

  switch (event.type) {
    case "message": {
      const { message } = event;
      if (message.type !== "job.text") return change(message.project_id, (s) => withMessage(s, message));
      // It only names its job. The state of a job always comes before its text.
      const owner = Object.values(sessions).find(({ job }) => job?.id === message.job_id);
      return owner ? change(owner.project.id, (s) => withText(s, message)) : sessions;
    }
    case "opened": {
      const { id, name } = event.project;
      return change(id, (s) => withVersion({ ...s, project: { id, name } }, event.version));
    }
    case "typed":
      return change(event.projectId, (s) => ({ ...s, draft: event.text, notice: undefined }));
    case "sent":
      return change(event.projectId, (s) => ({ ...s, isSending: true, sent: s.draft, notice: undefined }));
    case "refused":
    case "unanswered":
      return changeAll((s) => {
        if (!s.isSending) return s;
        return { ...s, isSending: false, sent: event.type === "refused" ? undefined : s.sent, notice: event.notice };
      });
    case "stopping":
      return change(event.projectId, (s) => withJob(s, { isStopping: true }));
    case "disconnected": // the wish to stop may not have arrived
      return changeAll((s) => withJob(s, { isStopping: false }));
    case "keeping":
      return change(event.projectId, (s) => withProposal(s, { isKeeping: true }));
    case "notKept":
      return change(event.projectId, (s) => withProposal(s, { isKeeping: false, isUnsure: event.isUnsure }, event.notice));
    case "kept":
      return change(event.projectId, (s) => kept(s, event.n));
    case "undone":
      return change(event.projectId, (s) =>
        withJob({ ...s, proposal: undefined, notice: undefined }, { settled: "undone" }),
      );
    case "read":
      return change(event.projectId, (s) => withJob(s, { settled: "read" }));
  }
}

const empty = (id: string): SessionState => ({
  project: { id, name: "" },
  version: null,
  source: null,
  earlier: [],
  draft: "",
  isSending: false,
});

/** The user decided on its change. A job that was only read can still get its text and its change. */
const isDone = ({ settled }: Job) => settled === "kept" || settled === "undone";

const withJob = (session: SessionState, change: Partial<Job>): SessionState =>
  session.job ? { ...session, job: { ...session.job, ...change } } : session;

const withProposal = (session: SessionState, change: Partial<Proposal>, notice?: string): SessionState =>
  session.proposal ? { ...session, proposal: { ...session.proposal, ...change }, notice } : session;

function withMessage(session: SessionState, message: JobStateMessage | JobProposal): SessionState {
  if (session.earlier.some(({ id }) => id === message.job_id)) return session;
  if (session.job?.id !== message.job_id) session = withNewJob(session, message.job_id);
  if (isDone(session.job!)) return session;
  const { state } = session.job!;

  if (message.type === "job.state") {
    if (isFinal(state) && !isFinal(message.state)) return session;
    const isEnd = isFinal(message.state);
    return withJob(session, {
      state: message.state,
      reason: message.reason ?? undefined,
      ...(isEnd && { isStopping: false }),
    });
  }
  if (session.proposal) return session;
  const { source, report, base_version: baseVersion } = message;
  // After a reconnect the end of a job comes before its change, so that it may already count as read.
  return withJob({ ...session, proposal: { source, report, baseVersion, isKeeping: false } }, { settled: undefined });
}

function withNewJob(session: SessionState, id: string): SessionState {
  const { job, sent, draft, earlier } = session;
  return {
    ...session,
    earlier: job ? [...earlier, job] : earlier,
    job: { id, message: sent, state: "queued", text: "", isStopping: false },
    proposal: undefined,
    draft: draft === sent ? "" : draft,
    isSending: false,
    sent: undefined,
    notice: undefined,
  };
}

function withText(session: SessionState, { text, reset }: JobText): SessionState {
  const job = session.job!;
  if (isDone(job)) return session;
  return withJob(session, { text: reset ? text : job.text + text });
}

/** A slow answer never replaces a newer version. */
function withVersion(session: SessionState, { n, source }: { n: number; source: string }): SessionState {
  const { proposal, version } = session;
  // Keep had worked, and only its answer got lost.
  if (proposal && n > proposal.baseVersion && source === proposal.source) return kept(session, n);
  return version !== null && n < version ? session : { ...session, version: n, source };
}

function kept(session: SessionState, n: number): SessionState {
  if (!session.proposal) return session;
  const { source } = session.proposal;
  const settled = withJob({ ...session, proposal: undefined, notice: undefined }, { settled: "kept", keptAs: n });
  return withVersion(settled, { n, source });
}
