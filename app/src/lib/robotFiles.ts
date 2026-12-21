/**
 * Imported STEP files on this laptop and on the server, and the engine's work for robots. The work is done in
 * src-tauri/src/robot.rs (file store, convert, placed subsystems, export) and transfer.rs (to and from the
 * server). Every function rejects with an `EngineError`.
 */
import { Channel, invoke } from "@tauri-apps/api/core";
import { type Report, splitModel, toEngineError } from "./engine";
import type { Vec3 } from "./robot";

export type Stage = "read" | "save" | "model" | "open" | "place" | "write";

/** What the screen says during each stage, and while a file is copied before its convert. */
export const STAGE_WORDS: Record<Stage | "copying", string> = {
  read: "Reading the STEP file",
  save: "Saving a fast copy",
  model: "Making the 3D model",
  open: "Opening the robot's fast copy",
  place: "Adding your new parts",
  write: "Saving the STEP file",
  copying: "Copying the file",
};

/** What the engine measured of an imported file. Sizes in mm; `units` is the file's own ("mm", "in", ...). */
export interface FileReport {
  units: string;
  total_size: Vec3;
  solids: number;
  parts: { name: string; size: Vec3; count: number }[];
  /** Parts left out of `parts`, which is cut short. */
  parts_cut: number;
}

/** A file copied into this laptop's store. `wasNew`: it was not there before this import. */
export interface Imported {
  sha256: string;
  /** The file's name without its ending. */
  name: string;
  bytes: number;
  wasNew: boolean;
}

/** "ready": converted by this engine. "stored": only the STEP file. "missing": not on this laptop. */
export type FileState = "ready" | "stored" | "missing";

export interface Progress {
  done: number;
  total: number;
}

/** As robot.rs's `RobotItem`: tagged by `kind`, fields in camelCase. */
export type ExportItem =
  | { kind: "file"; sha256: string; name: string; at: Vec3; turn: Vec3 }
  | { kind: "subsystem"; projectId: string; version: number; name: string; at: Vec3; turn: Vec3 };

async function command<T>(name: string, args?: Record<string, unknown>): Promise<T> {
  try {
    return await (args === undefined ? invoke<T>(name) : invoke<T>(name, args));
  } catch (error) {
    throw toEngineError(error);
  }
}

/**
 * Runs that take the engine for minutes, by what they make. A second ask for the same thing while one runs
 * joins it, rather than running the engine twice; it hears the stages from then on.
 */
function shared<T, S>(runs: Map<string, { result: Promise<T>; hear: Set<(said: S) => void> }>) {
  return (key: string, onSaid: ((said: S) => void) | null, start: (channel: () => Channel<S>) => Promise<T>): Promise<T> => {
    const running = runs.get(key);
    if (running) {
      if (onSaid) running.hear.add(onSaid);
      return running.result;
    }
    const hear = new Set(onSaid ? [onSaid] : []); // before the start: Rust may tell at once
    // A channel only for a command that tells something: each one holds a callback until it is dropped.
    const channel = () => new Channel<S>((said) => hear.forEach((listener) => listener(said)));
    const result = start(channel).finally(() => runs.delete(key));
    runs.set(key, { result, hear });
    return result;
  };
}
const converting = shared<FileReport, Stage>(new Map());
const placing = shared<ArrayBuffer, never>(new Map());

/** Copies the file into the store, hashing it on the way. Over 500 MB or not readable: refused. */
export const importRobotFile = (path: string): Promise<Imported> => command("import_robot_file", { path });

export const robotFileState = (sha256: string): Promise<FileState> => command("robot_file_state", { sha256 });

/** Reads the STEP once and keeps a fast copy, a 3D model and a report. Up to 15 minutes. */
export const convertRobotFile = (projectId: string, sha256: string, onStage: (stage: Stage) => void): Promise<FileReport> =>
  converting(sha256, onStage, (channel) => command("convert_robot_file", { projectId, sha256, onStage: channel() }));

/** An answer that can't be split is the app's own problem. */
function modelOf<T>(answer: ArrayBuffer): { report: T; glb: ArrayBuffer } {
  try {
    return splitModel<T>(answer);
  } catch (error) {
    throw toEngineError(error);
  }
}

/** The 3D model of a converted file, with its report. */
export const robotFileModel = async (sha256: string): Promise<{ report: FileReport; glb: ArrayBuffer }> =>
  modelOf<FileReport>(await command<ArrayBuffer>("robot_file_model", { sha256 }));

/** A kept version of a subsystem, run (or taken from the cache) for its place in a robot. */
export async function placedModel(projectId: string, version: number, source: string): Promise<{ report: Report; glb: ArrayBuffer }> {
  const key = JSON.stringify([projectId, version]); // a kept version's source never changes
  return modelOf<Report>(await placing(key, null, () => command<ArrayBuffer>("placed_model", { projectId, version, source })));
}

/** Saves the robot as a STEP file at `destPath`. `whole`: the whole robot, else only the subsystems. */
export const exportRobot = (
  projectId: string,
  name: string,
  items: ExportItem[],
  whole: boolean,
  destPath: string,
  onStage: (stage: Stage) => void,
): Promise<void> =>
  command("export_robot", { projectId, name, items, whole, destPath, onStage: new Channel<Stage>(onStage) });

/** Stops the convert or export that runs or waits now. Designs go on. */
export const cancelEngine = (): Promise<void> => command("cancel_engine");

/** Removes the STEP file and what was made of it from this laptop. */
export const forgetRobotFile = (sha256: string): Promise<void> => command("forget_robot_file", { sha256 });

export const serverHasFile = (sha256: string): Promise<boolean> => command("server_has_file", { sha256 });

export const uploadFile = (sha256: string, onProgress: (progress: Progress) => void): Promise<void> =>
  command("upload_file", { sha256, onProgress: new Channel<Progress>(onProgress) });

export const downloadFile = (sha256: string, onProgress: (progress: Progress) => void): Promise<void> =>
  command("download_file", { sha256, onProgress: new Channel<Progress>(onProgress) });
