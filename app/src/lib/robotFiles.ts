/**
 * Imported CAD files on this laptop and on the server, and the engine's work for robots. The work is done in
 * src-tauri/src/robot.rs (file store, convert, placed subsystems, export) and transfer.rs (to and from the
 * server). Every function rejects with an `EngineError`.
 */
import { Channel, invoke } from "@tauri-apps/api/core";
import { type Report, splitModel, toEngineError } from "./engine";
import type { Vec3 } from "./robot";

export type Stage = "read" | "save" | "model" | "open" | "place" | "write";

/** What the screen says during each stage, and while a file is copied before its convert. */
export const STAGE_WORDS: Record<Stage | "copying", string> = {
  read: "Reading the file",
  save: "Saving a fast copy",
  model: "Making the 3D model",
  open: "Opening the robot's fast copy",
  place: "Adding your new parts",
  write: "Saving the STEP file",
  copying: "Copying the file",
};

/** The units that a file without its own can be read in. */
export type Unit = "mm" | "in" | "m";

/** What the engine measured of an imported file. Sizes in mm; `units` is what it was read in ("mm", "in", ...). */
export interface FileReport {
  /** What the file is, also in a zip: "step", "iges", "brep", "stl", "obj", "3mf" or "glb". */
  kind: string;
  units: string;
  /** "file": it says them. "assumed": it says none. "standard": its format has only these. "picked": by the user. */
  units_from: string;
  total_size: Vec3;
  solids: number;
  parts: { name: string; size: Vec3; count: number }[];
  /** Parts left out of `parts`, which is cut short. */
  parts_cut: number;
  /** Only for a file of triangles. `left_out`: why it can't go into an exported STEP file, "open" or "big". */
  mesh: { triangles: number; left_out: string | null } | null;
  /** The names of the other files in its zip. */
  beside?: string[];
}

/** A file copied into this laptop's store. `wasNew`: it was not there before this import. */
export interface Imported {
  sha256: string;
  /** The file's name without its ending. */
  name: string;
  bytes: number;
  wasNew: boolean;
}

/** "ready": converted by this engine. "stored": only the file itself. "missing": not on this laptop. */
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

interface Run<T, S> {
  result: Promise<T>;
  hear: Set<(said: S) => void>;
  /** What `cancelEngine` is given to stop it: new for each run. */
  cancelId: string;
  /** How many asks still want its result. */
  wanting: number;
}

/**
 * Runs that take the engine for minutes, by what they make. A second ask for the same thing while one runs
 * joins it, rather than running the engine twice; it hears the stages from then on. An ask with a `signal`
 * leaves when it is aborted, and stops hearing; the engine is stopped once no ask wants the run any more.
 */
function shared<T, S>(runs: Map<string, Run<T, S>>) {
  return (
    key: string,
    onSaid: ((said: S) => void) | null,
    start: (channel: () => Channel<S>, cancelId: string) => Promise<T>,
    signal?: AbortSignal,
  ): Promise<T> => {
    let run = runs.get(key);
    if (run) {
      if (onSaid) run.hear.add(onSaid);
    } else {
      const hear = new Set(onSaid ? [onSaid] : []); // before the start: Rust may tell at once
      // A channel only for a command that tells something: each one holds a callback until it is dropped.
      const channel = () => new Channel<S>((said) => hear.forEach((listener) => listener(said)));
      const cancelId = crypto.randomUUID();
      const started = { hear, cancelId, wanting: 0 } as Run<T, S>;
      // Gone when it ends, unless a new run took its place.
      started.result = start(channel, cancelId).finally(() => runs.get(key) === started && runs.delete(key));
      run = started;
      runs.set(key, run);
    }
    run.wanting += 1;
    const joined = run;
    const leave = () => {
      if (onSaid) joined.hear.delete(onSaid);
      joined.wanting -= 1;
      if (joined.wanting > 0) return;
      // A cancel that Rust gets before the run is recorded there, and stops it when it comes. An ask from now
      // on starts a new run rather than get this one's "cancelled".
      if (runs.get(key) === joined) runs.delete(key);
      void cancelEngine(joined.cancelId).catch(() => {});
    };
    if (signal?.aborted) leave();
    else signal?.addEventListener("abort", leave, { once: true });
    return run.result;
  };
}
const converting = shared<FileReport, Stage>(new Map());
const placing = shared<ArrayBuffer, never>(new Map());

/** Copies the file into the store, hashing it on the way. Over 500 MB or not readable: refused. */
export const importRobotFile = (path: string): Promise<Imported> => command("import_robot_file", { path });

/**
 * Makes a new file of a stored one, which every laptop reads in `unit`. `null`: as if nobody had picked any, so the
 * file as it was imported. (The robot's list and the server know a file only by its bytes, so the choice is in them.)
 */
export const robotFileInUnits = (sha256: string, unit: Unit | null): Promise<Imported> => command("robot_file_in_units", { sha256, unit });

export const robotFileState = (sha256: string): Promise<FileState> => command("robot_file_state", { sha256 });

/**
 * Reads the file once and keeps a fast copy, a 3D model and a report. Up to 15 minutes. Aborting `signal` stops
 * it, unless another ask for the same file still wants it; it then rejects with kind "cancelled".
 */
export const convertRobotFile = (
  projectId: string,
  sha256: string,
  onStage: (stage: Stage) => void,
  signal?: AbortSignal,
): Promise<FileReport> =>
  converting(
    sha256,
    onStage,
    (channel, cancelId) => command("convert_robot_file", { projectId, sha256, cancelId, onStage: channel() }),
    signal,
  );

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
  command("export_robot", {
    projectId,
    name,
    items,
    whole,
    destPath,
    cancelId: crypto.randomUUID(), // its own, so that no other Cancel stops it
    onStage: new Channel<Stage>(onStage),
  });

/** Stops the convert or export with this cancel id, whether it runs, waits, or is still on its way. Designs go on. */
export const cancelEngine = (id: string): Promise<void> => command("cancel_engine", { id });

/** Removes the file and what was made of it from this laptop. */
export const forgetRobotFile = (sha256: string): Promise<void> => command("forget_robot_file", { sha256 });

export const serverHasFile = (sha256: string): Promise<boolean> => command("server_has_file", { sha256 });

export const uploadFile = (sha256: string, onProgress: (progress: Progress) => void): Promise<void> =>
  command("upload_file", { sha256, onProgress: new Channel<Progress>(onProgress) });

export const downloadFile = (sha256: string, onProgress: (progress: Progress) => void): Promise<void> =>
  command("download_file", { sha256, onProgress: new Channel<Progress>(onProgress) });
