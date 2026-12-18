/** Says in words how much is left of the plans that the models run on. */
import type { Model } from "./serverClient";

export interface Limit {
  window: "session" | "day" | "week" | "month" | "other";
  /** `null`: for all models of the plan. */
  model: string | null;
  used_percent: number;
  resets_at: string | null;
}

export interface Plan {
  cli: string;
  label: string;
  /** By the server's clock, which can differ from this computer's. */
  checked_at: string | null;
  /** Seconds since then, when the server answered. `null` if it never could read the limits. */
  age_s: number | null;
  limits: Limit[];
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
const WINDOWS = { session: "this session", day: "today", week: "this week", month: "this month", other: "" };
const isLong = ({ window }: Limit) => window === "week" || window === "month";

/** Such as "this week" or "until 18:05", for a label like "Claude, this week". */
function windowName(limit: Limit, now: number): string {
  if (isLong(limit) || limit.resets_at === null) return WINDOWS[limit.window];
  return `until ${moment(Date.parse(limit.resets_at), now)}`;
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

/** One line for the plan of this model: the limit with the least left. */
export function usageFor(usage: Usage | null, model: Model, now: number): UsageText {
  const plan = usage?.plans.find(({ cli }) => cli === model.cli);
  const planLabel = plan?.label ?? PLANS[model.cli] ?? model.label;
  const limits = plan?.limits.filter((limit) => limit.model === null || limit.model === model.id) ?? [];
  const age = plan && usage ? ageOf(plan, usage, now) : null;
  if (!usage || !plan || age === null || limits.length === 0) return unknown(planLabel);

  const label = limits.some((limit) => limit.model !== null) ? shortName(model) : planLabel;
  const known = limits.filter((limit) => !hasStartedAgain(limit, plan, usage, now));
  if (known.length === 0) return { ...unknown(label), rest: startedAgainText(limits[0], now) };

  const tightest = known.reduce((a, b) => (leftOf(b) < leftOf(a) ? b : a));
  const left = leftOf(tightest);
  const isOld = age > OLD_S;
  const isLow = left <= LOW_PERCENT;
  // A long window names its end only when little is left. A short one has it in the label.
  const { resets_at } = tightest;
  const until = isLow && isLong(tightest) && resets_at !== null ? `until ${moment(Date.parse(resets_at), now)}` : "";
  const rest = [until, "·", agoText(age)].filter(Boolean).join(" ");
  return { label: withWindow(label, tightest, now), left, amount: amountOf(left), rest, isLow: isLow && !isOld, isOld };
}

/** Every limit of every plan, for the list of models. */
export function planRows(usage: Usage, models: Model[], now: number) {
  const { plans } = usage;
  const rows = plans.flatMap((plan): UsageText[] => {
    const age = ageOf(plan, usage, now);
    if (age === null || plan.limits.length === 0) return [unknown(plan.label)];
    return plan.limits.map((limit) => {
      const model = models.find(({ id }) => id === limit.model);
      // A model that the list does not know keeps its own name, so that it is not taken for the plan.
      const label = model ? shortName(model) : (limit.model ?? plan.label);
      if (hasStartedAgain(limit, plan, usage, now)) return { ...unknown(label), rest: startedAgainText(limit, now) };
      const left = leftOf(limit);
      const isShort = !isLong(limit) || limit.resets_at === null;
      const rest = isShort ? "" : `until ${moment(Date.parse(limit.resets_at!), now)}`;
      const isOld = age > OLD_S;
      const isLow = left <= LOW_PERCENT && !isOld;
      return { label: withWindow(label, limit, now), left, amount: amountOf(left), rest, isLow, isOld };
    });
  });
  const ages = plans.flatMap((plan) => {
    const age = ageOf(plan, usage, now);
    return age === null ? [] : [{ label: plan.label, text: agoText(age) }];
  });
  const isOneAge = ages.every(({ text }) => text === ages[0].text);
  return {
    title: "Left on your plans", // each row names its window
    rows,
    checked: isOneAge
      ? ages.length > 0 && `Checked ${ages[0].text}.`
      : `Checked: ${ages.map(({ label, text }) => `${label} ${text}`).join(", ")}.`,
  };
}

export interface Summary {
  /** Such as `{ name: "Claude", amount: "62%" }`. */
  entries: { name: string; amount: string }[];
  /** The age of the oldest reading in it, such as "4 min ago". */
  age: string | null;
  /** As in the usage line: older than an hour. */
  isOld: boolean;
  /** All of it, such as "Left: Claude 62% · Fable 41% · GPT 88% · 4 min ago". */
  text: string;
}

/**
 * For a list that is cut: what the usage line would say for each kind of model. `null` without
 * models.
 */
export function summaryOf(usage: Usage | null, models: Model[], now: number): Summary | null {
  const clis = [...new Set(models.map(({ cli }) => cli))];
  const found = new Map<string, { order: number; amount: string }>();
  let oldest: number | null = null;
  for (const model of models) {
    const { label, left } = usageFor(usage, model, now);
    const name = label.split(",")[0];
    if (found.has(name)) continue;
    // By plan, and the plan before a model with a limit of its own.
    const plan = usage?.plans.find(({ cli }) => cli === model.cli);
    const planLabel = plan?.label ?? PLANS[model.cli];
    const order = clis.indexOf(model.cli) * 2 + (name === planLabel ? 0 : 1);
    const amount = left === null ? "not known" : amountOf(left).replace(" left", "");
    found.set(name, { order, amount });
    const age = plan && usage && left !== null ? ageOf(plan, usage, now) : null;
    if (age !== null) oldest = Math.max(oldest ?? 0, age);
  }
  if (found.size === 0) return null;
  const entries = [...found].sort(([, a], [, b]) => a.order - b.order).map(([name, { amount }]) => ({ name, amount }));
  const age = oldest === null ? null : agoText(oldest);
  const text = `Left: ${[...entries.map(({ name, amount }) => `${name} ${amount}`), ...(age ? [age] : [])].join(" · ")}`;
  return { entries, age, isOld: oldest !== null && oldest > OLD_S, text };
}
