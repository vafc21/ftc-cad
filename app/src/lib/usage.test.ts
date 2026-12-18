import { readFileSync } from "node:fs";
import { afterEach, beforeEach, expect, test, vi } from "vitest";
import { MODELS } from "../testingServer";
import { toModels } from "./serverClient";
import {
  type Limit,
  type Plan,
  type ShareRow,
  type Usage,
  agoText,
  ftcCadRows,
  ftcCadSummary,
  ftcCadUsageFor,
  leftForFtcCad,
  usedUpWords,
  windowWords,
} from "./usage";

const models = toModels(MODELS);
const opus = models.find(({ id }) => id === "opus")!;
const fable = models.find(({ id }) => id === "fable")!;
const sol = models.find(({ id }) => id === "gpt-6.2-sol")!;

const MINUTE = 60_000;
/** Thursday, 17 December 2026, 15:10 on this computer. */
const NOW = new Date(2026, 11, 17, 15, 10).getTime();
const at = (day: number, hour: number, minute = 0) => new Date(2026, 11, day, hour, minute).toISOString();
const MONDAY = at(21, 9);
const TUESDAY = at(22, 8);

beforeEach(() => void vi.useFakeTimers({ now: NOW }));
afterEach(() => void vi.useRealTimers());

const limit = (used: number, change: Partial<Limit> = {}): Limit => ({
  window: "week",
  model: null,
  used_percent: used,
  resets_at: MONDAY,
  ...change,
});
/** By the server's clock, which is an hour wrong. */
const checkedAt = (age: number) => new Date(NOW - age * MINUTE - 60 * MINUTE).toISOString();
/** Read `age` minutes ago, by a server that knows no shares. */
const claude = (limits: Limit[], age = 4): Usage => ({
  plans: [{ cli: "claude", label: "Claude", age_s: age * 60, checked_at: checkedAt(age), limits }],
  receivedAt: NOW,
});
const gpt = (limits: Limit[], share?: number): Plan => ({
  cli: "codex",
  label: "GPT",
  age_s: 240,
  checked_at: checkedAt(4),
  limits,
  ...(share === undefined ? {} : { share }),
});

/** As in the spec's mock-up: FTC CAD may use 50% of each limit. */
const SPEC_CLAUDE = [
  limit(38, { ftccad_used: 31 }),
  limit(59, { model: "fable", ftccad_used: 40 }),
  limit(30, { window: "session", resets_at: at(17, 20, 10), ftccad_used: 4 }),
];
const shared = (
  claudeLimits = SPEC_CLAUDE,
  { share = 50, gptShare = 50, gptLimits = [limit(12, { resets_at: TUESDAY })] } = {},
): Usage => ({
  plans: [{ ...claude(claudeLimits).plans[0], share }, gpt(gptLimits, gptShare)],
  receivedAt: NOW,
});

/** The usage line as it reads. */
const line = (usage: Usage | null, model = opus, now = NOW) => {
  const { label, left, amount, rest, isLow, isOld } = ftcCadUsageFor(usage, model, now);
  return [[label, amount, rest].filter(Boolean).join(" "), left, ...(isLow ? ["low"] : []), ...(isOld ? ["old"] : [])];
};

/** Each row as it reads: "label: amount / detail", or its one line. */
const read = ({ label, amount, detail, text }: ShareRow) =>
  text ?? [amount === null ? label : `${label}: ${amount}`, ...(detail ? [detail] : [])].join(" / ");
const rowsOf = (usage: Usage, now = NOW) => ftcCadRows(usage, models, now).rows.map(read);

// ---- what is left for FTC CAD ----

test("what is left for FTC CAD is the smaller of its share and the plan", () => {
  expect(leftForFtcCad(limit(38, { ftccad_used: 31 }), 50)).toBe(19);
  expect(leftForFtcCad(limit(94, { ftccad_used: 31 }), 50)).toBe(6);
  expect(leftForFtcCad(limit(38), 50)).toBe(50); // FTC CAD has not used it yet
  expect(leftForFtcCad(limit(38, { ftccad_used: 31 }), 60)).toBe(29);
  expect(leftForFtcCad(limit(99.6, { ftccad_used: 1 }), 50)).toBeCloseTo(0.4);
});

test("share 100 is the plan's own limit only", () => {
  expect(leftForFtcCad(limit(38, { ftccad_used: 90 }), 100)).toBe(62);
  expect(leftForFtcCad(limit(100, { ftccad_used: 3 }), 100)).toBe(0);
});

test("a count over the share is 0% left and says the real count", () => {
  const over = limit(38, { ftccad_used: 52 });
  expect(leftForFtcCad(over, 50)).toBe(0);
  const [row] = ftcCadRows(shared([over]), models, NOW).rows;
  expect(row).toMatchObject({ left: 0, isUsedUp: true });
  expect(row.text).toBe("Claude, this week: 0% left. FTC CAD used 52 of its 50 · starts again Mon 9:00");
  expect(line(shared([over]))).toEqual(["FTC CAD: 0% left · Claude, this week", 0, "low"]);
});

test("the short line says what is left for FTC CAD for each kind of model", () => {
  const text = (usage: Usage | null, list = models, now = NOW) => ftcCadSummary(usage, list, now)?.text;
  expect(text(shared())).toBe("Left for FTC CAD: Claude 19% · Fable 10% · GPT 50%");
  expect(ftcCadSummary(shared(), models, NOW)).toMatchObject({
    entries: [
      { name: "Claude", amount: "19%" },
      { name: "Fable", amount: "10%" },
      { name: "GPT", amount: "50%" },
    ],
    isOld: false,
    age: null,
  });
  // Only when the numbers are old does it say how old, and then it is grey.
  const later = NOW + 2 * 60 * MINUTE;
  expect(text(shared(), models, later)).toBe("Left for FTC CAD: Claude 19% · Fable 10% · GPT 50% · 2 h ago");
  expect(ftcCadSummary(shared(), models, later)).toMatchObject({ isOld: true, age: "2 h ago" });
  // An older server: what is left on the plans, which is all FTC CAD's.
  const older = claude([limit(38), limit(59, { model: "fable" })]);
  expect(text(older)).toBe("Left for FTC CAD: Claude 62% · Fable 41% · GPT not known");
  expect(text(claude([limit(99.5)]))).toBe("Left for FTC CAD: Claude under 1% · GPT not known");
  expect(text({ plans: [], receivedAt: NOW })).toBe("Left for FTC CAD: Claude not known · GPT not known");
  expect(text(null)).toBe("Left for FTC CAD: Claude not known · GPT not known");
  expect(ftcCadSummary(shared(), [], NOW)).toBeNull();
});

test("each window has two lines, and the end of a week is named once", () => {
  const list = ftcCadRows(shared(), models, NOW);
  expect(list.rows.map(read)).toEqual([
    "Claude, this week: 19% left / FTC CAD used 31 of its 50 · until Mon 9:00",
    "Fable, this week: 10% left / FTC CAD used 40 of its 50",
    "Claude, until 20:10: 46% left / FTC CAD used 4 of its 50",
    "GPT, this week: 50% left", // FTC CAD used none of it, and the plan has more
  ]);
  expect(list.rows.map(({ left, isLow, isUsedUp }) => [left, isLow, isUsedUp])).toEqual([
    [19, false, false],
    [10, true, false],
    [46, false, false],
    [50, false, false],
  ]);
  expect(list).toMatchObject({
    title: "FTC CAD may use 50% of each limit",
    plans: "Your plans: Claude 62% left · GPT 88% left",
    checked: "Checked 4 min ago.",
  });
  // Another end is named on its own first row.
  const gptUsed = [limit(12, { resets_at: TUESDAY, ftccad_used: 5 })];
  expect(rowsOf(shared(SPEC_CLAUDE, { gptLimits: gptUsed }))[3]).toBe(
    "GPT, this week: 45% left / FTC CAD used 5 of its 50 · until Tue 8:00",
  );
  // A window that does not start again by time names no end.
  expect(rowsOf(shared([limit(38, { ftccad_used: 31, resets_at: null })]))[0]).toBe(
    "Claude, this week: 19% left / FTC CAD used 31 of its 50",
  );
  // Shares that differ are said for each plan.
  const sixty = shared(SPEC_CLAUDE, { share: 60 });
  expect(ftcCadRows(sixty, models, NOW).title).toBe("FTC CAD may use 60% of each Claude limit, 50% of each GPT limit");
  expect(rowsOf(sixty)[0]).toBe("Claude, this week: 29% left / FTC CAD used 31 of its 60 · until Mon 9:00");
});

test("at the share the row says it in words", () => {
  const atShare = [limit(38, { ftccad_used: 50 }), limit(59, { model: "fable", ftccad_used: 50 })];
  const { rows } = ftcCadRows(shared(atShare), models, NOW);
  expect(rows.map(read).slice(0, 2)).toEqual([
    "Claude, this week: 0% left. FTC CAD used 50 of its 50 · starts again Mon 9:00",
    "Fable, this week: 0% left. FTC CAD used 50 of its 50 · starts again Mon 9:00",
  ]);
  expect(rows[0]).toMatchObject({ left: 0, amount: "0% left", isUsedUp: true });
  // The end is named, so the rows below don't name it again.
  const below = [limit(38, { ftccad_used: 50 }), limit(59, { model: "fable", ftccad_used: 40 })];
  expect(rowsOf(shared(below))[1]).toBe("Fable, this week: 10% left / FTC CAD used 40 of its 50");
  // Without a reset time there is no "starts again".
  expect(rowsOf(shared([limit(38, { ftccad_used: 50, resets_at: null })]))[0]).toBe(
    "Claude, this week: 0% left. FTC CAD used 50 of its 50",
  );
  // A short window has its end in its name.
  const session = limit(30, { window: "session", resets_at: at(17, 20, 10), ftccad_used: 51 });
  expect(rowsOf(shared([session]))[0]).toBe("Claude, until 20:10: 0% left. FTC CAD used 51 of its 50");
});

test("a plan with less left than the share says so", () => {
  const rows = ftcCadRows(shared([limit(94, { ftccad_used: 31 })]), models, NOW).rows;
  expect(rows.map(read)[0]).toBe("Claude, this week: 6% left / Your plan has 6% left this week · until Mon 9:00");
  expect(rows[0]).toMatchObject({ left: 6, isLow: true, isUsedUp: false });
  // Also when FTC CAD used none of it.
  expect(rowsOf(shared([limit(70)]))[0]).toBe(
    "Claude, this week: 30% left / Your plan has 30% left this week · until Mon 9:00",
  );
  expect(rowsOf(shared([limit(97, { window: "session", resets_at: at(17, 20, 10) })]))[0]).toBe(
    "Claude, until 20:10: 3% left / Your plan has 3% left until 20:10",
  );
  expect(rowsOf(shared([limit(99.6)]))[0]).toBe(
    "Claude, this week: under 1% left / Your plan has under 1% left this week · until Mon 9:00",
  );
  // The same as FTC CAD's is not less.
  expect(rowsOf(shared([limit(69, { ftccad_used: 19 })]))[0]).toBe(
    "Claude, this week: 31% left / FTC CAD used 19 of its 50 · until Mon 9:00",
  );
});

test("a plan at share 0 says FTC CAD may not use it", () => {
  const usage = shared(SPEC_CLAUDE, { share: 0 });
  const list = ftcCadRows(usage, models, NOW);
  expect(list.rows.map(read)).toEqual(["FTC CAD may not use Claude (share set to 0).", "GPT, this week: 50% left"]);
  expect(list.rows[0]).toMatchObject({ isUsedUp: true, left: 0 });
  expect(list.title).toBe("FTC CAD may use 0% of each Claude limit, 50% of each GPT limit");
  expect(line(usage)).toEqual(["FTC CAD may not use Claude (share set to 0).", null]);
  expect(ftcCadSummary(usage, models, NOW)?.text).toBe("Left for FTC CAD: Claude 0% · GPT 50%");
  // Also when the plan's usage can't be read.
  const unread = { ...usage, plans: [{ ...usage.plans[0], age_s: null, checked_at: null, limits: [] }] };
  expect(rowsOf(unread)).toEqual(["FTC CAD may not use Claude (share set to 0)."]);
  expect(line(unread)).toEqual(["FTC CAD may not use Claude (share set to 0).", null]);
});

test("the usage line says what is left for FTC CAD and names the window", () => {
  expect(line(shared())).toEqual(["FTC CAD: 19% left · Claude, this week", 19]);
  expect(line(shared(), fable)).toEqual(["FTC CAD: 10% left · Fable, this week", 10, "low"]);
  expect(line(shared(), sol)).toEqual(["FTC CAD: 50% left · GPT, this week", 50]);
  const session = limit(30, { window: "session", resets_at: at(17, 20, 10), ftccad_used: 45 });
  const tighter = shared([limit(38, { ftccad_used: 31 }), session]);
  expect(line(tighter)).toEqual(["FTC CAD: 5% left · Claude, until 20:10", 5, "low"]);
  // The age only when the numbers are old.
  expect(line(shared(), opus, NOW + 56 * MINUTE)).toEqual(["FTC CAD: 19% left · Claude, this week", 19]);
  const old = ["FTC CAD: 19% left · Claude, this week · 2 h ago", 19, "old"];
  expect(line(shared(), opus, NOW + 2 * 60 * MINUTE)).toEqual(old);
});

test("an older server without shares shows the plans' own limits", () => {
  const usage = claude([limit(38), limit(59, { model: "fable" })]);
  expect(line(usage)).toEqual(["FTC CAD: 62% left · Claude, this week", 62]);
  expect(line(usage, fable)).toEqual(["FTC CAD: 41% left · Fable, this week", 41]);
  const list = ftcCadRows(usage, models, NOW);
  expect(list.rows.map(read)).toEqual(["Claude, this week: 62% left / until Mon 9:00", "Fable, this week: 41% left"]);
  expect(list).toMatchObject({ title: "Left on your plans", plans: "", checked: "Checked 4 min ago." });
  // At 100 FTC CAD's count does not matter.
  const full = { ...usage, plans: [{ ...usage.plans[0], share: 100, limits: [limit(38, { ftccad_used: 70 })] }] };
  expect(rowsOf(full)).toEqual(["Claude, this week: 62% left / until Mon 9:00"]);
  expect(ftcCadRows(full, models, NOW)).toMatchObject({
    title: "FTC CAD may use 100% of each limit",
    plans: "Your plans: Claude 62% left",
  });
});

// ---- the rules of the usage line before, which hold on ----

test("Fable counts the smaller of its two limits", () => {
  const own = (used: number) => limit(used, { model: "fable" });
  expect(line(claude([limit(38), own(59)]), fable)).toEqual(["FTC CAD: 41% left · Fable, this week", 41]);
  expect(line(claude([limit(70), own(59)]), fable)).toEqual(["FTC CAD: 30% left · Fable, this week", 30]);
  expect(line(claude([limit(38), own(59)]), opus)).toEqual(["FTC CAD: 62% left · Claude, this week", 62]);
});

test("a shorter window that is tighter says until when", () => {
  const session = limit(65, { window: "session", resets_at: at(17, 18, 5) });
  expect(line(claude([limit(38), session]))).toEqual(["FTC CAD: 35% left · Claude, until 18:05", 35]);
  const tomorrow = limit(65, { window: "day", resets_at: at(18, 0, 30) });
  expect(line(claude([tomorrow]))).toEqual(["FTC CAD: 35% left · Claude, until Fri 0:30", 35]);
});

test("10% or less is low, and under 1% says so", () => {
  expect(line(claude([limit(89)]))).toEqual(["FTC CAD: 11% left · Claude, this week", 11]);
  expect(line(claude([limit(90)]))).toEqual(["FTC CAD: 10% left · Claude, this week", 10, "low"]);
  expect(line(claude([limit(100)]))).toEqual(["FTC CAD: 0% left · Claude, this week", 0, "low"]);
  const last = ["FTC CAD: under 1% left · Claude, this week", expect.closeTo(0.4), "low"];
  expect(line(claude([limit(99.6)]))).toEqual(last);
});

test("a date that is more than a week away is a date", () => {
  const month = limit(95, { window: "month", resets_at: new Date(2027, 0, 1, 0, 0).toISOString() });
  expect(rowsOf(claude([month]))).toEqual(["Claude, this month: 5% left / until 1 Jan"]);
  expect(line(claude([month]))).toEqual(["FTC CAD: 5% left · Claude, this month", 5, "low"]);
});

test("a weekday that is today's, but a week away, has its date", () => {
  const monday = new Date(2026, 11, 21, 10, 0).getTime();
  const usage = { ...claude([limit(95, { resets_at: at(28, 9) })]), receivedAt: monday };
  usage.plans[0].checked_at = new Date(monday - 64 * MINUTE).toISOString();
  expect(rowsOf(usage, monday)).toEqual(["Claude, this week: 5% left / until Mon 28 Dec 9:00"]);
});

test("the age counts on, and after an hour the number is old", () => {
  const usage = claude([limit(95)], 0);
  expect(line(usage)).toEqual(["FTC CAD: 5% left · Claude, this week", 5, "low"]);
  expect(line(usage, opus, NOW + 60 * MINUTE)).toEqual(["FTC CAD: 5% left · Claude, this week", 5, "low"]);
  expect(line(usage, opus, NOW + 61 * MINUTE)).toEqual(["FTC CAD: 5% left · Claude, this week · 1 h ago", 5, "old"]);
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
    const usage = claude([limit(97, { window, ftccad_used: 50 })], 120);
    usage.plans[0].limits[0].resets_at = new Date(NOW - 60 * MINUTE - 60 * MINUTE).toISOString(); // by its clock
    return usage;
  };
  expect(line(renewed("week"))).toEqual(["Claude new week since 13:10, not checked yet", null]);
  expect(line(renewed("session"))).toEqual(["Claude started again at 13:10, not checked yet", null]);
  const withShare = renewed("week");
  withShare.plans[0].share = 50; // FTC CAD's count starts again with it
  expect(rowsOf(withShare)).toEqual(["Claude / new week since 13:10, not checked yet"]);
  // What is still known counts.
  const both = claude([limit(97, { window: "session", resets_at: at(17, 10) }), limit(38)], 600);
  expect(line(both)).toEqual(["FTC CAD: 62% left · Claude, this week · 10 h ago", 62, "old"]);
});

test("the times are counted by the server's clock, which can differ from this computer's", () => {
  // This computer is an hour ahead. By its clock the limit would have started again 30 min ago, by the
  // server's it starts in 30 min.
  const usage = claude([limit(95, { resets_at: new Date(NOW - 30 * MINUTE).toISOString() })], 4);
  expect(line(usage)).toEqual(["FTC CAD: 5% left · Claude, this week", 5, "low"]);
  expect(rowsOf(usage)).toEqual(["Claude, this week: 5% left / until 14:40"]);
});

test("what is not known is not a number", () => {
  const unknown = ["Claude usage not known", null];
  expect(line(null)).toEqual(unknown);
  expect(line({ plans: [], receivedAt: NOW })).toEqual(unknown);
  expect(line(claude([]))).toEqual(unknown);
  expect(line(claude([limit(38, { model: "fable" })]))).toEqual(unknown);
  const never: Plan = { cli: "claude", label: "Claude", age_s: null, checked_at: null, limits: [] };
  expect(line({ plans: [never], receivedAt: NOW })).toEqual(unknown);
  expect(line({ plans: [{ ...never, share: 50 }], receivedAt: NOW })).toEqual(unknown);
  expect(line(null, sol)).toEqual(["GPT usage not known", null]);
});

test("the list has a row for every limit of every plan", () => {
  const { plans: [first] } = claude([limit(38), limit(59, { model: "fable" })]);
  const second: Plan = { ...first, cli: "codex", label: "GPT", limits: [limit(12, { resets_at: at(24, 14) })] };
  const list = (...plans: Plan[]) => ftcCadRows({ plans, receivedAt: NOW }, models, NOW);
  const texts = (result: ReturnType<typeof list>) => result.rows.map(read);
  expect(texts(list(first, second))).toEqual([
    "Claude, this week: 62% left / until Mon 9:00",
    "Fable, this week: 41% left",
    "GPT, this week: 88% left / until Thu 24 Dec 14:00", // the test day is a Thursday
  ]);
  // Two limits of one plan say which is which.
  const shorter = { ...first, limits: [limit(38), limit(65, { window: "session", resets_at: at(17, 18, 5) })] };
  expect(texts(list(shorter))).toEqual(["Claude, this week: 62% left / until Mon 9:00", "Claude, until 18:05: 35% left"]);
  // A model that the list does not know keeps its own name.
  const alone = ftcCadRows({ plans: [first], receivedAt: NOW }, [], NOW);
  expect(alone.rows.map(({ label }) => label)).toEqual(["Claude, this week", "fable, this week"]);
  expect(list(first, second)).toMatchObject({ title: "Left on your plans", checked: "Checked 4 min ago." });

  const session = { ...second, age_s: 7200, limits: [limit(5, { window: "session", resets_at: null })] };
  expect(texts(list(session))).toEqual(["GPT, 5 hours: 95% left"]);
  expect(list(first, session)).toMatchObject({ checked: "Checked: Claude 4 min ago, GPT 2 h ago." });
  const unknown = { ...second, age_s: null, checked_at: null, limits: [] };
  expect(texts(list(unknown))).toEqual(["GPT / usage not known"]);
  expect(list(unknown).checked).toBe("");
  // With shares, a plan that can't be read is "not known" among the plans.
  expect(list({ ...first, share: 50 }, { ...unknown, share: 50 })).toMatchObject({
    plans: "Your plans: Claude 62% left · GPT not known",
  });
});

// ---- the same words as the server's (protocol/fixtures/words/share.json, server/tests/test_words.py) ----

interface WindowCase {
  window: Limit["window"];
  end: string | null;
  words: string;
}
interface UsedUpCase {
  share: number;
  name: string;
  window: Limit["window"];
  end: string | null;
  text: string;
}
const WORDS: { windows: WindowCase[]; used_up: UsedUpCase[] } = JSON.parse(
  readFileSync(new URL("../../../protocol/fixtures/words/share.json", import.meta.url), "utf8"),
);

test.for(WORDS.windows)("the window $window, ending $end, has the server's words", ({ window, end, words }) => {
  expect(windowWords(window, end)).toBe(words);
});

test.for(WORDS.used_up)("a used up share reads as the server's: $text", ({ share, name, window, end, text }) => {
  expect(usedUpWords(share, name, window, end)).toBe(text);
});
