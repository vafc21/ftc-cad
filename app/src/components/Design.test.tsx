import { clearMocks, mockIPC } from "@tauri-apps/api/mocks";
import type { ReactNode } from "react";
import { afterEach, beforeEach, expect, test, vi } from "vitest";
import { commands, page } from "vitest/browser";
import { render as renderAlone } from "vitest-browser-react";
import "../App.css";
import type { EngineError, Report } from "../lib/engine";
import { answer, changed, copies, frames, inRows, plateGlb } from "../testing";
import { Design } from "./Design";

declare module "vitest/browser" {
  interface BrowserCommands {
    setForcedColors: (forcedColors: "active" | "none") => Promise<void>;
  }
}

/** The Rust side of the app. */
const runDesign = vi.fn();
const exportStep = vi.fn();
const save = vi.fn();

const report: Report = {
  sizes: {},
  total_size: [60, 40.004, 6.5],
  parts: [{ name: "plate", size: [60, 40, 6], volume: 14400, valid: true }],
  holes: [1, 2].map((x) => ({ part: "plate", diameter: 5, center: [x, 0, 0], axis: [0, 0, 1], depth: 6 })),
  poses: ["start", "extended"],
  connections: 0,
};
const failure: EngineError = { kind: "build", message: "The name 'wdith' was not found.", line: 6 };

beforeEach(async () => {
  mockIPC((command, args) => {
    const rust = { run_design: runDesign, export_step: exportStep, "plugin:dialog|save": save }[command];
    if (!rust) throw new Error(`unexpected command ${command}`);
    return rust(args);
  });
  await commands.setTheme("light");
  await page.viewport(1366, 768);
  runDesign.mockResolvedValue(plateAnswer(await plateGlb()));
});

afterEach(() => {
  clearMocks();
  vi.restoreAllMocks();
  vi.resetAllMocks();
});

/** At its place in the window. */
const render = (design: ReactNode) =>
  renderAlone(design, { wrapper: ({ children }) => <div className="app">{children}</div> });

const plate = { id: "local", name: "Plate", source: "a plate" };
const plateAnswer = (glb: ArrayBuffer) => answer(JSON.stringify(report), glb);

const exportButton = page.getByRole("button", { name: "Export STEP" });

test("it starts the engine and then shows the plate with its numbers", async () => {
  const run = Promise.withResolvers<ArrayBuffer>();
  runDesign.mockReturnValue(run.promise);
  await render(<Design {...plate} />);
  const starting = page.getByText("Starting the CAD engine");
  await expect.element(starting).toBeVisible();
  const { left, right, top } = starting.element().getBoundingClientRect();
  expect(left).toBeGreaterThan(300); // in the middle of the empty view, not in a corner
  expect(right).toBeLessThan(800);
  expect(top).toBeGreaterThan(250);
  await expect.element(exportButton).toBeDisabled();
  run.resolve(plateAnswer(await plateGlb()));
  await expect.element(page.getByText("Size: 60 x 40 x 6.5 mm")).toBeVisible();
  await expect.element(page.getByText("1 part", { exact: true })).toBeVisible();
  await expect.element(page.getByText("2 holes", { exact: true })).toBeVisible();
  await expect.element(page.getByText("Starting the CAD engine")).not.toBeInTheDocument();
  await expect.element(exportButton).toBeEnabled();
  expect(runDesign).toHaveBeenCalledWith({ projectId: "local", source: "a plate" });
});

test("a failed first run says what is wrong and can be tried again", async () => {
  const start = { kind: "start", message: "The CAD engine couldn't start.", line: null };
  runDesign.mockRejectedValueOnce(start);
  await render(<Design {...plate} />);
  await expect.element(page.getByRole("alert")).toHaveTextContent("The CAD engine couldn't start.");
  await expect.element(exportButton).toBeDisabled();
  await page.getByRole("button", { name: "Try again" }).click();
  await expect.element(page.getByText("Size: 60 x 40 x 6.5 mm")).toBeVisible();
  await expect.element(page.getByRole("alert")).not.toBeInTheDocument();
});

test("a design that fails keeps the last good model, with its numbers and export", async () => {
  const project = { id: "claw", name: "Claw", source: "good" };
  const { rerender } = await render(<Design {...project} />);
  await expect.element(page.getByText("Size: 60 x 40 x 6.5 mm")).toBeVisible();
  const canvas = document.querySelector("canvas");
  runDesign.mockRejectedValue(failure);
  await rerender(<Design {...project} source="bad" />);
  const alert = page.getByRole("alert");
  await expect.element(alert).toHaveTextContent(`This design has an error, so the 3D view can't show it. You still see the last version that worked.`);
  const details = page.getByText("details", { exact: true });
  expect(page.getByText("Line 6").element().checkVisibility()).toBe(false); // behind a quiet toggle
  await details.click();
  await expect.element(page.getByText("The name 'wdith' was not found.")).toBeVisible();
  await expect.element(page.getByText("Line 6")).toBeVisible();
  expect(page.getByRole("button", { name: "Try again" }).query()).toBeNull(); // it would fail the same way
  await expect.element(page.getByText("Size: 60 x 40 x 6.5 mm")).toBeVisible();
  expect(document.querySelector("canvas")).toBe(canvas);

  save.mockResolvedValue("/a.step");
  await exportButton.click();
  await vi.waitFor(() =>
    expect(exportStep).toHaveBeenCalledWith({ projectId: "claw", source: "good", destPath: "/a.step" }),
  );
});

test("only the newest design counts when several run", async () => {
  const runs = [1, 2, 3].map(() => Promise.withResolvers<ArrayBuffer>());
  for (const run of runs) runDesign.mockReturnValueOnce(run.promise);
  const project = { id: "claw", name: "Claw", source: "first" };
  const { rerender } = await render(<Design {...project} />);
  await rerender(<Design {...project} source="second" />);
  await rerender(<Design {...project} source="third" />);
  runs[0].reject(failure);
  await frames(5);
  expect(page.getByRole("alert").query()).toBeNull();
  await expect.element(page.getByText("Starting the CAD engine")).toBeVisible();

  const glb = await plateGlb();
  runs[2].resolve(plateAnswer(glb));
  await expect.element(page.getByText("Size: 60 x 40 x 6.5 mm")).toBeVisible();
  runs[1].resolve(answer(JSON.stringify({ ...report, total_size: [1, 2, 3] }), glb));
  await frames(5);
  await expect.element(page.getByText("Size: 60 x 40 x 6.5 mm")).toBeVisible();
});

test("a model that can't be drawn says so", async () => {
  vi.spyOn(console, "error").mockReturnValueOnce();
  const empty = changed(await plateGlb(), (gltf) => (gltf.scenes[0].nodes = []));
  runDesign.mockResolvedValue(plateAnswer(empty));
  await render(<Design {...plate} />);
  const alert = page.getByRole("alert");
  await expect.element(alert).toHaveTextContent("This model has no solid parts to show.");
  await expect.element(alert).not.toHaveTextContent("You still see");
});

test("a model that is too big says that the view still shows the one before it", async () => {
  const project = { id: "claw", name: "Claw", source: "small" };
  const { rerender } = await render(<Design {...project} />);
  await expect.element(page.getByText("2 holes")).toBeVisible();
  await frames(3);
  const large = answer(
    JSON.stringify({ ...report, total_size: [700, 500, 6] }),
    copies(await plateGlb(), 10_000, inRows),
  );
  runDesign.mockResolvedValue(large);
  await rerender(<Design {...project} source="large" />);
  const alert = page.getByRole("alert");
  await expect.element(alert).toHaveTextContent("This model is too big to show. You still see the model before it.");
  await expect.element(page.getByText("Size: 700 x 500 x 6 mm")).toBeVisible();

  // The same is still true when the next design does not even run.
  runDesign.mockRejectedValue(failure);
  await rerender(<Design {...project} source="bad" />);
  await expect.element(alert).toHaveTextContent("This design has an error, so the 3D view can't show it. You still see the model before it.");

  runDesign.mockResolvedValue(plateAnswer(await plateGlb()));
  await rerender(<Design {...project} source="small again" />);
  await expect.element(alert).not.toBeInTheDocument();
});

test("texts from a design are shown as text", async () => {
  const message = '<img src="x" onerror="document.title = `hacked`"> & <b>bold</b>';
  runDesign.mockRejectedValue({ kind: "build", message, line: 3 });
  const { container } = await render(<Design {...plate} />);
  await page.getByText("details", { exact: true }).click();
  await expect.element(page.getByText(message)).toBeVisible();
  expect(container.querySelector("img, b")).toBeNull();
});

test("an error in the assistant's change can be sent back to the assistant", async () => {
  const askFix = vi.fn();
  const project = { id: "claw", name: "Claw", source: "good" };
  const { rerender } = await render(<Design {...project} />);
  await expect.element(page.getByText("Size: 60 x 40 x 6.5 mm")).toBeVisible();
  runDesign.mockRejectedValue(failure);
  await rerender(<Design {...project} source="bad" isUnsaved onAskFix={askFix} />);
  const alert = page.getByRole("alert");
  await expect.element(alert).toHaveTextContent("The assistant's change has an error, so the 3D view can't show it. You still see the last version that worked.");
  await page.getByRole("button", { name: "Undo it and ask the assistant to fix it" }).click();
  expect(askFix).toHaveBeenCalledOnce();
  await rerender(<Design {...project} source="bad" onAskFix={askFix} />); // a kept version
  await expect.element(page.getByRole("button", { name: "Ask the assistant to fix it", exact: true })).toBeVisible();
  expect(page.getByRole("button", { name: "Try again" }).query()).toBeNull();
});

test("a design that took too long or too much memory says so, and can be tried again", async () => {
  for (const [kind, sentence] of [
    ["timeout", "The design took too long for this laptop, so the 3D view can't show it."],
    ["memory", "The design took too much memory for this laptop, so the 3D view can't show it."],
  ]) {
    runDesign.mockRejectedValueOnce({ kind, message: "This design took too long and was stopped.", line: null });
    const { unmount } = await render(<Design {...plate} onAskFix={() => {}} />);
    await expect.element(page.getByRole("alert")).toHaveTextContent(sentence);
    await expect.element(page.getByRole("button", { name: "Try again" })).toBeVisible();
    await unmount();
  }
});

test("only a crash of the engine itself offers Try again", async () => {
  for (const kind of ["crashed", "internal"]) {
    runDesign.mockRejectedValueOnce({ kind, message: "The CAD engine stopped unexpectedly. Try again.", line: null });
    const { unmount } = await render(<Design {...plate} onAskFix={() => {}} />);
    await expect.element(page.getByRole("button", { name: "Try again" })).toBeVisible();
    expect(page.getByRole("button", { name: "Ask the assistant to fix it" }).query()).toBeNull();
    await unmount();
  }
});

test("export asks for a place and says where the file is", async () => {
  save.mockResolvedValue("/Users/vlad. é/my plate.step");
  await render(<Design {...plate} />);
  await exportButton.click();
  await expect.element(page.getByText("Saved to /Users/vlad. é/my plate.step")).toBeVisible();
  expect(save.mock.calls[0][0].options.defaultPath).toBe("Plate.step");
  const destPath = "/Users/vlad. é/my plate.step";
  expect(exportStep).toHaveBeenCalledExactlyOnceWith({ projectId: "local", source: "a plate", destPath });
  await page.getByRole("button", { name: "Close" }).click();
  await expect.element(page.getByText(/Saved to/)).not.toBeInTheDocument();
});

test("a cancelled export does nothing", async () => {
  save.mockResolvedValue(null);
  await render(<Design {...plate} />);
  await exportButton.click();
  await vi.waitFor(() => expect(save).toHaveBeenCalled());
  await expect.element(exportButton).toBeEnabled();
  expect(exportStep).not.toHaveBeenCalled();
  await expect.element(page.getByRole("alert")).not.toBeInTheDocument();
});

test("a failed export says why, and only one runs at a time", async () => {
  save.mockResolvedValue("/no/a.step");
  const writing = Promise.withResolvers<null>();
  exportStep.mockReturnValue(writing.promise);
  await render(<Design {...plate} />);
  await exportButton.click();
  await expect.element(page.getByText("Saving the STEP file")).toBeVisible();
  await expect.element(exportButton).toBeDisabled();
  const message = "The app can't save in that folder. Pick another one.";
  writing.reject({ kind: "export", message, line: null });
  await expect.element(page.getByRole("alert")).toHaveTextContent(message);
  await expect.element(exportButton).toBeEnabled();
  await expect.element(page.getByText("Size: 60 x 40 x 6.5 mm")).toBeVisible();
});

/** Greyed out with its reason, and still reached by the keyboard. */
async function isGreyed(control: ReturnType<typeof page.getByRole>, why: string | RegExp) {
  await expect.element(control).toHaveAttribute("aria-disabled", "true");
  await expect.element(control).toHaveAccessibleDescription(why);
  await expect.element(control).not.toHaveAttribute("disabled"); // which would take it out of the keyboard's way
  control.element().focus();
  expect(document.activeElement).toBe(control.element());
}

test("Export STEP stays focusable while the engine starts or a file is saved, and says why", async () => {
  const run = Promise.withResolvers<ArrayBuffer>();
  runDesign.mockReturnValueOnce(run.promise);
  save.mockResolvedValue("/no/a.step");
  const writing = Promise.withResolvers<null>();
  exportStep.mockReturnValue(writing.promise);
  await render(<Design {...plate} />);
  await isGreyed(exportButton, "Starting the CAD engine");
  await exportButton.click({ force: true });
  expect(save).not.toHaveBeenCalled();
  run.resolve(plateAnswer(await plateGlb()));
  await expect.element(exportButton).not.toHaveAttribute("aria-disabled");
  await expect.element(exportButton).toHaveAccessibleDescription("");
  await exportButton.click();
  await isGreyed(exportButton, "Saving the STEP file");
  await exportButton.click({ force: true });
  expect(save).toHaveBeenCalledOnce();
  writing.resolve(null);
  await expect.element(page.getByText("Saved to /no/a.step")).toBeVisible();
  await expect.element(exportButton).not.toHaveAttribute("aria-disabled");
});

test("after a first run that failed, Export STEP points to what went wrong", async () => {
  runDesign.mockRejectedValueOnce({ kind: "start", message: "The CAD engine couldn't start.", line: null });
  await render(<Design {...plate} />);
  await isGreyed(exportButton, /^The CAD engine couldn't start\./);
});

test("in a Windows contrast theme, a greyed-out button looks unavailable, as a disabled one does", async () => {
  runDesign.mockReturnValue(new Promise(() => {})); // the engine keeps starting
  await render(<Design {...plate} />);
  await expect.element(exportButton).toHaveAttribute("aria-disabled", "true");
  const disabled = Object.assign(document.createElement("button"), { disabled: true, textContent: "Disabled" });
  const working = Object.assign(document.createElement("button"), { textContent: "Working" });
  document.querySelector(".export")!.append(disabled, working);
  await commands.setForcedColors("active");
  try {
    const grey = getComputedStyle(disabled).color;
    expect(getComputedStyle(working).color).not.toBe(grey); // the theme has a colour of its own for it
    const greyed = exportButton.element();
    expect(getComputedStyle(greyed).color).toBe(grey);
    expect(getComputedStyle(greyed).borderTopColor).toBe(grey);
    expect(getComputedStyle(greyed.querySelector(".icon")!).color).toBe(grey);
  } finally {
    await commands.setForcedColors("none");
    disabled.remove();
    working.remove();
  }
});

test.for([
  ["Claw", "Claw.step"],
  ['a/b\\c:d*e?f"g<h>i|j', "a b c d e f g h i j.step"],
  ["café 🤖", "café 🤖.step"],
  ["version 1. ", "version 1.step"],
  ["con", "Design con.step"],
  ["LPT1.old", "Design LPT1.old.step"],
  ["???", "Design.step"],
  ["🤖".repeat(150), `${"🤖".repeat(100)}.step`],
])("the project %j is exported as %j", async ([name, file]) => {
  save.mockResolvedValue(null);
  await render(<Design {...plate} name={name} />);
  await exportButton.click();
  await vi.waitFor(() => expect(save).toHaveBeenCalled());
  expect(save.mock.calls[0][0].options.defaultPath).toBe(file);
});
