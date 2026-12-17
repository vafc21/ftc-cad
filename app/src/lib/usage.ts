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
const PLANS: Record<string, string> = { claude: "Claude", codex: "GPT" };
const WINDOWS = { session: "this session", day: "today", week: "this week", month: "this month", other: "" };

const weekday = new Intl.DateTimeFormat("en", { weekday: "short" });
const date = new Intl.DateTimeFormat("en-GB", { day: "numeric", month: "short" });

/** In this computer's time zone: "15:10", "Mon 9:00" or "1 Jan". */
function moment(time: number, now: number): string {
  const then = new Date(time);
  const clock = `${then.getHours()}:${String(then.getMinutes()).padStart(2, "0")}`;
  if (then.toDateString() === new Date(now).toDateString()) return clock;
  const days = Math.abs(time - now) / 86_400_000;
  return days < 7 ? `${weekday.format(then)} ${clock}` : date.format(then);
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
  const { window, resets_at } = tightest;
  const left = leftOf(tightest);
  const isOld = age > OLD_S;
  const isLow = left <= LOW_PERCENT;
  const isLong = window === "week" || window === "month";
  const until = resets_at !== null && (isLow || !isLong) ? `until ${moment(Date.parse(resets_at), now)}` : WINDOWS[window];
  const rest = [until, "·", agoText(age)].filter(Boolean).join(" ");
  return { label, left, amount: amountOf(left), rest, isLow: isLow && !isOld, isOld };
}

/** Every limit of every plan, for the list of models. */
export function planRows(usage: Usage, models: Model[], now: number) {
  const { plans } = usage;
  const rows = plans.flatMap((plan): UsageText[] => {
    const age = ageOf(plan, usage, now);
    if (age === null || plan.limits.length === 0) return [unknown(plan.label)];
    return plan.limits.map((limit) => {
      const model = models.find(({ id }) => id === limit.model);
      const label = model ? shortName(model) : plan.label;
      if (hasStartedAgain(limit, plan, usage, now)) return { ...unknown(label), rest: startedAgainText(limit, now) };
      const left = leftOf(limit);
      const rest = limit.resets_at === null ? WINDOWS[limit.window] : `until ${moment(Date.parse(limit.resets_at), now)}`;
      const isOld = age > OLD_S;
      return { label, left, amount: amountOf(left), rest, isLow: left <= LOW_PERCENT && !isOld, isOld };
    });
  });
  const ages = plans.flatMap((plan) => {
    const age = ageOf(plan, usage, now);
    return age === null ? [] : [{ label: plan.label, text: agoText(age) }];
  });
  const isWeekly = plans.every(({ limits }) => limits.every(({ window }) => window === "week"));
  const isOneAge = ages.every(({ text }) => text === ages[0].text);
  return {
    title: isWeekly ? "Left on your plans this week" : "Left on your plans",
    rows,
    checked: isOneAge
      ? ages.length > 0 && `Checked ${ages[0].text}.`
      : `Checked: ${ages.map(({ label, text }) => `${label} ${text}`).join(", ")}.`,
  };
}
