import { readFileSync } from "node:fs";
import { beforeEach, expect, test, vi } from "vitest";
import { exportStep, runDesign, toEngineError } from "./engine";
import plate from "./plate.py?raw";
import { answer } from "../testing";

const invoke = vi.hoisted(() => vi.fn());
vi.mock("@tauri-apps/api/core", () => ({ invoke }));

const report = {
  sizes: { width: 60 },
  total_size: [60, 40, 6],
  parts: [{ name: "plaque é", size: [60, 40, 6], volume: 14400, valid: true }],
  holes: [],
  poses: ["start", "extended"],
  connections: 0,
};

beforeEach(() => void invoke.mockReset());

test("runDesign takes the report and the model out of the raw answer", async () => {
  invoke.mockResolvedValue(answer(JSON.stringify(report), new Uint8Array([1, 2, 3]).buffer));
  const result = await runDesign("local", "source", { width: 60 });
  expect(result.report).toEqual(report);
  expect(result.glb).toBeInstanceOf(ArrayBuffer);
  expect([...new Uint8Array(result.glb)]).toEqual([1, 2, 3]);
  expect(invoke).toHaveBeenCalledWith("run_design", {
    projectId: "local",
    source: "source",
    sizes: { width: 60 },
  });
});

test("runDesign passes the engine's error on", async () => {
  const error = { kind: "build", message: "The hole is too big.", line: 7 };
  invoke.mockRejectedValue(error);
  await expect(runDesign("local", "source")).rejects.toEqual(error);
});

test("exportStep sends the chosen path and passes errors on", async () => {
  invoke.mockResolvedValue(null);
  await expect(exportStep("local", "source", "/a/b.step")).resolves.toBeUndefined();
  expect(invoke).toHaveBeenCalledWith("export_step", {
    projectId: "local",
    source: "source",
    destPath: "/a/b.step",
  });
  const error = { kind: "export", message: "The app can't save in that folder.", line: null };
  invoke.mockRejectedValue(error);
  await expect(exportStep("local", "source", "/a/b.step")).rejects.toEqual(error);
});

test("every other failure becomes a plain engine error", async () => {
  vi.spyOn(console, "error").mockReturnValue(); // where the details go
  const plain = { kind: "internal", message: "Something went wrong in the app. Try again.", line: null };
  for (const reason of ["invalid args `sizes` for command", new Error("x"), undefined, { kind: 1 }]) {
    invoke.mockRejectedValue(reason);
    await expect(runDesign("local", "source")).rejects.toEqual(plain);
    expect(toEngineError(reason)).toEqual(plain);
  }
  for (const broken of [answer("{", new ArrayBuffer(0)), new ArrayBuffer(2), null]) {
    invoke.mockResolvedValue(broken);
    await expect(runDesign("local", "source")).rejects.toEqual(plain);
  }
});

test("the plate is the one that the engine's tests prove", () => {
  const designs = readFileSync(new URL("../../../engine/tests/designs.py", import.meta.url), "utf8");
  expect(designs).toContain(`PLATE = '''${plate}'''`);
});
