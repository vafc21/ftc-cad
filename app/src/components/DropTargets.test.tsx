import { clearMocks, mockIPC, mockWindows } from "@tauri-apps/api/mocks";
import { emit } from "@tauri-apps/api/event";
import { afterEach, beforeEach, expect, test, vi } from "vitest";
import { page } from "vitest/browser";
import { cleanup, render } from "vitest-browser-react";
import "../App.css";
import { DropTargets } from "./DropTargets";

const onAdd = vi.fn();
const onNew = vi.fn();
const onRefused = vi.fn();
const props = { robot: null, whyNotNew: null, onAdd, onNew, onRefused };
const ROBOT = { name: "Robot", why: null };
const LEAD = "Mechanical leads and mentors can make a robot project.";

beforeEach(async () => {
  await page.viewport(1000, 600);
  for (const mock of [onAdd, onNew, onRefused]) mock.mockReset();
  mockWindows("main");
  mockIPC(() => {}, { shouldMockEvents: true });
});
afterEach(async () => {
  await cleanup(); // it stops listening, which needs the mock
  clearMocks();
});

/** As Tauri tells it, in the screen's pixels. */
const at = (x: number, y = 300) => ({ x: x * devicePixelRatio, y: y * devicePixelRatio });
const enter = (paths: string[], x = 250) => emit("tauri://drag-enter", { paths, position: at(x) });
const over = (x: number) => emit("tauri://drag-over", { position: at(x) });
const drop = (paths: string[], x = 250) => emit("tauri://drag-drop", { paths, position: at(x) });
const leave = () => emit("tauri://drag-leave");

const box = page.getByRole("status");
const targets = () => [...document.querySelectorAll<HTMLElement>(".drop-target")];
const lit = () => targets().filter((target) => target.dataset.over).map((target) => target.querySelector("strong")!.textContent);

async function shown(more: object = {}) {
  const screen = await render(<DropTargets {...props} {...more} />);
  await new Promise((done) => setTimeout(done, 20)); // the listener is there
  return screen;
}

test("without a robot open, a drop anywhere makes a new project named after the file", async () => {
  await shown();
  expect(box.query()).toBeNull();
  await enter(["C:\\robots\\Robot 12-20-26.STEP"]);
  await expect.element(box).toHaveTextContent('New projectNamed "Robot 12-20-26"');
  expect(targets()).toHaveLength(1);
  const { width, height } = targets()[0].getBoundingClientRect();
  expect([width > 900, height > 500]).toEqual([true, true]); // the whole window
  await drop(["C:\\robots\\Robot 12-20-26.STEP"], 5);
  expect(onNew).toHaveBeenCalledExactlyOnceWith(["C:\\robots\\Robot 12-20-26.STEP"]);
  await expect.element(box).not.toBeInTheDocument();
});

test("with a robot open, there are two places, and the one under the file is marked", async () => {
  await shown({ robot: ROBOT });
  await enter(["/a/arm.step", "/a/claw.stl", "/a/plate.obj"], 250);
  await expect.element(box).toHaveTextContent("Add to Robotarm and 2 more files");
  expect(lit()).toEqual(["Add to Robot"]);
  await over(750);
  await vi.waitFor(() => expect(lit()).toEqual(["New project"]));
  await drop(["/a/arm.step", "/a/claw.stl", "/a/plate.obj"], 750);
  expect(onNew).toHaveBeenCalledOnce();
  expect(onAdd).not.toHaveBeenCalled();
  await enter(["/a/arm.step"], 250);
  await expect.element(box).toBeVisible();
  await drop(["/a/arm.step"], 250);
  expect(onAdd).toHaveBeenCalledExactlyOnceWith(["/a/arm.step"]);
});

test("the two places share the whole window, so no drop falls between them", async () => {
  await shown({ robot: ROBOT });
  await enter(["/a/arm.step"]);
  await expect.element(box).toBeVisible();
  for (const [width, height] of [[1000, 600], [720, 420]]) {
    await page.viewport(width, height);
    for (let x = 0; x < width; x += 7) {
      for (const y of [0, height / 2, height - 1]) {
        const under = document.elementFromPoint(x, y)?.closest(".drop-target");
        expect(under && targets().indexOf(under as HTMLElement), `${x},${y}`).toBe(x < width / 2 ? 0 : 1);
      }
    }
  }
});

test("a drop so quick that nothing was drawn yet still goes where it was dropped", async () => {
  await shown({ robot: ROBOT });
  void enter(["/a/arm.step"], 750);
  await drop(["/a/arm.step"], 750);
  expect(onNew).toHaveBeenCalledExactlyOnceWith(["/a/arm.step"]);
  await expect.element(box).not.toBeInTheDocument();
});

test("leaving the window drops nothing", async () => {
  await shown();
  await enter(["/a/arm.step"]);
  await expect.element(box).toBeVisible();
  await leave();
  await expect.element(box).not.toBeInTheDocument();
  expect(onNew).not.toHaveBeenCalled();
});

test("who can't make a robot sees why, and a drop says it again", async () => {
  await shown({ whyNotNew: LEAD });
  await enter(["/a/arm.step"]);
  await expect.element(box).toHaveTextContent(LEAD);
  await drop(["/a/arm.step"]);
  expect(onNew).not.toHaveBeenCalled();
  expect(onRefused).toHaveBeenCalledExactlyOnceWith(LEAD);
});

test("a robot that is busy greys only its own place", async () => {
  await shown({ robot: { name: "Robot", why: 'Wait until "arm" is added.' } });
  await enter(["/a/claw.step"], 250);
  await expect.element(box).toHaveTextContent('Add to RobotWait until "arm" is added.');
  expect(lit()).toEqual([]);
  await drop(["/a/claw.step"], 250);
  expect(onRefused).toHaveBeenCalledExactlyOnceWith('Wait until "arm" is added.');
  await enter(["/a/claw.step"], 750);
  await expect.element(box).toBeVisible();
  await drop(["/a/claw.step"], 750);
  expect(onNew).toHaveBeenCalledOnce();
});

test("another program's file is told before it is dropped", async () => {
  await shown({ robot: ROBOT });
  await enter(["/a/arm.step", "/a/claw.sldprt"]);
  await expect.element(box).toHaveTextContent("This file can't be openedThe app can't read SolidWorks files.");
  await drop(["/a/arm.step", "/a/claw.sldprt"]);
  expect(onRefused).toHaveBeenCalledExactlyOnceWith(expect.stringContaining("File > Save As"));
  expect(onAdd).not.toHaveBeenCalled();
});

test("over an open dialog, a drop opens nothing and says so, also once the dialog is closed", async () => {
  await shown();
  const dialog = document.createElement("dialog");
  document.body.append(dialog);
  dialog.showModal();
  try {
    await enter(["/a/arm.step"]);
    await expect.element(box).toHaveTextContent("Finish what is open in front first, then drop the file.");
    // In the top layer, where what was shown last is in front.
    expect(document.querySelector(".drop")!.matches(":popover-open")).toBe(true);
    await drop(["/a/arm.step"]);
    expect(onNew).not.toHaveBeenCalled();
    expect(onRefused).toHaveBeenCalledExactlyOnceWith("Nothing was opened, because something else was open in front. Drop the file again.");
  } finally {
    dialog.remove();
  }
});

test("without Tauri nothing listens and nothing breaks", async () => {
  clearMocks();
  await shown();
  expect(box.query()).toBeNull();
});
