/** Says in words how much is left for FTC CAD of the plans that the models run on. */
import type { Refusal } from "./protocol";
import type { Model } from "./serverClient";

export interface Limit {
  window: "session" | "day" | "week" | "month" | "other";
  /** `null`: for all models of the plan. */
  model: string | null;
  used_percent: number;
  resets_at: string | null;
  /** FTC CAD's own use of it, in whole percent. An older server leaves it out: 0. */
  ftccad_used?: number | null;
}

export interface Plan {
  cli: string;
  label: string;
  /** By the server's clock, which can differ from this computer's. */
  checked_at: string | null;
  /** Seconds since then, when the server answered. `null` if it never could read the limits. */
  age_s: number | null;
  limits: Limit[];
  /** FTC CAD may use this percent of each limit. An older server leaves it out: 100, the plan's own. */
  share?: number | null;
}

export interface Usage {
  plans: Plan[];
  /** When the answer came, by this computer's clock. */
  receivedAt: number;
}

export interface UsageText {
  label: string;
  /** In percent. `null` if it is not known. */
  left: number | null;
  /** Such as "62% left". */
  amount: string | null;
  /** What follows, such as "this week · 4 min ago". */
  rest: string;
  isLow: boolean;
  isOld: boolean;
}

const LOW_PERCENT = 10;
const OLD_S = 60 * 60;
const UNKNOWN = "usage not known";
/** For a server that can't tell. */
export const PLANS: Record<string, string> = { claude: "Claude", codex: "GPT" };
/**
 * The words for a window, the same as the server's (server/src/ftccad_server/words.py). Both sides test
 * them against protocol/fixtures/words/share.json.
 */
const NAMED: Partial<Record<Limit["window"], string>> = { day: "today", week: "this week", month: "this month" };
/** A window the plan gives no name. */
const OTHER = "one of its limits";
const isLong = ({ window }: Limit) => window === "week" || window === "month";

/**
 * For a sentence, such as "this week" or "in the 5 hours until 15:10". `end`: the window's end, as
 * `moment` writes it. Only the 5 hours name it: the others say "Starts again" where they need it.
 */
export function windowWords(window: Limit["window"], end: string | null): string {
  if (window === "session") return `in the 5 hours${end ? ` until ${end}` : ""}`;
  return NAMED[window] ?? `in ${OTHER}`;
}

/** Such as "FTC CAD has used its 50% of Claude in the 5 hours until 15:10." */
export const usedUpWords = (share: number, name: string, window: Limit["window"], end: string | null) =>
  `FTC CAD has used its ${share}% of ${name} ${windowWords(window, end)}.`;

/** Such as "this week" or "until 18:05", for a label like "Claude, this week". */
function windowName(limit: Limit, now: number): string {
  if (!isLong(limit) && limit.resets_at !== null) return `until ${moment(Date.parse(limit.resets_at), now)}`;
  return limit.window === "session" ? "5 hours" : (NAMED[limit.window] ?? OTHER);
}

/** Such as "this week", "until 18:05" or "in the 5 hours", to follow "Your plan has 6% left". */
function windowAfterLeft(limit: Limit, now: number): string {
  if (!isLong(limit) && limit.resets_at !== null) return windowName(limit, now);
  return windowWords(limit.window, null);
}

const withWindow = (label: string, limit: Limit, now: number) =>
  [label, windowName(limit, now)].filter(Boolean).join(", ");

const weekday = new Intl.DateTimeFormat("en", { weekday: "short" });
const date = new Intl.DateTimeFormat("en-GB", { day: "numeric", month: "short" });

/** In this computer's time zone: "15:10", "Mon 9:00", "Mon 28 Dec 9:00" or "1 Jan". */
export function moment(time: number, now: number): string {
  const then = new Date(time);
  const today = new Date(now);
  const clock = `${then.getHours()}:${String(then.getMinutes()).padStart(2, "0")}`;
  if (then.toDateString() === today.toDateString()) return clock;
  const days = Math.abs(time - now) / 86_400_000;
  if (days >= 7) return date.format(then);
  // "Mon 9:00" on a Monday would read as this morning.
  const isTodaysWeekday = then.getDay() === today.getDay();
  return `${weekday.format(then)}${isTodaysWeekday ? ` ${date.format(then)}` : ""} ${clock}`;
}

export function agoText(seconds: number): string {
  if (seconds < 60) return "just now";
  if (seconds < 3600) return `${Math.floor(seconds / 60)} min ago`;
  const hours = Math.floor(seconds / 3600);
  return hours < 48 ? `${hours} h ago` : `${Math.floor(hours / 24)} days ago`;
}

/** Such as "Fable" for "Claude Fable 5.2". */
const shortName = ({ label }: Model) => label.split(" ").findLast((word) => !/\d/.test(word)) ?? label;

const leftOf = ({ used_percent }: Limit) => Math.max(0, 100 - used_percent);
const amountOf = (left: number) => `${left > 0 && left < 1 ? "under 1" : Math.floor(left)}% left`;

/** Now, by the clock that `resets_at` was told by. */
function serverNow(plan: Plan, { receivedAt }: Usage, now: number): number {
  const checked = plan.checked_at === null ? NaN : Date.parse(plan.checked_at);
  return Number.isNaN(checked) || plan.age_s === null ? now : checked + plan.age_s * 1000 + (now - receivedAt);
}

const ageOf = (plan: Plan, { receivedAt }: Usage, now: number) =>
  plan.age_s === null ? null : plan.age_s + Math.max(0, now - receivedAt) / 1000;

function hasStartedAgain(limit: Limit, plan: Plan, usage: Usage, now: number): boolean {
  return limit.resets_at !== null && Date.parse(limit.resets_at) <= serverNow(plan, usage, now);
}

function startedAgainText({ window, resets_at }: Limit, now: number): string {
  const since = moment(Date.parse(resets_at!), now);
  const text = window === "week" || window === "month" ? `new ${window} since ${since}` : `started again at ${since}`;
  return `${text}, not checked yet`;
}

const unknown = (label: string): UsageText => ({
  label,
  left: null,
  amount: null,
  rest: UNKNOWN,
  isLow: false,
  isOld: false,
});

const shareOf = ({ share }: Plan) => share ?? 100;
const notAllowed = ({ label }: Pick<Plan, "label">) => `FTC CAD may not use ${label} (share set to 0).`;

/** Such as "Claude", for the plan that the program `cli` runs on. */
export const planLabel = (usage: Usage | null, cli: string) =>
  usage?.plans.find((plan) => plan.cli === cli)?.label ?? PLANS[cli] ?? cli;

/** In percent: the smaller of what is left of FTC CAD's share and of the plan. */
export function leftForFtcCad(limit: Limit, share: number): number {
  if (share >= 100) return leftOf(limit);
  return Math.max(0, Math.min(share - (limit.ftccad_used ?? 0), leftOf(limit)));
}

type Tightest =
  | { kind: "unknown"; text: UsageText }
  | { kind: "not allowed"; name: string; plan: Plan }
  | { kind: "known"; name: string; limit: Limit; left: number; age: number };

/** The limit of this model's plan with the least left for FTC CAD. */
function tightestFor(usage: Usage | null, model: Model, now: number): Tightest {
  const plan = usage?.plans.find(({ cli }) => cli === model.cli);
  const planLabel = plan?.label ?? PLANS[model.cli] ?? model.label;
  if (plan && shareOf(plan) === 0) return { kind: "not allowed", name: planLabel, plan };
  const limits = plan?.limits.filter((limit) => limit.model === null || limit.model === model.id) ?? [];
  const age = plan && usage ? ageOf(plan, usage, now) : null;
  if (!usage || !plan || age === null || limits.length === 0) return { kind: "unknown", text: unknown(planLabel) };

  const name = limits.some((limit) => limit.model !== null) ? shortName(model) : planLabel;
  const known = limits.filter((limit) => !hasStartedAgain(limit, plan, usage, now));
  if (known.length === 0) return { kind: "unknown", text: { ...unknown(name), rest: startedAgainText(limits[0], now) } };
  const share = shareOf(plan);
  const leftIn = (limit: Limit) => leftForFtcCad(limit, share);
  const limit = known.reduce((a, b) => (leftIn(b) < leftIn(a) ? b : a));
  return { kind: "known", name, limit, left: leftIn(limit), age };
}

/** The usage line: what is left for FTC CAD of the plan of this model, such as "FTC CAD: 19% left · Claude, this week". */
export function ftcCadUsageFor(usage: Usage | null, model: Model, now: number): UsageText {
  const found = tightestFor(usage, model, now);
  if (found.kind === "unknown") return found.text;
  if (found.kind === "not allowed") return { ...unknown(notAllowed(found.plan)), rest: "" };
  const { name, limit, left, age } = found;
  const isOld = age > OLD_S;
  const rest = ["·", withWindow(name, limit, now), ...(isOld ? ["·", agoText(age)] : [])].join(" ");
  return { label: "FTC CAD:", left, amount: amountOf(left), rest, isLow: left <= LOW_PERCENT && !isOld, isOld };
}

/** A row of the list of models for one limit, or for a plan that FTC CAD may not use. */
export interface ShareRow {
  /** Such as "Claude, this week". */
  label: string;
  /** In percent, for FTC CAD. `null` if it is not known. */
  left: number | null;
  /** Such as "19% left". */
  amount: string | null;
  /** The second line, such as "FTC CAD used 31 of its 50 · until Mon 9:00". */
  detail: string | null;
  /** FTC CAD may not start a job that counts on it. Said in `text`. */
  isUsedUp: boolean;
  isLow: boolean;
  isOld: boolean;
  /** All of the row in one line, in place of the others. */
  text?: string;
}

export const CHANGE_SHARE = {
  text: "Change the share on the Jetson.",
  command:
    "Only on the Jetson: sudo ftccad-server limit 50 (both plans), or sudo ftccad-server limit claude 60 (one plan)",
};

const unknownRow = (label: string, detail: string | null = UNKNOWN): ShareRow => ({
  label,
  left: null,
  amount: null,
  detail,
  isUsedUp: false,
  isLow: false,
  isOld: false,
});

/** What is left of the plan itself, for the limits for all of its models. */
function planAmount(plan: Plan, usage: Usage, now: number): string {
  const known = plan.limits.filter((limit) => !hasStartedAgain(limit, plan, usage, now));
  const forAll = known.filter(({ model }) => model === null);
  const limits = forAll.length > 0 ? forAll : known;
  if (ageOf(plan, usage, now) === null || limits.length === 0) return "not known";
  return amountOf(Math.min(...limits.map(leftOf)));
}

function sharesTitle(plans: Plan[]): string {
  const shares = plans.map(shareOf);
  if (shares.every((share) => share === shares[0])) return `FTC CAD may use ${shares[0]}% of each limit`;
  return `FTC CAD may use ${plans.map((plan) => `${shareOf(plan)}% of each ${plan.label} limit`).join(", ")}`;
}

/**
 * Every limit of every plan, for the list of models: what is left of each for FTC CAD, and what FTC CAD
 * used of its share. `plans` is "" for an older server, which knows no shares.
 */
export function ftcCadRows(usage: Usage, models: Model[], now: number) {
  const { plans } = usage;
  const hasShares = plans.some((plan) => plan.share !== undefined && plan.share !== null);
  /** The ends of weeks and months that a row above names already. */
  const named = new Set<string>();
  const rows = plans.flatMap((plan): ShareRow[] => {
    const share = shareOf(plan);
    if (share === 0) return [{ ...unknownRow(plan.label, null), left: 0, isUsedUp: true, text: notAllowed(plan) }];
    const age = ageOf(plan, usage, now);
    if (age === null || plan.limits.length === 0) return [unknownRow(plan.label)];
    const isOld = age > OLD_S;
    return plan.limits.map((limit): ShareRow => {
      const model = models.find(({ id }) => id === limit.model);
      // A model that the list does not know keeps its own name, so that it is not taken for the plan.
      const name = model ? shortName(model) : (limit.model ?? plan.label);
      if (hasStartedAgain(limit, plan, usage, now)) return unknownRow(name, startedAgainText(limit, now));
      const label = withWindow(name, limit, now);
      const left = leftForFtcCad(limit, share);
      const row = { label, left, amount: amountOf(left), isUsedUp: false, isLow: left <= LOW_PERCENT && !isOld, isOld };
      // A short window has its end in its label.
      const end = isLong(limit) && limit.resets_at !== null ? moment(Date.parse(limit.resets_at), now) : null;
      const used = limit.ftccad_used ?? 0;
      if (share < 100 && used >= share) {
        if (end) named.add(end);
        const again = end ? ` · starts again ${end}` : "";
        const text = `${label}: 0% left. FTC CAD used ${used} of its ${share}${again}`;
        return { ...row, detail: null, isUsedUp: true, isLow: false, text };
      }
      let first: string | null = null;
      if (share < 100 && leftOf(limit) < share - used) {
        first = ["Your plan has", amountOf(leftOf(limit)), windowAfterLeft(limit, now)].join(" ");
      } else if (share < 100 && used > 0) {
        first = `FTC CAD used ${used} of its ${share}`;
      }
      // Where FTC CAD's share counts, the end goes on a second line, and there is none without one.
      const until = end !== null && !named.has(end) && (first !== null || share >= 100) ? `until ${end}` : null;
      if (until) named.add(end!);
      const detail = [first, until].filter(Boolean).join(" · ") || null;
      return { ...row, detail };
    });
  });
  const ages = plans.flatMap((plan) => {
    const age = ageOf(plan, usage, now);
    return age === null ? [] : [{ label: plan.label, text: agoText(age) }];
  });
  const isOneAge = ages.every(({ text }) => text === ages[0].text);
  const checked =
    ages.length === 0
      ? ""
      : isOneAge
        ? `Checked ${ages[0].text}.`
        : `Checked: ${ages.map(({ label, text }) => `${label} ${text}`).join(", ")}.`;
  return {
    title: hasShares ? sharesTitle(plans) : "Left on your plans", // each row names its window
    rows,
    plans: hasShares
      ? `Your plans: ${plans.map((plan) => `${plan.label} ${planAmount(plan, usage, now)}`).join(" · ")}`
      : "",
    checked,
  };
}

export interface Summary {
  /** Such as `{ name: "Claude", amount: "19%" }`. */
  entries: { name: string; amount: string }[];
  /** The age of the oldest reading in it, such as "2 h ago", once it is old. */
  age: string | null;
  /** As in the usage line: older than an hour. */
  isOld: boolean;
  /** All of it, such as "Left for FTC CAD: Claude 19% · Fable 10% · GPT 50%". */
  text: string;
}

/** At the top of the list: what the usage line would say for each kind of model. `null` without models. */
export function ftcCadSummary(usage: Usage | null, models: Model[], now: number): Summary | null {
  const clis = [...new Set(models.map(({ cli }) => cli))];
  const found = new Map<string, { order: number; amount: string }>();
  let oldest: number | null = null;
  for (const model of models) {
    const tightest = tightestFor(usage, model, now);
    const name = tightest.kind === "unknown" ? tightest.text.label.split(",")[0] : tightest.name;
    if (found.has(name)) continue;
    // By plan, and the plan before a model with a limit of its own.
    const plan = usage?.plans.find(({ cli }) => cli === model.cli);
    const planLabel = plan?.label ?? PLANS[model.cli];
    const order = clis.indexOf(model.cli) * 2 + (name === planLabel ? 0 : 1);
    const left = tightest.kind === "known" ? tightest.left : tightest.kind === "not allowed" ? 0 : null;
    const amount = left === null ? "not known" : amountOf(left).replace(" left", "");
    found.set(name, { order, amount });
    if (tightest.kind === "known") oldest = Math.max(oldest ?? 0, tightest.age);
  }
  if (found.size === 0) return null;
  const entries = [...found].sort(([, a], [, b]) => a.order - b.order).map(([name, { amount }]) => ({ name, amount }));
  const isOld = oldest !== null && oldest > OLD_S;
  const age = isOld ? agoText(oldest!) : null;
  const text = `Left for FTC CAD: ${[...entries.map(({ name, amount }) => `${name} ${amount}`), ...(age ? [age] : [])].join(" · ")}`;
  return { entries, age, isOld, text };
}

// ---- at FTC CAD's share ----

/**
 * Such as "FTC CAD has used its 50% of Claude this week. Starts again Mon 9:00." The 5 hours name their
 * end already.
 */
function usedText(share: number, name: string, window: Limit["window"], resetsAt: number | null, now: number): string {
  const end = resetsAt === null ? null : moment(resetsAt, now);
  const again = end === null || window === "session" ? "" : ` Starts again ${end}.`;
  return `${usedUpWords(share, name, window, end)}${again}`;
}

/**
 * Why the server did not start a job, in this computer's time, without "Not started:". Once its window
 * has started again, it says so in place of a time that has passed.
 */
export function refusalText(refusal: Refusal, models: Model[], now: number): string {
  const plan = PLANS[refusal.cli] ?? refusal.cli;
  if (refusal.kind === "share_unknown") return `FTC CAD can't check its share of ${plan} right now. Try again in a few minutes.`;
  if (!refusal.window || refusal.share === 0) return notAllowed({ label: plan });
  const model = models.find(({ id }) => id === refusal.model);
  const name = !refusal.model ? plan : model ? shortName(model) : refusal.model;
  const parsed = refusal.resets_at ? Date.parse(refusal.resets_at) : NaN;
  const resetsAt = Number.isNaN(parsed) ? null : parsed;
  if (resetsAt !== null && resetsAt <= now) return `FTC CAD's share of ${name} started again at ${moment(resetsAt, now)}.`;
  return usedText(refusal.share, name, refusal.window, resetsAt, now);
}

/** What stops a job on this model at FTC CAD's share, as far as the app knows. `resetsAt`: when it ends. */
function usedUpFor(usage: Usage | null, model: Model, now: number): { text: string; resetsAt: number | null } | null {
  const plan = usage?.plans.find(({ cli }) => cli === model.cli);
  if (!usage || !plan) return null;
  const share = shareOf(plan);
  if (share === 0) return { text: notAllowed(plan), resetsAt: null };
  if (share >= 100 || ageOf(plan, usage, now) === null) return null;
  const used = plan.limits.filter(
    (limit) =>
      (limit.model === null || limit.model === model.id) &&
      (limit.ftccad_used ?? 0) >= share &&
      !hasStartedAgain(limit, plan, usage, now),
  );
  if (used.length === 0) return null;
  // As the server: the one that starts again last. One without a time does not by time.
  const endOf = ({ resets_at }: Limit) => (resets_at === null ? Infinity : Date.parse(resets_at));
  const last = used.reduce((a, b) => (endOf(b) > endOf(a) ? b : a));
  const name = last.model === null ? plan.label : shortName(model);
  const resetsAt = last.resets_at === null ? null : Date.parse(last.resets_at);
  return { text: usedText(share, name, last.window, resetsAt, now), resetsAt };
}

/**
 * The hint under the message box when FTC CAD's share of this model's plan is used up, or `null`. The app
 * never picks another model by itself: the hint says which plan has share left.
 */
export function shareUsedUp(usage: Usage | null, model: Model, models: Model[], now: number): string | null {
  const own = usedUpFor(usage, model, now);
  if (!own) return null;
  const others = models.filter(({ cli }) => cli !== model.cli);
  const isFree = (other: Model) => other.id !== model.id && !usedUpFor(usage, other, now);
  // A model of the same plan first: it keeps Vlad on the plan he picked.
  const same = models.find((other) => other.cli === model.cli && isFree(other));
  const other = others.find(isFree);
  if (same) {
    const also = other ? `, or a ${planLabel(usage, other.cli)} model` : "";
    return `${own.text} Pick another ${planLabel(usage, model.cli)} model, such as ${shortName(same)}${also}.`;
  }
  if (other) return `${own.text} Pick a ${planLabel(usage, other.cli)} model, or change the share on the Jetson.`;
  if (others.length === 0) return `${own.text} ${CHANGE_SHARE.text}`;
  // Each plan starts again when the first of its models may be used again.
  const clis = [...new Set([model.cli, ...others.map(({ cli }) => cli)])];
  const times = clis.flatMap((cli) => {
    const ends = models
      .filter((other) => other.cli === cli)
      .map((other) => usedUpFor(usage, other, now)!.resetsAt)
      .filter((end) => end !== null);
    return ends.length === 0 ? [] : [{ label: planLabel(usage, cli), at: moment(Math.min(...ends), now) }];
  });
  // "Claude starts again Mon 9:00, GPT Tue 8:00."
  const again = times.map(({ label, at }, i) => `${label} ${i === 0 ? "starts again " : ""}${at}`).join(", ");
  return `Both plans' shares are used.${again ? ` ${again}.` : ""}`;
}
