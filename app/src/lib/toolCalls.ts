/** Does on this computer what the assistant's CAD tools ask for. */
import { type Report, toEngineError } from "./engine";
import type { Picture, ToolCall, ToolResult } from "./protocol";

interface Run {
  report: Report;
  glb: ArrayBuffer;
}

export interface ToolDeps {
  runDesign: (projectId: string, source: string) => Promise<Run>;
  takePictures: (glb: ArrayBuffer) => Promise<Picture[]>;
  /** The last run of each project, because pictures are mostly taken of what was just run. */
  lastRuns: Map<string, { source: string; run: Promise<Run> }>;
}

/** The server runs two jobs at a time. A model file can be large, so no more are kept. */
const MAX_RUNS = 2;

/** Never rejects: an error is an answer too, so that the assistant can correct its design. */
export async function handleToolCall(call: ToolCall, deps: ToolDeps): Promise<ToolResult> {
  const answer = { type: "tool.result", call_id: call.call_id } as const;
  try {
    switch (call.tool) {
      case "run_design":
        return { ...answer, ok: true, report: (await run(call, deps)).report };
      case "take_pictures":
        return { ...answer, ok: true, pictures: await deps.takePictures((await run(call, deps)).glb) };
      default: {
        const message = "This version of the app doesn't have this tool.";
        return { ...answer, ok: false, error: { kind: "unknown_tool", message, line: null } };
      }
    }
  } catch (error) {
    return { ...answer, ok: false, error: toEngineError(error) };
  }
}

function run({ project_id, source }: ToolCall, { runDesign, lastRuns }: ToolDeps): Promise<Run> {
  const last = lastRuns.get(project_id);
  if (last?.source === source) return last.run;
  const entry = { source, run: runDesign(project_id, source) };
  lastRuns.delete(project_id); // so that it becomes the newest one
  lastRuns.set(project_id, entry);
  if (lastRuns.size > MAX_RUNS) lastRuns.delete(lastRuns.keys().next().value!);
  entry.run.catch(() => {
    if (lastRuns.get(project_id) === entry) lastRuns.delete(project_id);
  });
  return entry.run;
}
