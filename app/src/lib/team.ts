/**
 * Positions, rights, codes and the team's words, as in server/src/ftccad_server/people.py. The server
 * checks every right; the app only greys out what the server would refuse, with the same sentence.
 *
 * Times come from the server in UTC and are written here in this computer's zone.
 */
import type { JoinError } from "./serverClient";

/** Low to high. */
export type Position = "none" | "builder" | "lead" | "mentor";
export const POSITIONS: readonly Position[] = ["none", "builder", "lead", "mentor"];

/** As the server's SCREEN_WORDS. Always "Mechanical lead" in full. */
export const POSITION_WORDS: Record<Position, string> = {
  none: "No position yet",
  builder: "Builder",
  lead: "Mechanical lead",
  mentor: "Mentor",
};

export const POSITION_HELP: Record<Position, string> = {
  none: "can look and try things",
  builder: "can share and ask for approval",
  lead: "also approves",
  mentor: "also runs the team",
};

export type Right = "keep" | "make_project" | "make_robot" | "change_robot" | "use_ai" | "run_team";

const LEAST: Record<Right, Position> = {
  keep: "builder",
  make_project: "builder",
  use_ai: "builder",
  make_robot: "lead",
  change_robot: "lead",
  run_team: "mentor",
};

/** As the server's people.refusal, before "Your position: ...". */
const REFUSALS: Record<Right, string> = {
  keep: "Builders and up can keep versions on the Jetson.",
  make_project: "Builders and up can make projects.",
  use_ai: "Builders and up can use the AI.",
  make_robot: "Mechanical leads and mentors can make a robot project.",
  change_robot: "Mechanical leads and mentors can change the robot.",
  run_team: "Only mentors can change the team.",
};

/** Whether this computer writes times with AM and PM, as Windows is set. */
const HOUR12 = new Intl.DateTimeFormat(undefined, { hour: "numeric" }).resolvedOptions().hour12 ?? false;

export const AI_OFF = "The AI is off for you. A mentor can tell you why.";

/** The server's own sentence for what only the Jetson changes: the owner, their position, AI and laptops. */
export const OWNER_ON_JETSON = "The owner is changed on the Jetson.";

/** One laptop of a person. `seenAt` is UTC, `null` if it never talked to the server. */
export interface Laptop {
  id: string;
  name: string;
  seenAt: string | null;
}

/** This laptop's person, from the `me` message or from `GET /me` (which adds the rest). */
export interface Me {
  personId: string;
  name: string;
  position: Position;
  ai: boolean;
  isOwner: boolean;
  laptopId?: string;
  laptopName: string;
  laptops?: Laptop[];
  /** When this person's waiting code for another laptop runs out, UTC. */
  codeUntil?: string | null;
}

/** A person in the Team list. Mentors get it all; everyone else only the first four. */
export interface Member {
  id: string;
  name: string;
  position: Position;
  isOwner: boolean;
  ai?: boolean;
  seenAt?: string | null;
  laptops?: Laptop[];
  /** Their waiting code: an invite, or a code for another laptop. */
  code?: { forNewPerson: boolean; expiresAt: string } | null;
  /** Their invite ran out before any laptop joined. */
  ranOut?: boolean;
}

/** A code just made. It is shown this once. */
export interface NewCode {
  code: string;
  name: string;
  position: Position;
  expiresAt: string;
}

export const may = (position: Position, right: Right): boolean =>
  POSITIONS.indexOf(position) >= POSITIONS.indexOf(LEAST[right]);

/**
 * Why this laptop's person may not do it, in the server's words, or `null`. Not known yet (`null`
 * me): `null`, and the server still checks.
 */
export function whyNot(me: Me | null, right: Right): string | null {
  if (me === null) return null;
  // The position first, as the server's why_no_ai: without Builder the AI's switch does not matter.
  if (!may(me.position, right)) return `${REFUSALS[right]} Your position: ${POSITION_WORDS[me.position]}.`;
  return right === "use_ai" && !me.ai ? AI_OFF : null;
}

// ---- codes ----

/** Crockford's alphabet: no I, L, O or U. */
const ALPHABET = "0123456789ABCDEFGHJKMNPQRSTVWXYZ";
const CODE = new RegExp(`^[${ALPHABET}]{12}$`);

/**
 * As the server's people.normalize_code, and as the laptop's code_hash in Rust, all three tested against
 * protocol/fixtures/words/team.json: only ASCII letters and digits count, in capitals, O read as 0 and I
 * and L as 1. So a code pasted with a comma, en dashes or odd spaces still reads. `null` if it can't be a code.
 */
export function normalizeCode(typed: string): string | null {
  const text = typed
    .replace(/[^0-9A-Za-z]/g, "")
    .toUpperCase()
    .replace(/O/g, "0")
    .replace(/[IL]/g, "1");
  return CODE.test(text) ? text : null;
}

/** Said by the app, before the server is asked, when the text can't be a code at all. */
export const NOT_A_CODE = "A code has 12 letters and numbers, like KD7F-QX3M-PW9T. Check what you typed.";

/** "code KD7F-QX3M-PW9T" in a message: groups of four, with at most two marks between them. */
const INVITE_CODE = /\bcode\W+([0-9a-z]{4}[^0-9a-z\n]{0,2}[0-9a-z]{4}[^0-9a-z\n]{0,2}[0-9a-z]{4})(?![0-9a-z])/gi;
/** "server 100.104.22.23" in a message. */
const INVITE_SERVER = /\bserver:?\s+([^\s,;]+)/i;

/**
 * The address as typed or pasted, without a word such as "server" before it and a comma or a period
 * after it. Rust still checks what is left.
 */
export function readAddress(typed: string): string {
  const inMessage = INVITE_SERVER.exec(typed);
  return (inMessage ? inMessage[1] : typed)
    .trim()
    .replace(/^[a-z]+:?\s+/i, "")
    .replace(/[.,;:]+$/, "");
}

/**
 * The code, as `showCode` writes it, and the server's address, from a pasted invite message (as
 * `inviteMessage` writes it, or as a chat app changed it). `null` for what isn't there.
 */
export function readInvite(text: string): { code: string | null; address: string | null } {
  let code: string | null = null;
  for (const [, found] of text.matchAll(INVITE_CODE)) {
    const normalized = normalizeCode(found);
    if (normalized !== null) {
      code = showCode(normalized);
      break;
    }
  }
  const server = INVITE_SERVER.exec(text);
  return { code, address: server ? readAddress(server[0]) : null };
}

const groups = (normalized: string) => [normalized.slice(0, 4), normalized.slice(4, 8), normalized.slice(8)];

/** "KD7F-QX3M-PW9T". */
export const showCode = (normalized: string): string => groups(normalized).join("-");

/** For a screen reader, one character at a time: "K, D, 7, F, then Q, X, 3, M, then P, W, 9, T". */
export const spokenCode = (normalized: string): string =>
  groups(normalized)
    .map((group) => [...group].join(", "))
    .join(", then ");

/** One line, ready to text. `code` as the server sends it; `until` and `now` by this computer's clock. */
export function inviteMessage(name: string, host: string, code: string, until: number, now: number, hour12 = HOUR12): string {
  const normalized = normalizeCode(code);
  const shown = normalized === null ? code : showCode(normalized);
  return `FTC CAD invite for ${name}: server ${host}, code ${shown}, works once until ${dayTime(until, now, hour12)}.`;
}

/** The name a laptop gets when it joins, unless the person changes it. */
export const laptopNameFor = (name: string): string => `${name}'s laptop`;

// ---- times ----

const DAYS = ["Sunday", "Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday"];
const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
const DAY_MS = 86_400_000;
const WEEK_MS = 7 * DAY_MS;
const NOW_MS = 2 * 60_000;

const twoDigits = (number: number) => String(number).padStart(2, "0");
const date = (at: Date) => `${at.getDate()} ${MONTHS[at.getMonth()]}`;

/** "10:40", or "10:40 AM", in this computer's zone. */
export function clock(time: number, hour12 = HOUR12): string {
  const at = new Date(time);
  const [hours, minutes] = [at.getHours(), twoDigits(at.getMinutes())];
  return hour12 ? `${hours % 12 || 12}:${minutes} ${hours < 12 ? "AM" : "PM"}` : `${twoDigits(hours)}:${minutes}`;
}

/** Within 7 days of now, before or after: "Saturday 10:42". Further: "12 Dec 10:42". */
export function dayTime(time: number, now: number, hour12 = HOUR12): string {
  const at = new Date(time);
  return `${Math.abs(now - time) < WEEK_MS ? DAYS[at.getDay()] : date(at)} ${clock(time, hour12)}`;
}

/** Days between the two dates on this computer's calendar. */
function calendarDays(from: number, to: number): number {
  const midnight = (time: number) => new Date(time).setHours(0, 0, 0, 0);
  return Math.round((midnight(to) - midnight(from)) / DAY_MS); // a day can be 23 or 25 hours long
}

/** When a laptop last talked to the server: "seen now", "seen 10:05", "seen Monday", "seen 12 Dec", "never seen". */
export function seenText(seenAt: string | null, now: number, hour12 = HOUR12): string {
  const time = seenAt === null ? NaN : Date.parse(seenAt);
  if (Number.isNaN(time)) return "never seen";
  if (Math.abs(now - time) < NOW_MS) return "seen now";
  const days = calendarDays(time, now);
  if (days === 0) return `seen ${clock(time, hour12)}`;
  if (days > 0 && days < 7) return `seen ${DAYS[new Date(time).getDay()]}`;
  return `seen ${date(new Date(time))}`;
}

/** How a row of the Team list reads in full: "Sam Lee, Builder, AI off, seen Monday". */
export function memberRow(member: Member, now: number, hour12 = HOUR12): string {
  const words = [member.isOwner ? `${member.name} (owner)` : member.name, POSITION_WORDS[member.position]];
  if (member.ai !== undefined) words.push(member.ai ? "AI on" : "AI off");
  if (member.laptops !== undefined) {
    const hasNoLaptop = member.laptops.length === 0;
    if (hasNoLaptop && member.code) words.push("invite waiting");
    else if (hasNoLaptop && member.ranOut) words.push("invite ran out");
    else words.push(seenText(member.seenAt ?? null, now, hour12));
  }
  return words.join(", ");
}

/**
 * What a refused join says. A code that ran out, and a laptop that has to wait, get their time in this
 * computer's zone and hour setting rather than the Jetson's; everything else is the server's sentence.
 */
export function joinProblem(error: JoinError, now: number, hour12 = HOUR12): string {
  const at = error.at === null ? NaN : Date.parse(error.at);
  if (!Number.isNaN(at)) {
    if (error.problem === "ran_out") return `This code ran out on ${dayTime(at, now, hour12)}. Ask for a new one.`;
    if (error.problem === "too_many") return `Too many wrong codes from this laptop. Try again at ${clock(at, hour12)}.`;
  }
  return error.message;
}
