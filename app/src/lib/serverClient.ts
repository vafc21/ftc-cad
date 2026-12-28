/** Talks with the server through Tauri's plugins, so that the key never gets into web storage. */
import { Channel, invoke } from "@tauri-apps/api/core";
import { fetch } from "@tauri-apps/plugin-http";
import {
  type ClientMessage,
  type Effort,
  type ServerMessage,
  parseServerMessage,
  uuid,
  versionNumber,
} from "./protocol";
import { type Part, type PartAsk, type PartSearch, type Vendor, isPart, isPartSearch } from "./parts";
import { type Check, flag, list, maybe, number, object, oneOf, text, whole } from "./shape";
import { type Laptop, type Me, type Member, type NewCode, POSITIONS, type Position } from "./team";
import type { Limit, Plan } from "./usage";

/** With "off" and "no_tailscale" it keeps trying. With "bad_key" it has stopped. */
export type Status = "on" | "off" | "no_tailscale" | "bad_key";

export interface Rank {
  rank: number;
  /** From 0 to 1. */
  score: number;
  /** The score is not exact. */
  about: boolean;
}

export interface Model {
  id: string;
  label: string;
  /** The program that runs it, and with it the plan that it counts on. */
  cli: string;
  /** For each speed. `null` if the server does not know ranks. */
  ranks: Record<Effort, Rank | null> | null;
  isNew: boolean;
  scoresFrom: { name: string; readOn: Date } | null;
}

export type ProjectKind = "subsystem" | "robot";

export interface ProjectInfo {
  id: string;
  name: string;
  /** The number of the newest version. */
  latest: number;
  /** A robot's versions are robot lists (lib/robot.ts), a subsystem's are designs. */
  kind: ProjectKind;
}

export interface Project extends ProjectInfo {
  version: { n: number; source: string };
}

/** The message is made for the user. `status` is 0 if no answer came. */
export class ServerError extends Error {
  constructor(
    readonly status: number,
    message: string,
    /** It is worth asking again: there was no answer, the server had a problem, or the answer made no sense. */
    readonly isPassing = status === 0 || status >= 500,
  ) {
    super(message);
  }
}

/**
 * A join or a check of a code that did not work. `problem` is the server's word for a definite no to
 * this code ("wrong", "used", "ran_out", "cancelled", "full", "key", "too_many"), with `at` (UTC) for
 * "ran_out" and "too_many". Without a problem (no answer, a server problem, or an answer that makes no
 * sense) the join may have worked, or may work when it is sent again.
 */
export class JoinError extends ServerError {
  constructor(
    status: number,
    message: string,
    readonly problem: string | null = null,
    readonly at: string | null = null,
  ) {
    super(status, message, status === 0 || status === 200 || status >= 500);
  }
}

export const UNREACHABLE = "The server can't be reached.";
export const CANT_REACH_TEAM = "This laptop can't reach the team's server. Is Tailscale on and signed in? Vlad can add you.";
export const NO_TAILSCALE = "Turn on Tailscale to reach the server.";
const PROBLEM = "The server had a problem. Try again.";
const NONSENSE = "The server's answer makes no sense to this app.";
const NOT_SENT = "The server can't be reached, so your message was not sent. Try again when it is back.";

/** Between tries to connect; the last one repeats. */
const WAITS_MS = [1, 2, 4, 8, 15].map((seconds) => seconds * 1000);
/** A connection that ends sooner counts as a failed try. */
const WORKED_MS = 10_000;
const ANSWER_MS = 20_000;
/** For a part the server gets from its vendor, which it asks slowly: up to 90 seconds, and the way back. */
const FETCH_PART_MS = 100_000;
/** The server sends a ping every 20 seconds. */
const SILENCE_MS = 50_000;
const MAX_ERROR = 300;

interface ModelData {
  id: string;
  label: string;
  cli: string;
  ranks?: unknown;
  is_new?: unknown;
  scores_from?: unknown;
}
const unchecked = (_: unknown): _ is unknown => true;
const model = object<ModelData>({
  id: text,
  label: text,
  cli: text,
  ranks: unchecked,
  is_new: unchecked,
  scores_from: unchecked,
});
const rank = maybe(
  object<Rank>({
    rank: versionNumber,
    score: (value): value is number => number(value) && value >= 0 && value <= 1,
    about: flag,
  }),
);
const ranks = object<Record<Effort, Rank | null | undefined>>({ medium: rank, high: rank, max: rank });
const scoresFrom = object<{ name: string; read_on: string }>({ name: text, read_on: text });

const percent: Check<number> = (value): value is number => number(value) && value >= 0 && value <= 100;
const time: Check<string> = (value): value is string => text(value) && !Number.isNaN(Date.parse(value));
const limit = object<Limit>({
  window: oneOf("session", "day", "week", "month", "other"),
  model: maybe(text) as Check<string | null>,
  used_percent: percent,
  resets_at: maybe(time) as Check<string | null>,
  ftccad_used: maybe((value): value is number => whole(value) && value >= 0),
});
const plan = object<Plan>({
  cli: text,
  label: text,
  checked_at: maybe(time) as Check<string | null>,
  age_s: maybe((value): value is number => whole(value) && value >= 0) as Check<number | null>,
  limits: list(limit),
  share: maybe((value): value is number => whole(value) && value >= 0 && value <= 100),
});

/** A server that does not know ranks, or ranks that make no sense, must not cost the model itself. */
export const toModels = (data: ModelData[]): Model[] =>
  data.map(({ id, label, cli, ranks: ranked, is_new, scores_from: from }) => {
    const readOn = scoresFrom(from) ? new Date(from.read_on) : null;
    return {
      id,
      label,
      cli,
      ranks: ranks(ranked)
        ? { medium: ranked.medium ?? null, high: ranked.high ?? null, max: ranked.max ?? null }
        : null,
      isNew: is_new === true,
      scoresFrom: scoresFrom(from) && readOn && !Number.isNaN(readOn.getTime()) ? { name: from.name, readOn } : null,
    };
  });
const position = oneOf<Position>(...POSITIONS);
interface LaptopData {
  id: string;
  name: string;
  seen_at?: string | null;
}
const laptop = object<LaptopData>({ id: text, name: text, seen_at: maybe(time) });
const laptopOf = ({ id, name, seen_at }: LaptopData): Laptop => ({ id, name, seenAt: seen_at ?? null });
interface MeData {
  person_id: string;
  name: string;
  position: Position;
  ai: boolean;
  is_owner: boolean;
  laptop_id: string;
  laptop_name: string;
  laptops: LaptopData[];
  code_until?: string | null;
}
const meData = object<MeData>({
  person_id: uuid,
  name: text,
  position,
  ai: flag,
  is_owner: flag,
  laptop_id: text,
  laptop_name: text,
  laptops: list(laptop),
  code_until: maybe(time),
});
interface MemberData {
  id: string;
  name: string;
  position: Position;
  is_owner: boolean;
  ai?: boolean | null;
  seen_at?: string | null;
  laptops?: LaptopData[] | null;
  code?: { for_new_person: boolean | number; expires_at: string } | null;
  ran_out?: boolean | null;
}
const memberData = object<MemberData>({
  id: text,
  name: text,
  position,
  is_owner: flag,
  ai: maybe(flag),
  seen_at: maybe(time),
  laptops: maybe(list(laptop)),
  code: maybe(object({ for_new_person: (value) => flag(value) || value === 0 || value === 1, expires_at: time })), // SQLite's 0 or 1
  ran_out: maybe(flag),
});
/** Only what the server sent: who is not a mentor gets names and positions only. */
function memberOf(data: MemberData): Member {
  const member: Member = { id: data.id, name: data.name, position: data.position, isOwner: data.is_owner };
  if (data.ai != null) member.ai = data.ai;
  if (data.laptops != null) {
    member.laptops = data.laptops.map(laptopOf);
    member.seenAt = data.seen_at ?? null;
    member.code = data.code ? { forNewPerson: Boolean(data.code.for_new_person), expiresAt: data.code.expires_at } : null;
    member.ranOut = data.ran_out === true;
  }
  return member;
}
const team = object<{ is_mentor: boolean; people: MemberData[] }>({ is_mentor: flag, people: list(memberData) });
const change = object<{ at: string; text: string }>({ at: time, text });
interface CodeData {
  code: string;
  name: string;
  position: Position;
  expires_at: string;
}
const codeData = object<CodeData>({ code: text, name: text, position, expires_at: time });
const codeOf = ({ code, name, position: given, expires_at }: CodeData): NewCode => ({
  code,
  name,
  position: given,
  expiresAt: expires_at,
});
const done = object<object>({});
const checked = object<{ name: string; position: Position }>({ name: text, position });
interface JoinedData {
  name: string;
  position: Position;
  ai: boolean;
  is_owner: boolean;
  laptop_name: string;
}
const joined = object<JoinedData>({ name: text, position, ai: flag, is_owner: flag, laptop_name: text });

type Sent<T extends ProjectInfo> = Omit<T, "kind"> & { kind?: ProjectKind | null };
/** A server from before robot projects leaves the kind out: all its projects are subsystems. */
const info = { id: uuid, name: text, latest: versionNumber, kind: maybe(oneOf<ProjectKind>("subsystem", "robot")) };
const projectInfo = object<Sent<ProjectInfo>>(info);
const project = object<Sent<Project>>({ ...info, version: object({ n: versionNumber, source: text }) });
const withKind = <T extends ProjectInfo>(data: Sent<T>): T => ({ ...data, kind: data.kind ?? "subsystem" }) as T;

interface Connection {
  /** The plugin's number for it, once it is open. */
  id?: number;
  openedAt: number;
  /** Results and dismissals that went out on it. */
  sent: Set<string>;
}

export class ServerClient {
  status: Status = "off";
  #url: string;
  #key: string;
  #listeners = new Set<(message: ServerMessage) => void>();
  #watchers = new Set<(status: Status) => void>();
  /** Opening or open. Whatever an older one still says does not count. */
  #connection: Connection | null = null;
  #failedTries = 0;
  #timer: ReturnType<typeof setTimeout> | undefined;
  /** When it tries to connect next, by this computer's clock. `null` while it is connected or trying. */
  nextTryAt: number | null = null;
  #waiting = new Map<string, ClientMessage>();

  constructor({ url, key }: { url: string; key: string }) {
    this.#url = url;
    this.#key = key;
  }

  on(listener: (message: ServerMessage) => void): () => void {
    this.#listeners.add(listener);
    return () => void this.#listeners.delete(listener);
  }

  /** Is told the outcome of every try, so "off" can come several times in a row. */
  onStatus(watcher: (status: Status) => void): () => void {
    this.#watchers.add(watcher);
    return () => void this.#watchers.delete(watcher);
  }

  /** Connects, and stays connected until `close` or a bad key. */
  connect(): void {
    this.close();
    this.#failedTries = 0;
    void this.#open();
  }

  close(): void {
    this.#leave();
    this.status = "off";
  }

  /** Tries to connect at once, rather than when the wait is over. */
  tryNow(): void {
    if (this.nextTryAt === null) return;
    clearTimeout(this.#timer);
    this.nextTryAt = null;
    void this.#open();
  }

  /**
   * Without a connection, a tool result or a dismissal waits for the next one. Everything else is
   * refused with an `error` message, like one from the server.
   */
  send(message: ClientMessage): void {
    const connection = this.#connection;
    const waitsAs = message.type === "tool.result" ? message.call_id : message.type === "job.dismiss" ? message.job_id : null;
    if (connection?.id === undefined) {
      if (waitsAs) this.#waiting.set(waitsAs, message);
      else this.#tell({ type: "error", message: NOT_SENT });
      return;
    }
    if (waitsAs) {
      if (connection.sent.has(waitsAs)) return;
      connection.sent.add(waitsAs);
    }
    write(connection.id, { type: "Text", data: JSON.stringify(message) }).catch(() => {
      if (this.#connection === connection) this.#lost("off");
      if (waitsAs) this.send(message);
    });
  }

  // ---- requests; they reject with a ServerError ----

  models = async (): Promise<Model[]> => toModels(await this.#request(list(model), "/models"));

  /** How much of the plans is used. The server answers at once with what it read last. */
  usage = (): Promise<Plan[]> => this.#request(list(plan), "/usage");

  projects = async (): Promise<ProjectInfo[]> =>
    (await this.#request(list(projectInfo), "/projects")).map((data) => withKind<ProjectInfo>(data));

  /** With its newest version, or with version `n`. */
  project = async (id: string, n?: number): Promise<Project> =>
    withKind<Project>(await this.#request(project, `/projects/${encodeURIComponent(id)}${n === undefined ? "" : `?version=${n}`}`));

  createProject = async (name: string, kind: ProjectKind): Promise<Project> =>
    withKind<Project>(await this.#request(project, "/projects", { name, kind }));

  /** Returns the number of the new version. The status is 409 if there is a newer one than the base. */
  async keep(projectId: string, version: { base_version: number; source: string; job_id?: string }): Promise<number> {
    const path = `/projects/${encodeURIComponent(projectId)}/versions`;
    return (await this.#request(object({ n: versionNumber }), path, version)).n;
  }

  // ---- the vendors' parts (lib/parts.ts) ----

  /** The parts that match, best first; for an empty text, those the team has, newest first. 404: an older server. */
  async searchParts(typed: string, vendor: Vendor | null): Promise<PartSearch> {
    const asks = new URLSearchParams({ q: typed, ...(vendor && { vendor }), limit: "50" });
    const found = await this.#request(isPartSearch, `/parts/search?${asks}`);
    return { ...found, results: found.results.map(withSku) };
  }

  /** The part with its files, which the server gets from the vendor the first time. */
  fetchPart = async (ask: PartAsk): Promise<Part> => withSku(await this.#request(isPart, "/parts/fetch", ask, FETCH_PART_MS));

  // ---- this laptop's person, and the team; every change is a POST ----

  /** This laptop's person, with their laptops and their waiting code. */
  async me(): Promise<Me> {
    const data = await this.#request(meData, "/me");
    return {
      personId: data.person_id,
      name: data.name,
      position: data.position,
      ai: data.ai,
      isOwner: data.is_owner,
      laptopId: data.laptop_id,
      laptopName: data.laptop_name,
      laptops: data.laptops.map(laptopOf),
      codeUntil: data.code_until ?? null,
    };
  }

  /** Mentors get laptops, AI switches and codes; everyone else names and positions. */
  async team(): Promise<{ isMentor: boolean; people: Member[] }> {
    const data = await this.#request(team, "/team");
    return { isMentor: data.is_mentor, people: data.people.map(memberOf) };
  }

  /** The team's changes, newest first. Mentors only. */
  changes = (): Promise<{ at: string; text: string }[]> => this.#request(list(change), "/team/changes");

  invite = async (name: string, position: Position): Promise<NewCode> =>
    codeOf(await this.#request(codeData, "/team/invites", { name, position }));

  /** A code for another laptop of this person. It replaces their older one. */
  newCode = async (personId: string): Promise<NewCode> => codeOf(await this.#request(codeData, `${person(personId)}/code`, {}));

  /** A code for another laptop of this laptop's own person. */
  myCode = async (): Promise<NewCode> => codeOf(await this.#request(codeData, "/me/code", {}));

  cancelCode = (personId: string): Promise<void> => this.#change(`${person(personId)}/cancel`);

  cancelMyCode = (): Promise<void> => this.#change("/me/code/cancel");

  setPosition = (personId: string, position: Position): Promise<void> =>
    this.#change(`${person(personId)}/position`, { position });

  rename = (personId: string, name: string): Promise<void> => this.#change(`${person(personId)}/name`, { name });

  /** Only off: the AI is switched on on the Jetson. */
  aiOff = (personId: string): Promise<void> => this.#change(`${person(personId)}/ai`, { on: false });

  removePerson = (personId: string): Promise<void> => this.#change(`${person(personId)}/remove`);

  removeLaptop = (laptopId: string): Promise<void> =>
    this.#change(`/team/laptops/${encodeURIComponent(laptopId)}/remove`);

  /** One of this person's own laptops, this one too. */
  removeMyLaptop = (laptopId: string): Promise<void> =>
    this.#change(`/me/laptops/${encodeURIComponent(laptopId)}/remove`);

  async #change(path: string, body: object = {}): Promise<void> {
    await this.#request(done, path, body);
  }

  /** A 401 means this laptop's key is bad, so the connection ends too. */
  async #request<T>(check: Check<T>, path: string, body?: object, answerMs = ANSWER_MS): Promise<T> {
    try {
      return await request(this.#url, this.#key, check, path, body, asServerError, answerMs);
    } catch (error) {
      if (error instanceof ServerError && error.status === 401 && this.status !== "bad_key") this.#lost("bad_key");
      throw error;
    }
  }

  // ---- the connection ----

  async #open(): Promise<void> {
    const connection: Connection = { openedAt: Infinity, sent: new Set() };
    const isCurrent = () => this.#connection === connection;
    this.#connection = connection;
    this.#expectWithin(ANSWER_MS);
    // Not with the plugin's own web part: that one loses what comes before its `connect` returns.
    const onMessage = new Channel<unknown>((message) => {
      if (isCurrent()) this.#receive(message);
    });
    const headers = [["Authorization", `Bearer ${this.#key}`]];
    const isSafe = await isWaySafe(this.#url);
    if (!isCurrent()) return;
    if (!isSafe) return this.#lost("no_tailscale");
    try {
      const url = `${this.#url.replace(/^http/, "ws")}/ws`;
      const id = await invoke<number>("plugin:websocket|connect", { url, onMessage, config: { headers } });
      if (!isCurrent()) return closeSocket(id);
      connection.id = id;
      connection.openedAt = Date.now();
      this.#expectWithin(SILENCE_MS);
      const waiting = [...this.#waiting.values()];
      this.#waiting.clear();
      for (const message of waiting) this.send(message);
      this.#setStatus("on");
    } catch (error) {
      if (isCurrent()) this.#lost(/^HTTP error: 401\b/.test(String(error)) ? "bad_key" : "off");
    }
  }

  /** `message` is what the plugin passes on: an object, or a text if the connection broke. */
  #receive(message: unknown): void {
    if (typeof message === "string") return this.#lost("off");
    const { type, data } = message as { type: string; data: unknown };
    if (type === "Close") {
      return this.#lost((data as { code?: number } | null)?.code === 1008 ? "bad_key" : "off");
    }
    if (this.#connection?.id !== undefined) this.#expectWithin(SILENCE_MS); // pings count too
    if (type !== "Text" || typeof data !== "string") return;
    const parsed = parseServerMessage(data);
    if (parsed) return this.#tell(parsed);
    const unread = (parseJson(data) ?? {}) as { type?: unknown; call_id?: unknown };
    console.error(`The server sent a message that this app can't read: ${String(unread.type).slice(0, 40)}`);
    const { call_id } = unread;
    if (unread.type === "tool.call" && uuid(call_id)) {
      const message = "The app can't read this call. Update the app and the server.";
      this.send({ type: "tool.result", call_id, ok: false, error: { kind: "bad_call", message, line: null } });
    }
  }

  /** The connection counts as dead if nothing comes for this long. */
  #expectWithin(ms: number): void {
    clearTimeout(this.#timer);
    this.#timer = setTimeout(() => this.#lost("off"), ms);
  }

  #lost(status: Exclude<Status, "on">): void {
    const openedAt = this.#connection?.openedAt ?? Infinity;
    this.#leave();
    if (Date.now() - openedAt >= WORKED_MS) this.#failedTries = 0;
    if (status !== "bad_key") {
      const wait = WAITS_MS[Math.min(this.#failedTries++, WAITS_MS.length - 1)];
      this.nextTryAt = Date.now() + wait;
      this.#timer = setTimeout(() => {
        this.nextTryAt = null;
        void this.#open();
      }, wait);
    }
    this.#setStatus(status);
  }

  #leave(): void {
    clearTimeout(this.#timer);
    this.nextTryAt = null;
    const id = this.#connection?.id;
    this.#connection = null;
    if (id !== undefined) closeSocket(id);
  }

  #setStatus(status: Status): void {
    this.status = status;
    for (const watcher of [...this.#watchers]) watcher(status);
  }

  #tell(message: ServerMessage): void {
    for (const listener of [...this.#listeners]) listener(message);
  }
}

/** The server may leave out a number it doesn't know. */
const withSku = (part: Part): Part => ({ ...part, sku: part.sku ?? null });

const person = (id: string) => `/team/people/${encodeURIComponent(id)}`;

// ---- requests ----

/** How a request that did not get the answer it wanted is told. */
type Refuse = (status: number, said: string, data: unknown, isPassing?: boolean) => ServerError;
const asServerError: Refuse = (status, said, _, isPassing) => new ServerError(status, said, isPassing);

/**
 * Only over a safe way, with no proxy and no redirect, given up after `answerMs`. `key` goes in the
 * `Authorization` header only; without one, none is sent. Rejects with what `refuse` makes.
 */
async function request<T>(
  url: string,
  key: string | null,
  check: Check<T>,
  path: string,
  body?: object,
  refuse = asServerError,
  answerMs = ANSWER_MS,
): Promise<T> {
  const giveUp = new AbortController();
  const timer = setTimeout(() => giveUp.abort(), answerMs);
  const headers: Record<string, string> = { "Content-Type": "application/json" };
  if (key !== null) headers.Authorization = `Bearer ${key}`;
  let status: number;
  let answer: string;
  try {
    if (!(await isWaySafe(url))) throw refuse(0, NO_TAILSCALE, undefined);
    const response = await fetch(url + path, {
      method: body ? "POST" : "GET",
      headers,
      body: body && JSON.stringify(body),
      signal: giveUp.signal,
      maxRedirections: 0,
      // Any proxy named here switches off the one that the computer may have set, which would
      // get to see the key. This one is for https, which the app does not use.
      proxy: { https: "http://localhost" },
    });
    status = response.status;
    answer = await response.text();
  } catch (error) {
    throw error instanceof ServerError ? error : refuse(0, UNREACHABLE, undefined);
  } finally {
    clearTimeout(timer);
  }
  const data = parseJson(answer);
  if (status !== 200) {
    const said = object<{ error: string }>({ error: text })(data) ? data.error.slice(0, MAX_ERROR) : PROBLEM;
    throw refuse(status, said, data);
  }
  if (!check(data)) {
    // Without its content, which could be anything.
    console.error(`The server's answer to ${body ? "POST" : "GET"} ${path} has another shape.`);
    throw refuse(status, NONSENSE, undefined, true);
  }
  return data;
}

/** Asked each time, because Tailscale can go off at any moment. The key must not leave it. */
async function isWaySafe(url: string): Promise<boolean> {
  try {
    return (await invoke("is_way_safe", { url })) === true;
  } catch {
    return false;
  }
}

/** Without an answer, it is about the way to the server: a laptop that joins may not be on Tailscale yet. */
const asJoinError: Refuse = (status, said, data) => {
  if (status === 0) return new JoinError(0, CANT_REACH_TEAM);
  const { problem, at } = (data ?? {}) as { problem?: unknown; at?: unknown };
  return new JoinError(status, said, text(problem) ? problem : null, text(at) ? at : null);
};

/**
 * Whose code it is and for which position, without using it up. The only request without a key: the
 * code goes in the body only, and a 401 says nothing about this laptop's key. Rejects with a JoinError.
 */
export const checkCode = (url: string, code: string): Promise<{ name: string; position: Position }> =>
  request(url, null, checked, "/join", { code, check: true }, asJoinError);

/**
 * Ties the key whose SHA-256 is `key_hash` to the code's person. `old_key` is this laptop's key from
 * before, if it has one: its laptop entry is removed in the same step. Rejects with a JoinError.
 */
export async function joinTeam(
  url: string,
  body: { code: string; laptop_name: string; key_hash: string; old_key?: string },
): Promise<{ name: string; position: Position; ai: boolean; isOwner: boolean; laptopName: string }> {
  const data = await request(url, null, joined, "/join", body, asJoinError);
  return { name: data.name, position: data.position, ai: data.ai, isOwner: data.is_owner, laptopName: data.laptop_name };
}

const write = (id: number, message: { type: string; data: unknown }) =>
  invoke("plugin:websocket|send", { id, message });

/** Also if it is dead: what is never confirmed makes the system end it. */
function closeSocket(id: number): void {
  write(id, { type: "Close", data: { code: 1000, reason: "" } }).catch(() => {}); // already gone
}

function parseJson(json: string): unknown {
  try {
    return JSON.parse(json);
  } catch {
    return undefined;
  }
}
