/**
 * The messages between the app and the server, as in server/src/ftccad_server/protocol.py. Both are
 * tested with the files in protocol/fixtures. All sizes are millimetres.
 *
 * Texts in them come from an AI or from its design: show them as text.
 */
import type { EngineError, Report } from "./engine";
import { type Check, flag, list, matches, maybe, number, object, oneOf, table, text, whole } from "./shape";
import type { Limit } from "./usage";

export type Effort = "medium" | "high" | "max";
export type View = "iso" | "front" | "top" | "right";
/** checking: the server reads the plan to know whether FTC CAD's share lets the job start. */
export type JobState = "queued" | "checking" | "running" | "waiting_laptop" | "done" | "failed" | "stopped";

export interface Picture {
  view: View;
  png_base64: string;
}

// ---- app to server ----

export interface JobStart {
  type: "job.start";
  project_id: string;
  base_version: number;
  message: string;
  model: string;
  effort: Effort;
}

export interface JobStop {
  type: "job.stop";
  job_id: string;
}

/** The user has dealt with a finished job, so that the server doesn't send it again. */
export interface JobDismiss {
  type: "job.dismiss";
  job_id: string;
}

export type ToolResult = { type: "tool.result"; call_id: string } & (
  | { ok: true; report: Report }
  | { ok: true; pictures: Picture[] }
  | { ok: false; error: EngineError }
);

export type ClientMessage = JobStart | JobStop | JobDismiss | ToolResult;

// ---- server to app ----

/**
 * Why a job may not start, for the app to say in its own words. share_used: FTC CAD has used its share of
 * `window` (for all models when `model` is null); without a window the share is 0. share_unknown: the
 * plan's usage can't be read now.
 */
export interface Refusal {
  kind: "share_used" | "share_unknown";
  /** The plan, such as "claude" or "codex". */
  cli: string;
  /** In percent. */
  share: number;
  window?: Limit["window"] | null;
  model?: string | null;
  /** What FTC CAD used of it, in whole percent. */
  used?: number | null;
  /** UTC. `null`: the window does not start again by time. */
  resets_at?: string | null;
}

export interface JobStateMessage {
  type: "job.state";
  job_id: string;
  project_id: string;
  state: JobState;
  reason?: string | null;
  /** The job ended `failed` without starting, at FTC CAD's share. `reason` says it in words. */
  refusal?: Refusal | null;
}

export interface JobText {
  type: "job.text";
  job_id: string;
  text: string;
  /** This is the whole text so far. */
  reset?: boolean | null;
}

/** A helper the AI started inside a job, as it is now: a newer one with the same number replaces it. */
export interface JobHelper {
  type: "job.helper";
  job_id: string;
  number: number;
  task: string;
  state: "working" | "done";
  /** Our tools it called, in order, by their short names. */
  tools: string[];
  text: string;
}

export interface ToolCall {
  type: "tool.call";
  call_id: string;
  job_id: string;
  project_id: string;
  /** "run_design" or "take_pictures". A newer server may know more. */
  tool: string;
  source: string;
}

export interface JobProposal {
  type: "job.proposal";
  job_id: string;
  project_id: string;
  base_version: number;
  source: string;
  report: Report;
}

export interface ErrorMessage {
  type: "error";
  message: string;
  /** A job was not started at FTC CAD's share. `message` says it in words. */
  refusal?: Refusal | null;
}

/** Who this laptop is for now: sent when the connection opens and whenever it changes. Not shown yet. */
export interface MeMessage {
  type: "me";
  person_id: string;
  name: string;
  /** "none", "builder", "lead" or "mentor". */
  position: string;
  ai: boolean;
  is_owner: boolean;
  laptop_name: string;
}

export type ServerMessage = JobStateMessage | JobText | JobHelper | ToolCall | JobProposal | ErrorMessage | MeMessage;

// ---- checks ----

export const uuid = matches(/^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/);
export const versionNumber: Check<number> = (value): value is number => whole(value) && value >= 1;

const vec3 = ((value: unknown) => list(number)(value) && value.length === 3) as Check<[number, number, number]>;

const report = object<Report>({
  sizes: table(number),
  total_size: vec3,
  parts: list(object<Report["parts"][number]>({ name: text, size: vec3, volume: number, valid: flag })),
  holes: list(
    object<Report["holes"][number]>({ part: text, diameter: number, center: vec3, axis: vec3, depth: number }),
  ),
  poses: list(text),
  connections: whole,
});

const refusal = object<Refusal>({
  kind: oneOf("share_used", "share_unknown"),
  cli: text,
  share: (value): value is number => whole(value) && value >= 0 && value <= 100,
  window: maybe(oneOf("session", "day", "week", "month", "other")),
  model: maybe(text),
  used: maybe((value): value is number => whole(value) && value >= 0),
  resets_at: maybe((value): value is string => text(value) && !Number.isNaN(Date.parse(value))),
});

const picture = object<Picture>({ view: oneOf("iso", "front", "top", "right"), png_base64: text });

type Checks<M extends { type: string }> = { [T in M["type"]]: Check<Extract<M, { type: T }>> };

const SERVER: Checks<ServerMessage> = {
  "job.state": object<JobStateMessage>({
    type: oneOf("job.state"),
    job_id: uuid,
    project_id: uuid,
    state: oneOf("queued", "checking", "running", "waiting_laptop", "done", "failed", "stopped"),
    reason: maybe(text),
    refusal: maybe(refusal),
  }),
  "job.text": object<JobText>({ type: oneOf("job.text"), job_id: uuid, text, reset: maybe(flag) }),
  "job.helper": object<JobHelper>({
    type: oneOf("job.helper"),
    job_id: uuid,
    number: versionNumber,
    task: text,
    state: oneOf("working", "done"),
    tools: list(text),
    text,
  }),
  "tool.call": object<ToolCall>({
    type: oneOf("tool.call"),
    call_id: uuid,
    job_id: uuid,
    project_id: uuid,
    tool: text,
    source: text,
  }),
  "job.proposal": object<JobProposal>({
    type: oneOf("job.proposal"),
    job_id: uuid,
    project_id: uuid,
    base_version: versionNumber,
    source: text,
    report,
  }),
  error: object<ErrorMessage>({ type: oneOf("error"), message: text, refusal: maybe(refusal) }),
  me: object<MeMessage>({
    type: oneOf("me"),
    person_id: uuid,
    name: text,
    position: oneOf("none", "builder", "lead", "mentor"),
    ai: flag,
    is_owner: flag,
    laptop_name: text,
  }),
};

const engineError = object<EngineError>({
  kind: text,
  message: text,
  line: maybe(whole) as Check<EngineError["line"]>,
});

const toolResult = ((value: unknown) => {
  const base = { type: oneOf("tool.result"), call_id: uuid };
  const { ok, report: measured, pictures, error } = value as Record<string, unknown>;
  if (!object(base)(value)) return false;
  if (ok === false) return engineError(error) && measured === undefined && pictures === undefined;
  if (ok !== true || error !== undefined) return false;
  return measured === undefined ? list(picture)(pictures) : report(measured) && pictures === undefined;
}) as Check<ToolResult>;

const CLIENT: Checks<ClientMessage> = {
  "job.start": object<JobStart>({
    type: oneOf("job.start"),
    project_id: uuid,
    base_version: versionNumber,
    message: text,
    model: text,
    effort: oneOf("medium", "high", "max"),
  }),
  "job.stop": object<JobStop>({ type: oneOf("job.stop"), job_id: uuid }),
  "job.dismiss": object<JobDismiss>({ type: oneOf("job.dismiss"), job_id: uuid }),
  "tool.result": toolResult,
};

function parse<M extends { type: string }>(json: string, checks: Checks<M>, fix = (message: unknown) => message): M | null {
  let message: unknown;
  try {
    message = JSON.parse(json);
  } catch {
    return null;
  }
  const type = (message as { type?: unknown } | null)?.type;
  if (typeof type !== "string" || !Object.hasOwn(checks, type)) return null;
  const check: Check<M> = checks[type as M["type"]] as Check<any>;
  message = fix(message);
  return check(message) ? message : null;
}

/**
 * A refusal that does not have its shape is left out, and only it: its message still says it in words,
 * so that a job does not look stuck and a refused message is not taken for one on its way.
 */
function withoutBadRefusal(message: unknown): unknown {
  const { refusal: given, ...rest } = message as Record<string, unknown>;
  if (maybe(refusal)(given)) return message;
  console.warn("A refusal that this app can't read was left out:", given);
  return rest;
}

/** `null` for a type that this app does not know, and for a message that does not have its shape. */
export const parseServerMessage = (json: string): ServerMessage | null => parse(json, SERVER, withoutBadRefusal);

/** For tests, which check with it what the app sends. */
export const parseClientMessage = (json: string): ClientMessage | null => parse(json, CLIENT);
