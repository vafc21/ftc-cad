import { readFileSync } from "node:fs";
import { afterEach, expect, test } from "vitest";
import { JoinError } from "./serverClient";
import {
  AI_OFF,
  type Me,
  NOT_A_CODE,
  type Member,
  POSITION_HELP,
  POSITION_WORDS,
  type Position,
  type Right,
  clock,
  dayTime,
  inviteMessage,
  joinProblem,
  laptopNameFor,
  may,
  memberRow,
  normalizeCode,
  readAddress,
  readInvite,
  seenText,
  showCode,
  spokenCode,
  whyNot,
} from "./team";

const WORDS = JSON.parse(readFileSync(new URL("../../../protocol/fixtures/words/team.json", import.meta.url), "utf8"));

const zone = process.env.TZ;
afterEach(() => {
  if (zone === undefined) delete process.env.TZ;
  else process.env.TZ = zone;
});

/** Thursday 17 December 2026, 14:10 on this computer. */
const NOW = new Date(2026, 11, 17, 14, 10).getTime();
const local = (day: number, hour: number, minute = 0) => new Date(2026, 11, day, hour, minute).getTime();
const iso = (time: number) => new Date(time).toISOString();

test("codes are read as the server reads them", () => {
  expect(WORDS.codes.length).toBeGreaterThan(5);
  for (const { typed, normalized } of WORDS.codes) expect(normalizeCode(typed), JSON.stringify(typed)).toBe(normalized);
  // As people.normalize_code and the laptop's code_hash: only ASCII letters and digits count.
  expect(normalizeCode("2ıBL-2LBI-0000")).toBeNull(); // a dotless ı is dropped, not read as I
  expect(normalizeCode("KD7F-QX3M-PW9U")).toBeNull(); // U is not in the alphabet
  expect(normalizeCode("KD7F_QX3M_PW9T")).toBe("KD7FQX3MPW9T");
  expect(NOT_A_CODE).toBe("A code has 12 letters and numbers, like KD7F-QX3M-PW9T. Check what you typed.");
});

test("a pasted invite gives its code and its server", () => {
  const until = local(19, 10, 42);
  const message = inviteMessage("Ana Cruz", "100.104.22.23", "KD7F-QX3M-PW9T", until, NOW, true);
  expect(readInvite(message)).toEqual({ code: "KD7F-QX3M-PW9T", address: "100.104.22.23" });
  expect(readInvite(`  ${message.replace(/-/g, "–")}\n`)).toEqual({ code: "KD7F-QX3M-PW9T", address: "100.104.22.23" });
  expect(readInvite("server 100.104.22.23:9000, code kd7f qx3m pw9t")).toEqual({ code: "KD7F-QX3M-PW9T", address: "100.104.22.23:9000" });
  // "code for another laptop" is not a code.
  expect(readInvite("FTC CAD code for another laptop of Sam: server 100.104.22.23, code 9CB7-VWYM-N1A3.")).toEqual({
    code: "9CB7-VWYM-N1A3",
    address: "100.104.22.23",
  });
  // Only a whole message is read: what is typed stays as it is.
  expect(readInvite("KD7F-QX3M-PW9T")).toEqual({ code: null, address: null });
  expect(readInvite("100.104.22.23")).toEqual({ code: null, address: null });
  expect(readInvite("code KD7F-QX3M")).toEqual({ code: null, address: null });
});

test("an address is read without a word before it or a comma after it", () => {
  for (const typed of ["100.104.22.23", " 100.104.22.23, ", "100.104.22.23.", "server 100.104.22.23", "Server: 100.104.22.23;"]) {
    expect(readAddress(typed), typed).toBe("100.104.22.23");
  }
  expect(readAddress("FTC CAD invite for Ana Cruz: server 100.104.22.23, code KD7F-QX3M-PW9T.")).toBe("100.104.22.23");
  expect(readAddress("http://100.104.22.23:8787/")).toBe("http://100.104.22.23:8787/");
  expect(readAddress("[fd7a:115c:a1e0::1]:9000")).toBe("[fd7a:115c:a1e0::1]:9000");
  expect(readAddress("jetson")).toBe("jetson"); // Rust refuses it, with its own sentence
});

test("the code is shown in groups and read one character at a time", () => {
  expect(showCode("KD7FQX3MPW9T")).toBe("KD7F-QX3M-PW9T");
  expect(spokenCode("KD7FQX3MPW9T")).toBe("K, D, 7, F, then Q, X, 3, M, then P, W, 9, T");
});

test("the invite message is one line ready to text", () => {
  const until = local(19, 10, 42); // Saturday
  expect(inviteMessage("Ana Cruz", "100.104.22.23", "KD7F-QX3M-PW9T", until, NOW, false)).toBe(
    "FTC CAD invite for Ana Cruz: server 100.104.22.23, code KD7F-QX3M-PW9T, works once until Saturday 10:42.",
  );
  // The code as the server sends it, or without its dashes: it is shown the same.
  expect(inviteMessage("Ana Cruz", "100.104.22.23", "KD7FQX3MPW9T", until, NOW, false)).toContain("code KD7F-QX3M-PW9T,");
});

test("days are written out, and the hour follows the setting", () => {
  expect(dayTime(local(19, 10, 42), NOW, false)).toBe("Saturday 10:42");
  expect(dayTime(local(19, 10, 42), NOW, true)).toBe("Saturday 10:42 AM");
  expect(dayTime(local(19, 22, 5), NOW, true)).toBe("Saturday 10:05 PM");
  expect(dayTime(local(19, 0, 5), NOW, true)).toBe("Saturday 12:05 AM");
  expect(dayTime(local(19, 9, 5), NOW, false)).toBe("Saturday 09:05");
  expect(dayTime(local(14, 16, 2), NOW, false)).toBe("Monday 16:02"); // days before, too
  // Over 7 days away, before or after, the date.
  expect(dayTime(local(10, 10, 42), NOW, false)).toBe("10 Dec 10:42");
  expect(dayTime(local(25, 10, 42), NOW, false)).toBe("25 Dec 10:42");
  expect(clock(local(19, 10, 40), false)).toBe("10:40");
  expect(clock(local(19, 10, 40), true)).toBe("10:40 AM");
  // Without a setting given, the computer's own: one of the two.
  expect(dayTime(local(19, 10, 42), NOW)).toMatch(/^Saturday 10:42( AM)?$/);
  expect(clock(local(19, 13, 40))).toMatch(/^(13:40|1:40 PM)$/);
});

test("the ran-out and wait times are the laptop's own", () => {
  process.env.TZ = "America/Los_Angeles"; // the Jetson's own zone does not count: the server sends UTC
  const now = Date.parse("2026-12-20T02:00:00Z"); // Saturday 18:00 in Los Angeles
  const ranOut = new JoinError(400, "This code ran out on Saturday 18:42. Ask for a new one.", "ran_out", "2026-12-19T18:42:00+00:00");
  expect(joinProblem(ranOut, now, false)).toBe("This code ran out on Saturday 10:42. Ask for a new one.");
  expect(joinProblem(ranOut, now, true)).toBe("This code ran out on Saturday 10:42 AM. Ask for a new one.");
  const tooMany = new JoinError(429, "Too many wrong codes from this laptop. Try again at 18:40.", "too_many", "2026-12-19T18:40:00+00:00");
  expect(joinProblem(tooMany, now, false)).toBe("Too many wrong codes from this laptop. Try again at 10:40.");
  // Every other problem is the server's sentence as it is.
  const wrong = new JoinError(400, "This code isn't right. Check it, or ask a mentor for a new one.", "wrong");
  expect(joinProblem(wrong, now)).toBe("This code isn't right. Check it, or ask a mentor for a new one.");
  // A time that can't be read leaves the server's sentence too.
  expect(joinProblem(new JoinError(400, "This code ran out.", "ran_out", "soon"), now)).toBe("This code ran out.");
  expect(joinProblem(new JoinError(0, "This laptop can't reach the team's server."), now)).toBe(
    "This laptop can't reach the team's server.",
  );
});

const laptop = (name: string, seenAt: number | null) => ({ id: name, name, seenAt: seenAt === null ? null : iso(seenAt) });

test("a row reads in full", () => {
  const sam: Member = {
    id: "s",
    name: "Sam Lee",
    position: "builder",
    isOwner: false,
    ai: false,
    seenAt: iso(local(14, 16, 2)),
    laptops: [laptop("Sam's laptop", local(14, 16, 2))],
    code: null,
    ranOut: false,
  };
  expect(memberRow(sam, NOW)).toBe("Sam Lee, Builder, AI off, seen Monday");
  const vlad: Member = {
    id: "v",
    name: "Vlad",
    position: "mentor",
    isOwner: true,
    ai: true,
    seenAt: iso(NOW - 30_000),
    laptops: [laptop("Vlad's laptop", NOW - 30_000)],
    code: null,
    ranOut: false,
  };
  expect(memberRow(vlad, NOW)).toBe("Vlad (owner), Mentor, AI on, seen now");
  const ana: Member = {
    id: "a",
    name: "Ana Cruz",
    position: "lead",
    isOwner: false,
    ai: false,
    seenAt: null,
    laptops: [],
    code: { forNewPerson: true, expiresAt: iso(local(18, 10, 42)) },
    ranOut: false,
  };
  expect(memberRow(ana, NOW)).toBe("Ana Cruz, Mechanical lead, AI off, invite waiting");
  expect(memberRow({ ...ana, code: null, ranOut: true }, NOW)).toBe("Ana Cruz, Mechanical lead, AI off, invite ran out");
  // A waiting code for another laptop does not hide when the person was seen.
  expect(memberRow({ ...sam, code: { forNewPerson: false, expiresAt: iso(local(18, 9)) } }, NOW)).toBe(
    "Sam Lee, Builder, AI off, seen Monday",
  );
  // Who is not a mentor sees names and positions only.
  expect(memberRow({ id: "s", name: "Sam Lee", position: "builder", isOwner: false }, NOW)).toBe("Sam Lee, Builder");
  expect(memberRow({ id: "n", name: "Neo", position: "none", isOwner: false }, NOW)).toBe("Neo, No position yet");
});

test("when a laptop was seen", () => {
  expect(seenText(null, NOW)).toBe("never seen");
  expect(seenText(iso(NOW - 119_000), NOW)).toBe("seen now");
  expect(seenText(iso(local(17, 10, 5)), NOW, false)).toBe("seen 10:05");
  expect(seenText(iso(local(17, 10, 5)), NOW, true)).toBe("seen 10:05 AM");
  expect(seenText(iso(local(16, 23, 50)), NOW)).toBe("seen Wednesday");
  expect(seenText(iso(local(14, 9)), NOW)).toBe("seen Monday");
  expect(seenText(iso(local(11, 9)), NOW)).toBe("seen Friday");
  expect(seenText(iso(local(10, 20)), NOW)).toBe("seen 10 Dec"); // a week ago: Thursday would be today's name
  expect(seenText(iso(local(1, 9)), NOW)).toBe("seen 1 Dec");
});

const RIGHTS: Right[] = ["keep", "make_project", "make_robot", "change_robot", "use_ai", "run_team"];
/** The table of section 4.2 of the spec. */
const TABLE: Record<Position, Right[]> = {
  none: [],
  builder: ["keep", "make_project", "use_ai"],
  lead: ["keep", "make_project", "use_ai", "make_robot", "change_robot"],
  mentor: RIGHTS,
};
/** As people.refusal on the server. */
const REFUSALS: Record<Right, string> = {
  keep: "Builders and up can keep versions on the Jetson.",
  make_project: "Builders and up can make projects.",
  use_ai: "Builders and up can use the AI.",
  make_robot: "Mechanical leads and mentors can make a robot project.",
  change_robot: "Mechanical leads and mentors can change the robot.",
  run_team: "Only mentors can change the team.",
};
const me = (position: Position, ai = true): Me => ({
  personId: "p",
  name: "Sam Lee",
  position,
  ai,
  isOwner: false,
  laptopName: "Sam's laptop",
});

test("each position may do what the table of 4.2 says, and a refusal says why", () => {
  expect(POSITION_WORDS).toEqual({ none: "No position yet", builder: "Builder", lead: "Mechanical lead", mentor: "Mentor" });
  expect(POSITION_HELP).toEqual({
    none: "can look and try things",
    builder: "can share and ask for approval",
    lead: "also approves",
    mentor: "also runs the team",
  });
  for (const position of Object.keys(TABLE) as Position[]) {
    for (const right of RIGHTS) {
      const allowed = TABLE[position].includes(right);
      expect(may(position, right), `${position} ${right}`).toBe(allowed);
      expect(whyNot(me(position), right), `${position} ${right}`).toBe(
        allowed ? null : `${REFUSALS[right]} Your position: ${POSITION_WORDS[position]}.`,
      );
    }
  }
  expect(whyNot(me("none"), "keep")).toBe("Builders and up can keep versions on the Jetson. Your position: No position yet.");
  expect(whyNot(null, "run_team")).toBeNull(); // not known yet: the server still checks
});

test("change_robot greys builders with the server's sentence", () => {
  expect(whyNot(me("builder"), "change_robot")).toBe("Mechanical leads and mentors can change the robot. Your position: Builder.");
  expect(whyNot(me("none"), "change_robot")).toBe("Mechanical leads and mentors can change the robot. Your position: No position yet.");
  expect(whyNot(me("lead"), "change_robot")).toBeNull();
  expect(whyNot(me("mentor", false), "change_robot")).toBeNull(); // the AI switch is about the AI only
});

test("the position is checked before the AI switch, as on the server", () => {
  expect(AI_OFF).toBe("The AI is off for you. A mentor can tell you why.");
  for (const position of ["builder", "lead", "mentor"] as const) {
    expect(whyNot(me(position, false), "use_ai"), position).toBe(AI_OFF);
  }
  // Without a position the AI can't be used, whether its switch is on or off.
  for (const ai of [false, true]) {
    expect(whyNot(me("none", ai), "use_ai")).toBe("Builders and up can use the AI. Your position: No position yet.");
  }
  // The AI switch has nothing to do with the other rights.
  expect(whyNot(me("builder", false), "keep")).toBeNull();
  expect(whyNot(me("none", false), "keep")).toBe("Builders and up can keep versions on the Jetson. Your position: No position yet.");
});

test("laptop names", () => {
  expect(laptopNameFor("Sam")).toBe("Sam's laptop");
  expect(laptopNameFor("Zoë O'Brien")).toBe("Zoë O'Brien's laptop");
});
