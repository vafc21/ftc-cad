import { readFileSync } from "node:fs";
import { expect, test } from "vitest";
import {
  EMPTY_ROBOT,
  type FileItem,
  LIMIT_DEG,
  LIMIT_MM,
  MAX_ITEMS,
  type SubsystemItem,
  UNREADABLE,
  fileItem,
  itemName,
  parseRobot,
  subsystemItem,
  writeRobot,
} from "./robot";
import type { ProjectInfo } from "./serverClient";

/** Shared with the server's tests: valid ones carry a JSON value, invalid ones the raw text. */
const DOCS: { valid: { why: string; doc: unknown }[]; invalid: { why: string; source: string }[] } = JSON.parse(
  readFileSync(new URL("../../../protocol/fixtures/robot/docs.json", import.meta.url), "utf8"),
);

const SHA = "9f86d081884c7d659a2feaa0c55ad015a3bf4f1b2b0b822cd15d6c15b0f00a08";
const INTAKE = "c0a8e6f2-4b1d-4e3a-9f7c-2d5b8a1e6c40";
const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/;

test("every valid fixture parses and writes back the same JSON", () => {
  expect(DOCS.valid.length).toBeGreaterThan(3);
  for (const { why, doc } of DOCS.valid) {
    const written = writeRobot(parseRobot(JSON.stringify(doc)));
    // The same values with the keys in the same order: the spec's.
    expect(JSON.stringify(JSON.parse(written)), why).toBe(JSON.stringify(doc));
  }
  // As the server writes a new robot's first version, exactly.
  expect(writeRobot(EMPTY_ROBOT)).toBe('{"robot": 1, "items": []}');
  expect(parseRobot('{"robot": 1, "items": []}')).toEqual(EMPTY_ROBOT);
  expect([LIMIT_MM, LIMIT_DEG, MAX_ITEMS]).toEqual([10_000, 360, 200]);
});

test("every invalid fixture throws the sentence", () => {
  expect(UNREADABLE).toBe("The server can't read this robot list. Update the app.");
  expect(DOCS.invalid.length).toBeGreaterThan(20);
  for (const { why, source } of DOCS.invalid) expect(() => parseRobot(source), why).toThrow(new Error(UNREADABLE));
});

test("whole numbers are whole in the text too, as Python reads them", () => {
  const [{ doc }] = DOCS.valid.filter(({ doc }) => JSON.stringify(doc).includes('"version"'));
  const text = JSON.stringify(doc);
  expect(() => parseRobot(text)).not.toThrow();
  expect(() => parseRobot(text.replace('"robot":1', '"robot":1.0'))).toThrow(UNREADABLE);
  expect(() => parseRobot(text.replace(/"version":(\d+)/, '"version":$1.0'))).toThrow(UNREADABLE);
  expect(() => parseRobot(text.replace(/"version":(\d+)/, '"version":$1e0'))).toThrow(UNREADABLE);
  // Places and turns may be fractions or written with an exponent.
  expect(parseRobot(text.replace(/"at":\[[^\]]*\]/, '"at":[1e2,0.5,-0]')).items[0].at).toEqual([100, 0.5, -0]);
});

test("itemName uses the current project name", () => {
  const item: SubsystemItem = { ...subsystemItem({ id: INTAKE, name: "Intake", latest: 7, kind: "subsystem" }) };
  const renamed: ProjectInfo[] = [{ id: INTAKE, name: "Intake 2", latest: 8, kind: "subsystem" }];
  expect(itemName(item, renamed)).toBe("Intake 2");
  expect(itemName(item, [])).toBe("Intake"); // a project this laptop doesn't know: the stored name
  expect(itemName(fileItem(SHA, "Robot 12-20-26"), renamed)).toBe("Robot 12-20-26");
});

test("subsystemItem takes the latest kept version", () => {
  const item = subsystemItem({ id: INTAKE, name: "Intake", latest: 7, kind: "subsystem" });
  expect(item).toEqual({ id: expect.stringMatching(UUID), kind: "subsystem", project: INTAKE, version: 7, name: "Intake", at: [0, 0, 0], turn: [0, 0, 0] });
});

test("fileItem ids are uuids and differ", () => {
  const [one, two]: FileItem[] = [fileItem(SHA, "Robot"), fileItem(SHA, "Robot")];
  expect(one).toEqual({ id: expect.stringMatching(UUID), kind: "file", file: SHA, name: "Robot", at: [0, 0, 0], turn: [0, 0, 0] });
  expect(two.id).toMatch(UUID);
  expect(two.id).not.toBe(one.id);
});

test("names are cut to the 100 characters that the server takes, counted as it counts them", () => {
  const long = "🤖".repeat(150); // 2 UTF-16 units each, 1 character for Python
  const file = fileItem(SHA, long);
  expect([...file.name].length).toBe(100);
  const sub = subsystemItem({ id: INTAKE, name: long, latest: 1, kind: "subsystem" });
  expect([...sub.name].length).toBe(100);
  // Both can be kept: the list they are in reads back.
  expect(parseRobot(writeRobot({ robot: 1, items: [file, sub] })).items).toEqual([file, sub]);
  // A file whose name is only its extension still gets a name.
  expect(fileItem(SHA, "").name).toBe("STEP file");
});
