import { expect, test } from "vitest";
import { type Box, type Part, asked, beside, countLine, fileSize, isAsked, matchesWords, pageOf, partItemName, searchText } from "./parts";
import { LIMIT_MM } from "./robot";

const SHA = "a".repeat(64);
const channel: Part = {
  key: "gobilda:1120-series-u-channel-11-hole-288mm-length",
  vendor: "gobilda",
  name: "1120 Series U-Channel (11 Hole, 288 mm Length)",
  sku: "1120-0011-0288",
  url: "https://www.gobilda.com/1120-series-u-channel-11-hole-288mm-length/",
  files: [{ name: "1120-0011-0288.STEP", file: SHA, bytes: 1000 }],
};
const motor: Part = {
  key: "rev:rev-41-1300",
  vendor: "rev",
  name: "Core Hex Motor",
  sku: "REV-41-1300",
  url: "https://www.revrobotics.com/rev-41-1300/",
  files: [],
};

// ---- what was typed ----

test.for([
  ["1120-0011-0288", "gobilda"],
  [" 1120 0011 0288 ", "gobilda"],
  ["112000110288", "gobilda"],
  ["1120\u20130011\u20130288", "gobilda"], // dashes as a web page writes them
  ["REV-41-1300", "rev"],
  ["rev 41 1300", "rev"],
  ["41-1300", "rev"],
  ["REV-41-1300-PK4", "rev"],
] as const)("%s is a part number of %s", ([text, vendor]) => {
  expect(asked(text)).toMatchObject({ kind: "number", vendor, text: text.trim() });
});

test.for([
  ["https://www.gobilda.com/1120-series-u-channel/", "gobilda"],
  ["http://gobilda.com/1120-series-u-channel", "gobilda"],
  ["www.revrobotics.com/rev-41-1300/?utm=1", "rev"],
  ["revrobotics.com/rev-41-1300", "rev"],
] as const)("%s is a product link of %s", ([text, vendor]) => {
  expect(asked(text)).toMatchObject({ kind: "link", vendor, text });
});

test.for(["https://www.andymark.com/products/x", "https://gobilda.com.evil.example/x", "https://evil.example/www.gobilda.com", "www.servocity.com/x"])(
  "%s is another shop's link",
  (text) => {
    expect(asked(text)).toEqual({ kind: "other_link" });
  },
);

test.for(["", "  ", "u channel 288mm", "1120", "1120-0011", "m4 0.7", "8mm-bore"])("%j is only words", (text) => {
  expect(asked(text)).toEqual({ kind: "words" });
});

test("a part is found again by its number, however it is written, and by its link", () => {
  for (const text of ["1120-0011-0288", "1120 0011 0288", "http://gobilda.com/1120-series-u-channel-11-hole-288mm-length?x=1#top"]) {
    expect(isAsked(channel, asked(text)), text).toBe(true);
    expect(isAsked(motor, asked(text)), text).toBe(false);
  }
  for (const text of ["41-1300", "REV-41-1300", "rev-41-1300", "www.revrobotics.com/rev-41-1300"]) {
    expect(isAsked(motor, asked(text)), text).toBe(true);
  }
  expect(isAsked(motor, asked("41-1301"))).toBe(false);
  expect(isAsked(channel, asked("u channel"))).toBe(false);
});

test("a link is searched by the words of its page, and no text is longer than the server takes", () => {
  expect(searchText("https://www.gobilda.com/1120-series-u-channel-11-hole-288mm-length/?x=1")).toBe("1120 series u channel 11 hole 288mm length");
  expect(searchText("www.revrobotics.com/rev-41-1300")).toBe("rev 41 1300");
  expect(searchText("https://www.gobilda.com/")).toBe("");
  expect(searchText("  u-channel 288 ")).toBe("u-channel 288");
  expect(searchText("motor ".repeat(80)).length).toBeLessThanOrEqual(200);
});

test("every word has to be in the name, the number or the vendor", () => {
  expect(matchesWords(channel, "")).toBe(true);
  expect(matchesWords(channel, "channel 288")).toBe(true);
  expect(matchesWords(channel, "GOBILDA u-channel")).toBe(true);
  expect(matchesWords(channel, "1120-0011")).toBe(true);
  expect(matchesWords(channel, "channel 312")).toBe(false);
});

// ---- names ----

test("an item is named after its part, with its number", () => {
  expect(partItemName(channel, channel.files[0])).toBe("1120 Series U-Channel (11 Hole, 288 mm Length) 1120-0011-0288");
  expect(partItemName({ ...channel, sku: null }, channel.files[0])).toBe("1120 Series U-Channel (11 Hole, 288 mm Length)");
  // A name that has the number already doesn't say it twice.
  expect(partItemName({ ...channel, name: "1120-0011-0288" }, channel.files[0])).toBe("1120-0011-0288");
});

test("a long name is cut, never the number", () => {
  const name = partItemName({ ...channel, name: "🤖".repeat(150) }, channel.files[0]);
  expect([...name]).toHaveLength(100);
  expect(name.endsWith("🤖… 1120-0011-0288")).toBe(true);
});

test("one of several files is named too, so that two of them can be told apart", () => {
  const files = [
    { name: "Left Bracket.STEP", file: SHA, bytes: 1 },
    { name: "Right Bracket.STEP", file: "b".repeat(64), bytes: 1 },
  ];
  expect(partItemName({ ...motor, files }, files[1])).toBe("Core Hex Motor, Right Bracket REV-41-1300");
});

// ---- the vendor's page ----

test("only https pages on the vendor's own hosts are linked", () => {
  expect(pageOf(channel)).toBe(channel.url);
  expect(pageOf({ ...motor, url: "https://revrobotics.com/rev-41-1300/" })).toBe("https://revrobotics.com/rev-41-1300/");
  for (const url of [
    "http://www.gobilda.com/x",
    "https://www.gobilda.com.evil.example/x",
    "https://evil.example/x",
    "https://user@www.gobilda.com/x",
    "https://www.gobilda.com:8443/x",
    "https://www.revrobotics.com/x", // the other vendor's
    "javascript:alert(1)",
    "",
  ]) {
    expect(pageOf({ ...channel, url }), url).toBeNull();
  }
});

test("a file's size is short to read", () => {
  expect([1_234_567, 34_000, 12, 9_960_000].map(fileSize)).toEqual(["1.2 MB", "34 kB", "1 kB", "10 MB"]);
});

// ---- how many can be searched ----

test("one line says how many parts can be searched", () => {
  const gobilda = { vendor: "gobilda", label: "goBILDA", count: 2422 } as const;
  const rev = { vendor: "rev", label: "REV", count: 1090 } as const;
  expect(countLine([gobilda, rev], null)).toBe("2,422 goBILDA and 1,090 REV parts can be searched.");
  expect(countLine([gobilda, rev], "rev")).toBe("1,090 REV parts can be searched.");
  expect(countLine([gobilda, { ...rev, count: 0 }], null)).toBe("2,422 goBILDA parts can be searched.");
  // Without a list there is still a way to a part.
  const none = "The server has no list of parts yet. A part number or a product link works.";
  expect(countLine([{ ...gobilda, count: 0 }, { ...rev, count: 0 }], null)).toBe(none);
  expect(countLine([gobilda, { ...rev, count: 0 }], "rev")).toBe("The server has no list of REV parts yet. A part number or a product link works.");
  expect(countLine([], null)).toBe(none);
});

// ---- where a new part goes ----

const box = (min: Box["min"], max: Box["max"]): Box => ({ min, max });
const robot = box([-285, -223, 0], [285, 223, 376]);
const cube = box([-10, -10, -10], [10, 10, 10]);
/** Where the part's box is once it is placed. */
const placed = (part: Box, at: readonly number[]) =>
  box(part.min.map((n, i) => n + at[i]) as Box["min"], part.max.map((n, i) => n + at[i]) as Box["max"]);
const overlap = (a: Box, b: Box) => a.min.every((n, i) => n < b.max[i]) && b.min.every((n, i) => n < a.max[i]);

test("a part goes to the right of the robot, at its front, on the same ground", () => {
  const at = beside([robot], cube);
  const there = placed(cube, at);
  expect(there.min[0]).toBeGreaterThanOrEqual(285 + 20);
  expect(there.min[0]).toBeLessThan(285 + 60);
  expect(there.min[1]).toBeCloseTo(-223, 0);
  expect(there.min[2]).toBeCloseTo(0, 2);
  expect(at.every((n) => Number(n.toFixed(2)) === n)).toBe(true); // short numbers to read
});

test("a part whose own origin is far from it still ends up beside the robot", () => {
  const far = box([1000, 2000, -500], [1048, 2048, -200]);
  const there = placed(far, beside([robot], far));
  expect(there.min[0]).toBeGreaterThanOrEqual(305);
  expect(there.min[0]).toBeLessThan(345);
  expect(there.min[2]).toBeCloseTo(0, 2);
});

test("many parts stand side by side: none in another, in rows no deeper than the robot", () => {
  const boxes = [robot];
  for (let i = 0; i < 40; i++) {
    const part = i % 3 === 0 ? box([0, 0, 0], [48, 48, 288]) : cube;
    const there = placed(part, beside(boxes, part));
    for (const other of boxes) expect(overlap(there, other)).toBe(false);
    boxes.push(there);
  }
  expect(Math.max(...boxes.map(({ max }) => max[1]))).toBeLessThanOrEqual(223);
  expect(Math.max(...boxes.map(({ max }) => max[0]))).toBeLessThan(900);
});

test("in an empty robot a part stands where its file has it", () => {
  expect(beside([], cube)).toEqual([0, 0, 0]);
  const far = box([90_000, 0, 0], [90_010, 10, 10]);
  expect(beside([], far).every((n) => Math.abs(n) <= LIMIT_MM)).toBe(true);
});

test("the place never leaves the limits of the list", () => {
  const huge = box([-9_990, -9_990, 0], [9_990, 9_990, 100]);
  for (const part of [cube, box([-90_000, 0, 0], [-89_000, 10, 10])]) {
    expect(beside([huge], part).every((n) => Math.abs(n) <= LIMIT_MM)).toBe(true);
  }
});
