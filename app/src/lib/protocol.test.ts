import { readFileSync, readdirSync } from "node:fs";
import { expect, test } from "vitest";
import { parseClientMessage, parseServerMessage } from "./protocol";

const FIXTURES = new URL("../../../protocol/fixtures/", import.meta.url);
const files = readdirSync(FIXTURES).filter((file) => file.endsWith(".json"));
const read = (file: string) => readFileSync(new URL(file, FIXTURES), "utf8");
const fixture = (file: string) => JSON.parse(read(file));

const FROM_SERVER = ["error", "job.proposal", "job.state", "job.text", "tool.call"];

test.for(files)("the fixture %s parses, for its own side only", (file) => {
  const text = read(file);
  const isFromServer = FROM_SERVER.includes(JSON.parse(text).type);
  const [own, other] = isFromServer
    ? [parseServerMessage, parseClientMessage]
    : [parseClientMessage, parseServerMessage];
  expect(own(text)).toEqual(JSON.parse(text));
  expect(other(text)).toBeNull();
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
] as const)("%s with %s = %j is refused", ([file, path, value]) => {
  expect(parseServerMessage(changed(file, path, value))).toBeNull();
});

test("what is optional may be missing or null, and unknown fields do no harm", () => {
  for (const value of [undefined, null]) {
    expect(parseServerMessage(changed("job.state.json", "reason", value))).not.toBeNull();
    expect(parseServerMessage(changed("job.text.json", "reset", value))).not.toBeNull();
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
