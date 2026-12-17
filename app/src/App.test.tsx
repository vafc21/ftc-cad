import { clearMocks, mockIPC } from "@tauri-apps/api/mocks";
import { afterEach, beforeEach, expect, test, vi } from "vitest";
import { commands, page, userEvent } from "vitest/browser";
import { render } from "vitest-browser-react";
import { App } from "./App";
import type { EngineError, Report } from "./lib/engine";
import plate from "./lib/plate.py?raw";
import { answer, changed, copies, frames, inRows, plateGlb } from "./testing";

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

const plateAnswer = (glb: ArrayBuffer) => answer(JSON.stringify(report), glb);

const exportButton = page.getByRole("button", { name: "Export STEP" });

test("it starts the engine and then shows the plate with its numbers", async () => {
  const run = Promise.withResolvers<ArrayBuffer>();
  runDesign.mockReturnValue(run.promise);
  await render(<App />);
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
  expect(runDesign).toHaveBeenCalledWith({ projectId: "local", source: plate });
  await expect.element(page.getByRole("heading", { name: "Assistant" })).toBeVisible();
});

test("a failed first run says what is wrong and can be tried again", async () => {
  const start = { kind: "start", message: "The CAD engine couldn't start.", line: null };
  runDesign.mockRejectedValueOnce(start);
  await render(<App />);
  await expect.element(page.getByRole("alert")).toHaveTextContent("The CAD engine couldn't start.");
  await expect.element(exportButton).toBeDisabled();
  await page.getByRole("button", { name: "Try again" }).click();
  await expect.element(page.getByText("Size: 60 x 40 x 6.5 mm")).toBeVisible();
  await expect.element(page.getByRole("alert")).not.toBeInTheDocument();
});

test("a design that fails keeps the last good model, with its numbers and export", async () => {
  const project = { id: "claw", name: "Claw", source: "good" };
  const { rerender } = await render(<App project={project} />);
  await expect.element(page.getByText("Size: 60 x 40 x 6.5 mm")).toBeVisible();
  const canvas = document.querySelector("canvas");
  runDesign.mockRejectedValue(failure);
  await rerender(<App project={{ ...project, source: "bad" }} />);
  const alert = page.getByRole("alert");
  await expect.element(alert).toHaveTextContent(/The name 'wdith' was not found\..*Line 6/);
  await expect.element(alert).toHaveTextContent("You still see the last version that worked.");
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
  const { rerender } = await render(<App project={project} />);
  await rerender(<App project={{ ...project, source: "second" }} />);
  await rerender(<App project={{ ...project, source: "third" }} />);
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
  await render(<App />);
  const alert = page.getByRole("alert");
  await expect.element(alert).toHaveTextContent("This model has no solid parts to show.");
  await expect.element(alert).not.toHaveTextContent("You still see");
});

test("a model that is too big says that the view still shows the one before it", async () => {
  const project = { id: "claw", name: "Claw", source: "small" };
  const { rerender } = await render(<App project={project} />);
  await expect.element(page.getByText("2 holes")).toBeVisible();
  await frames(3);
  const large = answer(
    JSON.stringify({ ...report, total_size: [700, 500, 6] }),
    copies(await plateGlb(), 10_000, inRows),
  );
  runDesign.mockResolvedValue(large);
  await rerender(<App project={{ ...project, source: "large" }} />);
  const alert = page.getByRole("alert");
  await expect.element(alert).toHaveTextContent("This model is too big to show. You still see the model before it.");
  await expect.element(page.getByText("Size: 700 x 500 x 6 mm")).toBeVisible();

  // The same is still true when the next design does not even run.
  runDesign.mockRejectedValue(failure);
  await rerender(<App project={{ ...project, source: "bad" }} />);
  await expect.element(alert).toHaveTextContent("The name 'wdith' was not found. You still see the model before it.");

  runDesign.mockResolvedValue(plateAnswer(await plateGlb()));
  await rerender(<App project={{ ...project, source: "small again" }} />);
  await expect.element(alert).not.toBeInTheDocument();
});

test("texts from a design are shown as text", async () => {
  const message = '<img src="x" onerror="document.title = `hacked`"> & <b>bold</b>';
  runDesign.mockRejectedValue({ kind: "build", message, line: 3 });
  const { container } = await render(<App />);
  await expect.element(page.getByText(message)).toBeVisible();
  expect(container.querySelector("img, b")).toBeNull();
});

test("export asks for a place and says where the file is", async () => {
  save.mockResolvedValue("/Users/vlad. é/my plate.step");
  await render(<App />);
  await exportButton.click();
  await expect.element(page.getByText("Saved to /Users/vlad. é/my plate.step")).toBeVisible();
  expect(save.mock.calls[0][0].options.defaultPath).toBe("Plate.step");
  const destPath = "/Users/vlad. é/my plate.step";
  expect(exportStep).toHaveBeenCalledExactlyOnceWith({ projectId: "local", source: plate, destPath });
  await page.getByRole("button", { name: "Close" }).click();
  await expect.element(page.getByText(/Saved to/)).not.toBeInTheDocument();
});

test("a cancelled export does nothing", async () => {
  save.mockResolvedValue(null);
  await render(<App />);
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
  await render(<App />);
  await exportButton.click();
  await expect.element(page.getByText("Saving the STEP file")).toBeVisible();
  await expect.element(exportButton).toBeDisabled();
  const message = "The app can't save in that folder. Pick another one.";
  writing.reject({ kind: "export", message, line: null });
  await expect.element(page.getByRole("alert")).toHaveTextContent(message);
  await expect.element(exportButton).toBeEnabled();
  await expect.element(page.getByText("Size: 60 x 40 x 6.5 mm")).toBeVisible();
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
  save.mockResolvedValue("/no/a.step");
  exportStep.mockRejectedValue(failure);
  const { rerender } = await render(<App />);
  await exportButton.click();
  await expect.element(page.getByRole("alert")).toBeVisible();
  const check = () => {
    const elements = textElements();
    expect(elements.length).toBeGreaterThan(6);
    for (const element of elements) {
      const ratio = contrast(getComputedStyle(element).color, backgroundOf(element));
      expect(ratio, `${element.textContent} in ${theme}`).toBeGreaterThanOrEqual(4.5);
    }
  };
  check();
  runDesign.mockRejectedValue(failure);
  await rerender(<App key="first run fails" />);
  await expect.element(page.getByText("Line 6")).toBeVisible();
  check();
});

test("the keyboard reaches everything, with a visible focus", async () => {
  await render(<App />);
  await expect.element(exportButton).toBeEnabled();
  await expect.element(page.getByRole("button", { name: "Fit" })).toBeVisible();
  const names: string[] = [];
  for (let i = 0; i < 3; i++) {
    await userEvent.keyboard("{Tab}");
    const focused = document.activeElement!;
    names.push(focused.textContent || focused.getAttribute("aria-label")!.split(".")[0]);
    const { outlineStyle, outlineWidth } = getComputedStyle(focused);
    expect(outlineStyle, names[i]).toBe("solid");
    expect(parseFloat(outlineWidth), names[i]).toBeGreaterThanOrEqual(2);
  }
  expect(names).toEqual(["Export STEP", "3D view", "Fit"]);
});

// A 1366 x 768 laptop, and the same one with Windows set to 150 %.
test.for([
  [1366, 768],
  [911, 480],
] as const)("it fits a window of %i x %i, with a long error too", async ([width, height]) => {
  await page.viewport(width, height);
  await render(<App />);
  await expect.element(page.getByText("2 holes")).toBeVisible();
  const view = () => page.getByRole("application").element().getBoundingClientRect();
  expect(view().width).toBeGreaterThan(width * 0.6);
  expect(view().height).toBeGreaterThan(height * 0.75);

  save.mockResolvedValue("/no/a.step");
  exportStep.mockRejectedValue({ ...failure, message: "Long words ".repeat(90) + "x".repeat(300) });
  await exportButton.click();
  await expect.element(page.getByRole("alert")).toBeVisible();
  expect(view().height).toBeGreaterThan(height * 0.4);
  const root = document.documentElement;
  expect([root.scrollWidth, root.scrollHeight]).toEqual([width, height]);
  expect(page.getByText("2 holes").element().getBoundingClientRect().bottom).toBeLessThanOrEqual(height);
});
