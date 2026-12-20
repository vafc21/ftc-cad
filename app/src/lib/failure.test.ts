import { afterEach, beforeEach, expect, test, vi } from "vitest";
import { MODELS } from "../testingServer";
import { failureOf, isLimit } from "./failure";
import type { Refusal } from "./protocol";
import { toModels } from "./serverClient";
import { type Limit, type Plan, type Usage, refusalText, shareUsedUp } from "./usage";

const models = toModels(MODELS);
/** Thursday 17 December 2026, 14:10 on this computer. */
const NOW = new Date(2026, 11, 17, 14, 10).getTime();
const at = (day: number, hour: number, minute = 0) => new Date(2026, 11, day, hour, minute).toISOString();

beforeEach(() => void vi.useFakeTimers({ now: NOW }));
afterEach(() => void vi.useRealTimers());

const usage = (limits: Limit[], cli = "claude"): Usage => ({
  plans: [{ cli, label: cli === "claude" ? "Claude" : "GPT", checked_at: new Date(NOW - 60_000).toISOString(), age_s: 60, limits }],
  receivedAt: NOW,
});
const failed = (reason: string, model = "opus", plans: Usage | null = null) =>
  failureOf({ reason, model, endedAt: NOW }, models, plans, NOW);

test("a used up plan gets the app's own sentence, with the time from the program's text", () => {
  expect(failed("You've hit your session limit · resets 3:45pm")).toEqual({
    lead: "Failed:",
    text: "the Claude plan is used up until 15:45. Pick a GPT model, or wait until then.",
    isLimit: true,
  });
  expect(failed("5-hour limit reached ∙ resets 9am").text).toBe(
    "the Claude plan is used up until Fri 9:00. Pick a GPT model, or wait until then.",
  );
  expect(failed("You've hit your usage limit. Try again in 2 hours 13 minutes.", "gpt-6.2-sol").text).toBe(
    "the GPT plan is used up until 16:23. Pick a Claude model, or wait until then.",
  );
  expect(failed("Usage limit reached. Try again at 18:05.", "gpt-6.2-sol").text).toBe(
    "the GPT plan is used up until 18:05. Pick a Claude model, or wait until then.",
  );
});

test("the usage answer tells the time better than the program's text", () => {
  const used = usage([
    { window: "session", model: null, used_percent: 100, resets_at: at(17, 15, 50) },
    { window: "week", model: null, used_percent: 40, resets_at: at(21, 9) },
  ]);
  expect(failed("You've hit your session limit · resets 3:45pm", "opus", used).text).toBe(
    "the Claude plan is used up until 15:50. Pick a GPT model, or wait until then.",
  );
  // Fable's own limit is used up, the plan's is not.
  const fable = usage([{ window: "week", model: "fable", used_percent: 100, resets_at: at(21, 9) }]);
  expect(failed("Weekly limit reached", "fable", fable).text).toBe(
    "the Claude plan is used up until Mon 9:00. Pick a GPT model, or wait until then.",
  );
});

test("without a time it says to try again later", () => {
  expect(failed("Claude AI usage limit reached").text).toBe(
    "the Claude plan is used up. Pick a GPT model, or try again later.",
  );
  // A time that has passed tells nothing.
  const old = usage([{ window: "session", model: null, used_percent: 100, resets_at: at(17, 9) }]);
  expect(failed("rate limit", "opus", old).text).toBe("the Claude plan is used up. Pick a GPT model, or try again later.");
});

test("a model that the app doesn't know, or a single plan, is said plainly", () => {
  expect(failureOf({ reason: "usage limit reached", endedAt: NOW }, models, null, NOW).text).toBe(
    "the plan is used up. Pick another model, or try again later.",
  );
  const claudeOnly = models.filter(({ cli }) => cli === "claude");
  expect(failureOf({ reason: "usage limit reached", model: "opus", endedAt: NOW }, claudeOnly, null, NOW).text).toBe(
    "the Claude plan is used up. Pick another model, or try again later.",
  );
});

test("the server's own sentences are never taken for a used up plan", () => {
  for (const reason of [
    "The design has an error on line 6: the arm reached the 18 inch size limit",
    "The design has an error: rate limit of the gears",
    "Something went wrong on the server.",
    "Claude Code could not be started on the server.",
    "The assistant stopped without saying why.",
    "Laptop was offline for 30 minutes",
    "The server was restarted.",
  ]) {
    expect(failed(reason), reason).toMatchObject({ lead: "Failed.", isLimit: false });
  }
  expect(failed("The design has an error on line 6: the arm reached the 18 inch size limit").text).toBe(
    "The design has an error on line 6: the arm reached the 18 inch size limit. Pick another model or try again.",
  );
});

test("the server's sentences about positions and the AI are never taken for a used up plan", () => {
  for (const reason of [
    "The AI is off for you. A mentor can tell you why.",
    "Builders and up can use the AI. Your position: No position yet.",
    "Builders and up can keep versions on the Jetson. Your position: No position yet.",
    "Mechanical leads and mentors can make a robot project. Your position: Builder.",
    "Only mentors can change the team. Your position: Mechanical lead.",
    // Words that would be a used up plan, after the server's own beginning.
    "The AI is off for you: its usage limit was reached.",
    "Builders and up can use the AI past the rate limit.",
    "Mechanical leads and mentors can go over the quota.",
    "Only mentors can see the weekly limit.",
  ]) {
    expect(isLimit(reason), reason).toBe(false);
    expect(failed(reason), reason).toMatchObject({ lead: "Failed.", isLimit: false });
  }
});

test("once the reset time has passed, it says the plan was used up", () => {
  const failedAt = NOW;
  const later = new Date(2026, 11, 17, 16, 0).getTime();
  const job = { reason: "You've hit your session limit · resets 3:45pm", model: "opus", endedAt: failedAt };
  expect(failureOf(job, models, null, later).text).toBe("the Claude plan was used up until 15:45. Try again.");
});

test("other failures keep their reason", () => {
  for (const reason of ["The prompt is too long for this model's context limit.", "The model broke."]) {
    expect(failed(reason)).toMatchObject({ lead: "Failed.", isLimit: false });
  }
  expect(failed("The model broke.").text).toBe("The model broke. Pick another model or try again.");
  expect(failed("").text).toBe("The job failed. Pick another model or try again.");
});

// ---- FTC CAD's share ----

const opus = models.find(({ id }) => id === "opus")!;
const fable = models.find(({ id }) => id === "fable")!;
const refused = (change: Partial<Refusal> = {}): Refusal => ({
  kind: "share_used",
  cli: "claude",
  share: 50,
  window: "week",
  model: null,
  used: 52,
  resets_at: at(21, 9),
  ...change,
});

test("a share refusal is never taken for a used up plan", () => {
  for (const reason of [
    "FTC CAD has used its 50% of Claude this week.",
    "FTC CAD has used its 50% of Fable in the 5 hours until 15:10.",
    "FTC CAD may not use GPT (share set to 0).",
    "FTC CAD can't check its share of Claude right now. Try again in a few minutes.",
    "FTC CAD has reached its weekly limit of Claude.", // words that would be a used up plan
  ]) {
    expect(isLimit(reason), reason).toBe(false);
    expect(failed(reason), reason).toMatchObject({ lead: "Not started:", text: reason, isLimit: false });
  }
  // In the fixed form it is said in the app's words, in this computer's time.
  const job = { reason: "FTC CAD has used its 50% of Claude this week.", model: "opus", refusal: refused(), endedAt: NOW };
  expect(failureOf(job, models, null, NOW)).toEqual({
    lead: "Not started:",
    text: "FTC CAD has used its 50% of Claude this week. Starts again Mon 9:00.",
    isLimit: false,
    isShare: true,
  });
});

test("the refusal names the model's own window: of Fable this week", () => {
  expect(refusalText(refused({ model: "fable" }), models, NOW)).toBe(
    "FTC CAD has used its 50% of Fable this week. Starts again Mon 9:00.",
  );
  expect(refusalText(refused({ model: "claude-nova-6" }), models, NOW)).toBe(
    "FTC CAD has used its 50% of claude-nova-6 this week. Starts again Mon 9:00.",
  );
  // The 5 hours name their end, so they need no "Starts again".
  expect(refusalText(refused({ window: "session", resets_at: at(17, 15, 10) }), models, NOW)).toBe(
    "FTC CAD has used its 50% of Claude in the 5 hours until 15:10.",
  );
  expect(refusalText(refused({ window: "other", resets_at: null }), models, NOW)).toBe(
    "FTC CAD has used its 50% of Claude in one of its limits.",
  );
  expect(refusalText(refused({ cli: "codex", share: 60, resets_at: at(22, 8) }), models, NOW)).toBe(
    "FTC CAD has used its 60% of GPT this week. Starts again Tue 8:00.",
  );
  expect(refusalText({ kind: "share_used", cli: "claude", share: 0 }, models, NOW)).toBe(
    "FTC CAD may not use Claude (share set to 0).",
  );
  expect(refusalText({ kind: "share_unknown", cli: "claude", share: 50 }, models, NOW)).toBe(
    "FTC CAD can't check its share of Claude right now. Try again in a few minutes.",
  );
});

/** Both plans, read a minute ago, with FTC CAD's shares. */
const shares = (claude: Partial<Plan>, gpt: Partial<Plan> = {}): Usage => {
  const plan = (cli: string, label: string, change: Partial<Plan>): Plan => ({
    cli,
    label,
    checked_at: new Date(NOW - 60_000).toISOString(),
    age_s: 60,
    share: 50,
    limits: [{ window: "week", model: null, used_percent: 30, resets_at: at(cli === "claude" ? 21 : 22, cli === "claude" ? 9 : 8), ftccad_used: 10 }],
    ...change,
  });
  return { plans: [plan("claude", "Claude", claude), plan("codex", "GPT", gpt)], receivedAt: NOW };
};
const week = (used: number, change: Partial<Limit> = {}): Limit => ({
  window: "week",
  model: null,
  used_percent: 60,
  resets_at: at(21, 9),
  ftccad_used: used,
  ...change,
});

test("the hint before sending says whose share is used and what can be done", () => {
  const claudeUsed = shares({ limits: [week(50)] });
  expect(shareUsedUp(claudeUsed, opus, models, NOW)).toBe(
    "FTC CAD has used its 50% of Claude this week. Starts again Mon 9:00. Pick a GPT model, or change the share on the Jetson.",
  );
  expect(shareUsedUp(shares({ share: 0 }), opus, models, NOW)).toBe(
    "FTC CAD may not use Claude (share set to 0). Pick a GPT model, or change the share on the Jetson.",
  );
  // Fable's own week; Opus is not stopped by it, so it is named first.
  const fableUsed = shares({ limits: [week(20), week(55, { model: "fable" })] });
  expect(shareUsedUp(fableUsed, fable, models, NOW)).toBe(
    "FTC CAD has used its 50% of Fable this week. Starts again Mon 9:00. Pick another Claude model, such as Opus, or a GPT model.",
  );
  expect(shareUsedUp(fableUsed, opus, models, NOW)).toBeNull();
  // Nothing to say below the share, at share 100, and without numbers.
  expect(shareUsedUp(shares({ limits: [week(49)] }), opus, models, NOW)).toBeNull();
  expect(shareUsedUp(shares({ share: 100, limits: [week(100, { used_percent: 100 })] }), opus, models, NOW)).toBeNull();
  expect(shareUsedUp(null, opus, models, NOW)).toBeNull();
  // Only one plan: nothing else to pick.
  const claudeOnly = models.filter(({ cli }) => cli === "claude");
  expect(shareUsedUp(claudeUsed, opus, claudeOnly, NOW)).toBe(
    "FTC CAD has used its 50% of Claude this week. Starts again Mon 9:00. Change the share on the Jetson.",
  );
});

test("with both plans used the hint names both times", () => {
  const both = shares({ limits: [week(50)] }, { limits: [week(60, { resets_at: at(22, 8) })] });
  const said = "Both plans' shares are used. Claude starts again Mon 9:00, GPT Tue 8:00.";
  expect(shareUsedUp(both, opus, models, NOW)).toBe(said);
  expect(shareUsedUp(both, models.find(({ cli }) => cli === "codex")!, models, NOW)).toBe(
    "Both plans' shares are used. GPT starts again Tue 8:00, Claude Mon 9:00.",
  );
  // A plan at share 0 does not start again by time.
  expect(shareUsedUp(shares({ limits: [week(50)] }, { share: 0 }), opus, models, NOW)).toBe(
    "Both plans' shares are used. Claude starts again Mon 9:00.",
  );
});

test("a window without a reset time says no 'Starts again'", () => {
  const noEnd = shares({ limits: [week(50, { resets_at: null })] });
  expect(shareUsedUp(noEnd, opus, models, NOW)).toBe(
    "FTC CAD has used its 50% of Claude this week. Pick a GPT model, or change the share on the Jetson.",
  );
  expect(shareUsedUp(shares({ limits: [week(50, { resets_at: null })] }, { share: 0 }), opus, models, NOW)).toBe(
    "Both plans' shares are used.",
  );
  expect(refusalText(refused({ resets_at: null }), models, NOW)).toBe("FTC CAD has used its 50% of Claude this week.");
  const job = { reason: "FTC CAD has used its 50% of Claude this week.", refusal: refused({ resets_at: null }), endedAt: NOW };
  expect(failureOf(job, models, null, NOW).text).toBe("FTC CAD has used its 50% of Claude this week.");
});

test("a window that has started again since the reading does not stop anything", () => {
  const over = shares({ limits: [week(50, { resets_at: at(17, 14) })] });
  expect(shareUsedUp(over, opus, models, NOW)).toBeNull();
});

test("with Fable's week and GPT used up, the hint names Opus, not the Jetson", () => {
  const fableAndGpt = shares({ limits: [week(20), week(55, { model: "fable" })] }, { limits: [week(60, { resets_at: at(22, 8) })] });
  expect(shareUsedUp(fableAndGpt, fable, models, NOW)).toBe(
    "FTC CAD has used its 50% of Fable this week. Starts again Mon 9:00. Pick another Claude model, such as Opus.",
  );
  // Only a model of the other plan is free.
  const gptOnly = shares({ limits: [week(50)] });
  expect(shareUsedUp(gptOnly, fable, models, NOW)).toBe(
    "FTC CAD has used its 50% of Claude this week. Starts again Mon 9:00. Pick a GPT model, or change the share on the Jetson.",
  );
});

test("a refusal whose time has passed says that the share started again", () => {
  const later = new Date(2026, 11, 21, 9, 2).getTime();
  expect(refusalText(refused(), models, later)).toBe("FTC CAD's share of Claude started again at 9:00.");
  expect(refusalText(refused({ model: "fable", window: "session", resets_at: at(17, 15, 10) }), models, at17(15, 11))).toBe(
    "FTC CAD's share of Fable started again at 15:10.",
  );
  const job = { reason: "FTC CAD has used its 50% of Claude this week.", refusal: refused(), endedAt: NOW };
  expect(failureOf(job, models, null, later).text).toBe("FTC CAD's share of Claude started again at 9:00.");
});

const at17 = (hour: number, minute: number) => new Date(2026, 11, 17, hour, minute).getTime();
