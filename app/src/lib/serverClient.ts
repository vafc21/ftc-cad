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
import { type Check, flag, list, maybe, number, object, oneOf, text, whole } from "./shape";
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

export interface ProjectInfo {
  id: string;
  name: string;
  /** The number of the newest version. */
  latest: number;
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

export const UNREACHABLE = "The server can't be reached.";
export const NO_TAILSCALE = "Turn on Tailscale to reach the server.";
const PROBLEM = "The server had a problem. Try again.";
const NONSENSE = "The server's answer makes no sense to this app.";
const NOT_SENT = "The server can't be reached, so your message was not sent. Try again when it is back.";

/** Between tries to connect; the last one repeats. */
const WAITS_MS = [1, 2, 4, 8, 15].map((seconds) => seconds * 1000);
/** A connection that ends sooner counts as a failed try. */
const WORKED_MS = 10_000;
const ANSWER_MS = 20_000;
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
const info = { id: uuid, name: text, latest: versionNumber };
const projectInfo = object<ProjectInfo>(info);
const project = object<Project>({ ...info, version: object({ n: versionNumber, source: text }) });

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

  projects = (): Promise<ProjectInfo[]> => this.#request(list(projectInfo), "/projects");

  /** With its newest version, or with version `n`. */
  project = (id: string, n?: number): Promise<Project> =>
    this.#request(project, `/projects/${encodeURIComponent(id)}${n === undefined ? "" : `?version=${n}`}`);

  createProject = (name: string): Promise<Project> =>
    this.#request(project, "/projects", { name, kind: "subsystem" });

  /** Returns the number of the new version. The status is 409 if there is a newer one than the base. */
  async keep(projectId: string, version: { base_version: number; source: string; job_id?: string }): Promise<number> {
    const path = `/projects/${encodeURIComponent(projectId)}/versions`;
    return (await this.#request(object({ n: versionNumber }), path, version)).n;
  }

  async #request<T>(check: Check<T>, path: string, body?: object): Promise<T> {
    const giveUp = new AbortController();
    const timer = setTimeout(() => giveUp.abort(), ANSWER_MS);
    let status: number;
    let answer: string;
    try {
      if (!(await this.#isWaySafe())) throw new ServerError(0, NO_TAILSCALE);
      const response = await fetch(this.#url + path, {
        method: body ? "POST" : "GET",
        headers: { Authorization: `Bearer ${this.#key}`, "Content-Type": "application/json" },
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
      throw error instanceof ServerError ? error : new ServerError(0, UNREACHABLE);
    } finally {
      clearTimeout(timer);
    }
    if (status === 401 && this.status !== "bad_key") this.#lost("bad_key");
    const data = parseJson(answer);
    if (status !== 200) {
      const said = object<{ error: string }>({ error: text })(data) ? data.error.slice(0, MAX_ERROR) : PROBLEM;
      throw new ServerError(status, said);
    }
    if (!check(data)) {
      // Without its content, which could be anything.
      console.error(`The server's answer to ${body ? "POST" : "GET"} ${path} has another shape.`);
      throw new ServerError(status, NONSENSE, true);
    }
    return data;
  }

  /** Asked each time, because Tailscale can go off at any moment. The key must not leave it. */
  async #isWaySafe(): Promise<boolean> {
    try {
      return (await invoke("is_way_safe", { url: this.#url })) === true;
    } catch {
      return false;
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
    const isSafe = await this.#isWaySafe();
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
