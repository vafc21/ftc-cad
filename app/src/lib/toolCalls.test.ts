import { beforeEach, expect, test, vi } from "vitest";
import type { EngineError, Report } from "./engine";
import { type ToolCall, parseClientMessage } from "./protocol";
import { type ToolDeps, handleToolCall } from "./toolCalls";

const report: Report = {
  sizes: { width: 60 },
  total_size: [60, 40, 6],
  parts: [{ name: 'plaque "é" 🤖', size: [60, 40, 6], volume: 14400, valid: true }],
  holes: [],
  poses: ["start", "extended"],
  connections: 0,
};
const pictures = [{ view: "iso", png_base64: "aaaa" } as const];
const PROJECT = "0b7e9c3a-52d1-4f8e-a6b4-7c2d9e1f3a85";
const OTHER_PROJECT = "1c8fad4b-63e2-4a9f-b7c5-8d3eaf204b96";

let nextCall = 0;
const call = (tool: string, source: string, project_id = PROJECT): ToolCall => ({
  type: "tool.call",
  call_id: `a91c3e7d-6b24-4c58-8f10-${String(++nextCall).padStart(12, "0")}`,
  job_id: "4f6b1c52-8a0e-4d2b-9c7a-3e5d1b9f2a60",
  project_id,
  tool,
  source,
});

const runDesign = vi.fn<ToolDeps["runDesign"]>();
const takePictures = vi.fn<ToolDeps["takePictures"]>();
let deps: ToolDeps;

beforeEach(() => {
  vi.resetAllMocks();
  runDesign.mockImplementation(async (_, source) => ({
    report,
    glb: new TextEncoder().encode(source).buffer,
  }));
  takePictures.mockResolvedValue(pictures);
  deps = { runDesign, takePictures, lastRuns: new Map() };
});

/** Also checks that the server will understand the answer. */
async function answerTo(toolCall: ToolCall) {
  const answer = await handleToolCall(toolCall, deps);
  expect(parseClientMessage(JSON.stringify(answer))).toEqual(answer);
  expect(answer.call_id).toBe(toolCall.call_id);
  return answer;
}

test("run_design answers with what the engine measured", async () => {
  expect(await answerTo(call("run_design", "a"))).toMatchObject({ ok: true, report });
  expect(runDesign).toHaveBeenCalledExactlyOnceWith(PROJECT, "a");
});

test("pictures after a run of the same source cause one engine run", async () => {
  await answerTo(call("run_design", "a"));
  expect(await answerTo(call("take_pictures", "a"))).toMatchObject({ ok: true, pictures });
  expect(await answerTo(call("take_pictures", "a"))).toMatchObject({ ok: true, pictures });
  expect(runDesign).toHaveBeenCalledOnce();
  expect(new TextDecoder().decode(takePictures.mock.calls[0][0])).toBe("a");
});

test("pictures that are asked for while the same source still runs wait for that run", async () => {
  const answers = await Promise.all([answerTo(call("run_design", "a")), answerTo(call("take_pictures", "a"))]);
  expect(answers.map(({ ok }) => ok)).toEqual([true, true]);
  expect(runDesign).toHaveBeenCalledOnce();
});

test("another source and another project get runs of their own", async () => {
  await answerTo(call("run_design", "a"));
  await answerTo(call("take_pictures", "b"));
  await answerTo(call("take_pictures", "b", OTHER_PROJECT));
  expect(runDesign.mock.calls).toEqual([
    [PROJECT, "a"],
    [PROJECT, "b"],
    [OTHER_PROJECT, "b"],
  ]);
  // Two jobs run at the same time, so one project's run must not push out the other's.
  await answerTo(call("take_pictures", "b"));
  expect(runDesign).toHaveBeenCalledTimes(3);
  expect(deps.lastRuns.size).toBeLessThanOrEqual(2); // model files can be large
});

test.for<EngineError>([
  { kind: "build", message: 'The name "wdith" was not found.', line: 6 },
  { kind: "start", message: "The CAD engine couldn't start.", line: null },
])("an engine error ($kind) is an answer too, and is not remembered", async (error) => {
  runDesign.mockRejectedValueOnce(error);
  expect(await answerTo(call("run_design", "a"))).toMatchObject({ ok: false, error });
  expect(await answerTo(call("run_design", "a"))).toMatchObject({ ok: true });
});

test.for<EngineError>([
  { kind: "too_big", message: "This model is too big to show.", line: null },
  { kind: "empty", message: "This model has no solid parts to show.", line: null },
])("pictures that can't be taken ($kind) are an answer too", async (error) => {
  takePictures.mockRejectedValue(error);
  expect(await answerTo(call("take_pictures", "a"))).toMatchObject({ ok: false, error });
});

test("a mistake in the app is told in plain words", async () => {
  const log = vi.spyOn(console, "error").mockReturnValue();
  takePictures.mockRejectedValue(new TypeError("x is undefined"));
  const answer = await answerTo(call("take_pictures", "a"));
  expect(answer).toMatchObject({ ok: false, error: { kind: "internal" } });
  expect(JSON.stringify(answer)).not.toContain("undefined");
  expect(log).toHaveBeenCalled(); // where the details go
});

test("a tool that the app does not know gets an answer, or the assistant would wait forever", async () => {
  expect(await answerTo(call("fold_paper", "a"))).toMatchObject({ ok: false, error: { kind: "unknown_tool" } });
  expect(runDesign).not.toHaveBeenCalled();
});
