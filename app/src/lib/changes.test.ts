import { expect, test } from "vitest";
import { whatChanged } from "./changes";
import type { Report } from "./engine";
import fixtures from "./fixtures/reports.json";

/** Measured by the real engine. The names say how each design differs. */
const reports = fixtures as unknown as Record<keyof typeof fixtures, Report>;
type Name = keyof typeof fixtures;

const NEW_PARTS = "Most parts are new or have new names.";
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
  ["cube", "plate", [NEW_PARTS, "Parts: 1, as before", "Holes: 0 → 2", "Size: 10 x 10 x 10 → 60 x 40 x 6 mm"]],
  ["plate", "claw", [NEW_PARTS, "Parts: 1 → 3", "Holes: 2 → 6", "Size: 60 x 40 x 6 → 80 x 95 x 24 mm"]],
  ["claw", "clawRenamed", [NEW_PARTS, "Parts: 3, as before", "Holes: 6, as before", "Size: no change"]],
])("from %s to %s", ([before, after, expected]) => expect(said(before, after)).toEqual(expected));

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
