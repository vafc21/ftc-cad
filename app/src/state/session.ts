/**
 * What the app knows about each project: its design, the chat and the change that is offered.
 *
 * Each project has a session of its own, because a job goes on while the user looks at another
 * project. The server sends the newest job of every project again after each reconnect, so every
 * message here can come twice.
 */
import type { Report } from "../lib/engine";
import { shareRefusalOf } from "../lib/failure";
import type { Effort, JobHelper, JobProposal, JobState, JobStateMessage, JobText, Refusal } from "../lib/protocol";

/** A tool call of the assistant that was answered. */
export interface Step {
  callId: string;
  tool: string;
  isOk: boolean;
  /** How many were taken. */
  pictures: number;
}

/** A second AI that the job's AI started for part of its work. Its text is its own, never the job's. */
export interface Helper {
  number: number;
  /** What it was asked, at most 200 characters. It may have line breaks. */
  task: string;
  state: "working" | "done";
  /** Our tools it called, in order, by their short names. */
  tools: string[];
  /** What it said it found, at most 4,000 characters. */
  text: string;
}

export interface Job {
  id: string;
  /**
   * The app saw it from its start. Otherwise the app was restarted since, and the message, the model,
   * the times and some steps are not known.
   */
  isWhole: boolean;
  /** What the user asked for. */
  message?: string;
  model?: string;
  effort?: Effort;
  steps: Step[];
  /** By number. */
  helpers: Helper[];
  /** In ms, by this computer's clock. */
  startedAt?: number;
  endedAt?: number;
  /** The connection was away, so that the next state may have come about some time before. */
  wasAway: boolean;
  state: JobState;
  text: string;
  reason?: string;
  /** It ended `failed` without starting, at FTC CAD's share. A server that was restarted since only has `reason`. */
  refusal?: Refusal;
  /** Stop was pressed, and the job has not ended yet. */
  isStopping: boolean;
  /** What the user did with the finished job. */
  settled?: "kept" | "undone" | "read";
  /** The number of the version that its change became. */
  keptAs?: number;
  /** The version that was open once its change was undone. */
  undoneTo?: number;
  /** The version that its change was made on. */
  madeOn?: number;
  /** The version that was open when it ended. */
  endedOn?: number;
}

/** A change that waits for Keep or Undo. */
export interface Proposal {
  source: string;
  report: Report;
  baseVersion: number;
  isKeeping: boolean;
  /** Keep was tried and got no answer, so the server may have kept it. */
  isUnsure?: boolean;
  /** It came under an older key of this laptop. The server takes it, but not with its job's id. */
  isOfOldKey?: boolean;
  /** It was undone, so the server forgot its job. Kept the same way as under an older key. */
  isBroughtBack?: boolean;
  /** Keep was refused: another laptop had saved version `n` meanwhile. */
  conflict?: { n: number };
  /** The version that the last Keep was based on, if not `baseVersion`. */
  keptOn?: number;
}

interface Sent {
  message: string;
  model: string;
  effort: Effort;
  /** The connection was away since, so that its job can show up in any state. */
  wasAway: boolean;
}

interface Version {
  n: number;
  source: string;
}

export interface SessionState {
  project: { id: string; name: string };
  /** The kept version that is open. `null` until the project was opened. */
  version: number | null;
  source: string | null;
  /** What the engine measured of the open version, if it ran here. */
  report?: Report;
  /** A newer version, from another laptop. Only the user loads it. */
  newer?: Version;
  /** The server could not be asked for a newer version. */
  isUnchecked: boolean;
  /** Jobs before the newest one, oldest first. */
  earlier: Job[];
  job?: Job;
  proposal?: Proposal;
  /** The text in the message box. */
  draft: string;
  /** The message is on its way: the server has neither started a job nor refused it. */
  isSending: boolean;
  /** The last message that was sent, until its job shows up. */
  sent?: Sent;
  /** A message before it that got no answer. It may have arrived, so that the job is its job. */
  doubtful?: Sent;
  /** Why the last step did not work, for the user. */
  notice?: string;
  /**
   * The server's refusal at FTC CAD's share that `notice` tells of, so that it is said at the time it is
   * read: a time that has passed is not said as still to come. It goes with its notice.
   */
  refusal?: Refusal;
  /** The server could not check FTC CAD's share, and the box holds the message it did not start. */
  canRetry?: boolean;
  /** The change of the job that was undone last, until the next message or another project. */
  undone?: { jobId: string; proposal: Proposal };
}

/** By project id. */
export type Sessions = Readonly<Record<string, SessionState>>;

export type SessionEvent =
  | { type: "message"; message: JobStateMessage | JobText | JobHelper | JobProposal; at: number }
  | { type: "stepped"; projectId: string; jobId: string; step: Step }
  | { type: "measured"; projectId: string; source: string; report: Report }
  /**
   * The newest version was asked for. "opened": to show it. "lookedUp": while another version may be
   * open, so a newer one is only offered.
   */
  | { type: "opened" | "lookedUp"; project: { id: string; name: string }; version: Version }
  | { type: "unchecked"; projectId: string }
  | { type: "gotLatest"; projectId: string }
  | { type: "typed"; projectId: string; text: string }
  | { type: "sent"; projectId: string; model: string; effort: Effort }
  /** The server did not take the message that is on its way, or did not answer it. */
  | { type: "refused" | "unanswered"; notice: string; canRetry?: boolean; refusal?: Refusal }
  /** The same, because another job runs in its project. It may have shown up as the job of this message. */
  | { type: "refusedForJob"; notice: string }
  | { type: "stopping"; projectId: string }
  /** The job had ended before. */
  | { type: "stopRefused" }
  | { type: "disconnected" }
  /** The server does not tell this laptop any more what it told it under its old key. */
  | { type: "newKey" }
  | { type: "keeping"; projectId: string; jobId: string; on: number }
  | { type: "kept"; projectId: string; jobId: string; n: number }
  /** `isUnsure`: the server may have kept it. Without it, an earlier doubt stays. */
  | { type: "notKept"; projectId: string; jobId: string; notice: string; isUnsure?: boolean }
  /** The version after the base was looked at, and it is another one. */
  | { type: "surelyNotKept"; projectId: string; jobId: string }
  /** Keep was refused: version `n` is the newest, saved by another laptop. */
  | { type: "conflict"; projectId: string; jobId: string; n: number }
  /** `andLatest`: and the version that is offered is opened. */
  | { type: "undone"; projectId: string; jobId: string; andLatest?: boolean }
  | { type: "broughtBack"; projectId: string; jobId: string }
  /** Another project was opened. */
  | { type: "left"; projectId: string }
  | { type: "read"; projectId: string };

export const isFinal = (state: JobState) => state === "done" || state === "failed" || state === "stopped";

/** A message is on its way or a job has not ended yet. */
export const isBusy = ({ job, isSending }: SessionState) => isSending || (!!job && !isFinal(job.state));

/** The design on screen: the offered change, or else the open version. */
export const shownSource = ({ proposal, source }: SessionState) => proposal?.source ?? source;

/** The job was not started at FTC CAD's share, and the box holds its message, so that it can be sent as it is. */
export const isStillInBox = ({ job, draft }: SessionState) =>
  job?.state === "failed" &&
  job.message !== undefined &&
  draft === job.message &&
  shareRefusalOf(job.reason, job.refusal) !== null;

/** What the offered change can be compared with: the report of the version that it is based on. */
export const baseReport = ({ proposal, version, report }: SessionState): Report | null =>
  (proposal?.baseVersion === version && report) || null;

/** Kept for a server that did not say which version is newer. */
export const CONFLICT = "This project changed on another laptop. Your change was not saved over it.";

export function reduce(sessions: Sessions, event: SessionEvent): Sessions {
  /** A refusal goes with the notice that tells of it. */
  const withNotice = (session: SessionState, changed: SessionState): SessionState =>
    changed.refusal && changed.notice !== session.notice && event.type !== "refused"
      ? { ...changed, refusal: undefined }
      : changed;
  const change = (projectId: string, next: (session: SessionState) => SessionState): Sessions => {
    const session = sessions[projectId] ?? empty(projectId);
    const changed = withNotice(session, next(session));
    return changed === session ? sessions : { ...sessions, [projectId]: changed };
  };
  const changeAll = (next: (session: SessionState) => SessionState): Sessions =>
    Object.fromEntries(Object.entries(sessions).map(([id, session]) => [id, withNotice(session, next(session))]));

  switch (event.type) {
    case "message": {
      const { message, at } = event;
      if (message.type !== "job.text" && message.type !== "job.helper") {
        return change(message.project_id, (s) => withMessage(s, message, at));
      }
      // It only names its job. The state of a job always comes before its text and its helpers.
      const owner = Object.values(sessions).find(({ job }) => job?.id === message.job_id);
      if (!owner) return sessions;
      return change(owner.project.id, (s) => (message.type === "job.text" ? withText(s, message) : withHelper(s, message)));
    }
    case "stepped":
      return change(event.projectId, (s) => withStep(s, event.jobId, event.step));
    case "measured":
      return change(event.projectId, (s) => (s.source === event.source ? { ...s, report: event.report } : s));
    case "opened":
    case "lookedUp": {
      const { id, name } = event.project;
      const next = event.type === "opened" ? withVersion : withOffer;
      return change(id, (s) => next({ ...s, project: { id, name }, isUnchecked: false }, event.version));
    }
    case "unchecked":
      return change(event.projectId, (s) => ({ ...s, isUnchecked: true }));
    case "gotLatest":
      return change(event.projectId, (s) => (s.newer ? withVersion(s, s.newer) : s));
    case "typed":
      return change(event.projectId, (s) => ({ ...s, draft: event.text, notice: undefined, canRetry: undefined }));
    case "sent":
      return change(event.projectId, (s) => {
        const { model, effort } = event;
        const sent = { message: s.draft, model, effort, wasAway: false };
        return { ...s, isSending: true, sent, doubtful: s.sent, notice: undefined, canRetry: undefined, undone: undefined };
      });
    case "refused":
    case "refusedForJob":
    case "unanswered":
      // While a message is on its way, the refusal is for it. Only when none is, it may say that a job
      // which showed up belongs to a message before.
      const isAnyOnItsWay = Object.values(sessions).some(({ isSending }) => isSending);
      return changeAll((s) => {
        const { notice } = event;
        if (event.type === "refusedForJob" && !isAnyOnItsWay) return withRealMessage(s, notice);
        if (!s.isSending) return s;
        if (event.type === "unanswered") return { ...s, isSending: false, notice };
        const canRetry = event.type === "refused" ? event.canRetry : undefined;
        const refusal = event.type === "refused" ? event.refusal : undefined;
        return { ...s, isSending: false, sent: s.doubtful, doubtful: undefined, notice, canRetry, refusal };
      });
    case "stopping":
      return change(event.projectId, (s) => withJob(s, { isStopping: true }));
    case "stopRefused":
      return changeAll((s) => withJob(s, { isStopping: false }));
    case "disconnected": // the wish to stop may not have arrived
      return changeAll((session) => {
        const s = session.sent ? { ...session, sent: { ...session.sent, wasAway: true } } : session;
        return s.job && !isFinal(s.job.state) ? withJob(s, { isStopping: false, wasAway: true }) : s;
      });
    case "newKey":
      return changeAll(underNewKey);
    // An answer can come late, when another change is open already.
    case "keeping":
    case "notKept":
    case "surelyNotKept":
    case "conflict":
    case "kept":
    case "undone":
      return change(event.projectId, (s) => {
        if (!s.proposal || s.job?.id !== event.jobId) return s;
        if (event.type === "kept") return kept(s, event.n);
        if (event.type === "undone") return undone(s, event.andLatest);
        if (event.type === "keeping") return withProposal(s, { isKeeping: true, keptOn: event.on });
        if (event.type === "conflict") {
          // Whether or not that version is on screen already, see the order after a restart.
          if (event.n <= (s.proposal.keptOn ?? s.proposal.baseVersion)) return withProposal(s, { isKeeping: false }, CONFLICT);
          return withProposal(s, { isKeeping: false, conflict: { n: event.n } });
        }
        if (event.type === "surelyNotKept") return withProposal(s, { isUnsure: false }, s.notice);
        const isUnsure = event.isUnsure || s.proposal.isUnsure;
        return withProposal(s, { isKeeping: false, isUnsure }, event.notice);
      });
    case "broughtBack":
      return change(event.projectId, (s) => {
        if (!s.undone || s.undone.jobId !== event.jobId || s.job?.id !== event.jobId || isBusy(s)) return s;
        const proposal = { ...s.undone.proposal, isBroughtBack: true, isKeeping: false, conflict: undefined };
        return withJob({ ...s, proposal, undone: undefined, notice: undefined }, { settled: undefined, undoneTo: undefined });
      });
    case "left":
      return change(event.projectId, (s) => (s.undone ? { ...s, undone: undefined } : s));
    case "read":
      return change(event.projectId, (s) => withJob(s, { settled: "read" }));
  }
}

const empty = (id: string): SessionState => ({
  project: { id, name: "" },
  version: null,
  source: null,
  isUnchecked: false,
  earlier: [],
  draft: "",
  isSending: false,
});

function underNewKey(session: SessionState): SessionState {
  const { proposal, job } = session;
  if (proposal) return { ...session, proposal: { ...proposal, isOfOldKey: true } };
  if (!job || isFinal(job.state)) return session;
  const reason = "This laptop has a new key, so its running job can't be followed any more.";
  return withJob(session, { state: "failed", reason, isStopping: false, settled: "read" });
}

/** The user decided on its change. A job that was only read can still get its text and its change. */
const isDone = ({ settled }: Job) => settled === "kept" || settled === "undone";

const withJob = (session: SessionState, change: Partial<Job>): SessionState =>
  session.job ? { ...session, job: { ...session.job, ...change } } : session;

const withProposal = (session: SessionState, change: Partial<Proposal>, notice?: string): SessionState =>
  session.proposal ? { ...session, proposal: { ...session.proposal, ...change }, notice } : session;

/** The job that showed up belongs to the message before, which had arrived after all. */
function withRealMessage(session: SessionState, notice: string): SessionState {
  const { job, doubtful, draft } = session;
  if (!doubtful || job?.message === undefined) return session;
  const { message, model, effort } = doubtful;
  const real = withJob(session, { message, model, effort });
  return { ...real, doubtful: undefined, draft: draft.trim() ? draft : job.message, notice };
}

function withStep(session: SessionState, jobId: string, step: Step): SessionState {
  const { job } = session;
  if (job?.id !== jobId || job.steps.some(({ callId }) => callId === step.callId)) return session;
  return withJob(session, { steps: [...job.steps, step] });
}

function withMessage(session: SessionState, message: JobStateMessage | JobProposal, at: number): SessionState {
  if (session.earlier.some(({ id }) => id === message.job_id)) return session;
  if (session.job?.id !== message.job_id) {
    const hasEnded = message.type === "job.state" && isFinal(message.state);
    session = withNewJob(session, message.job_id, hasEnded);
  }
  if (isDone(session.job!)) return session;
  const { state, isWhole, startedAt, endedAt, wasAway } = session.job!;

  if (message.type === "job.state") {
    if (isFinal(state) && !isFinal(message.state)) return session;
    const isEnd = isFinal(message.state);
    const isStart = message.state === "running" && isWhole && !wasAway && startedAt === undefined;
    if (isEnd && !isFinal(state) && message.state === "failed") session = refusedAtTurn(session, message);
    return withJob(session, {
      state: message.state,
      reason: message.reason ?? undefined,
      refusal: message.refusal ?? undefined,
      startedAt: isStart ? at : startedAt,
      endedAt: isEnd && !isFinal(state) && startedAt !== undefined && !wasAway ? at : endedAt,
      ...(isEnd && !isFinal(state) && { endedOn: session.version ?? undefined }),
      wasAway: false,
      ...(isEnd && { isStopping: false }),
    });
  }
  if (session.proposal) return session;
  const { source, report, base_version: baseVersion } = message;
  // Servers before 7f3ded1 sent the end of a job before its change after a reconnect, so that it may
  // already count as read.
  return withJob({ ...session, proposal: { source, report, baseVersion, isKeeping: false } }, { settled: undefined });
}

/**
 * Not started at FTC CAD's share when its turn came: its message goes back into an empty box. A message
 * typed meanwhile stays.
 */
function refusedAtTurn(session: SessionState, { reason, refusal }: JobStateMessage): SessionState {
  const kind = shareRefusalOf(reason, refusal);
  const { message } = session.job!;
  if (!kind || message === undefined) return session;
  const draft = session.draft.trim() ? session.draft : message;
  return { ...session, draft, canRetry: kind === "unknown" && draft === message };
}

function withNewJob(session: SessionState, id: string, hasEnded: boolean): SessionState {
  const { job, sent, doubtful, draft, earlier, isSending } = session;
  // A job that had ended before can't be that of the message that was sent just now.
  const isOlder = hasEnded && isSending && !sent?.wasAway;
  const own = isOlder ? doubtful : sent;
  return {
    ...session,
    earlier: job ? [...earlier, job] : earlier,
    job: { id, isWhole: !!own, wasAway: false, ...own, state: "queued", text: "", steps: [], helpers: [], isStopping: false },
    proposal: undefined,
    undone: undefined,
    ...(isOlder
      ? { doubtful: undefined }
      : { draft: draft === sent?.message ? "" : draft, isSending: false, sent: undefined, notice: undefined, canRetry: undefined }),
  };
}

function withText(session: SessionState, { text, reset }: JobText): SessionState {
  const job = session.job!;
  if (isDone(job)) return session;
  return withJob(session, { text: reset ? text : job.text + text });
}

/** A newer message of the same helper replaces the older one. */
function withHelper(session: SessionState, { number, task, state, tools, text }: JobHelper): SessionState {
  const job = session.job!;
  if (isDone(job)) return session;
  const helper: Helper = { number, task, state, tools, text };
  const others = job.helpers.filter((known) => known.number !== number);
  const helpers = [...others, helper].sort((a, b) => a.number - b.number);
  return withJob(session, { helpers });
}

/** Keep had worked, and only its answer got lost. */
const wasKept = ({ proposal }: SessionState, { n, source }: Version) =>
  !!proposal && n > proposal.baseVersion && source === proposal.source;

/** Opens this version. A slow answer never replaces a newer one. */
function withVersion(session: SessionState, version: Version): SessionState {
  if (wasKept(session, version)) return kept(session, version.n);
  const { n, source } = version;
  if (session.version !== null && n < session.version) return session;
  const newer = session.newer && session.newer.n > n ? session.newer : undefined;
  const report = source === session.source ? session.report : undefined;
  return { ...session, version: n, source, report, newer };
}

/** Offers this version if it is newer than the open one. */
function withOffer(session: SessionState, version: Version): SessionState {
  if (session.version === null || wasKept(session, version)) return withVersion(session, version);
  return version.n > (session.newer?.n ?? session.version) ? { ...session, newer: version } : session;
}

function undone(session: SessionState, andLatest = false): SessionState {
  const { proposal, job } = session;
  const thrown = { ...session, proposal: undefined, notice: undefined, undone: { jobId: job!.id, proposal: proposal! } };
  const open = andLatest && thrown.newer ? withVersion(thrown, thrown.newer) : thrown;
  return withJob(open, { settled: "undone", undoneTo: open.version ?? undefined, madeOn: proposal!.baseVersion });
}

function kept(session: SessionState, n: number): SessionState {
  if (!session.proposal) return session;
  const { source, report } = session.proposal;
  const settled = withJob({ ...session, proposal: undefined, notice: undefined }, { settled: "kept", keptAs: n });
  const open = withVersion(settled, { n, source });
  return open.source === source ? { ...open, report } : open;
}
