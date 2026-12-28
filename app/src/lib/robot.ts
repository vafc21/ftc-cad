/**
 * A robot project's version: a list of placed items, not a design. The server checks the same shape in
 * server/src/ftccad_server/robots.py; protocol/fixtures/robot/docs.json pins it for both sides.
 */
import type { ProjectInfo } from "./serverClient";

export type Vec3 = [number, number, number];
/** An imported CAD file, by the SHA-256 of its bytes. */
export interface FileItem {
  id: string;
  kind: "file";
  file: string;
  name: string;
  at: Vec3;
  turn: Vec3;
}
/** A kept version of a subsystem project. `name` is only a fallback: the project's current name comes first. */
export interface SubsystemItem {
  id: string;
  kind: "subsystem";
  project: string;
  version: number;
  name: string;
  at: Vec3;
  turn: Vec3;
}
export type RobotItem = FileItem | SubsystemItem;
export interface RobotDoc {
  robot: 1;
  items: RobotItem[];
}

/** `at` is in mm and `turn` in degrees, each from -limit to limit. */
export const LIMIT_MM = 10_000,
  LIMIT_DEG = 360,
  MAX_ITEMS = 200;
/** Why `more` items can't be added to a robot's list, or `null`. The server refuses a longer one. */
export const whyNoRoom = (items: RobotItem[], more = 1): string | null =>
  items.length + more > MAX_ITEMS ? `A robot can have at most ${MAX_ITEMS} items.` : null;

/** Characters as Python counts them: code points. */
const MAX_NAME = 100;

/** A new robot project's first version. */
export const EMPTY_ROBOT: RobotDoc = Object.freeze({ robot: 1, items: Object.freeze([]) as unknown as RobotItem[] });

/** The server's sentence for a list of another shape: one side is older than the other. */
export const UNREADABLE = "The server can't read this robot list. Update the app.";

const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/;
const SHA256 = /^[0-9a-f]{64}$/;
const KEYS = {
  file: ["at", "file", "id", "kind", "name", "turn"],
  subsystem: ["at", "id", "kind", "name", "project", "turn", "version"],
};
/** Python reads 1.0 and 7e0 as floats, which it refuses where a whole number belongs. */
const NOT_WHOLE = 0.5;

/** The list in `source`, if it has exactly the server's shape. Throws an Error with `UNREADABLE`. */
export function parseRobot(source: string): RobotDoc {
  let doc: unknown;
  try {
    doc = JSON.parse(source, asPythonReads);
  } catch {
    throw new Error(UNREADABLE);
  }
  if (!isRobot(doc)) throw new Error(UNREADABLE);
  return doc;
}

/**
 * Where the browser tells the number's text (all but older WebKit), a number with a point or an exponent is
 * not whole. The only whole numbers of the list are "robot" and "version"; elsewhere the key is refused anyway.
 */
function asPythonReads(key: string, value: unknown, context?: { source?: string }): unknown {
  const isWhole = context?.source === undefined || /^-?\d+$/.test(context.source);
  return (key === "robot" || key === "version") && typeof value === "number" && !isWhole ? NOT_WHOLE : value;
}

const isObject = (value: unknown): value is Record<string, unknown> =>
  typeof value === "object" && value !== null && !Array.isArray(value);

const hasKeys = (value: Record<string, unknown>, keys: string[]) => {
  const own = Object.keys(value).sort();
  return own.length === keys.length && own.every((key, i) => key === keys[i]);
};

const numbers = (value: unknown, limit: number) =>
  Array.isArray(value) && value.length === 3 && value.every((n) => typeof n === "number" && -limit <= n && n <= limit);

const isName = (value: unknown) => typeof value === "string" && [...value].length >= 1 && [...value].length <= MAX_NAME;

function isRobot(doc: unknown): doc is RobotDoc {
  if (!isObject(doc) || !hasKeys(doc, ["items", "robot"]) || doc.robot !== 1) return false;
  const { items } = doc;
  if (!Array.isArray(items) || items.length > MAX_ITEMS) return false;
  const ids = new Set<unknown>();
  for (const item of items) {
    if (!isObject(item) || (item.kind !== "file" && item.kind !== "subsystem") || !hasKeys(item, KEYS[item.kind])) return false;
    if (typeof item.id !== "string" || !UUID.test(item.id) || ids.has(item.id)) return false;
    ids.add(item.id);
    if (item.kind === "file") {
      if (typeof item.file !== "string" || !SHA256.test(item.file)) return false;
    } else {
      if (typeof item.project !== "string" || item.project === "") return false;
      if (!Number.isInteger(item.version) || (item.version as number) < 1) return false;
    }
    if (!isName(item.name) || !numbers(item.at, LIMIT_MM) || !numbers(item.turn, LIMIT_DEG)) return false;
  }
  return true;
}

/** As the server writes JSON (`, ` and `: `), with the keys in the spec's order. */
export function writeRobot(doc: RobotDoc): string {
  const text = JSON.stringify;
  const vector = (values: Vec3) => `[${values.map((n) => text(n)).join(", ")}]`;
  const item = (entry: RobotItem) => {
    const what =
      entry.kind === "file"
        ? `"kind": "file", "file": ${text(entry.file)}`
        : `"kind": "subsystem", "project": ${text(entry.project)}, "version": ${text(entry.version)}`;
    return `{"id": ${text(entry.id)}, ${what}, "name": ${text(entry.name)}, "at": ${vector(entry.at)}, "turn": ${vector(entry.turn)}}`;
  };
  return `{"robot": 1, "items": [${doc.items.map(item).join(", ")}]}`;
}

/** At most 100 characters, as the server takes. Project names and file names have no such limit. */
const short = (name: string) => [...name].slice(0, MAX_NAME).join("");

/** A new entry at the origin, unturned. */
export function fileItem(sha256: string, name: string): FileItem {
  return { id: crypto.randomUUID(), kind: "file", file: sha256, name: short(name) || "CAD file", at: [0, 0, 0], turn: [0, 0, 0] };
}

/** The project's latest kept version, at the origin, unturned. */
export function subsystemItem(project: ProjectInfo): SubsystemItem {
  const { id, name, latest } = project;
  return { id: crypto.randomUUID(), kind: "subsystem", project: id, version: latest, name: short(name), at: [0, 0, 0], turn: [0, 0, 0] };
}

/** The project's current name for a subsystem, so a renamed one shows its new name; else the stored one. */
export function itemName(item: RobotItem, projects: ProjectInfo[]): string {
  if (item.kind === "file") return item.name;
  return projects.find(({ id }) => id === item.project)?.name ?? item.name;
}
