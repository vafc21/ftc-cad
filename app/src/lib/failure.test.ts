import { afterEach, beforeEach, expect, test, vi } from "vitest";
import { MODELS } from "../testingServer";
import { failureOf } from "./failure";
import { toModels } from "./serverClient";
import type { Limit, Usage } from "./usage";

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
