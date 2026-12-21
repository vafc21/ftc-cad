/** Runs designs on this computer. The work is done in src-tauri/src/engine.rs. */
import { invoke } from "@tauri-apps/api/core";

type Vec3 = [x: number, y: number, z: number];

/** What the engine measured. All lengths are in mm. Names come from the design: show them as text. */
export interface Report {
  sizes: Record<string, number>;
  total_size: Vec3;
  parts: { name: string; size: Vec3; volume: number; valid: boolean }[];
  holes: { part: string; diameter: number; center: Vec3; axis: Vec3; depth: number }[];
  poses: string[];
  connections: number;
}

/** A problem in words for the user. The message can come from a design: show it as text. */
export interface EngineError {
  kind: string;
  message: string;
  line: number | null;
}

/** An export to a STEP file, from Export STEP until its end is told. */
export type ExportState =
  | { step: "saving" }
  /** `isUnsaved`: it holds a change that wasn't kept when it was exported. */
  | { step: "saved"; path: string; isUnsaved?: boolean }
  | { step: "failed"; error: EngineError };

/** Runs one design after the other. `sizes` replaces named sizes. Rejects with an `EngineError`. */
export async function runDesign(
  projectId: string,
  source: string,
  sizes?: Record<string, number>,
): Promise<{ report: Report; glb: ArrayBuffer }> {
  try {
    return splitModel<Report>(await invoke<ArrayBuffer>("run_design", { projectId, source, sizes }));
  } catch (error) {
    throw toEngineError(error);
  }
}

/**
 * Rust's answer with a 3D model: 4 bytes with the length of the report, the report as JSON, and the model
 * file. Throws on an answer of another shape.
 */
export function splitModel<T>(answer: ArrayBuffer): { report: T; glb: ArrayBuffer } {
  const glbStart = 4 + new DataView(answer).getUint32(0, true);
  const report = JSON.parse(new TextDecoder().decode(new Uint8Array(answer, 4, glbStart - 4)));
  return { report, glb: answer.slice(glbStart) };
}

/**
 * Saves the design as a STEP file. `destPath` is a full path that ends in .step or .stp.
 * Rejects with an `EngineError`.
 */
export async function exportStep(projectId: string, source: string, destPath: string): Promise<void> {
  try {
    await invoke("export_step", { projectId, source, destPath });
  } catch (error) {
    throw toEngineError(error);
  }
}

/** Errors of the app itself, which are not made for users, become a plain sentence. */
export function toEngineError(error: unknown): EngineError {
  const { kind, message, line } = (error ?? {}) as Partial<EngineError>;
  if (typeof kind === "string" && typeof message === "string") return { kind, message, line: line ?? null };
  console.error(error);
  return { kind: "internal", message: "Something went wrong in the app. Try again.", line: null };
}
