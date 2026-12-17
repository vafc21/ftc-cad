import { expect, test } from "vitest";
import type { Report } from "../lib/engine";
import type { JobState, ServerMessage } from "../lib/protocol";
import {
  type SessionEvent,
  type SessionState,
  type Sessions,
  failureText,
  isBusy,
  reduce,
  shownSource,
} from "./session";

const A = "0b7e9c3a-52d1-4f8e-a6b4-7c2d9e1f3a85";
const B = "1c8fad4b-63e2-4a9f-b7c5-8d3eaf204b96";
const JOB = "4f6b1c52-8a0e-4d2b-9c7a-3e5d1b9f2a60";
const JOB_2 = "5a7c2d63-9b1f-4e3c-8d8b-4f6e2caf3b71";

const report: Report = { sizes: {}, total_size: [60, 40, 6], parts: [], holes: [], poses: [], connections: 0 };

const opened = (projectId: string, n: number, source: string): SessionEvent => ({
  type: "opened",
  project: { id: projectId, name: projectId === A ? "Claw" : "Arm" },
  version: { n, source },
});
const message = (message: ServerMessage): SessionEvent => ({ type: "message", message }) as SessionEvent;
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
  { type: "sent", projectId: A },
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
  const session = run([...proposed, { type: "keeping", projectId: A }, { type: "kept", projectId: A, n: 2 }])[A];
  expect(session).toMatchObject({ version: 2, source: "new", job: { settled: "kept", keptAs: 2 } });
  expect(session.proposal).toBeUndefined();
  expect(shownSource(session)).toBe("new");
});

test("Undo brings back the version before", () => {
  const session = run([...proposed, { type: "undone", projectId: A }])[A];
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
])("the reason %j reads as %j", ([reason, expected]) => expect(failureText(reason)).toBe(expected));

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
  // In the order of the server's messages after a reconnect.
  expect(run([state("done"), text("all of it", true), proposal()], all)).toEqual(all);
});

test.for<SessionEvent>([{ type: "undone", projectId: A }, { type: "kept", projectId: A, n: 2 }])(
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
  const undone = run([...proposed, { type: "undone", projectId: A }]);
  const next = run(
    [
      { type: "typed", projectId: A, text: "thicker" },
      { type: "sent", projectId: A },
      state("queued", { job: JOB_2 }),
    ],
    undone,
  );
  expect(next[A].earlier).toMatchObject([{ id: JOB, message: "make a plate", text: "I'll make it.", settled: "undone" }]);
  expect(next[A].job).toMatchObject({ id: JOB_2, message: "thicker", state: "queued", text: "" });
  expect(run([state("failed", { reason: "late" }), text("late"), proposal()], next)).toEqual(next);
});

test("a version from another laptop does not touch an open change, and Undo then shows it", () => {
  const after = run([...proposed, opened(A, 2, "from the other laptop")]);
  expect(after[A]).toMatchObject({ version: 2, proposal: { source: "new", baseVersion: 1 } });
  expect(shownSource(after[A])).toBe("new");
  const session = run([{ type: "undone", projectId: A }], after)[A];
  expect(shownSource(session)).toBe("from the other laptop");
});

test("if the newest version is the open change, it was kept and only the answer got lost", () => {
  const keeping = run([
    ...proposed,
    { type: "keeping", projectId: A },
    { type: "notKept", projectId: A, notice: "No answer.", isUnsure: true },
  ]);
  expect(keeping[A]).toMatchObject({ notice: "No answer.", proposal: { source: "new", isKeeping: false } });
  const session = run([opened(A, 2, "new")], keeping)[A];
  expect(session).toMatchObject({ version: 2, source: "new", job: { settled: "kept", keptAs: 2 } });
  expect(session.proposal).toBeUndefined();
  expect(session.notice).toBeUndefined();
});

test("an older answer never replaces a newer version", () => {
  expect(run([opened(A, 3, "three"), opened(A, 2, "two")])[A]).toMatchObject({ version: 3, source: "three" });
  const kept = run([...proposed, opened(A, 5, "five"), { type: "kept", projectId: A, n: 2 }])[A];
  expect(kept).toMatchObject({ version: 5, source: "five" });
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
    { type: "sent", projectId: A },
    state("running"),
    text(odd),
  ])[A];
  expect(session).toMatchObject({ source: odd, job: { message: odd, text: odd } });
});
