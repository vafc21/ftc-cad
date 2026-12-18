import { afterEach, beforeEach, expect, test, vi } from "vitest";
import { MODELS } from "../testingServer";
import { toModels } from "./serverClient";
import { type Limit, type Plan, type Usage, agoText, planRows, summaryOf, usageFor } from "./usage";

const models = toModels(MODELS);
const opus = models.find(({ id }) => id === "opus")!;
const fable = models.find(({ id }) => id === "fable")!;
const sol = models.find(({ id }) => id === "gpt-6.2-sol")!;

const MINUTE = 60_000;
/** Thursday, 17 December 2026, 15:10 on this computer. */
const NOW = new Date(2026, 11, 17, 15, 10).getTime();
const at = (day: number, hour: number, minute = 0) => new Date(2026, 11, day, hour, minute).toISOString();
const MONDAY = at(21, 9);

beforeEach(() => void vi.useFakeTimers({ now: NOW }));
afterEach(() => void vi.useRealTimers());

const limit = (used: number, change: Partial<Limit> = {}): Limit => ({
  window: "week",
  model: null,
  used_percent: used,
  resets_at: MONDAY,
  ...change,
});
/** Read `age` minutes ago by the server's clock, which is an hour wrong. */
const claude = (limits: Limit[], age = 4): Usage => {
  const checked_at = new Date(NOW - age * MINUTE - 60 * MINUTE).toISOString();
  return { plans: [{ cli: "claude", label: "Claude", age_s: age * 60, checked_at, limits }], receivedAt: NOW };
};
const line = (usage: Usage | null, model = opus, now = NOW) => {
  const { label, left, amount, rest, isLow, isOld } = usageFor(usage, model, now);
  return [label, left, amount === null ? rest : `${amount} ${rest}`, ...(isLow ? ["low"] : []), ...(isOld ? ["old"] : [])];
};

test("the usual case", () => {
  expect(line(claude([limit(38)]))).toEqual(["Claude, this week", 62, "62% left · 4 min ago"]);
});

test("Fable counts the smaller of its two limits", () => {
  const own = (used: number) => limit(used, { model: "fable" });
  expect(line(claude([limit(38), own(59)]), fable)).toEqual(["Fable, this week", 41, "41% left · 4 min ago"]);
  expect(line(claude([limit(70), own(59)]), fable)).toEqual(["Fable, this week", 30, "30% left · 4 min ago"]);
  expect(line(claude([limit(38), own(59)]), opus)).toEqual(["Claude, this week", 62, "62% left · 4 min ago"]);
});

test("a shorter window that is tighter says until when", () => {
  const session = limit(65, { window: "session", resets_at: at(17, 18, 5) });
  expect(line(claude([limit(38), session]))).toEqual(["Claude, until 18:05", 35, "35% left · 4 min ago"]);
  const tomorrow = limit(65, { window: "day", resets_at: at(18, 0, 30) });
  expect(line(claude([tomorrow]))).toEqual(["Claude, until Fri 0:30", 35, "35% left · 4 min ago"]);
});

test("10% or less says until when, and 0% too", () => {
  expect(line(claude([limit(89)]))).toEqual(["Claude, this week", 11, "11% left · 4 min ago"]);
  expect(line(claude([limit(90)]))).toEqual(["Claude, this week", 10, "10% left until Mon 9:00 · 4 min ago", "low"]);
  expect(line(claude([limit(100)]))).toEqual(["Claude, this week", 0, "0% left until Mon 9:00 · 4 min ago", "low"]);
  const last = ["Claude, this week", expect.closeTo(0.4), "under 1% left until Mon 9:00 · 4 min ago", "low"];
  expect(line(claude([limit(99.6)]))).toEqual(last);
  expect(line(claude([limit(95, { resets_at: null })]))).toEqual(["Claude, this week", 5, "5% left · 4 min ago", "low"]);
});

test("a date that is more than a week away is a date", () => {
  const month = limit(95, { window: "month", resets_at: new Date(2027, 0, 1, 0, 0).toISOString() });
  expect(line(claude([month]))).toEqual(["Claude, this month", 5, "5% left until 1 Jan · 4 min ago", "low"]);
  expect(line(claude([limit(38, { window: "month" })]))[2]).toBe("62% left · 4 min ago");
});

test("one short line tells what is left for each kind of model, by the rules of the usage line", () => {
  const plans = (claudeLimits: Limit[]) => ({
    plans: [
      { ...claude(claudeLimits).plans[0] },
      { cli: "codex", label: "GPT", age_s: 240, checked_at: claude([]).plans[0].checked_at, limits: [limit(12)] },
    ],
    receivedAt: NOW,
  });
  const own = (used: number) => limit(used, { model: "fable" });
  const text = (usage: Usage | null, list = models) => summaryOf(usage, list, NOW)?.text;
  expect(text(plans([limit(38), own(59)]))).toBe("Left: Claude 62% · Fable 41% · GPT 88% · 4 min ago");
  const session = limit(65, { window: "session", resets_at: at(17, 18, 5) });
  expect(text(plans([limit(38), session, own(59.6)]))).toBe("Left: Claude 35% · Fable 35% · GPT 88% · 4 min ago");
  expect(text(plans([limit(99.5)]))).toBe("Left: Claude under 1% · GPT 88% · 4 min ago");
  expect(text({ plans: [], receivedAt: NOW })).toBe("Left: Claude not known · GPT not known");
  expect(text(null)).toBe("Left: Claude not known · GPT not known");
  expect(summaryOf(plans([]), [], NOW)).toBeNull();
});

test("the short line says how old the numbers are, and is grey once they are old, as the usage line", () => {
  const usage = claude([limit(38)]);
  expect(summaryOf(usage, models, NOW)).toMatchObject({ isOld: false });
  const later = NOW + 2 * 60 * MINUTE;
  expect(summaryOf(usage, models, later)).toMatchObject({ text: "Left: Claude 62% · GPT not known · 2 h ago", isOld: true });
});

test("a weekday that is today's, but a week away, has its date", () => {
  const monday = new Date(2026, 11, 21, 10, 0).getTime();
  const usage = { ...claude([limit(95, { resets_at: at(28, 9) })]), receivedAt: monday };
  usage.plans[0].checked_at = new Date(monday - 64 * MINUTE).toISOString();
  expect(line(usage, opus, monday)[2]).toBe("5% left until Mon 28 Dec 9:00 · 4 min ago");
});

test("the age counts on, and after an hour the number is old", () => {
  const usage = claude([limit(95)], 0);
  expect(line(usage)[2]).toBe("5% left until Mon 9:00 · just now");
  expect(line(usage, opus, NOW + 60 * MINUTE)).toEqual(["Claude, this week", 5, "5% left until Mon 9:00 · 1 h ago", "low"]);
  expect(line(usage, opus, NOW + 61 * MINUTE)).toEqual(["Claude, this week", 5, "5% left until Mon 9:00 · 1 h ago", "old"]);
  expect([0, 59, 60, 200, 47 * 60, 49 * 60].map((minutes) => agoText(minutes * 60))).toEqual([
    "just now",
    "59 min ago",
    "1 h ago",
    "3 h ago",
    "47 h ago",
    "2 days ago",
  ]);
});

test("a limit that started again since the reading has no number", () => {
  // The server read this two hours ago, and the limit started again an hour ago.
  const renewed = (window: Limit["window"]) => {
    const usage = claude([limit(97, { window })], 120);
    usage.plans[0].limits[0].resets_at = new Date(NOW - 60 * MINUTE - 60 * MINUTE).toISOString(); // by its clock
    return line(usage);
  };
  expect(renewed("week")).toEqual(["Claude", null, "new week since 13:10, not checked yet"]);
  expect(renewed("session")).toEqual(["Claude", null, "started again at 13:10, not checked yet"]);
  // What is still known counts.
  const both = claude([limit(97, { window: "session", resets_at: at(17, 10) }), limit(38)], 600);
  expect(line(both)).toEqual(["Claude, this week", 62, "62% left · 10 h ago", "old"]);
});

test("the times are counted by the server's clock, which can differ from this computer's", () => {
  // This computer is an hour ahead. By its clock the limit would have started again 30 min ago, by the
  // server's it starts in 30 min.
  const usage = claude([limit(95, { resets_at: new Date(NOW - 30 * MINUTE).toISOString() })], 4);
  expect(line(usage)).toEqual(["Claude, this week", 5, "5% left until 14:40 · 4 min ago", "low"]);
});

test("what is not known is not a number", () => {
  const unknown = ["Claude", null, "usage not known"];
  expect(line(null)).toEqual(unknown);
  expect(line({ plans: [], receivedAt: NOW })).toEqual(unknown);
  expect(line(claude([]))).toEqual(unknown);
  expect(line(claude([limit(38, { model: "fable" })]))).toEqual(unknown);
  const never: Plan = { cli: "claude", label: "Claude", age_s: null, checked_at: null, limits: [] };
  expect(line({ plans: [never], receivedAt: NOW })).toEqual(unknown);
  expect(line(null, sol)).toEqual(["GPT", null, "usage not known"]);
});

test("the list has a row for every limit of every plan", () => {
  const { plans: [first] } = claude([limit(38), limit(59, { model: "fable" })]);
  const second: Plan = { ...first, cli: "codex", label: "GPT", limits: [limit(12, { resets_at: at(24, 14) })] };
  const list = (...plans: Plan[]) => planRows({ plans, receivedAt: NOW }, models, NOW);
  const texts = ({ rows }: ReturnType<typeof list>) =>
    rows.map(({ label, amount, rest }) => `${label}: ${amount ?? ""} ${rest}`);
  expect(texts(list(first, second))).toEqual([
    "Claude, this week: 62% left until Mon 9:00",
    "Fable, this week: 41% left until Mon 9:00",
    "GPT, this week: 88% left until Thu 24 Dec 14:00", // the test day is a Thursday
  ]);
  // Two limits of one plan say which is which.
  const shorter = { ...first, limits: [limit(38), limit(65, { window: "session", resets_at: at(17, 18, 5) })] };
  expect(texts(list(shorter))).toEqual(["Claude, this week: 62% left until Mon 9:00", "Claude, until 18:05: 35% left "]);
  // A model that the list does not know keeps its own name.
  const alone = planRows({ plans: [first], receivedAt: NOW }, [], NOW);
  expect(alone.rows.map(({ label }) => label)).toEqual(["Claude, this week", "fable, this week"]);
  expect(list(first, second)).toMatchObject({ title: "Left on your plans", checked: "Checked 4 min ago." });

  const session = { ...second, age_s: 7200, limits: [limit(5, { window: "session", resets_at: null })] };
  expect(texts(list(session))).toEqual(["GPT, this session: 95% left "]);
  expect(list(first, session)).toMatchObject({
    title: "Left on your plans",
    checked: "Checked: Claude 4 min ago, GPT 2 h ago.",
  });
  const unknown = { ...second, age_s: null, checked_at: null, limits: [] };
  expect(texts(list(unknown))).toEqual(["GPT:  usage not known"]);
  expect(list(unknown).checked).toBe(false);
});
