import { clearMocks, mockWindows } from "@tauri-apps/api/mocks";
import { StrictMode } from "react";
import { afterEach, beforeEach, expect, test, vi } from "vitest";
import { commands, page, userEvent } from "vitest/browser";
import { cleanup, render } from "vitest-browser-react";
import { App } from "./App";
import type { Report } from "./lib/engine";
import plate from "./lib/plate.py?raw";
import type { Settings } from "./lib/settings";
import { AUTO_CHECK_MS, type UpdateCheck } from "./lib/updates";
import { DRAW_CALLS, answer, countCalls, frames, inWideFont, plateGlb } from "./testing";
import { ARM, CLAW, FakeLaptop, FakeServer, JOB, JOB_2, REMOVED, REPORT, json, proposalFor, savedSettings } from "./testingServer";

let server: FakeServer;
let settings: Settings;
const runDesign = vi.fn();
const save = vi.fn();
const exportStep = vi.fn();
/** The Rust command that runs a subsystem's kept version for a robot. */
const placedModel = vi.fn();
/** The file dialog of Start from a CAD file, and the Rust commands that import the file. */
const openDialog = vi.fn();
const importRobotFile = vi.fn();
const convertRobotFile = vi.fn();
const robotFileModel = vi.fn();
const serverHasFile = vi.fn();
const exportRobot = vi.fn();
const forgetRobotFile = vi.fn();
/** What listens to files dragged over the window, by the event's name. */
let dragListeners: Record<string, number>;
/** Stand-ins for the Rust commands check_for_updates and open_release_page. */
const checkUpdates = vi.fn<() => Promise<UpdateCheck>>();
const openReleasePage = vi.fn();
let choices: unknown[];
let titles: string[];
/** The settings come from the disk once this is over. */
let settingsRead: Promise<void> | null;

/** The width on screen says which design it is. */
const WIDTHS: Record<string, number> = { "claw 1": 11, "claw new": 22, "claw from elsewhere": 33, "arm 1": 44, "start design": 55 };
const size = (source: string) => page.getByText(`Size: ${WIDTHS[source] ?? 60} x 40 x 6 mm`);

beforeEach(async () => {
  await commands.setTheme("light");
  await page.viewport(1366, 768);
  server = new FakeServer();
  server.projects = [
    { id: CLAW, name: "Claw", versions: ["claw 1"] },
    { id: ARM, name: "Arm", versions: ["arm 1"] },
  ];
  settings = { ...savedSettings(server), name: "Vlad" }; // asked for at the first start
  const laptop = new FakeLaptop(server, { get: () => settings, set: (next) => (settings = next) });
  choices = [];
  titles = [];
  settingsRead = null;
  const glb = await plateGlb();
  save.mockReset().mockResolvedValue(null);
  exportStep.mockReset().mockResolvedValue(null);
  placedModel.mockReset().mockImplementation(() => answer(JSON.stringify(REPORT), glb));
  openDialog.mockReset().mockResolvedValue(null);
  importRobotFile.mockReset();
  convertRobotFile.mockReset();
  robotFileModel.mockReset();
  serverHasFile.mockReset();
  exportRobot.mockReset().mockResolvedValue(null);
  forgetRobotFile.mockReset().mockResolvedValue(null);
  dragListeners = {};
  checkUpdates.mockReset().mockResolvedValue({ kind: "newest", version: "0.1.0" });
  openReleasePage.mockReset().mockResolvedValue(null);
  runDesign.mockReset().mockImplementation(({ source }) => {
    const report: Report = { ...REPORT, total_size: [WIDTHS[source] ?? 60, 40, 6] };
    return answer(JSON.stringify(report), glb);
  });
  server.install((command, args) => {
    if (command === "load_settings") return settingsRead ? settingsRead.then(() => settings) : settings;
    if (command === "save_choices") return void choices.push(args.choices);
    if (command === "run_design") return runDesign(args);
    if (command === "plugin:dialog|save") return save(args);
    if (command === "export_step") return exportStep(args);
    if (command === "placed_model") return placedModel(args);
    if (command === "plugin:dialog|open") return openDialog(args);
    if (command === "import_robot_file") return importRobotFile(args);
    if (command === "convert_robot_file") return convertRobotFile(args);
    if (command === "robot_file_state") return "ready"; // the import has just converted it
    if (command === "robot_file_model") return robotFileModel(args);
    if (command === "server_has_file") return serverHasFile(args);
    if (command === "export_robot") return exportRobot(args);
    if (command === "forget_robot_file") return forgetRobotFile(args);
    if (command === "cancel_engine") return null;
    if (command === "plugin:event|listen") return (dragListeners[args.event] = args.handler);
    if (command === "plugin:event|unlisten") return null;
    if (command === "plugin:window|set_title") return void titles.push(args.value);
    if (command === "check_for_updates") return checkUpdates();
    if (command === "open_release_page") return openReleasePage(args);
    return laptop.answer(command, args); // joining, and the name; it throws at any other command
  });
  mockWindows("main");
  (window as any).__TAURI_EVENT_PLUGIN_INTERNALS__ = { unregisterListener: () => {} };
});

afterEach(async () => {
  await cleanup(); // the app stops listening for dropped files, which needs the mocks
  clearMocks();
  vi.restoreAllMocks();
  localStorage.clear();
  sessionStorage.clear();
});

const keep = page.getByRole("button", { name: "Keep" });
const undo = page.getByRole("button", { name: "Undo" });
const getLatest = page.getByRole("button", { name: "Get latest" });
const exportButton = page.getByRole("button", { name: "Export STEP" });
const projectButton = page.getByRole("heading", { level: 1 }).getByRole("button");
const menu = page.getByRole("dialog", { name: "Projects" });
const updateLine = page.getByRole("banner").getByText(/is available/);
/** The automatic check, a few seconds after opening, with time to answer. */
const AFTER_CHECK = { timeout: AUTO_CHECK_MS + 3000 };

const running = { type: "job.state", job_id: JOB, project_id: CLAW, state: "running" } as const;
const done = { ...running, state: "done" } as const;

async function opened() {
  const screen = await render(<App />);
  await expect.element(size("claw 1")).toBeVisible();
  return screen;
}
async function proposed() {
  const screen = await opened();
  server.send(running, { type: "job.text", job_id: JOB, text: "I made it wider." }, proposalFor("claw new"), done);
  await expect.element(size("claw new")).toBeVisible();
  return screen;
}

test("the 3D view says how to use the mouse until the user has turned it once", async () => {
  vi.spyOn(Element.prototype, "setPointerCapture").mockImplementation(() => {});
  vi.spyOn(Element.prototype, "releasePointerCapture").mockImplementation(() => {});
  const { unmount } = await opened();
  const help = page.getByText("Drag: turn · Right-drag or Shift+drag: move · Scroll: zoom");
  await expect.element(help).toBeVisible();
  const view = document.querySelector(".view")!.getBoundingClientRect();
  const box = help.element().getBoundingClientRect();
  expect(box.left - view.left).toBeLessThan(20);
  expect(view.bottom - box.bottom).toBeLessThan(20);
  const canvas = document.querySelector("canvas")!;
  const { left, top, width, height } = canvas.getBoundingClientRect();
  const send = (type: string, dx: number) =>
    canvas.dispatchEvent(
      new PointerEvent(type, { bubbles: true, pointerId: 1, pointerType: "mouse", button: 0, buttons: type === "pointerup" ? 0 : 1, clientX: left + width / 2 + dx, clientY: top + height / 2 }),
    );
  send("pointerdown", 0);
  for (const dx of [20, 40, 60]) send("pointermove", dx);
  send("pointerup", 60);
  await expect.element(help).not.toBeInTheDocument();
  expect(choices.at(-1)).toMatchObject({ knowsView: true });
  await unmount();
  settings = { ...settings, knowsView: true };
  await opened();
  expect(help.query()).toBeNull();
});

test("without a server it shows the example, and says so", async () => {
  settings = { ...settings, url: null, key: null };
  await render(<App />);
  await expect.element(projectButton).toHaveTextContent("Example plate");
  await expect.element(size("the plate")).toBeVisible();
  expect(runDesign).toHaveBeenCalledWith({ projectId: "local", source: plate });
  await expect.element(page.getByText(/plate is only an example/)).toBeVisible();
  await expect.element(page.getByText("Server: not set up")).toBeVisible();
});

test("with a server it opens the last project, without showing the example first", async () => {
  await opened();
  await expect.element(projectButton).toHaveTextContent("Claw version 1");
  await expect.element(page.getByText("Server: on")).toBeVisible();
  expect(runDesign.mock.calls).toEqual([[{ projectId: CLAW, source: "claw 1" }]]);
});

test("a server that is off leaves the example, until it is back", async () => {
  server.isUp = false;
  await render(<App />);
  await expect.element(size("the plate")).toBeVisible();
  await expect.element(page.getByText("Server: off")).toBeVisible();
  // The laptop's side. Pressed in the same moment: the app's own next try, 1 s after the first, would
  // otherwise find Tailscale off first and take the button away while the click waits for it.
  const tryNow = page.getByRole("button", { name: "Try now" }).element() as HTMLElement;
  server.hasTailscale = false;
  tryNow.click();
  await expect.element(page.getByText("Server: Tailscale is off")).toBeVisible();
  server.hasTailscale = true;
  server.isUp = true;
  await expect.element(size("claw 1")).toBeVisible();
});

test("a proposal shows the new model, and Undo brings back the old one", async () => {
  await proposed();
  await expect.element(projectButton).toHaveTextContent("Claw version 1, changed");
  await undo.click();
  await expect.element(size("claw 1")).toBeVisible();
  await expect.element(projectButton).toHaveTextContent(/version 1$/);
  expect(server.receivedOf("job.dismiss")).toEqual([{ type: "job.dismiss", job_id: JOB }]);
});

test("Keep makes a new version and the model stays", async () => {
  await proposed();
  await keep.click();
  await expect.element(projectButton).toHaveTextContent("Claw version 2");
  await expect.element(size("claw new")).toBeVisible();
  expect(server.projects[0].versions).toEqual(["claw 1", "claw new"]);
  expect(runDesign).toHaveBeenCalledTimes(2); // keeping does not run it again
});

test("a 409 on Keep tells of the other laptop and keeps the proposal open", async () => {
  await proposed();
  server.projects[0].versions.push("claw from elsewhere");
  await keep.click();
  await expect
    .element(page.getByRole("alert"))
    .toHaveTextContent("Another laptop saved version 2 while this ran. This change was made on version 1.");
  await expect.element(size("claw new")).toBeVisible();
  await expect.element(projectButton).toHaveTextContent("Claw version 1, changed"); // what the view shows
  expect(getLatest.query()).toBeNull(); // first the change
  await page.getByRole("button", { name: "Use theirs" }).click();
  await expect.element(size("claw from elsewhere")).toBeVisible();
  expect(getLatest.query()).toBeNull();
  await expect.element(projectButton).toHaveTextContent("Claw version 2");
  await expect.element(exportButton).toBeEnabled();
});

test("another project shows nothing of the first one", async () => {
  await proposed();
  await projectButton.click();
  await menu.getByRole("button", { name: "Arm" }).click();
  await expect.element(size("arm 1")).toBeVisible();
  await expect.element(projectButton).toHaveTextContent("Arm version 1");
  expect(page.getByText("I made it wider.").query()).toBeNull();
  expect(keep.query()).toBeNull();
  const failed = { ...running, job_id: JOB_2, state: "failed", reason: "claw trouble" } as const;
  server.send({ ...running, job_id: JOB_2 }, failed);
  await frames(3);
  expect(page.getByText(/claw trouble/).query()).toBeNull();
  await projectButton.click();
  await menu.getByRole("button", { name: "Claw" }).click();
  await expect.element(page.getByText("I made it wider.")).toBeVisible();
  await expect.element(page.getByText(/claw trouble/)).toBeVisible();
});

test("a change that is ready in another project shows after the project button, and in the window title", async () => {
  await opened();
  await projectButton.click();
  await menu.getByRole("button", { name: "Arm" }).click();
  await expect.element(size("arm 1")).toBeVisible();
  const elsewhere = page.getByRole("button", { name: /change ready/ });
  expect(elsewhere.query()).toBeNull();
  server.send(running);
  await vi.waitFor(() => expect(titles.at(-1)).toBe("FTC CAD · working"));
  server.send(proposalFor("claw new"), done);
  await expect.element(elsewhere).toHaveTextContent("1 change ready");
  await vi.waitFor(() => expect(titles.at(-1)).toBe("FTC CAD · change ready"));
  expect(document.title).toBe("FTC CAD · change ready");
  await elsewhere.click();
  await expect.element(size("claw new")).toBeVisible();
  await expect.element(projectButton).toHaveTextContent("Claw version 1, changed");
  expect(elsewhere.query()).toBeNull(); // it is the open one now
  await keep.click();
  await vi.waitFor(() => expect(titles.at(-1)).toBe("FTC CAD"));
});

test("with changes ready in several other projects, the sign opens the list", async () => {
  server.projects.push({ id: "2d9f0b1c-74a5-4b0c-8e2d-9f6a1b3c5d70", name: "Wrist", versions: ["wrist 1"] });
  settings = { ...settings, lastProject: "2d9f0b1c-74a5-4b0c-8e2d-9f6a1b3c5d70" };
  await render(<App />);
  await expect.element(projectButton).toHaveTextContent("Wrist version 1");
  const armJob = { ...running, job_id: JOB_2, project_id: ARM } as const;
  server.send(running, proposalFor("claw new"), done);
  server.send(armJob, { ...proposalFor("arm new"), job_id: JOB_2, project_id: ARM }, { ...armJob, state: "done" });
  const elsewhere = page.getByRole("button", { name: /changes ready/ });
  await expect.element(elsewhere).toHaveTextContent("2 changes ready");
  await elsewhere.click();
  await expect.element(menu).toBeVisible();
  await expect.element(menu.getByRole("button", { name: /Claw/ })).toHaveTextContent("Claw change ready");
});

test("with no project open, the panel offers to make one or open one", async () => {
  settings = { ...settings, lastProject: null };
  await render(<App />);
  const make = page.getByRole("button", { name: "New project", exact: true });
  await expect.element(make).toBeVisible();
  expect(make.element().classList.contains("primary")).toBe(true);
  await make.click();
  await expect.element(menu).toBeVisible();
  await expect.element(menu.getByRole("textbox", { name: "New project" })).toHaveFocus();
  await userEvent.keyboard("Intake{Enter}");
  const message = page.getByRole("textbox", { name: "Message" });
  await expect.element(message).toHaveFocus(); // ready for the first request
  await expect.element(projectButton).toHaveTextContent("Intake version 1");
});

test("Open project opens the same list", async () => {
  settings = { ...settings, lastProject: null };
  await render(<App />);
  await page.getByRole("button", { name: "Open project", exact: true }).click();
  await expect.element(menu).toBeVisible();
  await menu.getByRole("button", { name: "Arm" }).click();
  await expect.element(size("arm 1")).toBeVisible();
});

test("before the server is set up, the list says where to do that", async () => {
  settings = { ...settings, url: null, key: null };
  await render(<App />);
  await projectButton.click();
  await expect.element(menu.getByText("Set up the server in Settings to see your projects.")).toBeVisible();
});

test("Export STEP is a plain button, and says when it holds a change that isn't kept", async () => {
  await proposed();
  expect(exportButton.element().classList.contains("primary")).toBe(false);
  save.mockResolvedValue("/home/claw.step");
  await exportButton.click();
  await expect.element(page.getByText("Saved to /home/claw.step (with the change that isn't kept yet)")).toBeVisible();
  await page.getByRole("button", { name: "Close", exact: true }).click();
  await keep.click();
  await expect.element(page.getByText("Kept as version 2")).toBeVisible();
  await exportButton.click();
  await expect.element(page.getByText("Saved to /home/claw.step", { exact: true })).toBeVisible();
});

test("Ask the assistant to fix it puts the request in the message box", async () => {
  await opened();
  const usual = runDesign.getMockImplementation()!;
  runDesign.mockImplementation((args) =>
    args.source === "claw new" ? Promise.reject({ kind: "build", message: "The hole is too big.", line: 6 }) : usual(args),
  );
  server.send(running, proposalFor("claw new"), done);
  await expect.element(page.getByText("The assistant's change has an error, so the 3D view can't show it.", { exact: false })).toBeVisible();
  const message = page.getByRole("textbox", { name: "Message" });
  await message.fill("and keep the holes");
  // The change isn't kept, and a message would go to the version before it: so it is undone first.
  await page.getByRole("button", { name: "Undo it and ask the assistant to fix it" }).click();
  await expect.element(message).toHaveValue("and keep the holes\nFix the error in the design");
  await expect.element(message).toHaveFocus();
  expect(keep.query()).toBeNull();
  await expect.element(page.getByRole("button", { name: "Bring it back" })).toBeVisible();
  await expect.element(page.getByRole("button", { name: "Send" })).toBeEnabled();
});

test("a project whose design fails shows nothing of the project before it", async () => {
  await opened();
  runDesign.mockImplementation(() => Promise.reject({ kind: "build", message: "The hole is too big.", line: 6 }));
  await projectButton.click();
  await menu.getByRole("button", { name: "Arm" }).click();
  const alert = page.getByRole("alert");
  await expect.element(alert).toHaveTextContent("The hole is too big.");
  await expect.element(alert).not.toHaveTextContent("You still see");
  expect(size("claw 1").query()).toBeNull();
  await expect.element(exportButton).toBeDisabled();
});

test("an export that ends in another project still says how it went", async () => {
  await opened();
  for (const outcome of ["saved", "failed"] as const) {
    const writing = Promise.withResolvers<null>();
    save.mockResolvedValue("/home/claw.step");
    exportStep.mockReturnValue(writing.promise);
    await exportButton.click();
    await expect.element(page.getByText("Saving the STEP file")).toBeVisible();
    await projectButton.click();
    await menu.getByRole("button", { name: outcome === "saved" ? "Arm" : "Claw" }).click();
    await expect.element(exportButton).toBeDisabled(); // one at a time
    if (outcome === "saved") writing.resolve(null);
    else writing.reject({ kind: "export", message: "The app can't save in that folder.", line: null });
    const said = outcome === "saved" ? page.getByText("Saved to /home/claw.step") : page.getByRole("alert");
    await expect.element(said).toBeVisible();
    await page.getByRole("button", { name: "Close", exact: true }).click();
  }
});

test("the change is only said to be in view once it is", async () => {
  await opened();
  const run = Promise.withResolvers<ArrayBuffer>();
  runDesign.mockReturnValueOnce(run.promise);
  server.send(running, proposalFor("claw new"), done);
  await expect.element(page.getByText("Change ready. The 3D view is still drawing it. It isn't saved yet.")).toBeVisible();
  run.resolve(answer(JSON.stringify({ ...REPORT, total_size: [22, 40, 6] }), await plateGlb()));
  await expect.element(page.getByText("Change ready. You see it in the 3D view. It isn't saved yet.")).toBeVisible();

  await keep.click();
  runDesign.mockImplementation(() => Promise.reject({ kind: "build", message: "The hole is too big.", line: 6 }));
  server.send({ ...running, job_id: JOB_2 }, { ...proposalFor("claw newer"), job_id: JOB_2, base_version: 2 }, {
    ...done,
    job_id: JOB_2,
  });
  await expect.element(page.getByText("Change ready, but the 3D view can't show it. It isn't saved yet.")).toBeVisible();
});

test("the list of projects says where a job works or a change waits", async () => {
  server.projects.push({ id: "2d9fbe5c-74f3-4b0a-a8d6-9e4fb0315ca7", name: "Slide", versions: ["s"] });
  await opened();
  server.send(running);
  await projectButton.click();
  await expect.element(menu.getByRole("button", { name: "Claw working" })).toBeVisible();
  await menu.getByRole("button", { name: "Arm" }).click();
  server.send(proposalFor("claw new"), done);
  await projectButton.click();
  await expect.element(menu.getByRole("button", { name: "Claw change ready" })).toBeVisible();
  await expect.element(menu.getByRole("button", { name: "Arm", exact: true })).toBeVisible();
  await expect.element(menu.getByRole("button", { name: "Slide", exact: true })).toBeVisible();
});

test("a new project opens with the start design", async () => {
  settings = { ...settings, lastProject: null };
  await render(<App />);
  await expect.element(page.getByRole("button", { name: "New project", exact: true })).toBeVisible();
  await projectButton.click();
  await menu.getByRole("textbox", { name: "New project" }).fill("Slide mount é");
  await menu.getByRole("button", { name: "Create" }).click();
  await expect.element(projectButton).toHaveTextContent("Slide mount é version 1");
  await expect.element(size("start design")).toBeVisible();
});

const welcome = page.getByRole("dialog", { name: "Welcome to FTC CAD" });
const joinDialog = page.getByRole("dialog", { name: "Join your team" });
const CODE = "KD7FQX3MPW9T";

test("at 911 x 480, after joining, the project keeps its name and the joined line gives way", async () => {
  await page.viewport(911, 480);
  settings = { ...settings, url: null, key: null, name: null };
  server.codes[CODE] = { name: "Maximiliana Fernández-Oyelaran", position: "lead" };
  await render(<App />);
  await userEvent.keyboard("Maximiliana{Enter}");
  await page.getByRole("textbox", { name: "Server address" }).fill(server.address);
  await page.getByRole("textbox", { name: "Code" }).fill(CODE);
  await page.getByRole("button", { name: "Check the code" }).click();
  await page.getByRole("button", { name: "Join", exact: true }).click();
  const said = "You joined as Maximiliana Fernández-Oyelaran, Mechanical lead, on Maximiliana's laptop.";
  const joined = page.getByRole("banner").getByText(said);
  await expect.element(joined).toBeVisible();
  await userEvent.keyboard("{Escape}"); // the project list
  await expect.element(projectButton).toHaveTextContent("Claw version 1");

  // The whole name shows; the joined line is cut with "…", and read out in full.
  const name = projectButton.element().querySelector(".name")!;
  expect(name.clientWidth).toBeGreaterThan(20);
  expect(name.scrollWidth).toBeLessThanOrEqual(name.clientWidth);
  const line = joined.element() as HTMLElement;
  expect(getComputedStyle(line).textOverflow).toBe("ellipsis");
  expect(line.scrollWidth).toBeGreaterThan(line.clientWidth);
  const bar = page.getByRole("banner").element().getBoundingClientRect();
  for (const button of ["Team", "Settings"]) {
    const { left, right } = page.getByRole("button", { name: button, exact: true }).element().getBoundingClientRect();
    expect(left, button).toBeGreaterThanOrEqual(bar.left);
    expect(right, button).toBeLessThanOrEqual(bar.right);
  }
  expect(line.getBoundingClientRect().left).toBeGreaterThanOrEqual(projectButton.element().getBoundingClientRect().right);
  expect(line.getBoundingClientRect().right).toBeLessThanOrEqual(page.getByText("Server: on").element().getBoundingClientRect().left);
  expect(document.documentElement.scrollWidth).toBe(911);
});

test("at the first start the name comes first, then joining with a code, and the key is nowhere afterwards", async () => {
  settings = { ...settings, url: null, key: null, name: null };
  server.codes[CODE] = { name: "Sam Lee", position: "builder" };
  await render(<App />);
  await expect.element(welcome).toBeVisible();
  await expect.element(page.getByRole("textbox", { name: "What's your name?" })).toHaveFocus();
  await userEvent.keyboard("Sam{Enter}");
  await expect.element(joinDialog).toBeVisible();
  expect(settings.name).toBe("Sam");
  await expect.element(page.getByText("Laptop name: Sam's laptop")).toBeVisible();
  await page.getByRole("textbox", { name: "Server address" }).fill(server.address);
  await page.getByRole("textbox", { name: "Code" }).fill("kd7f qx3m pw9t");
  await page.getByRole("button", { name: "Check the code" }).click();
  await expect.element(page.getByText("Sam Lee · Builder")).toBeVisible();
  await expect.element(page.getByText('You typed "Sam" at the start. The team will call you Sam Lee.')).toBeVisible();
  await page.getByRole("button", { name: "Join", exact: true }).click();

  // Join says who joined and opens the project list.
  await expect.element(page.getByRole("status").filter({ hasText: "You joined as Sam Lee, Builder, on Sam's laptop." })).toBeVisible();
  expect(joinDialog.query()).toBeNull();
  await expect.element(menu).toBeVisible();
  await expect.element(menu.getByRole("button", { name: "Claw" })).toBeVisible();
  await expect.element(page.getByText("Server: on")).toBeVisible();
  expect(settings.key).toMatch(/^[0-9a-f]{64}$/);
  expect(document.documentElement.outerHTML).not.toContain(settings.key);
  expect(JSON.stringify([{ ...localStorage }, { ...sessionStorage }, document.cookie])).not.toContain(settings.key);
  expect(document.documentElement.outerHTML).not.toContain(CODE);

  await userEvent.keyboard("{Escape}");
  await page.getByRole("button", { name: "Settings", exact: true }).click();
  await expect.element(page.getByText("Joined as Sam Lee · Builder, on Sam's laptop")).toBeVisible();
  expect(document.querySelector("dialog[open] input")).toBeNull(); // no key field, and the name is the team's now
});

test("a laptop with a key from before has the Jetson's name filled in, and needs no code", async () => {
  settings = { ...settings, name: null };
  await render(<App />);
  await expect.element(welcome).toBeVisible();
  const field = page.getByRole("textbox", { name: "What's your name?" });
  await expect.element(field).toHaveValue("Vlad");
  await page.getByRole("button", { name: "Continue" }).click();
  await expect.element(welcome).not.toBeInTheDocument();
  expect(settings.name).toBe("Vlad");
  expect(joinDialog.query()).toBeNull();
  await expect.element(size("claw 1")).toBeVisible();
});

test("Not now leaves the laptop working alone, and the panel offers the code again", async () => {
  settings = { ...settings, url: null, key: null, name: null };
  await render(<App />);
  await page.getByRole("textbox", { name: "What's your name?" }).fill("Sam");
  await page.getByRole("button", { name: "Continue" }).click();
  await page.getByRole("button", { name: "Not now" }).click();
  await expect.element(joinDialog).not.toBeInTheDocument();
  await expect.element(size("the plate")).toBeVisible();
  await expect.element(page.getByText("Server: not set up")).toBeVisible();
  await expect.element(page.getByText("The assistant runs on your team's server. Join with a code to use it.")).toBeVisible();
  expect(welcome.query()).toBeNull(); // the name is not asked again
  await page.getByRole("complementary").getByRole("button", { name: "Join with a code" }).click();
  await expect.element(joinDialog).toBeVisible();
  await userEvent.keyboard("{Escape}");
  await page.getByRole("button", { name: "Settings", exact: true }).click();
  await expect.element(page.getByRole("textbox", { name: "Your name" })).toHaveValue("Sam");
  await page.getByRole("dialog", { name: "Settings" }).getByRole("button", { name: "Join with a code" }).click();
  await expect.element(joinDialog).toBeVisible();
  expect(page.getByRole("dialog", { name: "Settings" }).query()).toBeNull();
});

test("closing the join dialog that came from Settings gives the focus to the Settings button", async () => {
  settings = { ...settings, url: null, key: null };
  await render(<App />);
  const settingsButton = page.getByRole("button", { name: "Settings", exact: true });
  await settingsButton.click();
  await page.getByRole("dialog", { name: "Settings" }).getByRole("button", { name: "Join with a code" }).click();
  await expect.element(joinDialog).toBeVisible();
  await page.getByRole("button", { name: "Not now" }).click();
  await expect.element(settingsButton).toHaveFocus();
  await settingsButton.click();
  await page.getByRole("dialog", { name: "Settings" }).getByRole("button", { name: "Join with a code" }).click();
  await userEvent.keyboard("{Escape}");
  await expect.element(joinDialog).not.toBeInTheDocument();
  await expect.element(settingsButton).toHaveFocus();
});

test("closing the join dialog of the first start gives the focus to the project button", async () => {
  settings = { ...settings, url: null, key: null, name: null };
  await render(<App />);
  await expect.element(page.getByRole("textbox", { name: "What's your name?" })).toHaveFocus();
  await userEvent.keyboard("Sam{Enter}");
  await expect.element(joinDialog).toBeVisible();
  await userEvent.keyboard("{Escape}");
  await expect.element(joinDialog).not.toBeInTheDocument();
  await expect.element(projectButton).toHaveFocus();
});

test("after joining, the status line says what the server answered", async () => {
  settings = { ...settings, url: null, key: null };
  server.codes[CODE] = { name: "Sam Lee", position: "builder" };
  const answer = { name: "Sam Lee", position: "builder", ai: false, is_owner: false, laptop_name: "Vlad's laptop 2" };
  // The first request is the check; the second, the join, is answered with a name the server picked.
  let joins = 0;
  server.intercept = (request) => (request === "POST /join" && ++joins === 2 ? json(200, answer) : null);
  await render(<App />);
  await page.getByRole("complementary").getByRole("button", { name: "Join with a code" }).click();
  await page.getByRole("textbox", { name: "Server address" }).fill(server.address);
  await page.getByRole("textbox", { name: "Code" }).fill(CODE);
  await page.getByRole("button", { name: "Check the code" }).click();
  await page.getByRole("button", { name: "Join", exact: true }).click();
  await expect.element(page.getByRole("status").filter({ hasText: "You joined as Sam Lee, Builder, on Vlad's laptop 2." })).toBeVisible();
});

test("Remove this laptop asks first, and then the laptop works alone with its name", async () => {
  server.person.is_owner = false; // the owner's laptops are removed on the Jetson
  await opened();
  await page.getByRole("button", { name: "Settings", exact: true }).click();
  await page.getByRole("button", { name: "Remove this laptop from the team" }).click();
  await page.getByRole("button", { name: "Remove this laptop", exact: true }).click();
  await expect.element(page.getByRole("button", { name: "Join with a code" }).first()).toBeVisible();
  expect(settings).toMatchObject({ key: null, url: server.address, name: "Vlad" });
  await expect.element(page.getByText("Server: not set up")).toBeVisible();
});

test("a removed laptop hears that it was removed and how to come back", async () => {
  await opened();
  server.isRemoved = true;
  server.drop();
  await page.getByRole("button", { name: "Try now" }).click();
  await expect.element(page.getByRole("complementary").getByRole("status").filter({ hasText: REMOVED })).toBeVisible();
  await expect.element(page.getByText("Server: laptop removed")).toBeVisible();
  await page.getByRole("button", { name: "Settings", exact: true }).click();
  const dialog = page.getByRole("dialog", { name: "Settings" });
  await expect.element(dialog.getByText(REMOVED)).toBeVisible();
  expect(dialog.getByText(/^Joined as/).query()).toBeNull();
  expect(dialog.getByRole("button", { name: "Remove this laptop from the team" }).query()).toBeNull();
  await dialog.getByRole("button", { name: "Join with a code" }).click();
  await expect.element(joinDialog).toBeVisible();
});

test("the list's New project follows the position the server sends", async () => {
  await opened();
  const why = "Builders and up can make projects. Your position: No position yet.";
  server.sendMe({ position: "none" });
  await projectButton.click();
  const name = menu.getByRole("textbox", { name: "New project" });
  await expect.element(name).toHaveAttribute("aria-disabled", "true");
  await expect.element(name).toHaveAccessibleDescription(why);
  server.sendMe({ position: "builder" });
  await expect.element(name).not.toHaveAttribute("aria-disabled", "true");
  expect(menu.getByText(why).query()).toBeNull();
});

test.for(["", " in a wide font"])("Team, before Settings, opens over the 3D view%s, and Escape gives the focus back to it", async (font) => {
  if (font) inWideFont();
  await page.viewport(911, 480);
  await opened();
  const team = page.getByRole("button", { name: "Team", exact: true });
  const settingsButton = page.getByRole("button", { name: "Settings", exact: true });
  expect(team.element().compareDocumentPosition(settingsButton.element()) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  await team.click();
  const screen = page.getByRole("dialog", { name: "Team" });
  await expect.element(screen.getByRole("option", { name: "Vlad (owner), Mentor, AI on, never seen" })).toHaveFocus();
  const view = document.querySelector(".middle")!.getBoundingClientRect();
  const box = screen.element().getBoundingClientRect();
  expect([box.left, box.top, box.width, box.height]).toEqual([view.left, view.top, view.width, view.height]);
  expect([box.width, box.height]).toEqual([631, 406]);
  expect(server.requests.filter((request) => request === "GET /team").length).toBeGreaterThanOrEqual(1);
  await userEvent.keyboard("{Escape}");
  await expect.element(screen).not.toBeInTheDocument();
  await expect.element(team).toHaveFocus();
});

/** Greyed out with its reason, and still reached by the keyboard. */
async function isGreyed(control: ReturnType<typeof page.getByRole>, why: string | RegExp) {
  await expect.element(control).toHaveAttribute("aria-disabled", "true");
  await expect.element(control).toHaveAccessibleDescription(why);
  await expect.element(control).not.toHaveAttribute("disabled"); // which would take it out of the keyboard's way
  control.element().focus();
  expect(document.activeElement).toBe(control.element());
}

test("while the last project opens, Team and Settings stay focusable and say why", async () => {
  const read = Promise.withResolvers<void>();
  settingsRead = read.promise;
  await render(<App />);
  const team = page.getByRole("button", { name: "Team", exact: true });
  const settingsButton = page.getByRole("button", { name: "Settings", exact: true });
  for (const button of [team, settingsButton]) {
    await isGreyed(button, "Opening the last project");
    await button.click({ force: true });
  }
  expect(page.getByRole("dialog").query()).toBeNull();
  read.resolve();
  await expect.element(size("claw 1")).toBeVisible();
  for (const button of [team, settingsButton]) {
    await expect.element(button).not.toHaveAttribute("aria-disabled");
    await expect.element(button).not.toHaveAccessibleDescription("Opening the last project");
  }
});

test("the assistant's text does not redraw the 3D view", async () => {
  await opened();
  server.send(running);
  await expect.element(page.getByText("Working", { exact: true })).toBeVisible();
  await frames(5);
  const canvas = document.querySelector("canvas")!;
  const draws = countCalls([...DRAW_CALLS], canvas);
  for (let i = 0; i < 20; i++) {
    server.send({ type: "job.text", job_id: JOB, text: `word ${i} ` });
    await frames(1);
  }
  await expect.element(page.getByText(/word 19/)).toBeVisible();
  expect(draws.count).toBe(0);
  expect(document.getAnimations()).toEqual([]); // nothing keeps the fan going
});

test("in React's strict mode, which starts everything twice, there is one connection", async () => {
  await render(
    <StrictMode>
      <App />
    </StrictMode>,
  );
  await expect.element(size("claw 1")).toBeVisible();
  expect(server.openSockets).toBe(1);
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

function textElements(): Element[] {
  return [...document.querySelectorAll("#root *, main *, header *, footer *, aside *")].filter((element) =>
    [...element.childNodes].some((node) => node.nodeType === Node.TEXT_NODE && node.textContent!.trim()),
  );
}

test.for(["light", "dark"] as const)("all texts can be read in the %s theme", async (theme) => {
  await commands.setTheme(theme);
  const check = (atLeast: number) => {
    const elements = textElements();
    expect(elements.length).toBeGreaterThan(atLeast);
    for (const element of elements) {
      const ratio = contrast(getComputedStyle(element).color, backgroundOf(element));
      expect(ratio, `${element.textContent} in ${theme}`).toBeGreaterThanOrEqual(4.5);
    }
    const fields = [...document.querySelectorAll("input, textarea, select")];
    expect(fields.length).toBeGreaterThan(1);
    for (const field of fields) {
      for (const part of [undefined, "::placeholder"]) {
        const ratio = contrast(getComputedStyle(field, part).color, backgroundOf(field));
        expect(ratio, `${field.outerHTML} ${part} in ${theme}`).toBeGreaterThanOrEqual(4.5);
      }
    }
  };
  await proposed();
  server.projects[0].versions.push("claw from elsewhere");
  await keep.click();
  await expect.element(page.getByRole("alert")).toBeVisible();
  check(15);
  await projectButton.click();
  await expect.element(menu.getByRole("button", { name: "Arm" })).toBeVisible();
  check(18);
  await userEvent.keyboard("{Escape}");
  await page.getByRole("button", { name: "Settings", exact: true }).click();
  await expect.element(page.getByText("Joined as Vlad · Mentor, on Vlad's laptop")).toBeVisible();
  checkUpdates.mockResolvedValue({ kind: "newer", version: "0.1.1" });
  await page.getByRole("button", { name: "Check for updates" }).click();
  await expect.element(page.getByRole("dialog").getByText(/is available/)).toBeVisible();
  await expect.element(updateLine).toBeVisible();
  check(20);
  await userEvent.keyboard("{Escape}");
  runDesign.mockImplementation(() => Promise.reject({ kind: "build", message: "The hole is too big.", line: 6 }));
  await page.getByRole("button", { name: "Use theirs" }).click();
  await expect.element(page.getByText(/so the 3D view can't show it/)).toBeVisible();
  server.send({ ...running, job_id: JOB_2 }, { ...running, job_id: JOB_2, state: "failed", reason: "Limit" });
  await expect.element(page.getByText("Failed.", { exact: true })).toBeVisible();
  check(15);
  await page.getByRole("button", { name: /Model and speed/ }).click();
  await expect.element(page.getByText("Left on your plans")).toBeVisible();
  check(40);
});

test("the keyboard reaches everything, with a visible focus", async () => {
  await proposed();
  await expect.element(page.getByRole("button", { name: "Fit" })).toBeVisible();
  const names: string[] = [];
  do {
    await userEvent.keyboard("{Tab}");
    const focused = document.activeElement!;
    const label = focused.closest("label")?.firstChild?.textContent;
    names.push(label ?? focused.getAttribute("aria-label")?.split(".")[0] ?? focused.textContent!);
    const { outlineStyle, outlineWidth } = getComputedStyle(focused);
    expect(outlineStyle, names.at(-1)).toBe("solid");
    expect(parseFloat(outlineWidth), names.at(-1)).toBeGreaterThanOrEqual(2);
  } while (names.at(-1) !== "Message" && names.length < 20);
  await userEvent.keyboard("{Tab}");
  names.push(document.activeElement!.textContent!);
  const top = ["Claw version 1, changed", "Team", "Settings", "Export STEP", "3D view", "Fit"];
  expect(names).toEqual([...top, "Chat", "Keep", "Undo", "Message", "Model and speed: Claude Opus 5.5 Normal"]);
});

test("the list of parts comes after Fit, and is named by how many parts there are", async () => {
  const glb = await plateGlb();
  const parts: Report["parts"] = ["left finger", "right finger"].map((name) => ({ name, size: [10, 20, 6], volume: 1200, valid: true }));
  runDesign.mockImplementation(({ source }) => {
    const report: Report = { ...REPORT, total_size: [WIDTHS[source] ?? 60, 40, 6], parts };
    return answer(JSON.stringify(report), glb);
  });
  await opened();
  const list = page.getByRole("list", { name: "2 parts" });
  await expect.element(list).toBeVisible();
  await expect.element(list.getByText("right finger")).toBeVisible();
  await expect.element(page.getByRole("contentinfo").getByText("2 parts", { exact: true })).toBeVisible(); // the same words
  page.getByRole("button", { name: "Fit" }).element().focus();
  const names: string[] = [];
  for (let i = 0; i < 3; i++) {
    await userEvent.keyboard("{Tab}");
    const focused = document.activeElement!;
    names.push(focused.getAttribute("aria-label") ?? focused.textContent!);
  }
  expect(names).toEqual(["Claw", "2 parts", "Chat"]);
});

test("once after opening, the app checks for a newer version, and shows it in the top bar", async () => {
  checkUpdates.mockResolvedValue({ kind: "newer", version: "0.1.1" });
  await opened();
  expect(checkUpdates).not.toHaveBeenCalled(); // opening doesn't wait for it
  expect(updateLine.query()).toBeNull();
  await expect.element(updateLine, AFTER_CHECK).toHaveTextContent("FTC CAD 0.1.1 is available · Download");
  expect(checkUpdates).toHaveBeenCalledOnce();
  const line = page.getByRole("banner").getByRole("status").filter({ hasText: /is available/ });
  await expect.element(line).toHaveTextContent("FTC CAD 0.1.1 is available · Download");
  expect(page.getByRole("dialog").query()).toBeNull(); // not a pop-up

  // From the keyboard: Download comes before Team and Settings.
  page.getByRole("button", { name: "Team", exact: true }).element().focus();
  await userEvent.keyboard("{Shift>}{Tab}{/Shift}");
  await expect.element(line.getByRole("button", { name: "Download" })).toHaveFocus();
  await userEvent.keyboard("{Enter}");
  expect(openReleasePage).toHaveBeenCalledExactlyOnceWith({ version: "0.1.1" });
  await new Promise((resolve) => setTimeout(resolve, AUTO_CHECK_MS + 500));
  expect(checkUpdates).toHaveBeenCalledOnce();
  await expect.element(updateLine).toBeVisible(); // until the app closes
});

test.for([
  ["on the newest version", () => checkUpdates.mockResolvedValue({ kind: "newest", version: "0.1.0" })],
  ["when GitHub can't be reached", () => checkUpdates.mockRejectedValue("error sending request")],
] as const)("%s, the automatic check shows nothing", async ([, answer]) => {
  answer();
  await opened();
  await vi.waitFor(() => expect(checkUpdates).toHaveBeenCalledOnce(), AFTER_CHECK);
  await new Promise((resolve) => setTimeout(resolve, 200));
  expect(updateLine.query()).toBeNull();
  expect(page.getByText(/Can't check for updates|newest version/).query()).toBeNull();
  expect(page.getByRole("alert").query()).toBeNull();
});

test("Check for updates in the settings also brings the line to the top bar", async () => {
  checkUpdates.mockResolvedValue({ kind: "newer", version: "0.2.0" });
  await opened();
  await page.getByRole("button", { name: "Settings", exact: true }).click();
  await page.getByRole("button", { name: "Check for updates" }).click();
  const dialog = page.getByRole("dialog", { name: "Settings" });
  await expect.element(dialog.getByRole("status")).toHaveTextContent("FTC CAD 0.2.0 is available · Download");
  await dialog.getByRole("button", { name: "Download" }).click();
  expect(openReleasePage).toHaveBeenCalledExactlyOnceWith({ version: "0.2.0" });
  await userEvent.keyboard("{Escape}");
  await expect.element(updateLine).toHaveTextContent("FTC CAD 0.2.0 is available · Download");
});

// A 1366 x 768 laptop, and the same one with Windows set to 150 %, also in a font wider than the Mac's.
test.for([
  [1366, 768, ""],
  [911, 480, ""],
  [911, 480, " in a wide font"],
] as const)("it fits a window of %i x %i%s, with much to show", async ([width, height, font]) => {
  if (font) inWideFont();
  await page.viewport(width, height);
  const long = "Long words ".repeat(90) + "x".repeat(300);
  server.projects[0].name = long;
  settings.effort = "max";
  checkUpdates.mockResolvedValue({ kind: "newer", version: "10.10.10" });
  await proposed();
  await expect.element(updateLine, AFTER_CHECK).toBeVisible();
  const view = () => page.getByRole("application").element().getBoundingClientRect();
  expect(view().width).toBeGreaterThan(width * 0.6);
  expect(view().height).toBeGreaterThan(height * 0.75);

  server.send({ type: "job.text", job_id: JOB, text: long });
  server.intercept = () => json(400, { error: long });
  await keep.click();
  await expect.element(page.getByRole("alert")).toBeVisible();
  const root = document.documentElement;
  const isInside = (element: Element) => {
    const { left, right, top, bottom } = element.getBoundingClientRect();
    return left >= 0 && right <= width && top >= 0 && bottom <= height;
  };
  const buttons = ["Download", "Team", "Settings", "Export STEP", "Keep", "Undo", "Send"].map((name) =>
    page.getByRole("button", { name, exact: true }).element(),
  );
  for (const element of [...buttons, page.getByRole("textbox", { name: "Message" }).element()]) {
    expect(isInside(element), element.textContent!).toBe(true);
  }
  expect(page.getByRole("log").element().clientHeight).toBeGreaterThan(40);
  expect([root.scrollWidth, root.scrollHeight]).toEqual([width, height]);

  runDesign.mockImplementation(() => Promise.reject({ kind: "build", message: long, line: 6 }));
  server.intercept = () => null;
  await undo.click();
  await expect.element(page.getByText(/so the 3D view can't show it/)).toBeVisible();
  expect(view().height).toBeGreaterThan(height * 0.4);
  expect([root.scrollWidth, root.scrollHeight]).toEqual([width, height]);
  expect(isInside(page.getByText("0 holes").element())).toBe(true);
});

// ---- robot projects ----

const ROBOT = "44444444-4444-4444-8444-444444444444";
/** A robot version as the server writes it, with the claw at X `x`. */
const robotVersion = (x: number) =>
  `{"robot": 1, "items": [{"id": "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa", "kind": "subsystem", "project": "${CLAW}", ` +
  `"version": 1, "name": "Claw", "at": [${x}, 0, 0], "turn": [0, 0, 0]}]}`;
const robotProject = () => server.projects.find(({ id }) => id === ROBOT)!;
const robotMain = page.getByRole("main");
const claw = robotMain.getByRole("button", { name: /^Claw v1/ });
const atX = page.getByRole("textbox", { name: "X", exact: true });

/** The robot project open, with the claw shown and picked. */
async function robotOpened() {
  server.projects.push({ id: ROBOT, name: "Robot", kind: "robot", versions: [robotVersion(0)] });
  settings = { ...settings, lastProject: ROBOT };
  await render(<App />);
  await expect.element(page.getByText(/^Size: .* mm$/)).toBeVisible();
  await claw.click();
}

async function openProject(name: RegExp) {
  await projectButton.click();
  await menu.getByRole("button", { name }).click();
}

test("a robot project shows its items, keeps a moved one, and keeps its change while another project is open", async () => {
  await robotOpened();
  await expect.element(page.getByText("1 item", { exact: true })).toBeVisible();
  expect(runDesign).not.toHaveBeenCalledWith(expect.objectContaining({ projectId: ROBOT }));
  expect(placedModel).toHaveBeenCalledExactlyOnceWith({ projectId: CLAW, version: 1, source: "claw 1" });
  await atX.fill("25");
  await userEvent.keyboard("{Enter}");
  await openProject(/Claw/);
  await expect.element(size("claw 1")).toBeVisible();
  await openProject(/Robot/);
  await expect.element(atX).toHaveValue("25"); // the same editor, with its change
  await robotMain.getByRole("button", { name: "Keep", exact: true }).click();
  await vi.waitFor(() => expect(robotProject().versions).toEqual([robotVersion(0), robotVersion(25)]));
  await expect.element(robotMain.getByRole("button", { name: "Keep", exact: true })).not.toBeInTheDocument();
  await expect.element(projectButton).toHaveTextContent("Robot version 2");
  expect(placedModel).toHaveBeenCalledTimes(1);
});

test("a newer robot version doesn't replace a change that isn't kept; Undo opens it", async () => {
  await robotOpened();
  await atX.fill("25");
  await userEvent.keyboard("{Enter}");
  await openProject(/Claw/);
  robotProject().versions.push(robotVersion(50)); // kept on another laptop
  await openProject(/Robot/);
  await expect.element(projectButton).toHaveTextContent("Robot version 2");
  await expect.element(atX).toHaveValue("25");
  await robotMain.getByRole("button", { name: "Undo", exact: true }).click();
  await expect.element(atX).toHaveValue("50");
  await expect.element(robotMain.getByRole("button", { name: "Keep", exact: true })).not.toBeInTheDocument();
});

test("after a robot Keep conflict, Get latest opens the newest version and the project no longer offers it", async () => {
  await robotOpened();
  await atX.fill("25");
  await userEvent.keyboard("{Enter}");
  robotProject().versions.push(robotVersion(50)); // kept on another laptop
  await robotMain.getByRole("button", { name: "Keep", exact: true }).click();
  await expect.element(robotMain.getByRole("alert")).toHaveTextContent(
    "This project changed on another laptop. Your change was not saved over it.",
  );
  await expect.element(projectButton).toHaveTextContent("Robot version 1"); // version 2 is offered
  await robotMain.getByRole("button", { name: "Get latest" }).click();
  await expect.element(atX).toHaveValue("50");
  await expect.element(projectButton).toHaveTextContent("Robot version 2");
  expect(robotProject().versions).toHaveLength(2);
});

// ---- starting from a CAD file ----

const FILE_REPORT = {
  kind: "step", units: "mm", units_from: "file", total_size: [60, 40, 6], solids: 1, parts: [], parts_cut: 0, mesh: null,
};
const ROBOT_PATH = "C:\\robots\\Robot 12-20-26.step";
const startButton = menu.getByRole("button", { name: "Start from a CAD file" });
const shownItem = page.getByRole("button", { name: "Robot 12-20-26 · 60 x 40 x 6 mm" });
const madeRobot = () => server.projects.find(({ name }) => name === "Robot 12-20-26");

/** The file dialog gives the file, and Rust copies it at once and converts it when `converted` says so. */
function cadFile(sha256 = "ab".repeat(32)) {
  const converted = Promise.withResolvers<unknown>();
  openDialog.mockResolvedValue([ROBOT_PATH]);
  importRobotFile.mockResolvedValue({ sha256, name: "Robot 12-20-26", bytes: 1000, wasNew: true });
  convertRobotFile.mockReturnValue(converted.promise);
  robotFileModel.mockImplementation(async () => answer(JSON.stringify(FILE_REPORT), await plateGlb()));
  return converted;
}

/** As Tauri tells of files dragged over the window. */
const dragged = (event: "enter" | "over" | "drop" | "leave", paths: string[] = [ROBOT_PATH], x = 200) =>
  (window as any).__TAURI_INTERNALS__.runCallback(dragListeners[`tauri://drag-${event}`], {
    event, id: 1, payload: { paths, position: { x: x * devicePixelRatio, y: 200 * devicePixelRatio } },
  });

test("Start from a CAD file opens the file on a robot's screen at once, and makes the project when it is open", async () => {
  const converted = cadFile();
  await opened();
  await projectButton.click();
  await startButton.click();

  await expect.element(projectButton).toHaveTextContent("Robot 12-20-26");
  await expect.element(menu).not.toBeInTheDocument();
  expect(openDialog).toHaveBeenCalledExactlyOnceWith({
    options: {
      title: "Start from a CAD file",
      multiple: true,
      directory: false,
      filters: [{ name: "CAD files", extensions: expect.arrayContaining(["step", "igs", "stl", "3mf", "zip"]) }, { name: "All files", extensions: ["*"] }],
    },
  });
  await expect.element(page.getByText(/^Copying the file · \d:\d\d$/)).toBeVisible();
  expect(importRobotFile).toHaveBeenCalledExactlyOnceWith({ path: ROBOT_PATH });
  // Nothing can be changed yet, with the reason, and the chat of the project before it is gone.
  await expect.element(robotMain.getByRole("button", { name: "Add a subsystem" })).toHaveAccessibleDescription("You can change and export the robot once its file is open.");
  await expect.element(exportButton).toHaveAccessibleDescription("You can change and export the robot once its file is open."); // said once for all
  expect(page.getByText("There is nothing to export.").query()).toBeNull();
  await expect.element(page.getByText("The assistant can't change a robot yet.")).toBeVisible();
  expect(madeRobot()).toBeUndefined(); // it could still fail or be cancelled

  converted.resolve(FILE_REPORT);
  await expect.element(projectButton).toHaveTextContent("Robot 12-20-26 version 1");
  await expect.element(shownItem).toBeVisible();
  expect(madeRobot()).toMatchObject({ kind: "robot", versions: ['{"robot": 1, "items": []}'] });
  await expect.element(robotMain.getByRole("button", { name: "Add a subsystem" })).not.toHaveAttribute("aria-disabled");
  serverHasFile.mockResolvedValue(true);
  await robotMain.getByRole("button", { name: "Keep", exact: true }).click(); // into the project that was made
  await vi.waitFor(() => expect(madeRobot()!.versions).toHaveLength(2));
});

test("Start from a CAD file does nothing when the dialog is closed without a file", async () => {
  openDialog.mockResolvedValue(null);
  await opened();
  const before = server.projects.length;
  await projectButton.click();
  await startButton.click();
  await vi.waitFor(() => expect(openDialog).toHaveBeenCalledOnce());
  await new Promise((resolve) => setTimeout(resolve, 50));
  expect(server.projects).toHaveLength(before);
  expect(importRobotFile).not.toHaveBeenCalled();
  await expect.element(projectButton).toHaveTextContent("Claw version 1");
});

test("Cancel goes back to the project before, and leaves nothing on the server or on the laptop", async () => {
  const converted = cadFile("cd".repeat(32)); // one that no robot of the other tests had in its list
  await opened();
  const before = server.projects.length;
  await projectButton.click();
  await startButton.click();
  await page.getByRole("button", { name: "Cancel" }).click();
  converted.reject({ kind: "cancelled", message: "Stopped.", line: null });
  await expect.element(projectButton).toHaveTextContent("Claw version 1");
  await expect.element(projectButton).toHaveFocus(); // Cancel is gone
  await vi.waitFor(() => expect(forgetRobotFile).toHaveBeenCalledOnce());
  expect(server.projects).toHaveLength(before);
  expect(page.getByRole("alert").query()).toBeNull();
});

test("a file dropped on a robot that is importing is told to wait, and one dropped after that is taken", async () => {
  const converted = cadFile();
  await robotOpened();
  await vi.waitFor(() => expect(Object.keys(dragListeners)).toHaveLength(4));
  const drops = document.getElementsByClassName("drop");
  const next = "C:\\robots\\claw arm.step";
  dragged("drop");
  await expect.element(page.getByText(/^(Copying|Reading) the file/)).toBeVisible();
  dragged("enter", [next]);
  await vi.waitFor(() => expect(drops[0]).toHaveTextContent('Add to RobotWait until "Robot 12-20-26" is added.'));
  dragged("drop", [next]);
  await expect.element(page.getByRole("alert")).toHaveTextContent('Wait until "Robot 12-20-26" is added.');
  expect(importRobotFile).toHaveBeenCalledOnce();

  // The whole window is drawn again while it goes on, and not when it ends.
  await page.getByRole("button", { name: "Settings" }).click();
  await userEvent.keyboard("{Escape}");
  converted.resolve(FILE_REPORT);
  await expect.element(shownItem).toBeVisible();
  dragged("enter", [next]);
  await vi.waitFor(() => expect(drops[0]).toHaveTextContent("Add to Robotclaw arm"));
  dragged("drop", [next]);
  await vi.waitFor(() => expect(importRobotFile).toHaveBeenLastCalledWith({ path: next }));
});

test("a file that can't be read leaves no project and says why where the user was", async () => {
  const converted = cadFile();
  await opened();
  const before = server.projects.length;
  await projectButton.click();
  await startButton.click();
  converted.reject({ kind: "damaged", message: "This STEP file can't be read. It may be damaged or only half copied.", line: null });
  await expect.element(page.getByRole("alert")).toHaveTextContent(
    "Robot 12-20-26.step: This STEP file can't be read. It may be damaged or only half copied. No project was made.",
  );
  await expect.element(projectButton).toHaveTextContent("Claw version 1");
  expect(server.projects).toHaveLength(before);
  await page.getByRole("alert").getByRole("button", { name: "Close" }).click();
  await expect.element(page.getByRole("alert")).not.toBeInTheDocument();
});

test("a file goes on opening while another project is on screen, and is told when it is ready", async () => {
  const converted = cadFile();
  serverHasFile.mockResolvedValue(true);
  await opened();
  await projectButton.click();
  await startButton.click();
  await expect.element(projectButton).toHaveTextContent("Robot 12-20-26");
  await openProject(/Arm/);
  await expect.element(size("arm 1")).toBeVisible();
  // It is in the list, to go back to; a second one waits.
  await projectButton.click();
  await expect.element(startButton).toHaveAccessibleDescription('Wait until "Robot 12-20-26" is open.');
  await menu.getByRole("button", { name: "Robot 12-20-26 opening" }).click();
  await expect.element(page.getByRole("button", { name: "Cancel" })).toBeVisible();
  await openProject(/Arm/);
  await expect.element(size("arm 1")).toBeVisible();

  converted.resolve(FILE_REPORT);
  const ready = page.getByRole("status").filter({ hasText: '"Robot 12-20-26" is ready.' });
  await expect.element(ready).toBeVisible();
  await expect.element(projectButton).toHaveTextContent("Arm version 1"); // the screen isn't taken away
  await ready.getByRole("button", { name: "Open" }).click();
  await expect.element(ready).not.toBeInTheDocument();
  await expect.element(shownItem).toBeVisible();
  await robotMain.getByRole("button", { name: "Keep", exact: true }).click();
  await vi.waitFor(() => expect(madeRobot()!.versions).toHaveLength(2));
  await expect.element(projectButton).toHaveTextContent("Robot 12-20-26 version 2");
});

test("a file dropped on the window starts a project from it", async () => {
  cadFile().resolve(FILE_REPORT);
  await opened();
  await vi.waitFor(() => expect(Object.keys(dragListeners)).toHaveLength(4));
  dragged("enter");
  await expect.element(page.getByText('Named "Robot 12-20-26"')).toBeVisible();
  dragged("drop");
  await expect.element(shownItem).toBeVisible();
  expect(madeRobot()).toMatchObject({ kind: "robot" });
});

test("a file dropped on an open robot is added to it, or starts a new one", async () => {
  cadFile().resolve(FILE_REPORT);
  await robotOpened();
  const before = server.projects.length;
  dragged("enter");
  await expect.element(page.getByText("Add to Robot")).toBeVisible();
  dragged("drop");
  await expect.element(shownItem).toBeVisible();
  await expect.element(projectButton).toHaveTextContent("Robot version 1"); // the same robot
  expect(server.projects).toHaveLength(before);
  dragged("drop", [ROBOT_PATH], 1200); // the right half: New project
  await vi.waitFor(() => expect(server.projects).toHaveLength(before + 1));
});

test("a builder who drops a file reads why no robot can be made", async () => {
  server.person = { ...server.person, position: "builder" };
  await opened();
  await vi.waitFor(() => expect(Object.keys(dragListeners)).toHaveLength(4));
  dragged("enter");
  const over = page.getByRole("status").filter({ hasText: "Not now" });
  await expect.element(over).toHaveTextContent("Mechanical leads and mentors can make a robot project. Your position: Builder.");
  dragged("drop");
  await expect.element(page.getByRole("alert")).toHaveTextContent("Mechanical leads and mentors can make a robot project.");
  expect(importRobotFile).not.toHaveBeenCalled();
});

test("the first screen, with no project open, offers to start from a CAD file", async () => {
  cadFile().resolve(FILE_REPORT);
  server.projects = [];
  settings = { ...settings, ...{ lastProject: null } };
  await render(<App />);
  const first = page.getByRole("complementary").getByRole("button", { name: "Start from a CAD file" });
  await expect.element(first).toHaveAccessibleDescription(/You can also drop the file on this window\.$/);
  await first.click();
  await expect.element(shownItem).toBeVisible();
  expect(madeRobot()).toMatchObject({ kind: "robot" });
});

test("a robot export goes on while another project is open, and says how it went back in the robot", async () => {
  await robotOpened();
  const writing = Promise.withResolvers<null>();
  save.mockResolvedValue("/home/robot.step");
  exportRobot.mockReturnValue(writing.promise);
  await exportButton.click();
  await page.getByRole("dialog", { name: "Export STEP" }).getByRole("button", { name: "Export", exact: true }).click();
  await expect.element(page.getByText("Saving the STEP file")).toBeVisible();
  expect(exportRobot).toHaveBeenCalledExactlyOnceWith(expect.objectContaining({ projectId: ROBOT, destPath: "/home/robot.step" }));

  await openProject(/Claw/);
  await expect.element(size("claw 1")).toBeVisible();
  await openProject(/Robot/);
  await expect.element(exportButton).toHaveAttribute("aria-disabled", "true"); // its export still runs
  await expect.element(exportButton).toHaveAccessibleDescription("Saving the STEP file");

  await openProject(/Claw/);
  await expect.element(size("claw 1")).toBeVisible();
  writing.resolve(null);
  await openProject(/Robot/);
  await expect.element(page.getByText("Saved to /home/robot.step")).toBeVisible();
  await expect.element(exportButton).not.toHaveAttribute("aria-disabled");
  expect(exportRobot).toHaveBeenCalledOnce();
});

const addPart = page.getByRole("button", { name: "Add a part" });
const partsWindow = page.getByRole("dialog", { name: "Parts library" });

/** The laptop has no part's STEP file yet: it is downloaded and converted. */
function withParts() {
  const report = { units: "mm", total_size: [60, 40, 6], solids: 1, parts: [], parts_cut: 0 };
  convertRobotFile.mockResolvedValue(report);
  robotFileModel.mockImplementation(async () => answer(JSON.stringify(report), await plateGlb()));
}

test("a part from the library goes into the robot while another project is open, and is kept with it", async () => {
  withParts();
  serverHasFile.mockResolvedValue(true); // the server fetched it itself
  const fetched = Promise.withResolvers<void>();
  server.answerLater = () => (server.lastRequest?.url.endsWith("/parts/fetch") ? fetched.promise : Promise.resolve());
  await robotOpened();
  await addPart.click();
  await partsWindow.getByRole("textbox", { name: "Search for a part" }).fill("core hex");
  await partsWindow.getByRole("button", { name: "Add Core Hex Motor" }).click();
  await expect.element(partsWindow.getByText(/^Getting it from REV/)).toBeVisible();
  await openProject(/Arm/);
  await expect.element(size("arm 1")).toBeVisible();
  await expect.element(addPart).not.toBeInTheDocument(); // a subsystem is a design, not a list of parts
  expect(partsWindow.query()).toBeNull();
  fetched.resolve();
  await vi.waitFor(() => expect(robotFileModel).toHaveBeenCalled());

  await openProject(/Robot/);
  await expect.element(robotMain.getByRole("button", { name: "Core Hex Motor REV-41-1300 · 60 x 40 x 6 mm" })).toBeVisible();
  await robotMain.getByRole("button", { name: "Keep", exact: true }).click();
  await vi.waitFor(() => expect(robotProject().versions).toHaveLength(2));
  const { items } = JSON.parse(robotProject().versions[1]);
  expect(items[1]).toMatchObject({ kind: "file", file: "c2".repeat(32), name: "Core Hex Motor REV-41-1300", turn: [0, 0, 0] });
  expect(items[1].at[0]).toBeGreaterThan(30);
});

test("the library says why the server can't be reached, and searches once it is back", async () => {
  withParts();
  await robotOpened();
  server.isUp = false;
  server.drop();
  await addPart.click();
  await expect.element(partsWindow.getByText(/^The server can't be reached\. Only parts already on this laptop can be used/)).toBeVisible();
  server.isUp = true;
  await expect.element(partsWindow.getByText("2,422 goBILDA and 1,090 REV parts can be searched."), { timeout: 5000 }).toBeVisible();
});
