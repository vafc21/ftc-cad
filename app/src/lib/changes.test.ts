import { expect, test } from "vitest";
import { whatChanged } from "./changes";
import type { Report } from "./engine";
import fixtures from "./fixtures/reports.json";

/** Measured by the real engine. The names say how each design differs. */
const reports = fixtures as unknown as Record<keyof typeof fixtures, Report>;
type Name = keyof typeof fixtures;

const MADE_AGAIN = "The parts were made again, so single changes can't be listed.";
const SAME = "Measured size, parts and holes are the same.";

/** As on screen, one text for each line. */
function said(before: Name | null, after: Name) {
  const { intro, lines, more } = whatChanged(before && reports[before], reports[after]);
  return [...(intro ? [intro] : []), ...lines.map(({ what, how }) => `${what}: ${how}`), ...(more ? [`+${more}`] : [])];
}

test.for<[Name, Name, string[]]>([
  ["claw", "clawWiderHoles", ["left finger: hole 4 → 9 mm", "right finger: hole 4 → 9 mm", "Size: no change"]],
  ["plate", "widerHoles", ["plate: 2 holes 5 → 9 mm", "Size: no change"]],
  ["plate", "movedHoles", ["Holes: 2 of 2 in other places", "Size: no change"]],
  ["plate", "moreHoles", ["Holes: 2 → 3", "Size: no change"]],
  ["moreHoles", "plate", ["Holes: 3 → 2", "Size: no change"]],
  ["plate", "longer", ["Size: 60 x 40 x 6 → 80 x 40 x 6 mm"]],
  ["claw", "clawOpen", ["Holes: 2 of 6 in other places", "Size: no change"]],
  ["plate", "pocket", ["plate: volume 14164.38 → 13964.38 mm³", "Size: no change"]],
  [
    "claw",
    "clawShort",
    [
      "left finger: 8 x 70 x 19 → 8 x 60 x 19 mm",
      "right finger: 8 x 70 x 19 → 8 x 60 x 19 mm",
      "Size: 80 x 95 x 24 → 80 x 90 x 24 mm",
    ],
  ],
  // The start design of every new project is a cube: only the new design is told.
  ["cube", "plate", ["New design: 60 x 40 x 6 mm, 1 part, 2 holes"]],
  ["cube", "claw", ["New design: 80 x 95 x 24 mm, 3 parts, 6 holes"]],
  ["plate", "claw", [MADE_AGAIN, "Parts: 1 → 3", "Holes: 2 → 6", "Size: 60 x 40 x 6 → 80 x 95 x 24 mm"]],
  ["claw", "clawRenamed", ["left finger: now named arm a", "right finger: now named arm b", "Size: no change"]],
])("from %s to %s", ([before, after, expected]) => expect(said(before, after)).toEqual(expected));

/** The report with these parts renamed, as an assistant might do in an edit. */
function renamed(name: Name, names: Record<string, string>): Report {
  const report = structuredClone(reports[name]);
  for (const part of report.parts) part.name = names[part.name] ?? part.name;
  for (const hole of report.holes) hole.part = names[hole.part] ?? hole.part;
  return report;
}

test("a renamed part is said, and its holes have not moved", () => {
  const after = renamed("claw", { "left finger": "finger left" });
  const { intro, lines } = whatChanged(reports.claw, after);
  expect(intro).toBeNull();
  expect(lines.map(({ what, how }) => `${what}: ${how}`)).toEqual([
    "left finger: now named finger left",
    "Size: no change",
  ]);
});

test("a renamed part still shows what changed in its holes", () => {
  const after = renamed("clawWiderHoles", { "left finger": "finger left" });
  const { lines } = whatChanged(reports.claw, after);
  expect(lines.map(({ what, how }) => `${what}: ${how}`)).toEqual([
    "finger left: hole 4 → 9 mm",
    "right finger: hole 4 → 9 mm",
    "left finger: now named finger left",
    "Size: no change",
  ]);
});

const NEW_NAMES = "The parts have new names, so single changes can't be listed.";

test("parts that are only named anew, with nothing to pair them by, keep the caveat", () => {
  const after = structuredClone(reports.plate);
  after.parts[0].name = "base";
  after.parts[0].volume += 50;
  after.holes = after.holes.map((hole) => ({ ...hole, part: "base", center: [hole.center[0] + 3, 0, 0] }));
  const { intro, lines } = whatChanged(reports.plate, after);
  expect(intro).toBe(NEW_NAMES); // the holes moved and the volume changed, which is not listed
  expect(lines.map(({ what, how }) => `${what}: ${how}`)).toEqual(["Parts: 1 (same)", "Holes: 2 (same)", "Size: no change"]);
});

test("all parts renamed while the fingers moved is not told as no change", () => {
  const after = renamed("clawOpen", { base: "plate", "left finger": "jaw a", "right finger": "jaw b" });
  const { intro } = whatChanged(reports.claw, after);
  expect(intro).toBe(NEW_NAMES);
});

test("two part names swapped, with nothing moved, are not holes in other places", () => {
  const after = renamed("claw", { "left finger": "right finger", "right finger": "left finger" });
  const { intro, lines } = whatChanged(reports.claw, after);
  expect(intro).toBeNull();
  expect(lines.map(({ what, how }) => `${what}: ${how}`)).toEqual(["Parts: 2 of 3 with another name", "Size: no change"]);
});

test("a renamed part with very many holes is paired with work that grows no faster than its holes", () => {
  // Not a time, which depends on the machine and what else it does: how often the pairing reads a coordinate
  // of a hole's place or axis, for 4 times the holes. Paired as now, by slices of their place, that is about 4
  // times as often; compared each with each, it would be 16 times.
  let looks = 0;
  const counted = (numbers: number[]) =>
    new Proxy(numbers, {
      get: (target, key, receiver) => {
        if (typeof key === "string" && /^\d+$/.test(key)) looks++;
        return Reflect.get(target, key, receiver);
      },
    }) as [number, number, number];
  const watched = (report: Report): Report => ({
    ...report,
    holes: report.holes.map((hole) => ({ ...hole, center: counted(hole.center), axis: counted(hole.axis) })),
  });
  const looksFor = (count: number) => {
    // Apart from each other, so that each slice holds one: the pairing's own growth is what is counted.
    const holes = Array.from({ length: count }, (_, i) => ({ center: [i * 2, i % 3, 0] as [number, number, number] }));
    const before = watched(design(holes));
    const after = watched(design(holes.map((hole) => ({ ...hole, part: "b" })), ["b"]));
    looks = 0;
    expect(whatChanged(before, after).lines.map(({ what, how }) => `${what}: ${how}`)).toEqual([
      "a: now named b",
      "Size: no change",
    ]);
    return looks;
  };
  const growth = looksFor(4000) / looksFor(1000);
  expect(growth).toBeLessThan(8); // between 4 and 16, on the scale of growth
});

test("a plate that grows to one side keeps its holes, although their middle moves", () => {
  expect(said("upwards", "thickerUpwards")).toEqual([
    "plate: 2 holes, depth 6 → 12 mm",
    "Size: 60 x 40 x 6 → 60 x 40 x 12 mm",
  ]);
});

test("nothing is claimed beyond what was measured", () => {
  for (const name of Object.keys(reports) as Name[]) expect(said(name, name)).toEqual([SAME]);
  expect(said(null, "plate")).toEqual(["Size: 60 x 40 x 6 mm"]);
});

const design = (holes: Partial<Report["holes"][number]>[], parts = ["a"]): Report => ({
  sizes: {},
  total_size: [100, 100, 5],
  parts: parts.map((name) => ({ name, size: [100, 100, 5], volume: 1000, valid: true })),
  holes: holes.map((hole) => ({ part: "a", diameter: 5, center: [0, 0, 0], axis: [0, 0, 1], depth: 5, ...hole })),
  poses: [],
  connections: 0,
});

test("less than 0.01 mm is no change", () => {
  const before = design([{ center: [10, 0, 0] }]);
  expect(whatChanged(before, design([{ center: [10.004, 0, 0], diameter: 5.004 }])).intro).toBe(SAME);
  expect(whatChanged(before, design([{ center: [10, 0, 0], diameter: 5.02 }])).lines[0].how).toBe("hole 5 → 5.02 mm");
});

test("two holes that cross in one point are two holes", () => {
  const across = { axis: [1, 0, 0] as [number, number, number], diameter: 3 };
  const { lines } = whatChanged(design([{}, across]), design([{}, { ...across, diameter: 4 }]));
  expect(lines[0]).toEqual({ what: "a", how: "hole 3 → 4 mm" });
});

const grid = Array.from({ length: 5000 }, (_, i): [number, number, number] => [i % 100, Math.floor(i / 100), 0]);

test("many different changes become a count", () => {
  const before = design(grid.map((center) => ({ center })));
  const after = design(grid.map((center, i) => ({ center, diameter: i % 2 ? 5 : 6 + i / 1000 })));
  expect(whatChanged(before, after).lines[0]).toEqual({ what: "Holes", how: "2500 of 5000 have another diameter" });
});

test("the most holes that a report can have are compared quickly", () => {
  const before = design(grid.map((center) => ({ center })));
  const after = design(grid.map(([x, y]) => ({ center: [x, y, 3], depth: 11 })));
  const start = performance.now();
  expect(whatChanged(before, after).lines[0]).toEqual({ what: "a", how: "5000 holes, depth 5 → 11 mm" });
  expect(performance.now() - start).toBeLessThan(1000); // about 50 ms on a Mac
});

test("at most four lines, with the size always among them", () => {
  const names = ["a", "b", "c", "d"];
  const before = design(names.map((part) => ({ part })), names);
  const after = design([...names.slice(0, 3).map((part) => ({ part, diameter: 6 })), { part: "d" }, { part: "d" }], names);
  after.parts[3].size = [1, 2, 3];
  const { lines, more } = whatChanged(before, after);
  expect(lines.map(({ what }) => what)).toEqual(["a", "b", "c", "Size"]);
  expect(more).toBe(2);
});
