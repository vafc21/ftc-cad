import { clearMocks } from "@tauri-apps/api/mocks";
import { useSyncExternalStore } from "react";
import { afterEach, beforeEach, expect, test, vi } from "vitest";
import { page, userEvent } from "vitest/browser";
import { render } from "vitest-browser-react";
import "../App.css";
import type { JobState, ServerMessage } from "../lib/protocol";
import type { Settings } from "../lib/settings";
import { Workspace, openSession } from "../state/workspace";
import { CLAW, FakeServer, JOB, proposalFor, savedSettings } from "../testingServer";
import { AssistantPanel } from "./AssistantPanel";

let server: FakeServer;
let settings: Settings;
let workspace: Workspace;
const openSettings = vi.fn();

beforeEach(() => {
  server = new FakeServer();
  server.projects = [{ id: CLAW, name: "Claw", versions: ["claw 1"] }];
  settings = savedSettings(server);
  server.install((command) => (command === "load_settings" ? settings : null));
  openSettings.mockReset();
});

afterEach(() => {
  workspace.stop();
  clearMocks();
});

function Panel() {
  const state = useSyncExternalStore(workspace.subscribe, workspace.getState);
  return (
    <div className="app">
      <AssistantPanel state={state} workspace={workspace} onOpenSettings={openSettings} />
    </div>
  );
}

async function start() {
  workspace = new Workspace();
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
const model = page.getByRole("combobox", { name: "Model" });
const speed = page.getByRole("combobox", { name: "Speed" });

const state = (value: JobState, reason?: string): ServerMessage => ({
  type: "job.state",
  job_id: JOB,
  project_id: CLAW,
  state: value,
  reason,
});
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
  await expect.element(page.getByText("Stopped")).toBeVisible();
  await expect.element(sendButton).toBeEnabled();
  expect(stopButton.query()).toBeNull();
});

test("the states are shown in words", async () => {
  await opened();
  for (const [value, words] of [
    ["queued", "Waiting in line"],
    ["running", "Working"],
    ["waiting_laptop", "Waiting for this laptop"],
    ["done", "Done"],
  ] as const) {
    server.send(state(value));
    await expect.element(page.getByText(words, { exact: true })).toBeVisible();
  }
});

test("a failure shows the server's reason and what to do, and the text before it stays", async () => {
  await opened();
  server.send(state("running"), text("I'll make"), state("failed", "You've hit your session limit · resets 3:45pm"));
  const reason = "You've hit your session limit · resets 3:45pm. Pick another model or try again.";
  await expect.element(page.getByText(reason)).toBeVisible();
  await expect.element(page.getByText("Failed", { exact: true })).toBeVisible();
  await expect.element(page.getByText("I'll make")).toBeVisible();
});

test("nothing is picked the first time, and the choice is the user's", async () => {
  settings = { ...settings, model: null };
  await opened();
  await message.fill("hello");
  await expect.element(model).toHaveValue("");
  await expect.element(page.getByText("Pick a model.")).toBeVisible();
  await expect.element(sendButton).toBeDisabled();
  await model.selectOptions("GPT-6.2 Sol");
  await expect.element(page.getByText("Pick a model.")).not.toBeInTheDocument();
  await sendButton.click();
  expect(server.receivedOf("job.start")).toMatchObject([{ model: "gpt-6.2-sol", effort: "high" }]);
});

test("the speeds are Quick, Normal and Best, and Best says that it is slow", async () => {
  await opened();
  await expect.element(speed).toHaveDisplayValue("Normal");
  const note = page.getByText("Best can take hours.");
  expect(note.query()).toBeNull();
  for (const [label, effort] of [["Quick", "medium"], ["Best", "max"], ["Normal", "high"]] as const) {
    await speed.selectOptions(label);
    expect(workspace.getState().effort).toBe(effort);
    expect(note.query() !== null).toBe(label === "Best");
  }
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
  const { container } = await opened();
  const odd = '<img src="x" onerror="document.title = `hacked`">\n**bold** & <b>b</b>';
  server.send(state("running"), text(odd), state("failed", odd));
  const answer = page.getByText(odd, { exact: true });
  await expect.element(answer).toBeVisible();
  expect(getComputedStyle(answer.element()).whiteSpace).toBe("pre-wrap");
  expect(container.querySelector("img, b")).toBeNull();
});

test("a change offers Keep and Undo, and has to be decided on before the next message", async () => {
  await opened();
  await message.fill("thicker");
  server.send(state("running"), proposalFor("claw new"));
  const keep = page.getByRole("button", { name: "Keep" });
  const undo = page.getByRole("button", { name: "Undo" });
  await expect.element(keep).toBeDisabled(); // the job is not over
  server.send(state("done"));
  await expect.element(keep).toBeEnabled();
  await expect.element(page.getByText("Keep or undo the change first.")).toBeVisible();
  await expect.element(sendButton).toBeDisabled();
  await keep.click();
  await expect.element(page.getByText("Kept as version 2")).toBeVisible();
  expect(keep.query()).toBeNull();
  expect(undo.query()).toBeNull();
  await expect.element(sendButton).toBeEnabled();
});

test("a change that is undone says so", async () => {
  await opened();
  server.send(state("running"), proposalFor("claw new"), state("done"));
  await page.getByRole("button", { name: "Undo" }).click();
  await expect.element(page.getByText("Undone")).toBeVisible();
  expect(server.projects[0].versions).toHaveLength(1);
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

test("without a server it says what to do", async () => {
  settings = { ...settings, url: null, key: null };
  await start();
  await expect.element(page.getByText(/address and this laptop's key/)).toBeVisible();
  await page.getByRole("button", { name: "Open settings" }).click();
  expect(openSettings).toHaveBeenCalledOnce();
  expect(message.query()).toBeNull();
});

test("a server that can't be reached, and a key that it doesn't know, are told in words", async () => {
  await opened();
  await message.fill("hello");
  server.isUp = false;
  server.drop();
  await expect.element(page.getByText("The server can't be reached. The app keeps trying.")).toBeVisible();
  await expect.element(sendButton).toBeDisabled();
  await expect.element(message).toHaveValue("hello");
  server.isUp = true;
  server.key = "another-key";
  await expect.element(page.getByText(/doesn't know this laptop's key/)).toBeVisible();
  await page.getByRole("button", { name: "Open settings" }).click();
  expect(openSettings).toHaveBeenCalledOnce();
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

test("the end of a long chat is in sight, also while it grows", async () => {
  await opened();
  server.send(state("running"), text("line\n".repeat(200)), text("the end"));
  const isInSight = () => {
    const chat = page.getByRole("log").element();
    return chat.scrollHeight > chat.clientHeight && Math.abs(chat.scrollTop) < 2;
  };
  await vi.waitFor(() => expect(isInSight()).toBe(true));
  server.send(text("\nmore\n".repeat(20)));
  await vi.waitFor(() => expect(openSession(workspace.getState())!.job!.text).toContain("more"));
  expect(isInSight()).toBe(true);
});
