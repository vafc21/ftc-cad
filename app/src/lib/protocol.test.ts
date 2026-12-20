import { readFileSync, readdirSync } from "node:fs";
import { expect, test } from "vitest";
import { parseClientMessage, parseServerMessage } from "./protocol";

const FIXTURES = new URL("../../../protocol/fixtures/", import.meta.url);
const files = readdirSync(FIXTURES).filter((file) => file.endsWith(".json"));
const read = (file: string) => readFileSync(new URL(file, FIXTURES), "utf8");
const fixture = (file: string) => JSON.parse(read(file));

const FROM_SERVER = ["error", "job.helper", "job.proposal", "job.state", "job.text", "me", "tool.call"];

test.for(files)("the fixture %s parses, for its own side only", (file) => {
  const text = read(file);
  const isFromServer = FROM_SERVER.includes(JSON.parse(text).type);
  const [own, other] = isFromServer
    ? [parseServerMessage, parseClientMessage]
    : [parseClientMessage, parseServerMessage];
  expect(own(text)).toEqual(JSON.parse(text));
  expect(other(text)).toBeNull();
});

test("every fixture parses, also the refusal and checking ones", () => {
  for (const file of ["error.share.json", "job.state.refused.json", "job.state.checking.json"]) {
    expect(files).toContain(file);
    expect(parseServerMessage(read(file))).toEqual(fixture(file));
  }
  expect(parseServerMessage(read("error.share.json"))).toMatchObject({
    refusal: { kind: "share_used", cli: "claude", share: 50, window: "week", model: "fable", used: 52 },
  });
  expect(parseServerMessage(read("job.state.checking.json"))).toMatchObject({ state: "checking" });
  // A refusal that only says what it is, as the server leaves out what is not set.
  expect(parseServerMessage(read("job.state.refused.json"))).toMatchObject({
    state: "failed",
    refusal: { kind: "share_unknown", cli: "claude", share: 50 },
  });
});

test("every fixture parses, also me", () => {
  expect(files).toContain("me.json");
  const me = parseServerMessage(read("me.json"));
  expect(me).toEqual(fixture("me.json"));
  expect(me).toMatchObject({ type: "me", name: "Zoë O'Brien", position: "lead", ai: false, is_owner: false });
  for (const position of ["none", "builder", "lead", "mentor"]) {
    expect(parseServerMessage(changed("me.json", "position", position)), position).toMatchObject({ position });
  }
});

test("there is a fixture for every type of message", () => {
  const types = new Set(files.map((file) => fixture(file).type));
  expect([...types].sort()).toEqual(
    [...FROM_SERVER, "job.dismiss", "job.start", "job.stop", "tool.result"].sort(),
  );
});

/** The fixture with one field changed; `undefined` leaves it out. */
const changed = (file: string, path: string, value: unknown) => {
  const message = fixture(file);
  const keys = path.split(".");
  const last = keys.pop()!;
  keys.reduce((object, key) => object[key], message)[last] = value;
  return JSON.stringify(message);
};

test.for([
  ["job.state.json", "job_id", "../../x"],
  ["job.state.json", "project_id", "__proto__"],
  ["job.state.json", "project_id", undefined],
  ["job.state.json", "state", "exploded"],
  ["job.state.json", "reason", 5],
  ["job.text.json", "text", { html: "<b>" }],
  ["job.text.json", "text", undefined],
  ["job.proposal.json", "source", null],
  ["job.proposal.json", "base_version", 1.5],
  ["job.proposal.json", "base_version", 0],
  ["job.proposal.json", "report", undefined],
  ["job.proposal.json", "report.total_size", [1, 2]],
  ["job.proposal.json", "report.parts", {}],
  ["job.proposal.json", "report.holes.0.center", "middle"],
  ["job.proposal.json", "report.sizes", { width: "96" }],
  ["job.proposal.json", "report.sizes", []],
  ["tool.call.json", "source", ["a"]],
  ["tool.call.json", "call_id", 7],
  ["error.json", "message", undefined],
  ["error.share.json", "message", undefined],
  ["job.state.refused.json", "state", "refused"],
  ["job.helper.json", "number", 0],
  ["job.helper.json", "number", 1.5],
  ["job.helper.json", "state", "lost"],
  ["job.helper.json", "task", undefined],
  ["job.helper.json", "tools", "read_design"],
  ["job.helper.json", "tools.0", 5],
  ["job.helper.json", "text", null],
  ["me.json", "person_id", "../x"],
  ["me.json", "position", "boss"],
  ["me.json", "position", "Mechanical lead"],
  ["me.json", "position", undefined],
  ["me.json", "name", 5],
  ["me.json", "ai", "yes"],
  ["me.json", "is_owner", undefined],
  ["me.json", "laptop_name", null],
] as const)("%s with %s = %j is refused", ([file, path, value]) => {
  expect(parseServerMessage(changed(file, path, value))).toBeNull();
});

test.for([
  ["error.share.json", "refusal", "share used"],
  ["error.share.json", "refusal.kind", "tired"],
  ["error.share.json", "refusal.share", 120],
  ["error.share.json", "refusal.share", 49.5],
  ["error.share.json", "refusal.cli", undefined],
  ["error.share.json", "refusal.window", "year"],
  ["error.share.json", "refusal.used", -1],
  ["error.share.json", "refusal.resets_at", "Monday"],
  ["job.state.refused.json", "refusal.kind", undefined],
  ["job.state.refused.json", "refusal.model", 5],
  ["job.state.refused.json", "refusal", []],
] as const)("%s with %s = %j keeps the message and its words, without the refusal", ([file, path, value]) => {
  const parsed = parseServerMessage(changed(file, path, value));
  const { refusal: _, ...rest } = fixture(file);
  expect(parsed).toEqual(rest);
});

test("what is optional may be missing or null, and unknown fields do no harm", () => {
  for (const value of [undefined, null]) {
    expect(parseServerMessage(changed("job.state.json", "reason", value))).not.toBeNull();
    expect(parseServerMessage(changed("job.text.json", "reset", value))).not.toBeNull();
    expect(parseServerMessage(changed("error.share.json", "refusal", value))).not.toBeNull();
    expect(parseServerMessage(changed("error.share.json", "refusal.resets_at", value))).not.toBeNull();
  }
  expect(parseServerMessage(changed("job.state.json", "since", "2027"))).not.toBeNull();
});

test("a tool that this app does not know still parses, so that it can be answered", () => {
  expect(parseServerMessage(changed("tool.call.json", "tool", "fold_paper"))).toMatchObject({
    tool: "fold_paper",
  });
});

test.for(["", "{", "null", "5", "[]", '"job.state"', "{}", '{"type":"job.news"}', '{"type":"toString"}', '{"type":5}'])(
  "%j is ignored",
  (text) => expect(parseServerMessage(text)).toBeNull(),
);
