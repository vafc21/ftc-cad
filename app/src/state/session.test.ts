import { expect, test } from "vitest";
import type { Report } from "../lib/engine";
import { otherFailureText } from "../lib/failure";
import type { JobState, Refusal, ServerMessage } from "../lib/protocol";
import {
  type SessionEvent,
  type SessionState,
  type Sessions,
  type Step,
  baseReport,
  isBusy,
  isStillInBox,
  reduce,
  shownSource,
} from "./session";

const A = "0b7e9c3a-52d1-4f8e-a6b4-7c2d9e1f3a85";
const B = "1c8fad4b-63e2-4a9f-b7c5-8d3eaf204b96";
const JOB = "4f6b1c52-8a0e-4d2b-9c7a-3e5d1b9f2a60";
const JOB_2 = "5a7c2d63-9b1f-4e3c-8d8b-4f6e2caf3b71";

const report: Report = { sizes: {}, total_size: [60, 40, 6], parts: [], holes: [], poses: [], connections: 0 };

const project = (id: string) => ({ id, name: id === A ? "Claw" : "Arm" });
const opened = (projectId: string, n: number, source: string): SessionEvent => ({
  type: "opened",
  project: project(projectId),
  version: { n, source },
});
const lookedUp = (n: number, source: string): SessionEvent => ({
  type: "lookedUp",
  project: project(A),
  version: { n, source },
});
const message = (message: ServerMessage, at = 0) => ({ type: "message", message, at }) as SessionEvent;
const atMinute = (minute: number, event: SessionEvent) => ({ ...event, at: minute * 60_000 }) as SessionEvent;
const state = (value: JobState, { job = JOB, project = A, reason }: { job?: string; project?: string; reason?: string } = {}) =>
  message({ type: "job.state", job_id: job, project_id: project, state: value, reason });
const text = (value: string, reset = false, job = JOB) =>
  message({ type: "job.text", job_id: job, text: value, reset });
const proposal = (source = "new", { job = JOB, project = A } = {}) =>
  message({ type: "job.proposal", job_id: job, project_id: project, base_version: 1, source, report });

const run = (events: SessionEvent[], from: Sessions = {}) => events.reduce(reduce, from);
const sent: SessionEvent[] = [
  opened(A, 1, "old"),
  { type: "typed", projectId: A, text: "make a plate" },
  { type: "sent", projectId: A, model: "opus", effort: "high" },
];
const proposed = [...sent, state("queued"), state("running"), text("I'll make "), text("it."), proposal(), state("done")];

test("a job shows its message, its text and its state, and then offers its change", () => {
  let session = run([...sent, state("queued"), state("running"), text("I'll make "), text("it.")])[A];
  expect(session.job).toMatchObject({ id: JOB, message: "make a plate", state: "running", text: "I'll make it." });
  expect(session).toMatchObject({ draft: "", version: 1, source: "old" });
  expect(isBusy(session)).toBe(true);
  expect(shownSource(session)).toBe("old");

  session = run(proposed)[A];
  expect(session.proposal).toMatchObject({ source: "new", report, baseVersion: 1 });
  expect(session.job?.state).toBe("done");
  expect(isBusy(session)).toBe(false);
  expect(shownSource(session)).toBe("new");
  expect(session.source).toBe("old"); // not kept yet
});

test("Keep makes the change the newest version", () => {
  const session = run([...proposed, { type: "keeping", projectId: A, jobId: JOB, on: 1 }, { type: "kept", projectId: A, jobId: JOB, n: 2 }])[A];
  expect(session).toMatchObject({ version: 2, source: "new", job: { settled: "kept", keptAs: 2 } });
  expect(session.proposal).toBeUndefined();
  expect(shownSource(session)).toBe("new");
});

test("Undo brings back the version before", () => {
  const session = run([...proposed, { type: "undone", projectId: A, jobId: JOB }])[A];
  expect(session).toMatchObject({ version: 1, source: "old", job: { settled: "undone" } });
  expect(session.proposal).toBeUndefined();
  expect(shownSource(session)).toBe("old");
});

test("a failed job says why, and the design stays as it was", () => {
  const session = run([...sent, state("running"), text("Half"), state("failed", { reason: "Out of luck" })])[A];
  expect(session.job).toMatchObject({ state: "failed", reason: "Out of luck", text: "Half" });
  expect(isBusy(session)).toBe(false);
  expect(session.proposal).toBeUndefined();
  expect(shownSource(session)).toBe("old");
});

test.for([
  ["Out of luck", "Out of luck. Pick another model or try again."],
  ["The server was restarted.", "The server was restarted. Pick another model or try again."],
  ["Is it on? ", "Is it on? Pick another model or try again."],
  ["resets 3:45pm…", "resets 3:45pm… Pick another model or try again."],
  [undefined, "The job failed. Pick another model or try again."],
  ["  ", "The job failed. Pick another model or try again."],
])("the reason %j reads as %j", ([reason, expected]) => expect(otherFailureText(reason)).toBe(expected));

test("a stopped job ends without a reason", () => {
  const running = run([...sent, state("running"), { type: "stopping", projectId: A }]);
  expect(running[A].job?.isStopping).toBe(true);
  const session = run([state("stopped")], running)[A];
  expect(session.job).toMatchObject({ state: "stopped", isStopping: false });
  expect(isBusy(session)).toBe(false);
  expect(shownSource(session)).toBe("old");
});

test("after a lost connection Stop can be pressed again", () => {
  const session = run([...sent, state("running"), { type: "stopping", projectId: A }, { type: "disconnected" }])[A];
  expect(session.job).toMatchObject({ state: "running", isStopping: false });
});

test("two projects never mix", () => {
  const both = run([
    ...sent,
    opened(B, 4, "arm"),
    state("running"),
    state("running", { job: JOB_2, project: B }),
    text("claw text"),
    text("arm text", false, JOB_2),
    state("failed", { reason: "arm reason", job: JOB_2, project: B }),
    proposal(),
  ]);
  expect(both[A].job).toMatchObject({ text: "claw text", state: "running", message: "make a plate" });
  expect(both[A].job?.reason).toBeUndefined();
  expect(both[B].job).toMatchObject({ text: "arm text", reason: "arm reason" });
  expect(both[B].job?.message).toBeUndefined();
  expect(both[B].proposal).toBeUndefined();
  expect(shownSource(both[B])).toBe("arm");
});

test("a job that the app did not start makes a session of its own", () => {
  const sessions = run([state("done"), text("whole text", true), proposal()]);
  expect(sessions[A]).toMatchObject({ version: null, source: null, job: { text: "whole text" } });
  const session = run([opened(A, 1, "old")], sessions)[A];
  expect(session).toMatchObject({ version: 1, source: "old", project: { name: "Claw" }, proposal: { source: "new" } });
});

test("text of an unknown job is ignored", () => {
  const before = run(sent);
  expect(run([text("whose?", true, JOB_2)], before)).toEqual(before);
});

test("what comes twice changes nothing", () => {
  const events = [state("queued"), state("running"), text("all of it", true), proposal(), state("done")];
  for (let count = 1; count <= events.length; count++) {
    const once = run([...sent, ...events.slice(0, count)]);
    expect(run([events[count - 1]], once)).toEqual(once);
  }
  const all = run([...sent, ...events]);
  expect(run([state("running")], all)).toEqual(all); // an ended job does not start again
  // In the order of the server's messages after a reconnect.
  expect(run([state("done"), text("all of it", true), proposal()], all)).toEqual(all);
});

test.for<SessionEvent>([{ type: "undone", projectId: A, jobId: JOB }, { type: "kept", projectId: A, jobId: JOB, n: 2 }])(
  "a job that was $type does not come back",
  (event) => {
    const after = run([...proposed, event]);
    expect(run([state("done"), text("I'll make it.", true), proposal()], after)).toEqual(after);
  },
);

test("a change that arrives after its job was read is still offered", () => {
  const read = run([state("done"), text("x", true), { type: "read", projectId: A }]);
  expect(read[A].job?.settled).toBe("read");
  const session = run([proposal()], read)[A];
  expect(session.proposal?.source).toBe("new");
  expect(session.job?.settled).toBeUndefined();
});

test("a failure that was read at once still gets its text, which comes after it", () => {
  const read = run([...sent, state("failed", { reason: "Limit" }), { type: "read", projectId: A }]);
  expect(run([text("I was about to", true)], read)[A].job).toMatchObject({ text: "I was about to", settled: "read" });
});

test("the next job puts the one before into the past, and its messages don't count any more", () => {
  const undone = run([...proposed, { type: "undone", projectId: A, jobId: JOB }]);
  const next = run(
    [
      { type: "typed", projectId: A, text: "thicker" },
      { type: "sent", projectId: A, model: "opus", effort: "high" },
      state("queued", { job: JOB_2 }),
    ],
    undone,
  );
  expect(next[A].earlier).toMatchObject([{ id: JOB, message: "make a plate", text: "I'll make it.", settled: "undone" }]);
  expect(next[A].job).toMatchObject({ id: JOB_2, message: "thicker", state: "queued", text: "" });
  expect(run([state("failed", { reason: "late" }), text("late"), proposal()], next)).toEqual(next);
});

test("a newer version is offered, and only the user loads it", () => {
  const after = run([opened(A, 1, "old"), lookedUp(2, "from the other laptop")]);
  expect(after[A]).toMatchObject({ version: 1, source: "old", newer: { n: 2, source: "from the other laptop" } });
  expect(shownSource(after[A])).toBe("old");
  expect(run([lookedUp(1, "old")], after)).toEqual(after); // an older answer that came late
  expect(run([lookedUp(3, "three")], after)[A].newer).toEqual({ n: 3, source: "three" });
  const latest = run([{ type: "gotLatest", projectId: A }], after)[A];
  expect(latest).toMatchObject({ version: 2, source: "from the other laptop" });
  expect(latest.newer).toBeUndefined();
  expect(run([opened(A, 2, "from the other laptop")], after)[A]).toEqual(latest); // opened again
});

test("looking up the version that is open offers nothing", () => {
  expect(run([opened(A, 2, "two"), lookedUp(2, "two")])[A].newer).toBeUndefined();
  expect(run([lookedUp(2, "two")])[A]).toMatchObject({ version: 2, source: "two" }); // nothing was open
});

test("a newer version does not touch an open change, and after Undo the version before stays", () => {
  const after = run([...proposed, lookedUp(2, "from the other laptop")]);
  expect(after[A]).toMatchObject({ version: 1, proposal: { source: "new", baseVersion: 1 } });
  expect(shownSource(after[A])).toBe("new");
  const session = run([{ type: "undone", projectId: A, jobId: JOB }], after)[A];
  expect(shownSource(session)).toBe("old");
  expect(session.newer?.n).toBe(2);
});

test("if the newest version is the open change, it was kept and only the answer got lost", () => {
  const keeping = run([
    ...proposed,
    { type: "keeping", projectId: A, jobId: JOB, on: 1 },
    { type: "notKept", projectId: A, jobId: JOB, notice: "No answer.", isUnsure: true },
  ]);
  expect(keeping[A]).toMatchObject({ notice: "No answer.", proposal: { source: "new", isKeeping: false } });
  for (const answer of [opened(A, 2, "new"), lookedUp(2, "new")]) {
    const session = run([answer], keeping)[A];
    expect(session).toMatchObject({ version: 2, source: "new", job: { settled: "kept", keptAs: 2 } });
    expect(session.proposal).toBeUndefined();
    expect(session.newer).toBeUndefined();
    expect(session.notice).toBeUndefined();
  }
});

test("an older answer never replaces a newer version", () => {
  expect(run([opened(A, 3, "three"), opened(A, 2, "two")])[A]).toMatchObject({ version: 3, source: "three" });
  const kept = run([...proposed, opened(A, 5, "five"), { type: "kept", projectId: A, jobId: JOB, n: 2 }])[A];
  expect(kept).toMatchObject({ version: 5, source: "five" });
  const offered = run([...proposed, lookedUp(5, "five"), { type: "kept", projectId: A, jobId: JOB, n: 2 }])[A];
  expect(offered).toMatchObject({ version: 2, source: "new", newer: { n: 5 } });
});

test("a message stays in the box until the server has taken it", () => {
  const sending = run(sent);
  expect(sending[A]).toMatchObject({ draft: "make a plate", isSending: true });
  expect(isBusy(sending[A])).toBe(true);
  const refused = run([{ type: "refused", notice: "The message is too long." }], sending);
  expect(refused[A]).toMatchObject({ draft: "make a plate", isSending: false, notice: "The message is too long." });
  expect(isBusy(refused[A])).toBe(false);
  expect(run([{ type: "typed", projectId: A, text: "shorter" }], refused)[A].notice).toBeUndefined();
});

test("a refusal only concerns the project whose message was sent", () => {
  const both = run([opened(B, 1, "arm"), ...sent, { type: "refused", notice: "No." }]);
  expect(both[A].notice).toBe("No.");
  expect(both[B].notice).toBeUndefined();
});

test("a job that shows up after the app gave up on it still takes its message", () => {
  const gaveUp = run([...sent, { type: "unanswered", notice: "Send it again." }]);
  expect(gaveUp[A]).toMatchObject({ draft: "make a plate", isSending: false, notice: "Send it again." });
  const session: SessionState = run([state("running")], gaveUp)[A];
  expect(session).toMatchObject({ draft: "", job: { message: "make a plate" } });
  expect(session.notice).toBeUndefined();

  const typedOn = run([{ type: "typed", projectId: A, text: "make a plate, please" }, state("running")], gaveUp)[A];
  expect(typedOn).toMatchObject({ draft: "make a plate, please", job: { message: "make a plate" } });
});

test("odd text arrives as it is", () => {
  const odd = 'Make it "96 mm"\nfor the café 🤖 </script>';
  const session = run([
    opened(A, 1, odd),
    { type: "typed", projectId: A, text: odd },
    { type: "sent", projectId: A, model: "opus", effort: "high" },
    state("running"),
    text(odd),
  ])[A];
  expect(session).toMatchObject({ source: odd, job: { message: odd, text: odd } });
});

test("a job that had ended before is not that of the message that was just sent", () => {
  const second: SessionEvent[] = [
    { type: "typed", projectId: A, text: "second" },
    { type: "sent", projectId: A, model: "opus", effort: "high" },
  ];
  const gaveUp = run([...sent, { type: "unanswered", notice: "Send it again." }, ...second]);
  // The first message had arrived, and the server tells of its job only now.
  const told = run([state("failed", { reason: "Limit" })], gaveUp)[A];
  expect(told).toMatchObject({ job: { message: "make a plate" }, isSending: true, draft: "second" });
  const both = run([state("failed"), state("queued", { job: JOB_2 })], gaveUp)[A];
  expect(both).toMatchObject({ earlier: [{ message: "make a plate" }], job: { message: "second" }, draft: "" });

  // The same right after the start of the app, when the server still tells of an old job.
  const old = run([...sent, state("failed")])[A];
  expect(old).toMatchObject({ isSending: true, job: { isWhole: false } });
  expect(old.job!.message).toBeUndefined();
  // After a reconnect, the job of the message can have any state.
  expect(run([...sent, { type: "disconnected" }, state("failed")])[A].job!.message).toBe("make a plate");
});

// ---- how a job went ----

const step = (callId: string, change: Partial<Step> = {}, job = JOB): SessionEvent => ({
  type: "stepped",
  projectId: A,
  jobId: job,
  step: { callId, tool: "run_design", isOk: true, pictures: 0, ...change },
});

test("a job knows its model, its steps and how long it took", () => {
  const { job } = run([
    ...sent,
    state("queued"),
    atMinute(5, state("running")),
    step("1", { isOk: false }),
    step("2"),
    step("2"), // the server asked again
    step("3", { tool: "take_pictures", pictures: 4 }),
    step("9", {}, JOB_2), // of a job that is not here
    atMinute(6, state("waiting_laptop")),
    atMinute(7, state("running")),
    atMinute(9, state("done")),
    atMinute(30, state("done")),
  ])[A];
  expect(job).toMatchObject({ isWhole: true, model: "opus", effort: "high", startedAt: 300_000, endedAt: 540_000 });
  expect(job!.steps.map(({ callId }) => callId)).toEqual(["1", "2", "3"]);
});

test("what the app did not see from the start has no times", () => {
  const { job } = run([state("running"), step("7"), atMinute(3, state("done"))])[A];
  expect(job).toMatchObject({ isWhole: false, steps: [{ callId: "7" }] });
  expect(job!.startedAt).toBeUndefined();
  expect(job!.endedAt).toBeUndefined();
});

test("a start or an end that came while the connection was away has no time", () => {
  const away: SessionEvent = { type: "disconnected" };
  const back = atMinute(20, state("running"));
  const running = run([...sent, state("queued"), atMinute(5, state("running")), away]);
  expect(run([atMinute(20, state("done"))], running)[A].job!.endedAt).toBeUndefined();
  expect(run([back, atMinute(21, state("done"))], running)[A].job).toMatchObject({ startedAt: 300_000, endedAt: 1_260_000 });
  expect(run([...sent, state("queued"), away, back])[A].job!.startedAt).toBeUndefined();
});

test("a Stop that came too late says nothing about the connection", () => {
  const { job } = run([
    ...sent,
    atMinute(1, state("running")),
    { type: "stopping", projectId: A },
    { type: "stopRefused" },
    atMinute(2, state("done")),
  ])[A];
  expect(job).toMatchObject({ isStopping: false, endedAt: 120_000 });
});

test("the report of the open version is kept, to compare a change with it", () => {
  const measured = (source: string): SessionEvent => ({ type: "measured", projectId: A, source, report: other });
  const other = { ...report, total_size: [1, 2, 3] as [number, number, number] };
  expect(run([...sent, measured("something else")])[A].report).toBeUndefined();
  const known = run([...sent, measured("old")]);
  expect(known[A].report).toBe(other);
  expect(run([opened(A, 1, "old")], known)[A].report).toBe(other); // the same version again
  expect(run([opened(A, 2, "newer")], known)[A].report).toBeUndefined();
  const kept = run([state("running"), proposal(), state("done"), { type: "kept", projectId: A, jobId: JOB, n: 2 }], known);
  expect(kept[A].report).toBe(report); // of the change
  expect(baseReport(run([state("running"), proposal()], known)[A])).toBe(other);
});

test("a change of an older version is not compared with the open one", () => {
  const sessions = run([opened(A, 3, "three"), { type: "measured", projectId: A, source: "three", report }, state("done"), proposal()]);
  expect(baseReport(sessions[A])).toBeNull(); // the change is based on version 1
});

// ---- refused at FTC CAD's share when its turn came ----

const USED: Refusal = { kind: "share_used", cli: "claude", share: 50, window: "week", model: null, used: 50, resets_at: null };
const UNKNOWN: Refusal = { kind: "share_unknown", cli: "claude", share: 50 };
const refusedAtTurn = (refusal: Refusal | null, reason = "FTC CAD has used its 50% of Claude this week.") =>
  message({ type: "job.state", job_id: JOB, project_id: A, state: "failed", reason, refusal });

test("a job refused when its turn comes puts its message back into an empty box", () => {
  const queued = run([...sent, state("queued"), state("checking")]);
  expect(queued[A]).toMatchObject({ draft: "", job: { state: "checking" } });
  expect(isBusy(queued[A])).toBe(true);
  const session = run([refusedAtTurn(USED)], queued)[A];
  expect(session).toMatchObject({ draft: "make a plate", job: { state: "failed", refusal: USED } });
  expect(isStillInBox(session)).toBe(true);
  expect(session.canRetry).toBeFalsy();
  expect(isBusy(session)).toBe(false);
  // A box of spaces counts as empty.
  expect(run([{ type: "typed", projectId: A, text: " \n" }, refusedAtTurn(USED)], queued)[A].draft).toBe("make a plate");
  // Once it is changed, the sentence is left out.
  expect(isStillInBox(run([{ type: "typed", projectId: A, text: "make a plate!" }], { [A]: session })[A])).toBe(false);
  // The end comes again after a reconnect: the box is left as it is.
  const emptied = run([{ type: "typed", projectId: A, text: "" }, refusedAtTurn(USED)], { [A]: session })[A];
  expect(emptied.draft).toBe("");
});

test("a new message typed meanwhile is not overwritten, and the box sentence is left out", () => {
  const typed = run([...sent, state("queued"), { type: "typed", projectId: A, text: "and a hole" }]);
  for (const refusal of [USED, UNKNOWN]) {
    const session = run([refusedAtTurn(refusal)], typed)[A];
    expect(session.draft).toBe("and a hole");
    expect(isStillInBox(session)).toBe(false);
    expect(session.canRetry).toBeFalsy(); // Try again would send the new message
  }
});

test("Try again after 'can't check' is offered while the box holds that message", () => {
  const can = "FTC CAD can't check its share of Claude right now. Try again in a few minutes.";
  const session = run([...sent, state("queued"), state("checking"), refusedAtTurn(UNKNOWN, can)])[A];
  expect(session).toMatchObject({ draft: "make a plate", canRetry: true });
  expect(isStillInBox(session)).toBe(true);
  const again = run([{ type: "sent", projectId: A, model: "opus", effort: "high" }], { [A]: session })[A];
  expect(again).toMatchObject({ isSending: true, sent: { message: "make a plate" } });
  expect(again.canRetry).toBeFalsy();
  expect(run([{ type: "typed", projectId: A, text: "other" }], { [A]: session })[A].canRetry).toBeFalsy();
  // Refused at once: the message is still in the box.
  const atOnce = run([...sent, { type: "refused", notice: "Not started: ...", canRetry: true }])[A];
  expect(atOnce).toMatchObject({ draft: "make a plate", canRetry: true, notice: "Not started: ..." });
  expect(run([{ type: "typed", projectId: A, text: "x" }], { [A]: atOnce })[A].canRetry).toBeFalsy();
});

test("a refusal after a restart of the server has only its reason, and still puts the message back", () => {
  const can = "FTC CAD can't check its share of Claude right now. Try again in a few minutes.";
  const session = run([...sent, state("queued"), refusedAtTurn(null, can)])[A];
  expect(session).toMatchObject({ draft: "make a plate", canRetry: true, job: { state: "failed", reason: can } });
  expect(session.job!.refusal).toBeUndefined();
  // Other failures leave the box alone, as before.
  const other = run([...sent, state("queued"), state("failed", { reason: "The model broke." })])[A];
  expect(other.draft).toBe("");
  expect(isStillInBox(other)).toBe(false);
});

// ---- helpers ----

const helper = (number: number, change: { state?: "working" | "done"; tools?: string[]; text?: string; task?: string } = {}, job = JOB) =>
  message({ type: "job.helper", job_id: job, number, task: `part ${number}`, state: "working", tools: [], text: "", ...change });

test("job.helper parses, and a newer one replaces the older of the same number", () => {
  const { job } = run([
    ...sent,
    state("running"),
    helper(2),
    helper(1),
    helper(1, { tools: ["read_design"] }),
    text("I'll make it."),
    helper(1, { state: "done", tools: ["read_design", "take_pictures"], text: "40 mm apart." }),
    helper(3, {}, JOB_2), // of a job that is not here
  ])[A];
  expect(job!.helpers).toEqual([
    { number: 1, task: "part 1", state: "done", tools: ["read_design", "take_pictures"], text: "40 mm apart." },
    { number: 2, task: "part 2", state: "working", tools: [], text: "" },
  ]);
  expect(job!.text).toBe("I'll make it."); // a helper's text never goes into the job's own
  expect(job!.steps).toEqual([]);
});

test("helpers come again after a reconnect without changing anything, and a new job starts without them", () => {
  const events = [state("running"), helper(1, { state: "done", tools: ["run_design"], text: "ok" }), state("done")];
  const all = run([...sent, ...events]);
  expect(run([state("done"), text("", true), ...events.slice(1, 2)], all)).toEqual(all);
  const next = run(
    [{ type: "typed", projectId: A, text: "again" }, { type: "sent", projectId: A, model: "opus", effort: "high" }, state("running", { job: JOB_2 })],
    all,
  )[A];
  expect(next.job!.helpers).toEqual([]);
  expect(next.earlier[0].helpers).toHaveLength(1);
});
