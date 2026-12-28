import { clearMocks, mockIPC } from "@tauri-apps/api/mocks";
import type { ReactNode } from "react";
import { afterEach, beforeEach, expect, onTestFinished, test, vi } from "vitest";
import { commands, page, userEvent } from "vitest/browser";
import { render as renderAlone } from "vitest-browser-react";
import "../App.css";
import { type FileItem, type RobotDoc, type SubsystemItem, writeRobot } from "../lib/robot";
import type { FileReport } from "../lib/robotFiles";
import type { ProjectInfo } from "../lib/serverClient";
import type { ItemView, RobotEditor, RobotState } from "../state/robot";
import { inWideFont, plateGlb } from "../testing";
import { RobotDesign } from "./RobotDesign";

const WHY = "Mechanical leads and mentors can change the robot. Your position: Builder.";
const INTAKE = "11111111-1111-4111-8111-111111111111";
const CLAW = "22222222-2222-4222-8222-222222222222";
const ROBOT_PROJECT = "33333333-3333-4333-8333-333333333333";
const NOW = 1_800_000_000_000;

const robot: FileItem = {
  id: "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa",
  kind: "file",
  file: "ab".repeat(32),
  name: "Robot 12-20-26",
  at: [0, 0, 0],
  turn: [0, 0, 0],
};
const intake: SubsystemItem = {
  id: "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb",
  kind: "subsystem",
  project: INTAKE,
  version: 7,
  name: "Intake",
  at: [100, 0, 0],
  turn: [0, 0, 90],
};
const doc: RobotDoc = { robot: 1, items: [robot, intake] };
const projects: ProjectInfo[] = [
  { id: ROBOT_PROJECT, name: "Robot", latest: 3, kind: "robot" },
  { id: INTAKE, name: "Intake", latest: 7, kind: "subsystem" },
  { id: CLAW, name: "Claw", latest: 2, kind: "subsystem" },
];

let plate: ArrayBuffer;
let shown: Record<string, ItemView>;
/** The file dialog of Import: the paths chosen, or `null` when it is closed without one. */
const openDialog = vi.fn<(args: unknown) => string[] | null>();

beforeEach(async () => {
  await commands.setTheme("light");
  await page.viewport(1366, 768);
  vi.spyOn(Date, "now").mockReturnValue(NOW);
  plate = await plateGlb();
  openDialog.mockReset().mockReturnValue(null);
  mockIPC((command, args) => {
    if (command === "plugin:dialog|open") return openDialog(args);
    throw new Error(`unexpected command ${command}`);
  });
  shown = {
    [robot.id]: { step: "shown", glb: plate, size: [570, 446, 376], isFile: true },
    [intake.id]: { step: "shown", glb: plate, size: [60, 40, 6], isFile: false },
  };
});

afterEach(() => {
  clearMocks();
  vi.restoreAllMocks();
});

/** Only the state and the methods the screen uses; each method is a spy. */
function fakeEditor(state: Partial<RobotState> = {}) {
  let current: RobotState = {
    keptVersion: 3,
    kept: doc,
    doc,
    picked: null,
    views: shown,
    importing: null,
    keeping: null,
    notice: null,
    canKeep: true,
    ...state,
  };
  const listeners = new Set<() => void>();
  const fake = {
    subscribe: (listener: () => void) => {
      listeners.add(listener);
      return () => void listeners.delete(listener);
    },
    getState: () => current,
    set(change: Partial<RobotState>) {
      current = { ...current, ...change };
      for (const listener of [...listeners]) listener();
    },
    isChanged: () => writeRobot(current.doc) !== writeRobot(current.kept),
    pick: vi.fn((id: string | null) => fake.set({ picked: id })),
    move: vi.fn(),
    remove: vi.fn(),
    useNewer: vi.fn(),
    undo: vi.fn(),
    keep: vi.fn(async () => {}),
    retry: vi.fn(),
    addSubsystem: vi.fn(async () => {}),
    getLatest: vi.fn(async () => {}),
    importFiles: vi.fn(async () => {}),
    readIn: vi.fn(async () => {}),
    cancelImport: vi.fn(),
  };
  return fake;
}
type Fake = ReturnType<typeof fakeEditor>;

/** At its place in the window. */
function render(editor: Fake, more: { projects?: ProjectInfo[]; whyNotChange?: string | null } = {}) {
  const design: ReactNode = (
    <RobotDesign
      id={ROBOT_PROJECT}
      name="Robot"
      editor={editor as unknown as RobotEditor}
      projects={more.projects ?? projects}
      whyNotChange={more.whyNotChange ?? null}
      hasViewHelp={false}
      onViewTurned={() => {}}
    />
  );
  return renderAlone(design, { wrapper: ({ children }) => <div className="app">{children}</div> });
}

const button = (name: string) => page.getByRole("button", { name, exact: true });
/** A DOM click: Playwright's own waits for a control that isn't greyed out. */
const press = (name: string) => (button(name).element() as HTMLElement).click();
const field = (name: string) => page.getByRole("textbox", { name, exact: true });
const at = page.getByRole("region", { name: "At" });

test("the list shows each item with its size and version", async () => {
  await render(fakeEditor());
  await expect.element(button("Robot 12-20-26 · 570 x 446 x 376 mm")).toBeVisible();
  await expect.element(page.getByText("Intake v7", { exact: true })).toBeVisible();
  await expect.element(button("Intake v7 · 60 x 40 x 6 mm")).toBeVisible();
  await expect.element(page.getByRole("list", { name: "2 items" })).toBeVisible();
});

test("a renamed subsystem shows its new name", async () => {
  const renamed = projects.map((project) => (project.id === INTAKE ? { ...project, name: "Intake 2" } : project));
  await render(fakeEditor(), { projects: renamed });
  await expect.element(page.getByText("Intake 2 v7", { exact: true })).toBeVisible();
  expect(page.getByText("Intake v7", { exact: true }).query()).toBeNull();
});

test("picking an item opens At with its numbers", async () => {
  const editor = fakeEditor();
  await render(editor);
  expect(at.query()).toBeNull();
  await button("Intake v7 · 60 x 40 x 6 mm").click();
  expect(editor.pick).toHaveBeenCalledWith(intake.id);
  await expect.element(at).toBeVisible();
  await expect.element(field("X")).toHaveValue("100");
  await expect.element(field("Y")).toHaveValue("0");
  await expect.element(field("Turn Z")).toHaveValue("90");
  await expect.element(button("Intake v7 · 60 x 40 x 6 mm")).toHaveAttribute("aria-pressed", "true");
  await expect.element(field("X")).toHaveFocus(); // At is one key away

  await field("X").fill("abc");
  await userEvent.keyboard("{Enter}");
  await expect.element(at.getByText("Type a number.")).toBeVisible();
  await expect.element(field("X")).toHaveAttribute("aria-invalid", "true");
  await expect.element(field("X")).toHaveAccessibleDescription("Type a number.");
  await field("X").fill("20000");
  await userEvent.keyboard("{Enter}");
  await expect.element(at.getByText("Use a number from -10000 to 10000.")).toBeVisible();
  await field("Turn X").fill("400");
  await userEvent.keyboard("{Enter}");
  await expect.element(at.getByText("Use a number from -360 to 360.")).toBeVisible();
  expect(editor.move).not.toHaveBeenCalled();

  await field("Turn X").fill("-15.5");
  await userEvent.keyboard("{Enter}");
  expect(editor.move).toHaveBeenLastCalledWith(intake.id, [100, 0, 0], [-15.5, 0, 90]);
  await field("X").fill("25");
  await userEvent.keyboard("{Enter}");
  expect(editor.move).toHaveBeenLastCalledWith(intake.id, [25, 0, 0], [0, 0, 90]);
  await expect.element(field("X")).not.toHaveAttribute("aria-invalid");
  expect(at.getByText("Type a number.").query()).toBeNull();

  await at.getByRole("button", { name: "Remove from the robot" }).click();
  expect(editor.remove).toHaveBeenCalledWith(intake.id);
});

test("a moved item shows its new numbers", async () => {
  const editor = fakeEditor({ picked: intake.id });
  await render(editor);
  await expect.element(field("X")).toHaveValue("100");
  const moved = { ...intake, at: [12.5, -3, 0] as [number, number, number] };
  editor.set({ doc: { robot: 1, items: [robot, moved] } });
  await expect.element(field("X")).toHaveValue("12.5");
  await expect.element(field("Y")).toHaveValue("-3");
});

test("Escape in At closes it without taking what was typed, and the focus goes back to the item", async () => {
  const editor = fakeEditor({ picked: intake.id });
  await render(editor);
  for (const typed of ["abc", "25"]) {
    editor.pick(intake.id);
    await field("X").fill(typed);
    await userEvent.keyboard("{Escape}");
    expect(editor.pick).toHaveBeenLastCalledWith(null);
    await expect.element(at).not.toBeInTheDocument();
    await expect.element(button("Intake v7 · 60 x 40 x 6 mm")).toHaveFocus();
  }
  expect(editor.move).not.toHaveBeenCalled();
});

test("Close in At gives the focus back to the item", async () => {
  const editor = fakeEditor();
  await render(editor);
  await button("Robot 12-20-26 · 570 x 446 x 376 mm").click();
  await at.getByRole("button", { name: "Close" }).click();
  await expect.element(at).not.toBeInTheDocument();
  await expect.element(button("Robot 12-20-26 · 570 x 446 x 376 mm")).toHaveFocus();
});

test("the progress bar shows until the 3D view has placed every item", async () => {
  await render(fakeEditor());
  expect(document.querySelector(".progress")).not.toBeNull(); // the models are read after a frame
  await expect.element(page.getByText("Size: 150 x 60 x 6 mm")).toBeVisible();
  expect(document.querySelector(".progress")).toBeNull();
});

test("in a narrow window a press on an item picks it: no row moves under the mouse", async () => {
  await page.viewport(720, 420);
  const items = [robot, ...["Motor mount", "Scan of the claw"].map((name, i) => ({ ...robot, id: `cccccccc-cccc-4ccc-8ccc-cccccccccc0${i}0`.slice(0, 36), name }))];
  const editor = fakeEditor({ doc: { robot: 1, items }, views: Object.fromEntries(items.map(({ id }) => [id, shown[robot.id]])) });
  await render(editor);
  for (const { id, name } of items) {
    await page.getByRole("button", { name: `${name} · 570 x 446 x 376 mm` }).click();
    expect(editor.pick).toHaveBeenLastCalledWith(id);
  }
  // With the keyboard, the sizes show: nothing is being pressed.
  await userEvent.keyboard("{Escape}");
  await expect.element(page.getByText("570 x 446 x 376 mm").first()).toBeVisible();
});

// ---- Import ----

const STEP_PATH = "C:\\robots\\Robot 12-20-26.step";
const EMPTY: RobotDoc = { robot: 1, items: [] };
const importing = (stage: NonNullable<RobotState["importing"]>["stage"], seconds: number): RobotState["importing"] => ({
  name: "Robot 12-20-26",
  stage,
  since: NOW - seconds * 1000,
});
const importBlock = () => page.getByText("The first open of a big file takes a few minutes.");

test("Import opens the file dialog and imports the chosen file", async () => {
  openDialog.mockReturnValue([STEP_PATH]);
  const editor = fakeEditor({ doc: EMPTY, kept: EMPTY, views: {} });
  editor.importFiles.mockImplementation(async () => editor.set({ importing: importing("copying", 3) }));
  await render(editor);
  // The status is there, empty, before the import: its first stage is said too.
  const status = page.getByRole("status").element();
  expect(status.textContent).toBe("");
  await button("Import").click();
  await vi.waitFor(() => expect(editor.importFiles).toHaveBeenCalledExactlyOnceWith([STEP_PATH]));
  expect(openDialog).toHaveBeenCalledExactlyOnceWith({
    options: {
      title: "Import CAD files",
      multiple: true,
      directory: false,
      filters: [
        { name: "CAD files", extensions: ["step", "stp", "stpz", "iges", "igs", "brep", "brp", "stl", "obj", "3mf", "glb", "zip"] },
        { name: "All files", extensions: ["*"] },
      ],
    },
  });

  // Over the 3D view: the stage, the time and the note, with the progress bar.
  await expect.element(page.getByText("Copying the file · 0:03")).toBeVisible();
  await expect.element(importBlock()).toBeVisible();
  expect(page.getByRole("status").all().map((found) => found.element())).toEqual([status]); // one live region
  expect(status.textContent).toBe("Copying the file");
  expect(document.querySelector(".progress")).not.toBeNull();
  editor.set({ importing: importing("read", 75) });
  await expect.element(page.getByText("Reading the file · 1:15")).toBeVisible();

  // One import at a time: Import says what is going on.
  await expect.element(button("Import")).toHaveAttribute("aria-disabled", "true");
  await expect.element(button("Import")).toHaveAccessibleDescription("Reading the file");
  press("Import");
  await new Promise((resolve) => setTimeout(resolve, 50));
  expect(openDialog).toHaveBeenCalledOnce();
});

test("closing the dialog without a file does nothing", async () => {
  const editor = fakeEditor();
  await render(editor);
  await button("Import").click();
  await vi.waitFor(() => expect(openDialog).toHaveBeenCalledOnce());
  await new Promise((resolve) => setTimeout(resolve, 50));
  expect(editor.importFiles).not.toHaveBeenCalled();
  expect(importBlock().query()).toBeNull();
  expect(page.getByRole("alert").query()).toBeNull();
  await expect.element(button("Import")).not.toHaveAttribute("aria-disabled");
});

test("Cancel during import keeps nothing and adds no item", async () => {
  const editor = fakeEditor({ doc: EMPTY, kept: EMPTY, views: {}, importing: importing("model", 134) });
  editor.cancelImport.mockImplementation(() => editor.set({ importing: null }));
  await render(editor);
  await expect.element(page.getByText("Making the 3D model · 2:14")).toBeVisible();
  await page.getByRole("button", { name: "Cancel" }).click();
  expect(editor.cancelImport).toHaveBeenCalledOnce();
  await expect.element(importBlock()).not.toBeInTheDocument();
  await expect.element(page.getByText("0 items", { exact: true })).toBeVisible();
  expect(page.getByRole("list").query()).toBeNull();
  expect(document.querySelector(".message")).toBeNull();
  expect(document.querySelector(".progress")).toBeNull();
  expect(button("Keep").query()).toBeNull(); // nothing changed
  await expect.element(button("Import")).toHaveFocus(); // where the import began
});

test("an inch file says so after import", async () => {
  openDialog.mockReturnValue([STEP_PATH]);
  const editor = fakeEditor({ doc: EMPTY, kept: EMPTY, views: {} });
  editor.importFiles.mockImplementation(async () => {
    editor.set({ importing: importing("model", 40) });
    await new Promise((resolve) => setTimeout(resolve, 20));
    const inches = "This file was in inches, so the app turned it into millimetres.";
    editor.set({ importing: null, doc: { robot: 1, items: [robot] }, views: { [robot.id]: shown[robot.id] }, notice: { text: inches, isProblem: false } });
  });
  await render(editor);
  await button("Import").click();
  const notice = page.getByRole("status").filter({ hasText: "This file was in inches, so the app turned it into millimetres." });
  await expect.element(notice).toBeVisible();
  await expect.element(button("Robot 12-20-26 · 570 x 446 x 376 mm")).toBeVisible();
  expect(importBlock().query()).toBeNull();
  await notice.getByRole("button", { name: "Close" }).click();
  await expect.element(notice).not.toBeInTheDocument();
});

test("several files say which one is being opened", async () => {
  const editor = fakeEditor({ importing: { ...importing("read", 12)!, name: "claw", nth: 2, of: 3 } });
  await render(editor);
  await expect.element(page.getByText("Reading the file: claw, 2 of 3 · 0:12")).toBeVisible();
});

const MM = "An STL file says no units, so the app read it as millimetres.";
/** The plate as an STL file that was imported. */
const stl = (more: Partial<FileReport> = {}): ItemView => ({
  step: "shown", glb: plate, size: [60, 40, 6], isFile: true,
  report: {
    kind: "stl", units: "mm", units_from: "assumed", total_size: [60, 40, 6], solids: 1, parts: [], parts_cut: 0,
    mesh: { triangles: 124, left_out: null }, ...more,
  },
});

test("a file without units can be read as inches with one click in the notice", async () => {
  const notice = { text: MM, isProblem: false, readIn: { id: robot.id, unit: "in", label: "Read it as inches" } } as const;
  const editor = fakeEditor({ views: { ...shown, [robot.id]: stl() }, notice });
  const screen = await render(editor);
  await expect.element(button("Robot 12-20-26 · 60 x 40 x 6 mm · mesh")).toBeVisible();
  await button("Read it as inches").click();
  expect(editor.readIn).toHaveBeenCalledExactlyOnceWith(robot.id, "in");
  // Who may not change the robot reads the sentence, without the button.
  await screen.unmount();
  await render(fakeEditor({ views: { ...shown, [robot.id]: stl() }, notice }), { whyNotChange: WHY });
  await expect.element(page.getByText(MM)).toBeVisible();
  expect(button("Read it as inches").query()).toBeNull();
});

test("At says how a file's units were read, and changes them later too", async () => {
  const editor = fakeEditor({ views: { ...shown, [robot.id]: stl() }, picked: robot.id });
  await render(editor);
  await expect.element(at.getByText(MM)).toBeVisible();
  await at.getByRole("button", { name: "Read it as inches" }).click();
  expect(editor.readIn).toHaveBeenLastCalledWith(robot.id, "in");
  editor.set({ views: { ...shown, [robot.id]: stl({ units: "in", units_from: "picked" }) } });
  await expect.element(at.getByText("This file is read as inches, as your team picked.")).toBeVisible();
  await at.getByRole("button", { name: "Read it as millimetres" }).click();
  expect(editor.readIn).toHaveBeenLastCalledWith(robot.id, null);
  // A STEP file says its units itself, and a subsystem has none.
  editor.set({ views: shown });
  await expect.element(at.getByRole("button", { name: /^Read it/ })).not.toBeInTheDocument();
});

test("a builder sees the units in At, greyed with the reason", async () => {
  const editor = fakeEditor({ views: { ...shown, [robot.id]: stl() }, picked: robot.id });
  await render(editor, { whyNotChange: WHY });
  const inches = at.getByRole("button", { name: "Read it as inches" });
  await expect.element(inches).toHaveAccessibleDescription(WHY);
  await inches.click({ force: true });
  expect(editor.readIn).not.toHaveBeenCalled();
});

test.for([
  "This STEP file can't be read. It may be damaged or only half copied.",
  "This file is over 500 MB, the largest the app takes.",
  "This STEP file has no solid parts.",
  "Opening this file needs more memory than this laptop could give. Close other programs and try again.",
])("a refused file shows one sentence: %s", async (sentence) => {
  openDialog.mockReturnValue([STEP_PATH]);
  const editor = fakeEditor({ doc: EMPTY, kept: EMPTY, views: {} });
  editor.importFiles.mockImplementation(async () => editor.set({ importing: null, notice: { text: sentence, isProblem: true } }));
  await render(editor);
  await button("Import").click();
  await expect.element(page.getByRole("alert")).toHaveTextContent(sentence);
  expect(page.getByRole("alert").all()).toHaveLength(1);
  expect(page.getByText(sentence).all()).toHaveLength(1);
  await expect.element(page.getByText("0 items", { exact: true })).toBeVisible();
  await page.getByRole("alert").getByRole("button", { name: "Close" }).click();
  await expect.element(page.getByRole("alert")).not.toBeInTheDocument();
});

test.for(["light", "dark"] as const)("import progress fits 911 x 480 in %s, covers neither the items nor At, and Cancel is reached by keyboard", async (theme) => {
  await commands.setTheme(theme);
  await page.viewport(911, 480);
  const long: SubsystemItem[] = Array.from({ length: 6 }, (_, i) => ({
    ...intake,
    id: `dddddddd-dddd-4ddd-8ddd-${String(i).padStart(12, "0")}`,
    project: `eeeeeeee-eeee-4eee-8eee-${String(i).padStart(12, "0")}`,
    name: `Intake with a very long name for the left side, number ${i}`,
    at: [i * 70, 0, 0],
  }));
  const views = Object.fromEntries(long.map(({ id }) => [id, shown[intake.id]]));
  const editor = fakeEditor({ doc: { robot: 1, items: [robot, ...long] }, views: { ...shown, ...views }, picked: long[5].id, importing: importing("save", 61) });
  await render(editor);
  await expect.element(page.getByText("Saving a fast copy · 1:01")).toBeVisible();
  await expect.element(at).toBeVisible();
  const cancel = page.getByRole("button", { name: "Cancel" });
  const card = document.querySelector(".importing")!;
  for (const element of [card, cancel.element(), button("Import").element()]) {
    expect(isInside(element, 911, 480)).toBe(true);
  }
  const list = document.querySelector(".parts.items")!;
  expect(list.getBoundingClientRect().width).toBeGreaterThan(200); // the long names make it wide
  for (const other of [list, at.element()]) expect(meets(card, other), other.className).toBe(false);
  const root = document.documentElement;
  expect([root.scrollWidth, root.scrollHeight]).toEqual([911, 480]);
  button("Import").element().focus();
  // After Add a subsystem, the 3D view's own controls, the items and At.
  for (let tabs = 0; tabs < 40 && document.activeElement !== cancel.element(); tabs++) await userEvent.keyboard("{Tab}");
  await expect.element(cancel).toHaveFocus();
  await userEvent.keyboard("{Enter}");
  expect(editor.cancelImport).toHaveBeenCalledOnce();
});

/** Whether two boxes on screen share any of their area. */
const meets = (one: Element, other: Element) => {
  const a = one.getBoundingClientRect();
  const b = other.getBoundingClientRect();
  return a.left < b.right && b.left < a.right && a.top < b.bottom && b.top < a.bottom;
};

test("a builder sees every change control greyed with the reason", async () => {
  const editor = fakeEditor({ picked: intake.id });
  await render(editor, { whyNotChange: WHY });
  await expect.element(at).toBeVisible();
  const controls = [
    ...["Import", "Add a subsystem", "Keep", "Undo", "Remove from the robot"].map(button),
    ...["X", "Y", "Z", "Turn X", "Turn Y", "Turn Z"].map(field),
  ];
  for (const control of controls) {
    await expect.element(control).toHaveAttribute("aria-disabled", "true");
    await expect.element(control).toHaveAccessibleDescription(WHY);
    control.element().focus();
    expect(document.activeElement).toBe(control.element());
  }
  await expect.element(page.getByText(WHY)).toBeVisible(); // said once, for everyone
  await expect.element(button("Export STEP")).not.toHaveAttribute("aria-disabled");

  // Greyed controls can be pressed, and do nothing.
  for (const name of ["Add a subsystem", "Keep", "Undo", "Remove from the robot", "Import"]) press(name);
  expect(page.getByRole("menu", { name: "Add a subsystem" }).query()).toBeNull();
  field("X").element().focus();
  await userEvent.keyboard("5{Enter}");
  await expect.element(field("X")).toHaveValue("100");
  expect([editor.keep, editor.undo, editor.remove, editor.move, editor.addSubsystem].map((spy) => spy.mock.calls)).toEqual([[], [], [], [], []]);
});

test("Keep and Undo are there once the robot has a change", async () => {
  const editor = fakeEditor();
  await render(editor);
  expect(button("Keep").query()).toBeNull();
  expect(button("Undo").query()).toBeNull();
  editor.set({ doc: { robot: 1, items: [robot] } });
  await button("Keep").click();
  expect(editor.keep).toHaveBeenCalled();
  await button("Undo").click();
  expect(editor.undo).toHaveBeenCalled();
});

test("Add a subsystem lists subsystem projects only", async () => {
  const editor = fakeEditor();
  await render(editor);
  await button("Add a subsystem").click();
  const menu = page.getByRole("menu", { name: "Add a subsystem" });
  await expect.element(menu).toBeVisible();
  expect(menu.getByRole("menuitem").all().map((choice) => choice.element().textContent)).toEqual(["Intake", "Claw"]);
  await menu.getByRole("menuitem", { name: "Claw" }).click();
  expect(editor.addSubsystem).toHaveBeenCalledWith(projects[2]);
  await expect.element(menu).not.toBeInTheDocument();
  await expect.element(button("Add a subsystem")).toHaveFocus();
});

test("the Add a subsystem menu works by keyboard and keeps the focus until it closes", async () => {
  const editor = fakeEditor();
  await render(editor);
  button("Add a subsystem").element().focus();
  await userEvent.keyboard("{Enter}");
  const menu = page.getByRole("menu", { name: "Add a subsystem" });
  const choice = (name: string) => menu.getByRole("menuitem", { name });
  await expect.element(choice("Intake")).toHaveFocus();
  await userEvent.keyboard("{ArrowDown}");
  await expect.element(choice("Claw")).toHaveFocus();
  await userEvent.keyboard("{ArrowDown}");
  await expect.element(choice("Intake")).toHaveFocus(); // round again
  await userEvent.keyboard("{End}");
  await expect.element(choice("Claw")).toHaveFocus();
  await userEvent.keyboard("{ArrowUp}{Home}");
  await expect.element(choice("Intake")).toHaveFocus();
  await userEvent.keyboard("{Tab}"); // Tab doesn't leave the menu open behind the focus
  await expect.element(menu).not.toBeInTheDocument();
  await expect.element(button("Add a subsystem")).toHaveFocus();
  await userEvent.keyboard("{Enter}");
  await expect.element(choice("Intake")).toHaveFocus();
  await userEvent.keyboard("{ArrowDown}{Enter}");
  expect(editor.addSubsystem).toHaveBeenCalledWith(projects[2]);
  await expect.element(button("Add a subsystem")).toHaveFocus();
});

test("Add a subsystem without subsystem projects says so", async () => {
  await render(fakeEditor(), { projects: [projects[0]] });
  await button("Add a subsystem").click();
  const dialog = page.getByRole("dialog", { name: "Add a subsystem" });
  await expect.element(dialog.getByText("There are no subsystem projects yet.")).toBeVisible();
  await expect.element(dialog).toHaveFocus();
  expect(dialog.getByRole("button").query()).toBeNull();
  await userEvent.keyboard("{Tab}");
  await expect.element(dialog).not.toBeInTheDocument();
  await expect.element(button("Add a subsystem")).toHaveFocus();
});

test("a newer kept version is offered", async () => {
  const editor = fakeEditor();
  const newer = projects.map((project) => (project.id === INTAKE ? { ...project, latest: 9 } : project));
  await render(editor, { projects: newer });
  await expect.element(page.getByText("Intake has a newer kept version")).toBeVisible();
  await button("Use it").click();
  expect(editor.useNewer).toHaveBeenCalledWith(intake.id, 9);
});

test("a builder is not offered to use a newer version", async () => {
  const editor = fakeEditor();
  const newer = projects.map((project) => (project.id === INTAKE ? { ...project, latest: 9 } : project));
  await render(editor, { projects: newer, whyNotChange: WHY });
  await expect.element(button("Use it")).toHaveAttribute("aria-disabled", "true");
  await expect.element(button("Use it")).toHaveAccessibleDescription(WHY);
  press("Use it");
  expect(editor.useNewer).not.toHaveBeenCalled();
});

test("item progress is shown in words", async () => {
  const editor = fakeEditor({
    views: {
      [robot.id]: { step: "converting", stage: "read", since: NOW - 5_000 },
      [intake.id]: { step: "making", name: "Intake" },
    },
  });
  await render(editor);
  await expect.element(page.getByText("Reading the file · 0:05")).toBeVisible();
  await expect.element(page.getByText("Making Intake v7")).toBeVisible();
  editor.set({ views: { [robot.id]: { step: "getting", done: 45, total: 100 } } });
  await expect.element(page.getByText("Getting Robot 12-20-26 from the server: 45 %")).toBeVisible();
  editor.set({ views: { [robot.id]: { step: "converting", stage: "model", since: NOW - 134_000 } } });
  await expect.element(page.getByText("Making the 3D model · 2:14")).toBeVisible();

  const missing = "A placed subsystem version isn't on the server.";
  editor.set({ views: { ...shown, [intake.id]: { step: "failed", error: { kind: "server", message: missing, line: null } } } });
  await expect.element(page.getByText(missing)).toBeVisible();
  await button("Try again").click();
  expect(editor.retry).toHaveBeenCalledWith(intake.id);
});

test("the status bar shows the whole size and the item count", async () => {
  await render(fakeEditor());
  // Both plates, the second at X 100 and turned: from -30 to 120 along X.
  await expect.element(page.getByText("Size: 150 x 60 x 6 mm")).toBeVisible();
  await expect.element(page.getByText("2 items", { exact: true })).toBeVisible();
});

test("keeping shows sending progress", async () => {
  const editor = fakeEditor({ doc: { robot: 1, items: [robot] } });
  await render(editor);
  editor.set({ keeping: { step: "sending", name: "Robot 12-20-26", done: 45, total: 100 } });
  await expect.element(page.getByText("Sending Robot 12-20-26 to the server: 45 %")).toBeVisible();
  await expect.element(button("Keep")).toHaveAttribute("aria-disabled", "true");
  editor.set({ keeping: { step: "keeping" } });
  await expect.element(page.getByText("Keeping", { exact: true })).toBeVisible();
  await expect.element(button("Keep")).toHaveAccessibleDescription("Keeping");
  press("Keep");
  expect(editor.keep).not.toHaveBeenCalled();
});

test("a notice is shown, and a conflict offers Get latest", async () => {
  const onGotLatest = vi.fn();
  const conflict = "This project changed on another laptop. Your change was not saved over it.";
  const editor = fakeEditor({ doc: { robot: 1, items: [robot] }, notice: { text: conflict, isProblem: true, canGetLatest: true } });
  await renderAlone(
    <RobotDesign id={ROBOT_PROJECT} name="Robot" editor={editor as unknown as RobotEditor} projects={projects}
      whyNotChange={null} hasViewHelp={false} onViewTurned={() => {}} onGotLatest={onGotLatest} />,
    { wrapper: ({ children }) => <div className="app">{children}</div> },
  );
  await expect.element(page.getByRole("alert")).toHaveTextContent(conflict);
  await button("Get latest").click();
  expect(editor.getLatest).toHaveBeenCalled();
  await vi.waitFor(() => expect(onGotLatest).toHaveBeenCalledTimes(1));
  // A fault of the app is told on the console, and the project still stops offering the newer version.
  const details = vi.spyOn(console, "error").mockReturnValue();
  editor.getLatest.mockRejectedValueOnce(new Error("broken"));
  await button("Get latest").click();
  await vi.waitFor(() => expect(onGotLatest).toHaveBeenCalledTimes(2));
  expect(details).toHaveBeenCalledWith(new Error("broken"));

  const inches = "This file was in inches, so the app turned it into millimetres.";
  editor.set({ notice: { text: inches, isProblem: false } });
  await expect.element(page.getByRole("status").filter({ hasText: inches })).toBeVisible();
  await button("Close").click();
  expect(page.getByText(inches).query()).toBeNull();
});

test("Keep is greyed while the kept version can't be read", async () => {
  const unreadable = "The server can't read this robot list. Update the app.";
  const editor = fakeEditor({ doc: { robot: 1, items: [robot] }, canKeep: false, notice: { text: unreadable, isProblem: true } });
  await render(editor);
  await expect.element(button("Keep")).toHaveAttribute("aria-disabled", "true");
  await expect.element(button("Keep")).toHaveAccessibleDescription(unreadable);
  // Said once, in the toolbar, where it stays as long as Keep is greyed: it can't be closed.
  await expect.element(page.getByRole("alert")).toHaveTextContent(unreadable);
  expect(page.getByText(unreadable).all()).toHaveLength(1);
  expect(page.getByRole("button", { name: "Close" }).query()).toBeNull();
  editor.set({ notice: null }); // as Undo does
  await expect.element(page.getByText(unreadable)).toBeVisible();
  await expect.element(button("Keep")).toHaveAccessibleDescription(unreadable);
});

const isInside = (element: Element, width: number, height: number) => {
  const { left, right, top, bottom } = element.getBoundingClientRect();
  return left >= 0 && right <= width && top >= 0 && bottom <= height;
};

test.for([
  ["light", ""],
  ["dark", ""],
  ["dark", " in a wide font"],
] as const)("fits 911 x 480 in %s%s, and works by keyboard alone", async ([theme, font]) => {
  if (font) inWideFont();
  await commands.setTheme(theme);
  await page.viewport(911, 480);
  const many: SubsystemItem[] = Array.from({ length: 30 }, (_, i) => ({
    ...intake,
    id: `cccccccc-cccc-4ccc-8ccc-${String(i).padStart(12, "0")}`,
    at: [i * 70, 0, 0],
  }));
  const views = Object.fromEntries(many.map(({ id }) => [id, shown[intake.id]]));
  const editor = fakeEditor({ doc: { robot: 1, items: [robot, ...many] }, views: { ...shown, ...views } });
  await render(editor);
  await expect.element(page.getByText("31 items", { exact: true })).toBeVisible();

  // The list scrolls inside the view; the bars and their buttons are all on screen.
  const list = page.getByRole("list", { name: "31 items" }).element();
  expect(list.scrollHeight).toBeGreaterThan(list.clientHeight);
  for (const name of ["Import", "Add a subsystem", "Keep", "Undo", "Export STEP", "Fit"]) {
    expect(isInside(button(name).element(), 911, 480), name).toBe(true);
  }
  const root = document.documentElement;
  expect([root.scrollWidth, root.scrollHeight]).toEqual([911, 480]);

  // Add a subsystem opens from the keyboard and Escape closes it.
  button("Add a subsystem").element().focus();
  await userEvent.keyboard("{Enter}");
  const menu = page.getByRole("menu", { name: "Add a subsystem" });
  await expect.element(menu).toBeVisible();
  await expect.element(menu.getByRole("menuitem", { name: "Intake" })).toHaveFocus();
  await userEvent.keyboard("{Escape}");
  await expect.element(menu).not.toBeInTheDocument();
  await expect.element(button("Add a subsystem")).toHaveFocus();

  // Pick the last item with the keyboard: the focus goes to At, and Escape brings it back.
  const last = page.getByRole("button", { name: /^Intake v7/ }).last();
  last.element().focus();
  await userEvent.keyboard("{Enter}");
  await expect.element(at).toBeVisible();
  expect(isInside(at.element(), 911, 480)).toBe(true);
  expect(isInside(at.getByRole("button", { name: "Remove from the robot" }).element(), 911, 480)).toBe(true);
  await expect.element(field("X")).toHaveFocus();
  await userEvent.keyboard("7{Enter}"); // the number is selected, so it is replaced
  expect(editor.move).toHaveBeenCalledWith(many[29].id, [7, 0, 0], [0, 0, 90]);
  await userEvent.keyboard("{Tab}{Tab}{Escape}");
  await expect.element(last).toHaveFocus();
  expect([root.scrollWidth, root.scrollHeight]).toEqual([911, 480]);
});

// Export STEP

const exportRobot = vi.fn();
const save = vi.fn();
const SAVED = "/Users/sam/Robot.step";

/** Rust's export and the save dialog, for this test only. */
function mockRust() {
  exportRobot.mockReset().mockResolvedValue(null);
  save.mockReset().mockResolvedValue(SAVED);
  mockIPC((command, args) => {
    const rust = { export_robot: exportRobot, "plugin:dialog|save": save }[command];
    if (!rust) throw new Error(`no ${command} here`);
    return rust(args);
  });
  onTestFinished(() => clearMocks());
}

const exportDialog = page.getByRole("dialog", { name: "Export STEP" });

/** On screen at a size one can read: not only for screen readers. */
async function seen(text: string) {
  await expect.element(page.getByText(text, { exact: true })).toBeVisible();
  const { width, height } = page.getByText(text, { exact: true }).element().getBoundingClientRect();
  expect(width * height).toBeGreaterThan(100);
}

async function exportAs(choice: "Only my new parts" | "The whole robot with my new parts") {
  await button("Export STEP").click();
  await page.getByRole("radio", { name: choice }).click();
  await button("Export").click();
}

test("export sends current names", async () => {
  mockRust();
  const renamed = projects.map((project) => (project.id === INTAKE ? { ...project, name: "Intake 2" } : project));
  await render(fakeEditor(), { projects: renamed });
  await exportAs("The whole robot with my new parts");
  await vi.waitFor(() => expect(exportRobot).toHaveBeenCalledOnce());
  expect(save).toHaveBeenCalledExactlyOnceWith({
    options: { title: "Export STEP", defaultPath: "Robot.step", filters: [{ name: "STEP file", extensions: ["step", "stp"] }] },
  });
  expect(exportRobot).toHaveBeenCalledWith({
    projectId: ROBOT_PROJECT,
    name: "Robot",
    items: [
      { kind: "file", sha256: robot.file, name: "Robot 12-20-26", at: [0, 0, 0], turn: [0, 0, 0] },
      { kind: "subsystem", projectId: INTAKE, version: 7, name: "Intake 2", at: [100, 0, 0], turn: [0, 0, 90] },
    ],
    whole: true,
    destPath: SAVED,
    cancelId: expect.any(String),
    onStage: expect.anything(),
  });
});

test("only my new parts sends subsystems only with whole false", async () => {
  mockRust();
  await render(fakeEditor());
  await button("Export STEP").click();
  await expect.element(page.getByRole("radio", { name: "Only my new parts" })).toBeChecked();
  await button("Export").click();
  await vi.waitFor(() => expect(exportRobot).toHaveBeenCalledOnce());
  expect(exportRobot.mock.calls[0][0]).toMatchObject({
    items: [{ kind: "subsystem", projectId: INTAKE, version: 7, name: "Intake", at: [100, 0, 0], turn: [0, 0, 90] }],
    whole: false,
  });
  await expect.element(page.getByText(`Saved to ${SAVED}`)).toBeVisible();
});

test("whole robot shows each stage, and Saved to after it", async () => {
  mockRust();
  let tell!: (stage: string) => void;
  let finish!: () => void;
  exportRobot.mockImplementation(({ onStage }) => {
    tell = (stage) => onStage.onmessage(stage);
    return new Promise<null>((resolve) => (finish = () => resolve(null)));
  });
  await render(fakeEditor());
  await exportAs("The whole robot with my new parts");
  await expect.element(exportDialog).not.toBeInTheDocument();
  await expect.element(button("Export STEP")).toHaveFocus();
  const status = page.getByRole("status").filter({ hasText: "Saving the STEP file" });
  await expect.element(status).toBeVisible(); // before the engine tells a stage
  await expect.element(button("Export STEP")).toHaveAttribute("aria-disabled", "true");
  await expect.element(button("Export STEP")).toHaveAccessibleDescription("Saving the STEP file");
  for (const [stage, words] of [
    ["open", "Opening the robot's fast copy"],
    ["place", "Adding your new parts"],
    ["write", "Saving the STEP file"],
  ]) {
    tell(stage);
    await expect.element(page.getByRole("status").filter({ hasText: words })).toBeVisible();
  }
  press("Export STEP"); // one export at a time
  expect(exportDialog.query()).toBeNull();
  expect(document.querySelector(".progress")).not.toBeNull();

  finish();
  await expect.element(page.getByRole("status").filter({ hasText: `Saved to ${SAVED}` })).toBeVisible();
  expect(page.getByText("Adding your new parts").query()).toBeNull();
  await expect.element(button("Export STEP")).not.toHaveAttribute("aria-disabled");
  await button("Close").click();
  expect(page.getByText(/Saved to/).query()).toBeNull();
});

test("an export of an unkept change says so, a failed one says why, and a closed save dialog does nothing", async () => {
  mockRust();
  const editor = fakeEditor({ doc: { robot: 1, items: [intake] } });
  await render(editor);
  await exportAs("Only my new parts");
  await expect.element(page.getByText(`Saved to ${SAVED} (with the change that isn't kept yet)`)).toBeVisible();
  await button("Close").click();

  const stopped = "The export took longer than 15 minutes and was stopped.";
  exportRobot.mockRejectedValueOnce({ kind: "timeout", message: stopped, line: null });
  await exportAs("Only my new parts");
  await expect.element(page.getByRole("alert").filter({ hasText: stopped })).toBeVisible();
  await button("Close").click();

  exportRobot.mockClear();
  save.mockResolvedValueOnce(null);
  await exportAs("Only my new parts");
  await vi.waitFor(() => expect(save).toHaveBeenCalledTimes(3));
  await expect.element(button("Export STEP")).not.toHaveAttribute("aria-disabled");
  expect(exportRobot).not.toHaveBeenCalled();
  expect(page.getByText(/Saved to/).query()).toBeNull();
});

test("a cancelled export shows nothing", async () => {
  mockRust();
  exportRobot.mockRejectedValueOnce({ kind: "cancelled", message: "Stopped.", line: null });
  await render(fakeEditor());
  await exportAs("Only my new parts");
  await vi.waitFor(() => expect(exportRobot).toHaveBeenCalledOnce());
  await expect.element(button("Export STEP")).not.toHaveAttribute("aria-disabled");
  expect(page.getByText(/Stopped/).query()).toBeNull();
  expect(page.getByRole("alert").query()).toBeNull();
  expect(document.querySelector(".progress")).toBeNull();
});

test("without a placed subsystem the whole robot is chosen", async () => {
  mockRust();
  await render(fakeEditor({ doc: { robot: 1, items: [robot] }, kept: { robot: 1, items: [robot] } }));
  await button("Export STEP").click();
  await expect.element(page.getByRole("radio", { name: "The whole robot with my new parts" })).toBeChecked();
  await expect.element(page.getByRole("radio", { name: "Only my new parts" })).toHaveAttribute("aria-disabled", "true");
  await userEvent.keyboard("{Escape}");
  await expect.element(exportDialog).not.toBeInTheDocument();
  await expect.element(button("Export STEP")).toHaveFocus();
  await button("Export STEP").click();
  await button("Cancel").click();
  await expect.element(exportDialog).not.toBeInTheDocument();
  await expect.element(button("Export STEP")).toHaveFocus();
  expect(save).not.toHaveBeenCalled();
});

test("Export STEP waits until every item is shown", async () => {
  mockRust();
  const waiting = "Wait until every part of the robot is shown, then export again.";
  const editor = fakeEditor({ views: { ...shown, [intake.id]: { step: "making", name: "Intake" } } });
  await render(editor);
  await expect.element(button("Export STEP")).toHaveAttribute("aria-disabled", "true");
  await expect.element(button("Export STEP")).toHaveAccessibleDescription(waiting);
  await seen(waiting); // for everyone, not only screen readers
  press("Export STEP");
  expect(exportDialog.query()).toBeNull();
  editor.set({ views: { ...shown, [intake.id]: { step: "failed", error: { kind: "server", message: "No.", line: null } } } });
  await expect.element(button("Export STEP")).toHaveAccessibleDescription(waiting);
  editor.set({ views: shown });
  await expect.element(button("Export STEP")).not.toHaveAttribute("aria-disabled");
  expect(page.getByText(waiting).query()).toBeNull();

  // An empty robot has nothing to export.
  editor.set({ doc: { robot: 1, items: [] }, kept: { robot: 1, items: [] }, views: {} });
  await expect.element(button("Export STEP")).toHaveAccessibleDescription("There is nothing to export.");
  await seen("There is nothing to export.");
  press("Export STEP");
  expect(exportDialog.query()).toBeNull();
});

test("a mesh that can't be a body is named before the export and left out of it", async () => {
  mockRust();
  const claw: FileItem = { ...robot, id: "cccccccc-cccc-4ccc-8ccc-cccccccccccc", name: "claw", file: "c".repeat(64) };
  const cover: FileItem = { ...robot, id: "dddddddd-dddd-4ddd-8ddd-dddddddddddd", name: "cover", file: "d".repeat(64) };
  const items = [robot, intake, claw, cover];
  const views = { ...shown, [claw.id]: stl(), [cover.id]: stl({ mesh: { triangles: 12, left_out: "open" } }) };
  await render(fakeEditor({ doc: { robot: 1, items }, views }));
  await button("Export STEP").click();
  expect(exportDialog.getByText(/will be missing/).query()).toBeNull(); // only the new parts: no file is in it
  await page.getByRole("radio", { name: "The whole robot with my new parts" }).click();
  await expect.element(exportDialog.getByRole("status")).toHaveTextContent(
    "This item will be missing from the STEP file:cover: the mesh has gaps, so it isn't a solid part" +
      "claw: a mesh, so it has flat faces instead of round ones.",
  );
  await button("Export").click();
  await vi.waitFor(() => expect(exportRobot).toHaveBeenCalledOnce());
  expect(exportRobot.mock.calls[0][0].items.map(({ name }: { name: string }) => name)).toEqual(["Robot 12-20-26", "Intake", "claw"]);
});

test("a robot of nothing but meshes that can't be bodies can't be exported, and says so", async () => {
  mockRust();
  const views = { [robot.id]: stl({ mesh: { triangles: 1_900_000, left_out: "big" } }) };
  await render(fakeEditor({ doc: { robot: 1, items: [robot] }, views }));
  const why = "There is nothing to export: these meshes can't go into a STEP file.";
  await expect.element(button("Export STEP")).toHaveAccessibleDescription(why);
  await seen(why);
  press("Export STEP");
  expect(exportDialog.query()).toBeNull();
});

test("a Builder can export", async () => {
  mockRust();
  await render(fakeEditor(), { whyNotChange: WHY });
  await expect.element(button("Export STEP")).not.toHaveAttribute("aria-disabled");
  await exportAs("The whole robot with my new parts");
  await vi.waitFor(() => expect(exportRobot).toHaveBeenCalledOnce());
  await expect.element(page.getByText(`Saved to ${SAVED}`)).toBeVisible();
});
