/**
 * Says how a change differs from the version before it. It compares only what the engine measured,
 * never what the assistant says. The place of a part is not measured, so nothing here speaks of it.
 */
import type { Report } from "./engine";
import { count, digits, sides } from "./format";

type Hole = Report["holes"][number];
type Part = Report["parts"][number];

export interface Change {
  /** A part, or "Size" for example. */
  what: string;
  how: string;
}

export interface Changes {
  /** A sentence for what the lines alone don't tell. */
  intro: string | null;
  lines: Change[];
  /** Lines that were left out. */
  more: number;
}

/** In mm. Less is no change. */
const TOLERANCE = 0.01;
const MAX_LINES = 4;
/** More kinds of change than this are only counted. */
const MAX_KINDS = 3;

const differs = (a: number, b: number) => Math.abs(a - b) >= TOLERANCE;
const isSame = (a: readonly number[], b: readonly number[]) => !a.some((value, i) => differs(value, b[i]));

/** The only part of the design that every new project starts with, see the server's start_design. */
const START = "start_here";

export function whatChanged(before: Report | null, after: Report): Changes {
  const newSize = sides(after.total_size);
  if (!before) return { intro: null, lines: [{ what: "Size", how: `${newSize} mm` }], more: 0 };
  const isStart = ({ parts }: Report) => parts.length === 1 && parts[0].name === START;
  if (isStart(before) && !(isStart(after) && isSame(before.total_size, after.total_size))) {
    const how = `${newSize} mm, ${count(after.parts.length, "part")}, ${count(after.holes.length, "hole")}`;
    return { intro: null, lines: [{ what: "New design", how }], more: 0 };
  }

  const hasSize = isSame(before.total_size, after.total_size);
  const size = { what: "Size", how: hasSize ? "no change" : `${sides(before.total_size)} → ${newSize} mm` };
  const counts = (what: string, a: number, b: number) => ({ what, how: a === b ? `${a} (same)` : `${a} → ${b}` });

  // A part that was only named anew is the same part, with its holes where they were.
  const renames = findRenames(before, after);
  const rename = (part: string) => renames.get(part) ?? part;
  const old = {
    ...before,
    parts: before.parts.map((part) => ({ ...part, name: rename(part.name) })),
    holes: before.holes.map((hole) => ({ ...hole, part: rename(hole.part) })),
  };
  const oldParts = new Map(old.parts.map((part) => [part.name, part]));
  const kept = after.parts.filter(({ name }) => oldParts.has(name));
  if (kept.length * 2 < Math.max(before.parts.length, after.parts.length)) {
    // Comparing single holes and parts would mislead.
    // Here not every new name could be paired, so it is not known that only names changed.
    const isSameCount = before.parts.length === after.parts.length;
    const parts = counts("Parts", before.parts.length, after.parts.length);
    const holes = counts("Holes", before.holes.length, after.holes.length);
    const intro = isSameCount
      ? "The parts have new names, so single changes can't be listed."
      : "The parts were made again, so single changes can't be listed.";
    return { intro, lines: [parts, holes, size], more: 0 };
  }

  const { pairs, added, removed, renamedParts } = matchHoles(old.holes, after.holes);
  const wider = pairs.filter(([a, b]) => differs(a.diameter, b.diameter));
  const deeper = pairs.filter(([a, b]) => !differs(a.diameter, b.diameter) && differs(a.depth, b.depth));
  const lines = [
    ...holeLines(wider, after, "diameter", (a, b, holes) => `${holes} ${digits(a.diameter)} → ${digits(b.diameter)} mm`),
    ...holeLines(deeper, after, "depth", (a, b, holes) => `${holes}, depth ${digits(a.depth)} → ${digits(b.depth)} mm`),
    ...[...renames].map(([from, to]) => ({ what: from, how: `now named ${to}` })),
  ];
  if (before.parts.length !== after.parts.length) {
    lines.push(counts("Parts", before.parts.length, after.parts.length));
  } else if (kept.length < after.parts.length || renamedParts.size > 0) {
    // Names that went to other parts, such as two that were swapped, count too.
    const other = new Set([...after.parts.filter(({ name }) => !oldParts.has(name)).map(({ name }) => name), ...renamedParts]);
    lines.push({ what: "Parts", how: `${other.size} of ${after.parts.length} with another name` });
  }
  if (before.holes.length !== after.holes.length) {
    lines.push(counts("Holes", before.holes.length, after.holes.length));
  } else if (added.length > 0) {
    lines.push({ what: "Holes", how: `${added.length} of ${after.holes.length} in other places` });
  }
  const touched = new Set([...wider, ...deeper].map(([, hole]) => hole.part));
  for (const hole of [...added, ...removed]) touched.add(hole.part);
  lines.push(...partLines(oldParts, kept, touched, before.parts.length === 1 && after.parts.length === 1));

  if (lines.length === 0 && hasSize) {
    return { intro: "Measured size, parts and holes are the same.", lines: [], more: 0 };
  }
  const shown = lines.length < MAX_LINES ? lines : lines.slice(0, MAX_LINES - 1);
  return { intro: null, lines: [...shown, size], more: lines.length - shown.length };
}

/**
 * Pairs parts whose names are gone with parts whose names are new: first by holes at the same place,
 * then by the same size and volume. Only pairs that are unmistakable. Returns old name to new name.
 */
function findRenames(before: Report, after: Report): Map<string, string> {
  const oldNames = new Set(before.parts.map(({ name }) => name));
  const newNames = new Set(after.parts.map(({ name }) => name));
  const gone = before.parts.filter(({ name }) => !newNames.has(name));
  const added = after.parts.filter(({ name }) => !oldNames.has(name));
  const renames = new Map<string, string>();
  if (gone.length === 0 || added.length === 0) return renames;

  const isUnique = (from: string, to: string, all: [string, string][]) =>
    all.filter(([a]) => a === from).length === 1 && all.filter(([, b]) => b === to).length === 1;
  const take = (found: [string, string][]) => {
    for (const [from, to] of found) {
      const isFree = !renames.has(from) && ![...renames.values()].includes(to);
      if (isFree && isUnique(from, to, found)) renames.set(from, to);
    }
  };

  const goneNames = new Set(gone.map(({ name }) => name));
  const addedNames = new Set(added.map(({ name }) => name));
  // Sorted by place, see matchBy, so that a part with thousands of holes is quick.
  const oldHoles = before.holes.filter(({ part }) => goneNames.has(part));
  const newHoles = after.holes.filter(({ part }) => addedNames.has(part));
  const byPlace = new Set<string>();
  for (const [old, hole] of matchBy(({ center }) => center, oldHoles, newHoles, true, false).pairs) {
    byPlace.add(JSON.stringify([old.part, hole.part]));
  }
  take([...byPlace].map((pair) => JSON.parse(pair)));

  const bySize: [string, string][] = [];
  for (const old of gone) {
    for (const part of added) {
      if (isSame(old.size, part.size) && Math.abs(old.volume - part.volume) < 0.01) bySize.push([old.name, part.name]);
    }
  }
  take(bySize.filter(([from, to]) => !renames.has(from) && ![...renames.values()].includes(to)));
  return renames;
}

/** The same change of several holes in a part is one line. */
function holeLines(
  pairs: [Hole, Hole][],
  { holes }: Report,
  measure: string,
  say: (before: Hole, after: Hole, holes: string) => string,
): Change[] {
  const kinds = new Map<string, { pair: [Hole, Hole]; number: number }>();
  for (const pair of pairs) {
    const [a, b] = pair;
    const key = JSON.stringify([b.part, say(a, b, "")]);
    const kind = kinds.get(key);
    if (kind) kind.number++;
    else kinds.set(key, { pair, number: 1 });
  }
  if (kinds.size > MAX_KINDS) {
    return [{ what: "Holes", how: `${pairs.length} of ${holes.length} have another ${measure}` }];
  }
  return [...kinds.values()].map(({ pair: [a, b], number }) => ({
    what: b.part,
    how: say(a, b, number === 1 ? "hole" : count(number, "hole")),
  }));
}

function partLines(oldParts: Map<string, Part>, kept: Part[], touched: Set<string>, isOnlyOne: boolean): Change[] {
  const lines: Change[] = [];
  for (const { name, size, volume } of kept) {
    const old = oldParts.get(name)!;
    if (!isSame(old.size, size)) {
      // The size of the only part is the size of the design, which has its own line.
      if (!isOnlyOne) lines.push({ what: name, how: `${sides(old.size)} → ${sides(size)} mm` });
    } else if (!touched.has(name) && Math.abs(old.volume - volume) >= 0.01) {
      lines.push({ what: name, how: `volume ${digits(old.volume)} → ${digits(volume)} mm³` });
    }
  }
  if (lines.length <= MAX_KINDS) return lines;
  return [{ what: "Parts", how: `${lines.length} of ${kept.length} have another size or volume` }];
}

/**
 * Finds each hole again: first by its part, axis and middle. A hole that became deeper to one side has
 * another middle, so the rest is compared by the line that the axis lies on, if that is unmistakable.
 */
function matchHoles(before: Hole[], after: Hole[]) {
  const exact = matchBy(({ center }) => center, before, after, false);
  const onAxis = matchBy(pointOnAxis, exact.removed, exact.added, true);
  const { pairs } = exact;
  const { removed, added } = onAxis;
  for (const [a, b] of onAxis.pairs) {
    if (differs(a.diameter, b.diameter) || differs(a.depth, b.depth)) pairs.push([a, b]);
    else {
      removed.push(a); // moved along its axis
      added.push(b);
    }
  }
  // At the same place, but on a part of another name: the names moved, not the holes.
  const named = matchBy(({ center }) => center, removed, added, true, false);
  const renamedParts = new Set<string>();
  for (const [a, b] of named.pairs) {
    pairs.push([a, b]);
    renamedParts.add(b.part);
  }
  return { pairs, removed: named.removed, added: named.added, renamedParts };
}

/** The point of the axis that is nearest to the origin. */
function pointOnAxis({ center, axis }: Hole): number[] {
  const along = center[0] * axis[0] + center[1] * axis[1] + center[2] * axis[2];
  return center.map((value, i) => value - along * axis[i]);
}

/** `byPart`: only holes of parts of the same name. */
function matchBy(placeOf: (hole: Hole) => number[], before: Hole[], after: Hole[], onlyUnique: boolean, byPart = true) {
  const alikeIn = (holes: Hole[]) => {
    // Sorted into slices 1 mm wide, so that not every hole is compared with every other.
    const slices = new Map<string, { hole: Hole; place: number[] }[]>();
    const key = (part: string, x: number) => JSON.stringify([byPart ? part : "", x]);
    for (const hole of holes) {
      const place = placeOf(hole);
      const name = key(hole.part, Math.floor(place[0]));
      const slice = slices.get(name);
      if (slice) slice.push({ hole, place });
      else slices.set(name, [{ hole, place }]);
    }
    return ({ part, axis }: Hole, place: number[]): Hole[] => {
      const x = Math.floor(place[0]);
      const near = [x - 1, x, x + 1].flatMap((x) => slices.get(key(part, x)) ?? []);
      return near.filter((other) => isSame(other.place, place) && isSame(other.hole.axis, axis)).map(({ hole }) => hole);
    };
  };
  const oldOnes = alikeIn(before);
  const newOnes = alikeIn(after);
  const pairs: [Hole, Hole][] = [];
  const added: Hole[] = [];
  const used = new Set<Hole>();
  for (const hole of after) {
    const place = placeOf(hole);
    const alike = oldOnes(hole, place).filter((old) => !used.has(old));
    const isUnclear = onlyUnique && (alike.length > 1 || newOnes(hole, place).length > 1);
    // Of two at the same place, the one with the same diameter is the same hole.
    const old = alike.find(({ diameter }) => !differs(diameter, hole.diameter)) ?? alike[0];
    if (!old || isUnclear) added.push(hole);
    else {
      used.add(old);
      pairs.push([old, hole]);
    }
  }
  return { pairs, added, removed: before.filter((hole) => !used.has(hole)) };
}
