/**
 * goBILDA's and REV's parts, as the server finds and fetches them (GET /parts/search, POST /parts/fetch): the shape of
 * its answers, what a part number or product link looks like, how a placed part is named, and where it goes first.
 */
import { LIMIT_MM, type Vec3 } from "./robot";
import { type Check, list, matches, maybe, object, oneOf, text, whole } from "./shape";

export type Vendor = "gobilda" | "rev";
export const VENDORS: readonly Vendor[] = ["gobilda", "rev"];
export const VENDOR_LABELS: Record<Vendor, string> = { gobilda: "goBILDA", rev: "REV" };

/** A STEP file of a part, by the SHA-256 of its bytes. The server has it, as any imported file. */
export interface PartFile {
  name: string;
  file: string;
  bytes: number;
}

export interface Part {
  key: string;
  vendor: Vendor;
  name: string;
  /** The vendor's part number. */
  sku: string | null;
  /** The vendor's page of it. */
  url: string;
  /** Empty until the server fetched the part from its vendor. */
  files: PartFile[];
}

/** How many of a vendor's parts the server can search. */
export interface Catalogue {
  vendor: Vendor;
  label: string;
  count: number;
}

export interface PartSearch {
  results: Part[];
  /** Of all that match; `results` is cut short. */
  total: number;
  catalogue: Catalogue[];
}

/** What a part is fetched by: its key from a search, or a part number or product link as it was typed. */
export type PartAsk = { key: string } | { text: string };

const count: Check<number> = (value): value is number => whole(value) && value >= 0;
const vendor = oneOf<Vendor>(...VENDORS);
const isFile = object<PartFile>({ name: text, file: matches(/^[0-9a-f]{64}$/), bytes: count });
export const isPart = object<Part>({
  key: text,
  vendor,
  name: text,
  sku: maybe(text) as Check<string | null>,
  url: text,
  files: list(isFile),
});
export const isPartSearch = object<PartSearch>({
  results: list(isPart),
  total: count,
  catalogue: list(object<Catalogue>({ vendor, label: text, count })),
});

// ---- what was typed ----

export type Asked =
  | { kind: "words" }
  /** One part, by its number or by its page. `text` is what the server is asked for. */
  | { kind: "number"; vendor: Vendor; text: string; is: string }
  | { kind: "link"; vendor: Vendor; text: string; is: string }
  /** A page of a shop that the server doesn't fetch from. */
  | { kind: "other_link" };

const HOSTS: Record<Vendor, string[]> = {
  gobilda: ["www.gobilda.com", "gobilda.com"],
  rev: ["www.revrobotics.com", "revrobotics.com"],
};
/** As the server's vendors.py takes them: with, without or with other dashes. */
const NUMBERS: Record<Vendor, RegExp> = {
  gobilda: /^\d{4}[- ]?\d{4}[- ]?\d{4}$/,
  rev: /^(REV[- ]?)?\d{2}[- ]?\d{4}([- ]?(PK\d{1,3}|RFB))?$/i,
};
const LINK = /^(https?:\/\/|www\.)\S+$|^[a-z0-9-]+(\.[a-z0-9-]+)*\.com\/\S*$/i;

/** A part number without what may differ: "rev411300" for "REV-41-1300", also written "41 1300". */
const plainNumber = (of: Vendor, number: string) => {
  const plain = number.toLowerCase().replace(/[^a-z0-9]/g, "");
  return of === "rev" && !plain.startsWith("rev") ? `rev${plain}` : plain;
};

/** An address without what may differ between two links to one page. */
const plainPage = ({ hostname, pathname }: URL) => `${hostname.replace(/^www\./, "")}${pathname.replace(/\/+$/, "")}`.toLowerCase();

/** Whether the typed text names exactly one part, by its number or its page, and whose it is. */
export function asked(typed: string): Asked {
  const trimmed = typed.trim();
  const number = trimmed.replace(/[\u2010-\u2015\u2212]/g, "-"); // dashes as a web page or a phone writes them
  for (const of of VENDORS) if (NUMBERS[of].test(number)) return { kind: "number", vendor: of, text: trimmed, is: plainNumber(of, number) };
  if (!LINK.test(trimmed)) return { kind: "words" };
  const page = URL.parse(/^https?:/i.test(trimmed) ? trimmed : `https://${trimmed}`);
  const of = VENDORS.find((id) => page && HOSTS[id].includes(page.hostname));
  return of ? { kind: "link", vendor: of, text: trimmed, is: plainPage(page!) } : { kind: "other_link" };
}

/** As many characters as the server searches for. */
const MAX_SEARCH = 200;

/** What the server searches for. Its search knows words, so a link is searched by the name in its address. */
export function searchText(typed: string): string {
  const by = asked(typed);
  const words = by.kind === "link" ? (by.is.split("/").slice(1).pop() ?? "").replace(/-/g, " ") : typed;
  return words.slice(0, MAX_SEARCH).trim();
}

/** Whether this is the one part that was asked for by number or link. */
export function isAsked(part: Part, by: Asked): boolean {
  if (by.kind === "number") return part.vendor === by.vendor && part.sku !== null && plainNumber(part.vendor, part.sku) === by.is;
  if (by.kind !== "link") return false;
  const page = URL.parse(part.url);
  return page !== null && plainPage(page) === by.is;
}

/** For parts on this laptop while the server, which searches better, can't be reached. */
export function matchesWords({ name, sku, vendor: of }: Part, typed: string): boolean {
  const all = `${name} ${sku ?? ""} ${VENDOR_LABELS[of]}`.toLowerCase();
  return typed.toLowerCase().split(/\s+/).every((word) => all.includes(word));
}

/** The part's page, if it is a page on its vendor's own site. src-tauri/src/parts.rs checks it again and opens it. */
export function pageOf({ vendor: of, url }: Part): string | null {
  const page = URL.parse(url);
  const isOwn = page?.protocol === "https:" && HOSTS[of].includes(page.host) && page.username === "" && page.password === "";
  return isOwn ? page.href : null;
}

// ---- words ----

/** As the server takes an item's name, in code points. */
const MAX_NAME = 100;

/** "U-Channel 1120-0011-0288". A long name is cut, the number never. Of a part with several files, the file's name too. */
export function partItemName({ name, sku, files }: Part, file: PartFile): string {
  const which = files.length > 1 ? `, ${file.name.replace(/\.(step|stp)$/i, "")}` : "";
  const number = sku === null || name.includes(sku) ? "" : ` ${sku}`;
  const all = [...`${name}${which}`];
  const room = MAX_NAME - [...number].length;
  return `${all.length > room ? `${all.slice(0, room - 1).join("")}…` : all.join("")}${number}`;
}

/** "1.2 MB" or "34 kB", as Windows and the vendors count: rounded, never 0. */
export const fileSize = (bytes: number) =>
  bytes >= 1_000_000 ? `${Number((bytes / 1_000_000).toFixed(1))} MB` : `${Math.max(1, Math.round(bytes / 1000))} kB`;

const whole1000 = new Intl.NumberFormat("en");

/** "2,422 goBILDA and 1,090 REV parts can be searched." */
export function countLine(catalogue: Catalogue[], only: Vendor | null): string {
  const counts = catalogue.filter(({ vendor: of, count: n }) => n > 0 && (only === null || of === only));
  if (counts.length > 0) return `${counts.map(({ label, count: n }) => `${whole1000.format(n)} ${label}`).join(" and ")} parts can be searched.`;
  return `The server has no list of ${only === null ? "" : `${VENDOR_LABELS[only]} `}parts yet. A part number or a product link works.`;
}

// ---- where a new part goes ----

/** In mm with Z up. */
export interface Box {
  min: Vec3;
  max: Vec3;
}

/** Between a new part and what is there, in mm: they can be told apart, and stay in one view. */
const GAP = 25;

const inLimits = (n: number) => Math.min(LIMIT_MM, Math.max(-LIMIT_MM, n));

/**
 * Where a part with this box goes, so that it is seen and not hidden inside the robot: on the robot's ground, to
 * its right, beginning at its front. The next parts fill the row to the robot's back, then a new row further right.
 * The robot is the largest thing there. In an empty robot a part stays where its file has it.
 */
export function beside(there: Box[], part: Box): Vec3 {
  if (there.length === 0) return [0, 0, 0];
  const size = part.max.map((n, i) => n - part.min[i]);
  const length = ({ min, max }: Box) => Math.hypot(...max.map((n, i) => n - min[i]));
  const robot = there.reduce((largest, box) => (length(box) > length(largest) ? box : largest));
  const front = robot.min[1];
  const back = Math.max(robot.max[1], front + size[1]);
  const right = robot.max[0] + GAP;
  const upwards = (a: number, b: number) => a - b;
  const xs = [right, ...there.map(({ max }) => max[0] + GAP).filter((x) => x > right)].sort(upwards);
  const ys = [front, ...there.map(({ max }) => max[1] + GAP).filter((y) => y > front && y + size[1] <= back)].sort(upwards);
  const isFree = (x: number, y: number) =>
    there.every(({ min, max }) => x >= max[0] + GAP || x + size[0] <= min[0] || y >= max[1] + GAP || y + size[1] <= min[1]);
  const spots = xs.flatMap((x) => ys.map((y) => [x, y] as const));
  const [x, y] = spots.find((spot) => isFree(...spot)) ?? [xs[xs.length - 1], front]; // the last x is right of everything
  const at = [Math.ceil(x - part.min[0]), Math.ceil(y - part.min[1]), Math.round((robot.min[2] - part.min[2]) * 100) / 100];
  return at.map((n) => inLimits(n) + 0) as Vec3; // + 0: never -0
}
