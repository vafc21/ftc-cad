/**
 * How a failed job reads. A used up plan gets the app's own sentence, in 24-hour time, rather than
 * the AI program's text, which the app writes to its log.
 */
import type { Refusal } from "./protocol";
import type { Model } from "./serverClient";
import { PLANS, type Usage, moment, refusalText } from "./usage";

export interface FailureText {
  /**
   * "Failed:" before a sentence of the app, "Failed." before the server's reason, "Not started:" before
   * a refusal at FTC CAD's share.
   */
  lead: string;
  text: string;
  isLimit: boolean;
  /** It was not started at FTC CAD's share, so its message can be sent again as it is. */
  isShare?: boolean;
}

interface FailedJob {
  reason?: string;
  model?: string;
  /** By this computer's clock. */
  endedAt?: number;
  refusal?: Refusal;
}

/** Before a refusal at FTC CAD's share. */
export const NOT_STARTED = "Not started:";
/** After a refusal at FTC CAD's share, when the box holds the message that was refused. */
export const STILL_IN_BOX = "Your message is still in the box.";

/** How the server's refusals at FTC CAD's share begin, see refusal_text() in jobs.py. */
const SHARE = "FTC CAD ";
const CANT_CHECK = "FTC CAD can't check";

/**
 * Whether the server did not start a job at FTC CAD's share: "used", or "unknown" when it can't read the
 * plan. A server that was restarted since sends only the words.
 */
export function shareRefusalOf(reason: string | null | undefined, refusal?: Refusal | null): "used" | "unknown" | null {
  if (refusal) return refusal.kind === "share_unknown" ? "unknown" : "used";
  const words = reason?.trimStart() ?? "";
  if (!words.startsWith(SHARE)) return null;
  return words.startsWith(CANT_CHECK) ? "unknown" : "used";
}

// As the server's classify() in server/src/ftccad_server/adapters.py.
const TOO_LONG =
  /\b(prompt|input|message|conversation|chat)\b.{0,20}\btoo long\b|\btoo long\b.{0,20}\bmodel\b|context (window|length|limit)|too many tokens/is;
const LIMIT =
  /\b(usage|session|weekly|rate|daily|monthly|message|token|hourly|\d+-hour)\s+limits?\b|\b(hit|reached|exceeded)\b.{0,60}\blimit\b|\blimit reached\b|\bquota\b|too many requests|\b429\b|credit balance|out of credits?|\bcredits?\b.{0,20}\b(low|exhausted|ran out)\b/is;

/**
 * How the server's own reasons begin, from server/src/ftccad_server/jobs.py, and the app's own. Only
 * the AI program's text can tell of a used up plan; these may quote a design that says "limit".
 * Stage 2: the server sends the kind of failure.
 */
const OWN_SENTENCES = [
  "This project already has a job running.",
  "The server is stopping.",
  "The server was restarted.",
  "The assistant lost its earlier chat",
  "The assistant stopped without saying why.",
  "Something went wrong on the server.",
  "Claude Code could not be started",
  "Codex could not be started",
  "The design has an error",
  "The laptop sent an answer that does not fit.",
  "Laptop was offline",
  "This laptop has a new key",
  // A right that the person's position or AI switch lacks, from people.py.
  "The AI is off for you",
  "Builders and up",
  "Mechanical leads and mentors",
  "Only mentors",
  SHARE, // FTC CAD's share, which is not the plan's own limit
];

export const isLimit = (reason: string) =>
  !OWN_SENTENCES.some((own) => reason.trimStart().startsWith(own)) && !TOO_LONG.test(reason) && LIMIT.test(reason);

export function otherFailureText(reason: string | undefined): string {
  const text = reason?.trim() || "The job failed";
  return `${text}${/[.!?…]$/.test(text) ? "" : "."} Pick another model or try again.`;
}

export function failureOf(job: FailedJob, models: Model[], usage: Usage | null, now: number): FailureText {
  const reason = job.reason ?? "";
  if (shareRefusalOf(reason, job.refusal)) {
    const text = job.refusal ? refusalText(job.refusal, models, now) : reason.trim();
    return { lead: NOT_STARTED, text, isLimit: false, isShare: true };
  }
  if (!isLimit(reason)) return { lead: "Failed.", text: otherFailureText(reason), isLimit: false };
  const model = models.find(({ id }) => id === job.model);
  const labelOf = (cli: string) => usage?.plans.find((plan) => plan.cli === cli)?.label ?? PLANS[cli] ?? null;
  const plan = model ? labelOf(model.cli) : null;
  const otherCli = model && models.find(({ cli }) => cli !== model.cli)?.cli;
  const other = otherCli ? labelOf(otherCli) : null;
  const until = (model && usedUpUntil(usage, model, now)) ?? untilFromText(reason, job.endedAt ?? now);
  const pick = other ? `Pick a ${other} model` : "Pick another model";
  const isKnown = until !== null && until > now;
  const the = `the ${plan ? `${plan} ` : ""}plan`;
  if (until !== null && !isKnown) {
    return { lead: "Failed:", text: `${the} was used up until ${moment(until, now)}. Try again.`, isLimit: true };
  }
  const text = [
    `${the} is used up${isKnown ? ` until ${moment(until, now)}` : ""}.`,
    `${pick}, or ${isKnown ? "wait until then" : "try again later"}.`,
  ].join(" ");
  return { lead: "Failed:", text, isLimit: true };
}

/** The latest end of a used up limit of this model's plan that is still to come. */
function usedUpUntil(usage: Usage | null, model: Model, now: number): number | null {
  const plan = usage?.plans.find(({ cli }) => cli === model.cli);
  const ends = (plan?.limits ?? [])
    .filter((limit) => (limit.model === null || limit.model === model.id) && limit.used_percent >= 100)
    .map(({ resets_at }) => (resets_at === null ? NaN : Date.parse(resets_at)))
    .filter((end) => end > now);
  return ends.length > 0 ? Math.max(...ends) : null;
}

/** Such as "resets 3:45pm", "try again at 18:05" or "try again in 2 hours 13 minutes". */
function untilFromText(reason: string, failedAt: number): number | null {
  const later = /\b(?:resets?|try again)\s+in\s+(?:(\d+)\s*(?:hours?|hrs?|h)\b)?\s*(?:(\d+)\s*(?:minutes?|mins?|m)\b)?/i.exec(reason);
  if (later && (later[1] || later[2])) return failedAt + (Number(later[1] ?? 0) * 60 + Number(later[2] ?? 0)) * 60_000;
  const clock = /\b(?:resets?|try again)\s+(?:at\s+)?(\d{1,2})(?::(\d{2}))?\s*(?:([ap])\.?m\b\.?)?/i.exec(reason);
  if (!clock || (!clock[2] && !clock[3])) return null;
  let hours = Number(clock[1]);
  const minutes = Number(clock[2] ?? 0);
  if (clock[3]) hours = (hours % 12) + (clock[3].toLowerCase() === "p" ? 12 : 0);
  if (hours > 23 || minutes > 59) return null;
  // The next such time after the failure. The program said it on the server, which is in this house.
  const then = new Date(failedAt);
  then.setHours(hours, minutes, 0, 0);
  if (then.getTime() <= failedAt) then.setDate(then.getDate() + 1);
  return then.getTime();
}
