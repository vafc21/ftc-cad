import { clearMocks } from "@tauri-apps/api/mocks";
import reports from "../lib/fixtures/reports.json";
import { useSyncExternalStore } from "react";
import { afterEach, beforeEach, expect, test, vi } from "vitest";
import { commands, page, userEvent } from "vitest/browser";
import { render } from "vitest-browser-react";
import "../App.css";
import type { Report } from "../lib/engine";
import type { JobState, ServerMessage } from "../lib/protocol";
import type { Settings } from "../lib/settings";
import { moment } from "../lib/usage";
import { shownSource } from "../state/session";
import { Workspace, openSession } from "../state/workspace";
import { CLAW, FakeServer, JOB, JOB_2, json, plansNow, proposalFor, savedSettings } from "../testingServer";
import { frames } from "../testing";
import { AssistantPanel } from "./AssistantPanel";

let server: FakeServer;
let settings: Settings;
let workspace: Workspace;
const openJoin = vi.fn();
const openProjects = vi.fn();

beforeEach(async () => {
  await page.viewport(1366, 768);
  server = new FakeServer();
  server.projects = [{ id: CLAW, name: "Claw", versions: ["claw 1"] }];
  settings = savedSettings(server);
  server.install((command) => (command === "load_settings" ? settings : null));
  openJoin.mockReset();
  openProjects.mockReset();
});

afterEach(() => {
  workspace.stop();
  clearMocks();
});

/** The 3D view shows what is open at once. */
const seen = (state: ReturnType<Workspace["getState"]>) => {
  const session = openSession(state);
  const source = session && shownSource(session);
  return session && source !== null ? { id: session.project.id, source, step: "shown" as const } : null;
};

function Panel() {
  const state = useSyncExternalStore(workspace.subscribe, workspace.getState);
  return (
    <div className="app">
      <AssistantPanel state={state} workspace={workspace} view={seen(state)} onJoin={openJoin} onProjects={openProjects} />
    </div>
  );
}

const runDesign = vi.fn();
const takePictures = vi.fn();

async function start() {
  runDesign.mockReset().mockResolvedValue({ report: reports.plate, glb: new ArrayBuffer() });
  takePictures.mockReset().mockResolvedValue([{ view: "iso", png_base64: "" }, { view: "top", png_base64: "" }]);
  workspace = new Workspace({ runDesign, takePictures });
  workspace.start();
  const screen = await render(<Panel />);
  await vi.waitFor(() => expect(["none", "on", "off", "bad_key"]).toContain(workspace.getState().connection));
  return screen;
}
async function opened() {
  const screen = await start();
  await expect.element(message).toBeVisible();
  return screen;
}

const message = page.getByRole("textbox", { name: "Message" });
const sendButton = page.getByRole("button", { name: "Send" });
const stopButton = page.getByRole("button", { name: "Stop" });

const state = (value: JobState, reason?: string): ServerMessage => ({
  type: "job.state",
  job_id: JOB,
  project_id: CLAW,
  state: value,
  reason,
});
const toolCall = (tool: string, number: number, source = "new"): ServerMessage => ({
  type: "tool.call",
  call_id: `a91c3e7d-6b24-4c58-8f10-${String(number).padStart(12, "0")}`,
  job_id: JOB,
  project_id: CLAW,
  tool,
  source,
});
const strip = () => document.querySelector(".strip")!;
const chat = page.getByRole("log");
const keep = page.getByRole("button", { name: "Keep" });
const undo = page.getByRole("button", { name: "Undo" });
const primaries = () => [...document.querySelectorAll("button.primary")].map((button) => button.textContent);

async function send(words: string) {
  await message.fill(words);
  await sendButton.click();
  await vi.waitFor(() => expect(openSession(workspace.getState())!.isSending).toBe(true));
}

const text = (value: string): ServerMessage => ({ type: "job.text", job_id: JOB, text: value });

test("the Send button is disabled while a job runs, and Stop is there", async () => {
  await opened();
  await message.fill("make a plate");
  await expect.element(sendButton).toBeEnabled();
  expect(stopButton.query()).toBeNull();
  await sendButton.click();
  await expect.element(sendButton).toBeDisabled();
  server.send(state("queued"), state("running"));
  await expect.element(page.getByText("make a plate")).toBeVisible();
  await expect.element(message).toHaveValue("");
  await message.fill("and then");
  for (const running of ["queued", "running", "waiting_laptop"] as const) {
    server.send(state(running));
    await expect.element(sendButton).toBeDisabled();
    await expect.element(stopButton).toBeEnabled();
  }
  await stopButton.click();
  expect(server.receivedOf("job.stop")).toEqual([{ type: "job.stop", job_id: JOB }]);
  await expect.element(page.getByText("Stopping")).toBeVisible();
  server.send(state("stopped"));
  await expect.element(chat.getByText("Stopped. Nothing was changed, still version 1.")).toBeVisible();
  await expect.element(sendButton).toBeEnabled();
  expect(stopButton.query()).toBeNull();
});

test("after Stop and after Use this message again, the message box has the focus", async () => {
  await opened();
  await send("make a plate");
  server.send(state("running"));
  await expect.element(stopButton).toBeEnabled();
  stopButton.element().focus();
  await userEvent.keyboard("{Enter}");
  expect(server.receivedOf("job.stop")).toHaveLength(1);
  await expect.element(message).toHaveFocus();
  server.send(state("failed", "The model broke."));
  const again = page.getByRole("button", { name: "Use this message again" });
  await expect.element(again).toBeVisible();
  again.element().focus();
  await userEvent.keyboard("{Enter}");
  await expect.element(message).toHaveValue("make a plate");
  await expect.element(message).toHaveFocus();
});

test("a used up plan is told in the app's own words and 24-hour time, and the program's text goes to the log", async () => {
  const log = vi.spyOn(console, "info").mockReturnValue();
  await opened();
  await send("make a plate");
  const said = "You've hit your session limit · resets 3:45pm";
  server.send(state("running"), state("failed", said));
  const alert = page.getByRole("alert");
  await expect.element(alert).toHaveTextContent(/^Failed: the Claude plan is used up until (\w{3} )?15:45\. Pick a GPT model, or wait until then\.$/);
  expect(alert.element().textContent).not.toContain("3:45pm");
  expect(log).toHaveBeenCalledWith(`The AI program said: ${said}`);
  server.send({ ...state("running"), job_id: JOB_2 } as ServerMessage);
  await expect.element(chat.getByText(/the Claude plan is used up/)).toBeVisible();
});

test("the block says in words what happens, and Stop is never where Send is", async () => {
  await opened();
  expect(strip().textContent).toBe("");
  const place = sendButton.element().getBoundingClientRect();
  await send("make a plate");
  await expect.element(page.getByText("Sending")).toBeVisible();
  for (const [value, words] of [
    ["queued", "Waiting in line behind another job on the server"],
    ["running", "Working"],
    ["waiting_laptop", "Waiting for this laptop"],
  ] as const) {
    server.send(state(value));
    await expect.element(page.getByText(words, { exact: true })).toBeVisible();
    const stop = stopButton.element().getBoundingClientRect();
    expect(stop.bottom).toBeLessThan(sendButton.element().getBoundingClientRect().top);
    expect(sendButton.element().getBoundingClientRect()).toEqual(place);
  }
  server.send(state("done"));
  await expect.element(chat.getByText("Done")).toBeVisible();
  expect(strip().textContent).toBe("");
});

test("a failure says why at the message, and stays in the chat after the next message", async () => {
  await opened();
  await send("make a plate");
  server.send(state("running"), text("I'll make"), state("failed", "The model is busy"));
  const reason = "Failed. The model is busy. Pick another model or try again.";
  await expect.element(page.getByRole("alert")).toHaveTextContent(reason);
  await expect.element(chat.getByText("I'll make")).toBeVisible();
  expect(chat.element().textContent).not.toContain("Failed");
  await expect.element(sendButton).toBeVisible();

  await page.getByRole("button", { name: "Use this message again" }).click();
  await expect.element(message).toHaveValue("make a plate");
  expect(page.getByRole("button", { name: "Use this message again" }).query()).toBeNull();
  await sendButton.click();
  server.send({ ...state("running"), job_id: JOB_2 } as ServerMessage);
  await expect.element(chat.getByText(reason)).toBeVisible();
  expect(page.getByRole("alert").query()).toBeNull();
});

test("the steps of a job are lines, and fold into one when it ends", async () => {
  await opened();
  await send("make a plate");
  server.send(state("running"), toolCall("run_design", 1));
  runDesign.mockRejectedValueOnce({ kind: "build", message: "The hole is too big.", line: 4 });
  server.send(toolCall("run_design", 2, "bad"), toolCall("take_pictures", 3), toolCall("measure_gears", 4));
  const steps = () => [...document.querySelectorAll(".steps li")].map((step) => step.textContent);
  await vi.waitFor(() =>
    expect(steps().sort()).toEqual([
      "Could not do a step this app doesn't know",
      "Ran the design: it had an error",
      "Ran the design: no errors",
      "Took 2 pictures of it",
      "Working on the next step",
    ]),
  );
  expect(document.querySelector(".steps li:last-child")!.textContent).toBe("Working on the next step");
  server.send(text("All done."), state("done"));
  const worked = chat.getByText("Worked under 1 min, 4 steps");
  await expect.element(worked).toBeVisible();
  expect(chat.getByText("Took 2 pictures of it").element().checkVisibility()).toBe(false);
  expect(page.getByText("Working on the next step").query()).toBeNull();
  await worked.click();
  await expect.element(chat.getByText("Took 2 pictures of it")).toBeVisible();
});

test("a job from before a restart of the app makes up neither steps nor times", async () => {
  await opened();
  server.send(state("running"));
  await expect.element(page.getByText("Working", { exact: true })).toBeVisible();
  expect(document.querySelector(".minutes")!.textContent).toBe("");
  server.send(text("All done."), state("done"));
  await expect.element(chat.getByText("Done", { exact: true })).toBeVisible();
  expect(chat.element().textContent).not.toContain("Worked");
});

test("the minutes of a job count on, and screen readers are not told each of them", async () => {
  await opened();
  await send("make a plate");
  vi.useFakeTimers({ toFake: ["Date", "setInterval", "clearInterval"] });
  try {
    server.send(state("running"));
    await expect.element(page.getByText("Working", { exact: true })).toBeVisible();
    const minutes = document.querySelector(".minutes")!;
    expect(minutes.textContent).toBe("");
    expect(minutes.closest("[role=status], [role=alert], [role=log]")).toBeNull();
    vi.advanceTimersByTime(3 * 60_000);
    await expect.element(page.getByText("3 min", { exact: true })).toBeVisible();
    vi.advanceTimersByTime(62 * 60_000);
    await expect.element(page.getByText("1 h 5 min", { exact: true })).toBeVisible();
    server.send(state("done"));
    await expect.element(chat.getByText("Worked 1 h 5 min")).toBeVisible();
  } finally {
    vi.useRealTimers();
  }
});

test("without a model nothing can be sent: Send says why from the start, the visible hint waits for a message", async () => {
  settings = { ...settings, model: null };
  await opened();
  const hint = page.getByText("Pick a model.", { exact: true });
  // The reason is Send's description before anything is typed. Its text sits in a hidden span that
  // aria-describedby points to; nothing about it is on screen yet.
  await isGreyed(sendButton, "Pick a model.");
  const reason = document.getElementById(sendButton.element().getAttribute("aria-describedby")!)!;
  expect(reason.hidden).toBe(true);
  expect(hint.elements()).toEqual([reason]);
  expect(document.querySelector("#send-hint")).toBeNull();
  await expect.element(message).not.toHaveAccessibleDescription(/Pick a model/);
  await expect.element(page.getByText("Usage shows when you pick a model")).toBeVisible();
  await message.fill("hello");
  await expect.element(hint).toBeVisible();
  await expect.element(sendButton).toBeDisabled();
  await page.getByRole("button", { name: /Model and speed/ }).click();
  await page.getByRole("dialog", { name: "Model and speed" }).getByText("GPT-6.2 Sol").click();
  await expect.element(hint).not.toBeInTheDocument();
  await expect.element(page.getByText("88% left")).toBeVisible();
  await sendButton.click();
  expect(server.receivedOf("job.start")).toMatchObject([{ model: "gpt-6.2-sol", effort: "high", message: "hello" }]);
});

test("Send still works when nothing is left on the plan", async () => {
  server.usage = [{ ...(plansNow()[0] as object), limits: [{ window: "week", model: null, used_percent: 100, resets_at: null }] }];
  await opened();
  await expect.element(page.getByText("0% left", { exact: false })).toBeVisible();
  await message.fill("make a plate");
  await expect.element(sendButton).toBeEnabled();
  await sendButton.click();
  expect(server.receivedOf("job.start")).toHaveLength(1);
});

test("Best warns that it can take hours, also when it was picked before", async () => {
  settings = { ...settings, effort: "max" };
  await opened();
  const note = page.getByText("Best can take hours.");
  await expect.element(note).toBeVisible();
  expect(document.querySelector(".models:popover-open")).toBeNull(); // without opening the list
  await page.getByRole("button", { name: /Model and speed/ }).click();
  await page.getByText("Normal", { exact: true }).click();
  await expect.element(note).not.toBeInTheDocument();
});

test("another model can be picked for the next message while a job runs", async () => {
  await opened();
  await send("make a plate");
  server.send(state("running"));
  await page.getByRole("button", { name: /Model and speed/ }).click();
  await page.getByRole("dialog", { name: "Model and speed" }).getByText("GPT-6.2 Sol").click();
  await expect.element(page.getByText("Next: GPT-6.2 Sol")).toBeVisible();
  server.send(state("done"));
  await expect.element(page.getByText("Next: GPT-6.2 Sol")).not.toBeInTheDocument();
});

test("Enter sends, Shift and Enter starts a new line, and odd text arrives unchanged", async () => {
  await opened();
  await message.click();
  await userEvent.keyboard('Say "hi"{Shift>}{Enter}{/Shift}</script> é');
  expect(server.received).toEqual([]);
  await userEvent.keyboard("{Enter}");
  await userEvent.keyboard("{Enter}");
  expect(server.receivedOf("job.start")).toMatchObject([{ message: 'Say "hi"\n</script> é' }]);
});

test("Enter that only ends the spelling of a word does not send", async () => {
  await opened();
  await message.fill("にほん");
  const enter = new KeyboardEvent("keydown", { key: "Enter", isComposing: true, bubbles: true, cancelable: true });
  message.element().dispatchEvent(enter);
  expect(enter.defaultPrevented).toBe(false);
  expect(server.received).toEqual([]);
});

test("what the assistant and the server say is shown as text, with its line breaks", async () => {
  await opened();
  const odd = '<img src="x" onerror="document.title = `hacked`">\n**bold** & <b>b</b>';
  server.send(state("running"), text(odd), state("failed", odd));
  const answer = chat.getByText(odd, { exact: true });
  await expect.element(answer).toBeVisible();
  expect(getComputedStyle(answer.element()).whiteSpace).toBe("pre-wrap");
  expect(page.getByRole("alert").element().textContent).toContain("<b>b</b>");
  expect(document.querySelector("img, .chat b, .strip b")).toBeNull();
});

const proposed = (report: unknown): ServerMessage => ({ ...proposalFor("claw new"), report: report as Report });

test("a change offers Keep and Undo with what was measured, and has to be decided on first", async () => {
  await opened();
  workspace.measured(CLAW, "claw 1", reports.claw as unknown as Report);
  await message.fill("thicker");
  server.send(state("running"), proposed(reports.clawWiderHoles));
  await expect.element(page.getByText("Working", { exact: true })).toBeVisible();
  expect(keep.query()).toBeNull(); // the job is not over
  server.send(state("done"));
  await expect.element(page.getByText("Change ready. You see it in the 3D view. It isn't saved yet.")).toBeVisible();
  const facts = [...document.querySelectorAll(".facts > *")].map((cell) => cell.textContent);
  expect(facts).toEqual(["left finger", "hole 4 → 9 mm", "right finger", "hole 4 → 9 mm", "Size", "no change"]);
  expect(chat.element().textContent).not.toContain("Done");
  expect(primaries()).toEqual(["Keep"]);
  const [left, right] = [keep, undo].map((button) => button.element().getBoundingClientRect());
  expect(left.width).toBeCloseTo(right.width, 0);
  expect(left.height).toBeGreaterThanOrEqual(32);

  await expect.element(page.getByText("Keep or undo the change first.")).toBeVisible();
  await expect.element(sendButton).toBeDisabled();
  await keep.click();
  await expect.element(chat.getByText("Kept as version 2")).toBeVisible();
  expect(keep.query()).toBeNull();
  expect(primaries()).toEqual(["Send"]);
  await expect.element(sendButton).toBeEnabled();
  await expect.element(message).toHaveFocus(); // the button that was pressed is gone
});

test("without the report of the version before, only the new size is told", async () => {
  await opened();
  server.send(state("running"), proposed(reports.plate), state("done"));
  await expect.element(page.getByText("60 x 40 x 6 mm")).toBeVisible();
  expect(document.querySelectorAll(".facts > dt")).toHaveLength(1);
});

test("with an empty message box, Send names what blocks it; only when nothing does, it asks for a message", async () => {
  await opened();
  server.send(state("running"), proposed(reports.plate), state("done"));
  await expect.element(keep).toBeVisible();
  await expect.element(message).toHaveValue("");
  await isGreyed(sendButton, "Keep or undo the change first."); // not the placeholder, though the box is empty
  await undo.click();
  await isGreyed(sendButton, "Describe a part or a change"); // the empty box is all that is left
});

test("Keep and Undo stay focusable while the change is saved, and gain no words", async () => {
  await opened();
  server.send(state("running"), proposed(reports.plate), state("done"));
  await expect.element(keep).toBeVisible();
  const saving = Promise.withResolvers<void>();
  server.holdBack = saving.promise;
  await keep.click();
  for (const button of [keep, undo]) {
    await isGreyed(button, ""); // the old buttons had no reason either; the labels stay
    await button.click({ force: true });
  }
  saving.resolve();
  await expect.element(chat.getByText("Kept as version 2")).toBeVisible();
  expect(server.projects[0].versions).toHaveLength(2);
});

test("many changes are cut short", async () => {
  await opened();
  const names = ["a", "b", "c", "d"];
  const before = structuredClone(reports.plate) as unknown as Report;
  before.parts = names.map((name) => ({ ...before.parts[0], name }));
  before.holes = names.map((part) => ({ ...before.holes[0], part }));
  const after = structuredClone(before);
  for (const hole of after.holes.slice(0, 3)) hole.diameter = 8;
  after.parts[3].size = [1, 2, 3];
  workspace.measured(CLAW, "claw 1", before);
  server.send(state("running"), proposed(after), state("done"));
  await expect.element(page.getByText("and 1 more")).toBeVisible();
  expect(document.querySelectorAll(".facts > dt")).toHaveLength(4);
});

/** Keep was refused, because another laptop saved version 2 while the job ran on version 1. */
async function conflicted() {
  await opened();
  await send("make it thicker");
  server.send(state("running"), proposed(reports.plate), state("done"));
  server.projects[0].versions.push("from elsewhere");
  await keep.click();
  await expect.element(page.getByText(CONFLICT_2)).toBeVisible();
}
const CONFLICT_2 = "Another laptop saved version 2 while this ran. This change was made on version 1.";
const askAgain = page.getByRole("button", { name: "Ask again on version 2" });
const keepAnyway = page.getByRole("button", { name: "Keep mine anyway" });
const useTheirs = page.getByRole("button", { name: "Use theirs" });

test("after another laptop saved a version, Keep is gone and three ways out are offered", async () => {
  await conflicted();
  const alert = page.getByRole("alert");
  await expect.element(alert).toHaveTextContent(CONFLICT_2);
  expect(page.getByRole("button", { name: "Keep", exact: true }).query()).toBeNull();
  expect(undo.query()).toBeNull();
  expect(primaries()).toEqual(["Ask again on version 2"]);
  await expect.element(keepAnyway).toBeVisible();
  await expect.element(useTheirs).toBeVisible();
  await expect.element(page.getByText("Change ready.", { exact: false })).toBeVisible();
});

test("Ask again opens their version and puts the message back in the box", async () => {
  await conflicted();
  await askAgain.click();
  await expect.element(message).toHaveValue("make it thicker");
  await expect.element(message).toHaveFocus();
  await expect.element(chat.getByText("Undone. Now on version 2.")).toBeVisible();
  expect(openSession(workspace.getState())).toMatchObject({ version: 2, source: "from elsewhere" });
  expect(primaries()).toEqual(["Send"]);
  await expect.element(sendButton).toBeEnabled();
});

test("Keep mine anyway asks first, and then keeps on top of their version", async () => {
  await conflicted();
  await keepAnyway.click();
  const warning = "Version 2 stays saved, but yours becomes the newest and leaves out its changes.";
  await expect.element(page.getByText(warning)).toBeVisible();
  expect(primaries()).toEqual(["Keep mine"]);
  await page.getByRole("button", { name: "Cancel" }).click();
  await expect.element(page.getByText(warning)).not.toBeInTheDocument();
  await expect.element(keepAnyway).toHaveFocus();
  expect(server.projects[0].versions).toHaveLength(2);
  await keepAnyway.click();
  await page.getByRole("button", { name: "Keep mine" }).click();
  await expect.element(chat.getByText("Kept as version 3")).toBeVisible();
  expect(server.projects[0].versions).toEqual(["claw 1", "from elsewhere", "claw new"]);
  await expect.element(message).toHaveFocus();
});

test("a second refusal gives the same choice with the newer version", async () => {
  await conflicted();
  server.projects[0].versions.push("from a third laptop");
  await keepAnyway.click();
  await page.getByRole("button", { name: "Keep mine" }).click();
  const again = "Another laptop saved version 3 while this ran. This change was made on version 1.";
  await expect.element(page.getByText(again)).toBeVisible();
  await expect.element(page.getByRole("button", { name: "Ask again on version 3" })).toBeVisible();
  await expect.element(keepAnyway).toBeVisible(); // not the question of the version before
});

test("Use theirs opens their version and throws the change away", async () => {
  await conflicted();
  await useTheirs.click();
  await expect.element(chat.getByText("Undone. Now on version 2.")).toBeVisible();
  expect(openSession(workspace.getState())).toMatchObject({ version: 2, source: "from elsewhere", draft: "" });
  expect(server.projects[0].versions).toHaveLength(2);
  await expect.element(message).toHaveFocus();
});

test("a newer version is offered after Undo, but not while a job runs", async () => {
  await opened();
  server.send(state("running"), proposed(reports.plate), state("done"));
  server.projects[0].versions.push("from elsewhere");
  await workspace.open(CLAW); // looks for a newer one
  await undo.click();
  await expect.element(page.getByText("Version 2 is available.")).toBeVisible();
  const next = { ...state("running"), job_id: JOB_2 } as ServerMessage;
  server.send(next);
  await expect.element(page.getByText("Version 2 is available.")).not.toBeInTheDocument();
  server.send({ ...next, state: "stopped" } as ServerMessage);
  await page.getByRole("button", { name: "Get latest" }).click();
  await expect.element(page.getByText("Version 2 is available.")).not.toBeInTheDocument();
});

test("it says if it could not be checked whether there is a newer version", async () => {
  await opened();
  const note = page.getByText("Could not check for a newer version.");
  expect(note.query()).toBeNull();
  server.intercept = () => json(503, { error: "Busy." });
  await workspace.open(CLAW);
  await expect.element(note).toBeVisible();
  await message.fill("hello");
  await expect.element(sendButton).toBeEnabled();
  server.intercept = () => null;
  await workspace.open(CLAW);
  await expect.element(note).not.toBeInTheDocument();
});

test("a change that is undone says so, and can be brought back until the next message", async () => {
  await opened();
  server.send(state("running"), proposalFor("claw new"), state("done"));
  await undo.click();
  await expect.element(chat.getByText("Undone. Back to version 1.")).toBeVisible();
  expect(server.projects[0].versions).toHaveLength(1);
  const bringBack = chat.getByRole("button", { name: "Bring it back" });
  expect(bringBack.element().classList.contains("primary")).toBe(false);
  await bringBack.click();
  await expect.element(page.getByText("Change ready.", { exact: false })).toBeVisible();
  expect(bringBack.query()).toBeNull();
  await expect.element(message).toHaveFocus();
  await keep.click();
  await expect.element(chat.getByText("Kept as version 2")).toBeVisible();
  expect(server.projects[0].versions).toEqual(["claw 1", "claw new"]);

  server.send({ ...state("running"), job_id: JOB_2 } as ServerMessage, { ...proposalFor("claw newer"), job_id: JOB_2, base_version: 2 });
  server.send({ ...state("done"), job_id: JOB_2 } as ServerMessage);
  await undo.click();
  await expect.element(chat.getByText("Undone. Back to version 2.")).toBeVisible();
  await send("another try");
  await expect.element(chat.getByText("Undone. Back to version 2.")).toBeVisible();
  expect(chat.getByRole("button", { name: "Bring it back" }).query()).toBeNull();
});

test("earlier messages and answers stay while the app runs", async () => {
  await opened();
  await message.fill("first");
  await sendButton.click();
  server.send(state("running"), text("answer one"), state("done"));
  await message.fill("second");
  await sendButton.click();
  server.send({ ...state("running"), job_id: "5a7c2d63-9b1f-4e3c-8d8b-4f6e2caf3b71" } as ServerMessage);
  await expect.element(page.getByText("second")).toBeVisible();
  const chat = page.getByRole("log").element().textContent!;
  expect(chat.indexOf("first")).toBeLessThan(chat.indexOf("answer one"));
  expect(chat.indexOf("answer one")).toBeLessThan(chat.indexOf("second"));
});

test("without a key it points to joining with a code, not to a server that can't be reached", async () => {
  settings = { ...settings, url: null, key: null };
  const first = await start();
  await expect.element(page.getByText("The assistant runs on your team's server. Join with a code to use it.")).toBeVisible();
  expect(page.getByText(/can't be reached|Can't reach/).query()).toBeNull();
  await page.getByRole("button", { name: "Join with a code" }).click();
  expect(openJoin).toHaveBeenCalledOnce();
  expect(message.query()).toBeNull();

  // Also with the address of a server, as after leaving the team.
  workspace.stop();
  await first.unmount();
  settings = { ...settings, url: server.address, key: null };
  await start();
  await expect.element(page.getByText("The assistant runs on your team's server. Join with a code to use it.")).toBeVisible();
});

test("a saved key that can't be used is told", async () => {
  settings = { ...settings, key: null, keyProblem: "The saved key can't be used. Join with a code again." };
  await start();
  await expect.element(page.getByText("The saved key can't be used. Join with a code again.")).toBeVisible();
  await expect.element(page.getByRole("button", { name: "Join with a code" })).toBeVisible();
});

test("a server that can't be reached, and a laptop that was removed, are told in words", async () => {
  await opened();
  await message.fill("hello");
  server.isUp = false;
  server.drop();
  const top = page.getByRole("status").filter({ hasText: "Can't reach the server." });
  await expect.element(top).toBeVisible();
  expect(top.element().closest(".dock .strip")).not.toBeNull(); // not a line of the chat
  expect(top.element().closest(".trouble")!.querySelector("svg")).not.toBeNull();
  await expect.element(page.getByText(/^Trying again (in \d+ s|now)\.$/)).toBeVisible();
  await expect.element(sendButton).toBeDisabled();
  await expect.element(message).toHaveValue("hello");
  const attempts = server.attempts;
  await page.getByRole("button", { name: "Try now" }).click();
  await vi.waitFor(() => expect(server.attempts).toBeGreaterThan(attempts));
  server.isUp = true;
  server.isRemoved = true;
  await page.getByRole("button", { name: "Try now" }).click();
  await expect
    .element(page.getByRole("status").filter({ hasText: "This laptop was removed from the team. Ask a mentor for a new code." }))
    .toBeVisible();
  expect(page.getByText(/doesn't know this laptop's key/).query()).toBeNull();
  expect(top.query()).toBeNull();
  await page.getByRole("button", { name: "Join with a code" }).click();
  expect(openJoin).toHaveBeenCalledOnce();
});

test("the seconds until the next try count down", async () => {
  await opened();
  server.isUp = false;
  server.drop();
  const seconds = () => Number(/in (\d+) s/.exec(document.querySelector(".dock .strip")!.textContent!)?.[1] ?? 0);
  await vi.waitFor(() => expect(seconds()).toBeGreaterThanOrEqual(2), { timeout: 6000 });
  const first = seconds();
  await vi.waitFor(() => expect(seconds()).toBe(first - 1), { timeout: 1500 });
});

test("while a job runs it says that the job goes on without this laptop", async () => {
  await opened();
  await send("make a plate");
  server.send(state("running"));
  await expect.element(stopButton).toBeVisible();
  server.isUp = false;
  server.drop();
  // The server itself may be stopped.
  const mayGoOn = page.getByText("If the server is still running, the job goes on and waits up to 30 min for this laptop.");
  await expect.element(mayGoOn).toBeVisible();
  server.hasTailscale = false;
  await page.getByRole("button", { name: "Try now" }).click();
  await expect.element(page.getByText("Not connected.", { exact: true })).toBeVisible();
  await expect.element(page.getByText("Turn on Tailscale on this laptop.", { exact: false })).toBeVisible();
  await expect.element(page.getByText("The job goes on on the server and waits up to 30 min for this laptop.")).toBeVisible();
  expect(mayGoOn.query()).toBeNull();
  expect(page.getByRole("button", { name: "Try now" }).query()).toBeNull();
});

test("without Tailscale it says what to do", async () => {
  server.hasTailscale = false;
  workspace = new Workspace({ runDesign, takePictures });
  workspace.start();
  await render(<Panel />);
  await expect.element(page.getByText("Turn on Tailscale on this laptop.", { exact: false })).toBeVisible();
  await expect.element(page.getByText("Not connected.", { exact: true })).toBeVisible();
});

test("a refused message stays in the box, with the reason", async () => {
  await opened();
  await message.fill("hello");
  await sendButton.click();
  await expect.element(message).toHaveAttribute("readonly");
  server.send({ type: "error", message: "This project already has a job running." });
  await expect.element(page.getByRole("alert")).toHaveTextContent("This project already has a job running.");
  await expect.element(message).toHaveValue("hello");
  await expect.element(message).not.toHaveAttribute("readonly");
});

test("the chat follows its end, but a long answer starts at its first line", async () => {
  await opened();
  await send("first");
  server.send(state("running"), text("short\n".repeat(60)), state("done"));
  await expect.element(chat.getByText("Done")).toBeInTheDocument();
  const log = chat.element();
  const top = (selector: string) => {
    const all = log.querySelectorAll(selector);
    return all[all.length - 1].getBoundingClientRect().top - log.getBoundingClientRect().top;
  };
  await vi.waitFor(() => expect(top(".answer")).toBeLessThan(40));
  expect(top(".answer")).toBeGreaterThanOrEqual(0);

  // The next message is in sight at once, at the end.
  await send("second");
  server.send({ ...state("running"), job_id: JOB_2 } as ServerMessage);
  const atEnd = () => log.scrollHeight - log.clientHeight - log.scrollTop;
  await vi.waitFor(() => expect(atEnd()).toBeLessThan(2));
  const next = (value: string) => ({ ...text(value), job_id: JOB_2 }) as ServerMessage;
  server.send(next("one line\n"));
  await vi.waitFor(() => expect(atEnd()).toBeLessThan(2));
  server.send(next("more\n".repeat(80)));
  await vi.waitFor(() => expect(log.scrollHeight).toBeGreaterThan(log.clientHeight * 2));
  await vi.waitFor(() => expect(top(".answer")).toBeLessThan(40));
  expect(top(".answer")).toBeGreaterThanOrEqual(0);

  // Who goes to the end stays there, and who reads elsewhere is left alone.
  log.scrollTop = log.scrollHeight;
  await frames(2);
  server.send(next("more\n".repeat(20)));
  await vi.waitFor(() => expect(atEnd()).toBeLessThan(2));
  log.scrollTop = 10;
  await frames(2);
  server.send(next("more\n".repeat(20)));
  await frames(3);
  expect(log.scrollTop).toBe(10);
});

test("an empty chat says what can be written", async () => {
  await opened();
  await expect.element(chat.getByText(/Make a 60 x 40 x 6 mm plate with two 5 mm holes/)).toBeVisible();
});

test("the panel has the same width in every state", async () => {
  await opened();
  const width = () => document.querySelector(".assistant")!.getBoundingClientRect().width;
  const first = width();
  await message.fill("x".repeat(300));
  await sendButton.click();
  for (const next of [state("running"), text("y".repeat(300)), proposed(reports.claw), state("done")]) {
    server.send(next);
    await frames(2);
    expect(width()).toBe(first);
  }
  server.intercept = () => json(400, { error: "z".repeat(300) });
  await keep.click();
  await expect.element(page.getByRole("alert")).toBeVisible();
  expect(width()).toBe(first);
});

// ---- FTC CAD's share ----

const DAY = 86_400_000;
const claudeEnd = Date.now() + 3 * DAY;
const gptEnd = Date.now() + 4 * DAY + 3_600_000;
/** What FTC CAD used of its 50% of each plan this week. */
function shared(claude: number, gpt = 10) {
  const [claudePlan, gptPlan] = plansNow();
  const week = (used: number, end: number) => ({
    window: "week",
    model: null,
    used_percent: 60,
    resets_at: new Date(end).toISOString(),
    ftccad_used: used,
  });
  return [
    { ...claudePlan, share: 50, limits: [week(claude, claudeEnd)] },
    { ...gptPlan, share: 50, limits: [week(gpt, gptEnd)] },
  ];
}
const when = (end: number) => moment(end, Date.now());
const shareHint = () => document.getElementById("send-hint");
const isShown = (element: Element | null) => !!element && element.getBoundingClientRect().height > 1;
const tryAgain = page.getByRole("button", { name: "Try again" });
const CANT_CHECK = "FTC CAD can't check its share of Claude right now. Try again in a few minutes.";

test("the share hint shows before typing, wherever the focus is, and Send is greyed out", async () => {
  server.usage = shared(50);
  await opened();
  const said = `FTC CAD has used its 50% of Claude this week. Starts again ${when(claudeEnd)}. Pick a GPT model, or change the share on the Jetson.`;
  await vi.waitFor(() => expect(isShown(shareHint())).toBe(true));
  await expect.element(sendButton).toBeDisabled();
  const asked = server.requests.length;
  await message.click();
  await vi.waitFor(() => expect(isShown(shareHint())).toBe(true));
  expect(shareHint()!.textContent).toBe(said);
  await expect.element(message).toHaveAccessibleDescription(said);
  await expect.element(message).toHaveValue("");
  await expect.element(sendButton).toBeDisabled();
  await vi.waitFor(() => expect(server.requests.slice(asked)).toContain("GET /usage")); // the share may have been changed
  await userEvent.keyboard("make a plate{Enter}");
  await expect.element(message).toHaveValue("make a plate");
  expect(server.receivedOf("job.start")).toEqual([]);
  await expect.element(sendButton).toBeDisabled();

  // Once the share is changed on the Jetson, it can be sent.
  server.usage = shared(50).map((plan) => ({ ...plan, share: 60 }));
  await workspace.refreshUsage();
  await expect.element(sendButton).toBeEnabled();
  expect(shareHint()).toBeNull();
});

test("with both plans used the hint names both times", async () => {
  server.usage = shared(50, 55);
  await opened();
  message.element().focus();
  await vi.waitFor(() => expect(isShown(shareHint())).toBe(true));
  expect(shareHint()!.textContent).toBe(
    `Both plans' shares are used. Claude starts again ${when(claudeEnd)}, GPT ${when(gptEnd)}.`,
  );
  // On the model button, which is where Vlad goes next, the reason stays on screen.
  page.getByRole("button", { name: /Model and speed/ }).element().focus();
  await frames(2);
  expect(isShown(shareHint())).toBe(true);
  await expect.element(message).toHaveAccessibleDescription(/^Both plans' shares are used\./);
});

test("once the window starts again, the hint goes and Send is free, without typing again", async () => {
  await opened();
  await message.fill("make a plate");
  vi.useFakeTimers({ toFake: ["Date", "setInterval", "clearInterval"] });
  try {
    const end = Date.now() + 90_000;
    server.usage = shared(50).map((plan) =>
      plan.cli === "claude" ? { ...plan, limits: [{ ...plan.limits[0], resets_at: new Date(end).toISOString() }] } : plan,
    );
    await workspace.refreshUsage();
    await vi.waitFor(() => expect(shareHint()?.textContent).toMatch(/^FTC CAD has used its 50% of Claude this week\./));
    await expect.element(sendButton).toBeDisabled();
    vi.advanceTimersByTime(2 * 60_000);
    await frames(2); // nothing else happens meanwhile that would draw it again
    expect(sendButton.element()).toBeEnabled();
    expect(shareHint()).toBeNull();
  } finally {
    vi.useRealTimers();
  }
});

test("a refusal at once asks for the usage, and once its time has passed it says the share started again", async () => {
  await opened();
  vi.useFakeTimers({ toFake: ["Date", "setInterval", "clearInterval"] });
  try {
    await send("make a plate");
    const asked = server.requests.length;
    const end = Date.now() + 90_000;
    const refusal = { kind: "share_used", cli: "claude", share: 50, window: "week", model: null, used: 50, resets_at: new Date(end).toISOString() } as const;
    server.send({ type: "error", message: "FTC CAD has used its 50% of Claude this week.", refusal });
    const alert = page.getByRole("alert");
    await expect.element(alert).toHaveTextContent(
      `Not started: FTC CAD has used its 50% of Claude this week. Starts again ${when(end)}. Your message is still in the box.`,
    );
    await vi.waitFor(() => expect(server.requests.slice(asked)).toContain("GET /usage"));
    vi.advanceTimersByTime(2 * 60_000);
    await expect.element(alert).toHaveTextContent(
      `Not started: FTC CAD's share of Claude started again at ${moment(end, Date.now())}. Your message is still in the box.`,
    );
  } finally {
    vi.useRealTimers();
  }
});

test("the strip says it is checking the share while the job waits for a reading", async () => {
  await opened();
  await send("make a plate");
  server.send(state("queued"), state("checking"));
  const checking = page.getByText("Checking FTC CAD's share of Claude...", { exact: true });
  await expect.element(checking).toBeVisible();
  expect(checking.element().closest("[role=status]")).not.toBeNull();
  await expect.element(stopButton).toBeEnabled();
  await expect.element(sendButton).toBeDisabled();
  server.send(state("running"));
  await expect.element(page.getByText("Working", { exact: true })).toBeVisible();
  expect(checking.query()).toBeNull();
});

test("the app never picks another model at the share", async () => {
  server.usage = shared(50);
  await opened();
  const picker = page.getByRole("button", { name: "Model and speed: Claude Opus 5.5 Normal" });
  message.element().focus();
  await vi.waitFor(() => expect(isShown(shareHint())).toBe(true));
  await expect.element(picker).toBeVisible();
  expect(workspace.getState().model).toBe("opus");

  // The server's numbers were newer: refused at once, and when its turn came.
  server.usage = shared(40);
  await workspace.refreshUsage();
  await send("make a plate");
  const refusal = { kind: "share_used", cli: "claude", share: 50, window: "week", model: null, used: 50, resets_at: new Date(claudeEnd).toISOString() } as const;
  server.send({ type: "error", message: "FTC CAD has used its 50% of Claude this week.", refusal });
  await expect.element(page.getByRole("alert")).toHaveTextContent(
    `Not started: FTC CAD has used its 50% of Claude this week. Starts again ${when(claudeEnd)}. Your message is still in the box.`,
  );
  await sendButton.click();
  server.send(state("queued"), { ...state("failed", "FTC CAD has used its 50% of Claude this week."), refusal } as ServerMessage);
  await expect.element(page.getByRole("alert")).toHaveTextContent(/^Not started: FTC CAD has used its 50%/);
  await expect.element(picker).toBeVisible();
  expect(workspace.getState().model).toBe("opus");
  expect(server.receivedOf("job.start").map(({ model }) => model)).toEqual(["opus", "opus"]);
});

test("a job refused when its turn came is announced, its message is back in the box, and the sentence goes once it changes", async () => {
  await opened();
  await send("make a plate");
  server.send(state("queued"), state("checking"));
  await expect.element(message).toHaveValue("");
  const refusal = { kind: "share_used", cli: "claude", share: 50, window: "week", model: "fable", used: 52, resets_at: new Date(claudeEnd).toISOString() } as const;
  server.send({ ...state("failed", "FTC CAD has used its 50% of Fable this week."), refusal } as ServerMessage);
  const alert = page.getByRole("alert");
  await expect.element(alert).toHaveTextContent(
    `Not started: FTC CAD has used its 50% of Fable this week. Starts again ${when(claudeEnd)}. Your message is still in the box.`,
  );
  await expect.element(message).toHaveValue("make a plate");
  expect(page.getByRole("button", { name: "Use this message again" }).query()).toBeNull();
  await message.fill("make a plate with a hole");
  await expect.element(alert).toHaveTextContent(/this week\. Starts again [^.]+\.$/);

  // Refused again at once: one alert says it, not two.
  await sendButton.click();
  server.send({ type: "error", message: "FTC CAD has used its 50% of Fable this week.", refusal });
  await expect.element(alert).toHaveTextContent(/^Not started: FTC CAD has used its 50% of Fable this week\. .* Your message is still in the box\.$/);
  expect(document.querySelectorAll("[role=alert]")).toHaveLength(1);
  expect(alert.element().querySelector("strong")!.textContent).toBe("Not started:");
});

test("a new message typed while the job waited stays, and the box sentence is left out", async () => {
  await opened();
  await send("make a plate");
  server.send(state("queued"));
  await message.fill("and a hole");
  server.send({ ...state("failed", CANT_CHECK), refusal: { kind: "share_unknown", cli: "claude", share: 50 } } as ServerMessage);
  await expect.element(page.getByRole("alert")).toHaveTextContent(`Not started: ${CANT_CHECK}`);
  expect(page.getByRole("alert").element().textContent).not.toContain("still in the box");
  await expect.element(message).toHaveValue("and a hole");
  expect(tryAgain.query()).toBeNull();
});

test("Try again after 'can't check' is reached by keyboard and sends the message again", async () => {
  await opened();
  await send("make a plate");
  server.send({ type: "error", message: CANT_CHECK, refusal: { kind: "share_unknown", cli: "claude", share: 50 } });
  await expect.element(page.getByRole("alert")).toHaveTextContent(`Not started: ${CANT_CHECK} Your message is still in the box.`);
  await expect.element(message).toHaveValue("make a plate");
  message.element().focus();
  await userEvent.keyboard("{Shift>}{Tab}{/Shift}");
  await expect.element(tryAgain).toHaveFocus();
  await userEvent.keyboard("{Enter}");
  expect(server.receivedOf("job.start").map(({ message }) => message)).toEqual(["make a plate", "make a plate"]);
  await expect.element(message).toHaveFocus();
  // After a restart of the server a refusal has only its words.
  server.send(state("queued"), state("failed", CANT_CHECK));
  await expect.element(page.getByRole("alert")).toHaveTextContent(`Not started: ${CANT_CHECK} Your message is still in the box.`);
  await tryAgain.click();
  expect(server.receivedOf("job.start")).toHaveLength(3);
});

/** WCAG contrast of two colours as the browser gives them, such as "rgb(1, 2, 3)". */
function contrast(a: string, b: string): number {
  const [x, y] = [a, b].map((colour) => {
    const [r, g, b] = colour.match(/[\d.]+/g)!.map((part) => {
      const value = Number(part) / 255;
      return value <= 0.04045 ? value / 12.92 : ((value + 0.055) / 1.055) ** 2.4;
    });
    return 0.2126 * r + 0.7152 * g + 0.0722 * b + 0.05;
  });
  return Math.max(x, y) / Math.min(x, y);
}
function backgroundOf(element: Element): string {
  const colour = getComputedStyle(element).backgroundColor;
  const isClear = colour === "transparent" || colour === "rgba(0, 0, 0, 0)";
  return isClear && element.parentElement ? backgroundOf(element.parentElement) : colour;
}

test.for(["light", "dark"] as const)("at 911 x 480 in %s the hint and the refusal fit and can be read", async (theme) => {
  await commands.setTheme(theme);
  try {
    await page.viewport(911, 480);
    server.usage = shared(50);
    await opened();
    const isInside = (element: Element) => {
      const { left, right, top, bottom } = element.getBoundingClientRect();
      return left >= 0 && right <= 911 && top >= 0 && bottom <= 480;
    };
    const readable = (element: Element) =>
      expect(contrast(getComputedStyle(element).color, backgroundOf(element)), element.textContent!).toBeGreaterThanOrEqual(4.5);
    message.element().focus();
    await vi.waitFor(() => expect(isShown(shareHint())).toBe(true));
    readable(shareHint()!);
    for (const element of [shareHint()!, message.element(), sendButton.element()]) expect(isInside(element)).toBe(true);

    server.usage = shared(10);
    await workspace.refreshUsage();
    await send("make a plate");
    server.send({ type: "error", message: CANT_CHECK, refusal: { kind: "share_unknown", cli: "claude", share: 50 } });
    await expect.element(tryAgain).toBeVisible();
    const alert = page.getByRole("alert").element();
    readable(alert.querySelector("p")!);
    for (const element of [alert, tryAgain.element(), message.element(), sendButton.element()]) {
      expect(isInside(element), element.textContent!).toBe(true);
    }
    expect(document.querySelector(".assistant")!.scrollWidth).toBe(document.querySelector(".assistant")!.clientWidth);
  } finally {
    await commands.setTheme("light");
  }
});

// ---- helpers ----

const helper = (number: number, change: Partial<Extract<ServerMessage, { type: "job.helper" }>> = {}): ServerMessage => ({
  type: "job.helper",
  job_id: JOB,
  number,
  task: `Measure part ${number}`,
  state: "working",
  tools: [],
  text: "",
  ...change,
});
const helpersLine = () => document.querySelector<HTMLDetailsElement>(".chat details.helpers");
/**
 * How many lines the text of an element takes on screen, whatever the font: its boxes grouped by their height
 * on screen, within half a line of each other (two boxes can share a line, as with a split text node), and
 * what was seen, for a failure to explain itself.
 */
function linesOf(element: Element): { lines: number; seen: string } {
  const range = document.createRange();
  range.selectNodeContents(element);
  const boxes = [...range.getClientRects()].filter(({ width, height }) => width > 0 && height > 0);
  const style = getComputedStyle(element);
  const half = (parseFloat(style.lineHeight) || parseFloat(style.fontSize) * 1.2) / 2;
  const tops: number[] = [];
  for (const { top } of [...boxes].sort((a, b) => a.top - b.top)) {
    if (!tops.some((line) => Math.abs(line - top) < half)) tops.push(top);
  }
  const at = (n: number) => Math.round(n * 10) / 10;
  const seen = `boxes (top, height): ${boxes.map(({ top, height }) => `${at(top)}, ${at(height)}`).join("; ")}; width ${at(
    element.getBoundingClientRect().width,
  )}; line height ${style.lineHeight}; font ${style.fontFamily}`;
  return { lines: tops.length, seen };
}

/** The text of an element on one line, as long as it may be as wide as it needs: none of its own line breaks show. */
function expectNoBreaksOfItsOwn(element: HTMLElement) {
  const width = element.style.width;
  element.style.width = "max-content"; // a narrow panel and a wide font may still wrap it, as any text
  try {
    const { lines, seen } = linesOf(element);
    expect(lines, seen).toBe(1);
  } finally {
    element.style.width = width;
  }
}

test("helpers show as one folded line above the answer, and open with the keyboard", async () => {
  await opened();
  await send("make a plate");
  const task = "Measure the\n  motor holes\tand say how far apart";
  server.send(state("running"), helper(1, { task }));
  const one = chat.getByText("Used 1 helper", { exact: true });
  await expect.element(one).toBeVisible();
  server.send(helper(2), text("The plate now has 4 holes for the motor."));
  server.send(helper(1, { task, state: "done", tools: ["read_design", "take_pictures"], text: "They are 40 mm apart.\nBoth 5 mm." }));
  const line = chat.getByText("Used 2 helpers", { exact: true });
  await expect.element(line).toBeVisible();
  expect(document.querySelectorAll(".chat details.helpers")).toHaveLength(1);
  const answer = chat.getByText("The plate now has 4 holes for the motor.").element();
  expect(line.element().getBoundingClientRect().bottom).toBeLessThanOrEqual(answer.getBoundingClientRect().top);
  expect(helpersLine()!.open).toBe(false);
  expect(chat.getByText("They are 40 mm apart.", { exact: false }).element().checkVisibility()).toBe(false);

  line.element().focus();
  await expect.element(line).toHaveFocus();
  await userEvent.keyboard("{Enter}");
  await vi.waitFor(() => expect(helpersLine()!.open).toBe(true));
  // The task is one line, whatever line breaks it had: where the panel is narrow it wraps, as any text.
  const oneLine = chat.getByText("Measure the motor holes and say how far apart", { exact: true });
  await expect.element(oneLine).toBeVisible();
  expect(oneLine.element().textContent).toBe("Measure the motor holes and say how far apart");
  expectNoBreaksOfItsOwn(oneLine.element() as HTMLElement);
  // The folded line itself never wraps.
  const folded = linesOf(line.element());
  expect(folded.lines, folded.seen).toBe(1);
  await expect.element(chat.getByText("Read the design", { exact: true })).toBeVisible();
  await expect.element(chat.getByText("Took pictures of it", { exact: true })).toBeVisible();
  await expect.element(chat.getByText("They are 40 mm apart.\nBoth 5 mm.", { exact: true })).toBeVisible();
  // The one that still works says so in words.
  const second = chat.getByText("Measure part 2", { exact: true }).element().closest("li")!;
  expect(second.textContent).toContain("Still working");

  await userEvent.keyboard(" ");
  await vi.waitFor(() => expect(helpersLine()!.open).toBe(false));

  server.send(helper(2, { state: "done" }), state("done"));
  await expect.element(chat.getByText("Done", { exact: true })).toBeVisible();
  await expect.element(chat.getByText("Used 2 helpers", { exact: true })).toBeVisible();
  expect(chat.element().textContent).not.toContain("Still working");
});

test("no helper text is in the chat outside the folded line", async () => {
  await opened();
  await send("make a plate");
  const words = ["HELPER-TASK", "HELPER-SUMMARY", "Read the design", "Worked on the design"];
  server.send(
    state("running"),
    text("Main answer."),
    helper(1, { task: words[0], state: "done", tools: ["read_design", "write_design"], text: words[1] }),
    helper(2, { task: `${words[0]} 2`, text: `${words[1]} 2` }),
    text(" More of it."),
    state("done"),
  );
  await expect.element(chat.getByText("Used 2 helpers", { exact: true })).toBeVisible();
  await expect.element(chat.getByText("Main answer. More of it.", { exact: true })).toBeVisible();
  const outside = chat.element().cloneNode(true) as HTMLElement;
  outside.querySelectorAll("details.helpers").forEach((line) => line.remove());
  for (const word of words) expect(outside.textContent).not.toContain(word);
  expect([...document.querySelectorAll(".chat .answer")].map((answer) => answer.textContent)).toEqual([
    "Main answer. More of it.",
  ]);
  expect(chat.getByText("Used 2 helpers").element().closest("summary")).not.toBeNull();
  // Inside it: write_design sends no result, so the line does not say that the design was changed.
  await chat.getByText("Used 2 helpers").click();
  await expect.element(chat.getByText("Worked on the design", { exact: true })).toBeVisible();
  expect(chat.element().textContent).not.toContain("Changed the design");
});

test("the strip says how many helpers are working", async () => {
  await opened();
  await send("make a plate");
  const strip = (words: string) => page.getByRole("status").getByText(words, { exact: true });
  server.send(state("running"));
  await expect.element(strip("Working")).toBeVisible();
  server.send(helper(1));
  await expect.element(strip("Working · 1 helper")).toBeVisible();
  server.send(helper(2), helper(3));
  await expect.element(strip("Working · 3 helpers")).toBeVisible();
  server.send(helper(1, { state: "done" }));
  await expect.element(strip("Working · 2 helpers")).toBeVisible();
  server.send(state("waiting_laptop"));
  await expect.element(strip("Waiting for this laptop")).toBeVisible();
  server.send(state("running"), helper(2, { state: "done" }), helper(3, { state: "done" }));
  await expect.element(strip("Working")).toBeVisible();
  server.send(helper(4));
  await expect.element(strip("Working · 1 helper")).toBeVisible();
  await stopButton.click();
  await expect.element(strip("Stopping")).toBeVisible();
});

test.for(["light", "dark"] as const)("at 911 x 480 in %s three helpers with long summaries fit and can be read", async (theme) => {
  await commands.setTheme(theme);
  try {
    await page.viewport(911, 480);
    await opened();
    await send("make a plate");
    const long = "The motor plate needs four holes on a 40 mm square, and the bearing sits 12 mm off the edge. ".repeat(40);
    server.send(state("running"), text("The plate now has 4 holes for the motor."));
    for (const number of [1, 2, 3]) {
      const tools = ["read_design", "run_design", "take_pictures", "measure_gears"];
      server.send(helper(number, { task: "t".repeat(199) + "…", tools, text: long.slice(0, 3999) + "…" }));
    }
    const line = chat.getByText("Used 3 helpers", { exact: true });
    await expect.element(line).toBeVisible();
    await expect.element(page.getByText("Working · 3 helpers", { exact: true })).toBeVisible();
    await line.click();
    await vi.waitFor(() => expect(helpersLine()!.open).toBe(true));
    const readable = (element: Element) =>
      expect(contrast(getComputedStyle(element).color, backgroundOf(element)), element.textContent!).toBeGreaterThanOrEqual(4.5);
    readable(line.element());
    for (const element of document.querySelectorAll(".chat .helpers li p, .chat .helpers .steps li")) readable(element);
    const assistant = document.querySelector(".assistant")!;
    expect(assistant.scrollWidth).toBe(assistant.clientWidth);
    expect(chat.element().scrollWidth).toBe(chat.element().clientWidth);
    for (const element of [message.element(), sendButton.element(), stopButton.element()]) {
      const { left, right, top, bottom } = element.getBoundingClientRect();
      expect(left >= 0 && right <= 911 && top >= 0 && bottom <= 480, element.textContent!).toBe(true);
    }
  } finally {
    await commands.setTheme("light");
  }
});

test("a folded line opened and closed again leaves the chat following, so the answer comes into sight", async () => {
  await page.viewport(911, 480);
  await opened();
  await send("make a plate");
  server.send(state("running"), helper(1, { state: "done", tools: ["read_design"], text: "Found it.\n".repeat(15) }));
  const line = chat.getByText("Used 1 helper", { exact: true });
  await expect.element(line).toBeVisible();
  await line.click();
  await vi.waitFor(() => expect(helpersLine()!.open).toBe(true));
  await frames(2);
  await line.click();
  await vi.waitFor(() => expect(helpersLine()!.open).toBe(false));
  await frames(2);
  server.send(text("Done. I ran it and looked at the pictures.\n" + "more\n".repeat(40)), state("done"));
  await expect.element(chat.getByText("Done", { exact: true })).toBeInTheDocument();
  const log = chat.element();
  const answerTop = () => chat.getByText(/^Done\. I ran it/).element().getBoundingClientRect().top - log.getBoundingClientRect().top;
  // As without opening it: the long answer starts at its first line, at the top of the chat.
  await vi.waitFor(() => expect(answerTop()).toBeLessThan(20));
  expect(answerTop()).toBeGreaterThanOrEqual(0);
});

test("helpers opened while the job runs stay in sight as its text comes", async () => {
  await page.viewport(911, 480);
  await opened();
  await send("make a plate");
  server.send(state("running"), helper(1, { state: "done", tools: ["read_design"], text: "Found it.\n".repeat(15) }));
  server.send(text("I'll make it.\n"));
  const line = chat.getByText("Used 1 helper", { exact: true });
  await expect.element(line).toBeVisible();
  const log = chat.element();
  expect(log.scrollHeight).toBe(log.clientHeight); // the user had no need to scroll
  await line.click();
  await vi.waitFor(() => expect(helpersLine()!.open).toBe(true));
  await frames(2);
  expect(log.scrollHeight).toBeGreaterThan(log.clientHeight);
  const top = () => Math.round(line.element().getBoundingClientRect().top);
  const before = top();
  server.send(text("more\n".repeat(30)));
  await expect.element(chat.getByText(/more/)).toBeInTheDocument();
  await frames(3);
  expect(top()).toBe(before);
});

// ---- what a position can't do ----

const NO_KEEP = "Builders and up can keep versions on the Jetson. Your position: No position yet.";
const NO_AI = "Builders and up can use the AI. Your position: No position yet.";
const AI_OFF = "The AI is off for you. A mentor can tell you why.";
const NO_PROJECT = "Builders and up can make projects. Your position: No position yet.";
const keepMine = page.getByRole("button", { name: "Keep mine", exact: true });
const KEEP_MINE_WARNING = "Version 2 stays saved, but yours becomes the newest and leaves out its changes.";

/** Greyed out with its reason, and still reached by the keyboard. */
async function isGreyed(control: ReturnType<typeof page.getByRole>, why: string | RegExp) {
  await expect.element(control).toHaveAttribute("aria-disabled", "true");
  await expect.element(control).toHaveAccessibleDescription(why);
  await expect.element(control).not.toHaveAttribute("disabled"); // which would take it out of the keyboard's way
  control.element().focus();
  expect(document.activeElement).toBe(control.element());
}
async function isFree(control: ReturnType<typeof page.getByRole>) {
  await expect.element(control).not.toHaveAttribute("aria-disabled", "true");
  await expect.element(control).toBeEnabled();
}

test("for No position yet, Keep stays focusable, is not available, and says why", async () => {
  server.person.position = "none";
  await opened();
  server.send(state("running"), proposed(reports.plate), state("done"));
  await isGreyed(keep, NO_KEEP);
  expect(page.getByText(NO_KEEP).elements()).toHaveLength(1);
  await keep.click({ force: true });
  await userEvent.keyboard("{Enter}");
  await frames(2);
  expect(server.projects[0].versions).toEqual(["claw 1"]);
  expect(server.requests.filter((request) => request.startsWith("POST"))).toEqual([]);
  await expect.element(keep).toBeVisible();
  await isFree(undo); // anyone may throw a change away
});

test("with the AI off the assistant panel says so and Send is not available", async () => {
  server.person.ai = false;
  server.person.position = "builder";
  await opened();
  const line = page.getByText(AI_OFF);
  await expect.element(line).toBeVisible();
  // Above the box, before anything is typed.
  expect(line.element().compareDocumentPosition(message.element()) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  await isGreyed(sendButton, AI_OFF);
  await expect.element(message).toHaveAccessibleDescription(AI_OFF);
  await message.fill("make a plate");
  await sendButton.click({ force: true });
  await message.click();
  await userEvent.keyboard("{Enter}");
  await frames(2);
  expect(server.receivedOf("job.start")).toEqual([]);
  expect(page.getByText(AI_OFF).elements()).toHaveLength(1); // said once
  await expect.element(message).toHaveValue("make a plate");

  // Without a position, the position is the reason, not the switch.
  server.sendMe({ position: "none" });
  await expect.element(page.getByText(NO_AI)).toBeVisible();
  expect(page.getByText(AI_OFF).query()).toBeNull();
  await isGreyed(sendButton, NO_AI);

  // A laptop that is not on the team any more is pointed to joining, not to a position.
  server.isRemoved = true;
  server.drop();
  await workspace.tryNow();
  await expect
    .element(page.getByRole("status").filter({ hasText: "This laptop was removed from the team. Ask a mentor for a new code." }))
    .toBeVisible();
  expect(page.getByText(NO_AI).query()).toBeNull();
  await expect.element(page.getByRole("button", { name: "Join with a code" })).toBeVisible();
});

test("a position change from the server changes the buttons without a restart", async () => {
  server.person.position = "builder";
  await conflicted();
  await isFree(keepAnyway);
  await keepAnyway.click();
  await expect.element(keepMine).toBeVisible();
  await isFree(keepMine);

  server.sendMe({ position: "none" });
  await isGreyed(keepMine, NO_KEEP);
  await keepMine.click({ force: true });
  await frames(2);
  expect(server.projects[0].versions).toHaveLength(2);
  await page.getByRole("button", { name: "Cancel" }).click();
  await isGreyed(keepAnyway, NO_KEEP);
  await keepAnyway.click({ force: true });
  await frames(2);
  expect(page.getByText(KEEP_MINE_WARNING).query()).toBeNull();
  await isGreyed(sendButton, NO_AI);

  // Back to Builder, with the AI switched off: Keep is back, Send says why.
  server.sendMe({ position: "builder", ai: false });
  await isFree(keepAnyway);
  await isGreyed(sendButton, AI_OFF);
  expect(page.getByText(NO_KEEP).query()).toBeNull();
  server.sendMe({ ai: true });
  await expect.element(page.getByText(AI_OFF)).not.toBeInTheDocument();
  // The AI is back, but the change still waits: Send names that, though the message box is empty.
  await isGreyed(sendButton, "Keep or undo the change first.");
  await keepAnyway.click();
  await expect.element(page.getByText(KEEP_MINE_WARNING)).toBeVisible();
  await keepMine.click();
  // Kept: now only the empty box holds Send back, and the placeholder says what to do.
  await expect.element(sendButton).toHaveAccessibleDescription("Describe a part or a change");
});

test("with no project open, New project says why for No position yet", async () => {
  server.person.position = "none";
  settings = { ...settings, lastProject: null };
  await start();
  const first = page.getByRole("complementary").getByRole("button", { name: "New project" });
  await isGreyed(first, NO_PROJECT);
  await first.click({ force: true });
  await userEvent.keyboard("{Enter}");
  expect(openProjects).not.toHaveBeenCalled();
  await isFree(page.getByRole("button", { name: "Open project" })); // looking is for everyone
});

test.for(["light", "dark"] as const)("at 911 x 480 in %s the position's reasons fit beside a change and can be read", async (theme) => {
  await commands.setTheme(theme);
  try {
    await page.viewport(911, 480);
    server.person.position = "none";
    await opened();
    workspace.measured(CLAW, "claw 1", reports.claw as unknown as Report);
    server.send(state("running"), proposed(reports.clawWiderHoles), state("done"));
    await isGreyed(keep, NO_KEEP);
    await expect.element(page.getByText(NO_AI)).toBeVisible();
    const isInside = (element: Element) => {
      const { left, right, top, bottom } = element.getBoundingClientRect();
      return left >= 0 && right <= 911 && top >= 0 && bottom <= 480;
    };
    const readable = (element: Element) =>
      expect(contrast(getComputedStyle(element).color, backgroundOf(element)), element.textContent!).toBeGreaterThanOrEqual(4.5);
    const reasons = [page.getByText(NO_KEEP).element(), page.getByText(NO_AI).element()];
    for (const element of reasons) readable(element);
    for (const element of [...reasons, keep.element(), message.element(), sendButton.element()]) {
      expect(isInside(element), element.textContent!).toBe(true);
    }
    expect(document.querySelector(".assistant")!.scrollWidth).toBe(document.querySelector(".assistant")!.clientWidth);
  } finally {
    await commands.setTheme("light");
  }
});

test("Stop stays focusable while the job stops or the server is away, and says why", async () => {
  await opened();
  await send("make a plate");
  server.send(state("running"));
  await isFree(stopButton);
  await stopButton.click();
  await isGreyed(stopButton, "Stopping");
  await stopButton.click({ force: true });
  expect(server.receivedOf("job.stop")).toHaveLength(1);
  server.isUp = false;
  server.drop(); // the job goes on without this laptop
  await isGreyed(stopButton, "Can't reach the server.");
  await stopButton.click({ force: true });
  expect(server.receivedOf("job.stop")).toHaveLength(1);
});

test("the usage line is found in the Assistant region", async () => {
  settings = { ...settings, model: null };
  await opened();
  const region = page.getByRole("region", { name: "Assistant" });
  await expect.element(region.getByText("Usage shows when you pick a model")).toBeVisible();
});

test("Send stays focusable while a job runs, and says why", async () => {
  await opened();
  await isGreyed(sendButton, "Describe a part or a change"); // nothing typed yet
  await send("make a plate");
  server.send(state("running"));
  await expect.element(stopButton).toBeVisible();
  await isGreyed(sendButton, "You can send the next message when this one is done.");
  await message.fill("and then");
  await isGreyed(sendButton, "You can send the next message when this one is done.");
  await sendButton.click({ force: true });
  expect(server.receivedOf("job.start")).toHaveLength(1);
  await expect.element(message).toHaveValue("and then");

  // Without the server, Send points to the line that says so.
  server.isUp = false;
  server.drop();
  await isGreyed(sendButton, "Can't reach the server.");
});
