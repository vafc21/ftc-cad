/** A server for tests. It takes the place of Tauri's HTTP and WebSocket plugins and of the network. */
import { mockIPC } from "@tauri-apps/api/mocks";
import type { InvokeOptions } from "@tauri-apps/api/core";
import type { Report } from "./lib/engine";
import { type ClientMessage, type JobProposal, type ServerMessage, parseClientMessage } from "./lib/protocol";
import type { Part, PartFile } from "./lib/parts";
import type { Settings } from "./lib/settings";
import { type Position, normalizeCode } from "./lib/team";

interface Socket {
  id: number;
  channel: number;
  count: number;
  isOpen: boolean;
}

interface Response {
  status: number;
  body: string;
}

interface Request {
  method: string;
  url: string;
  headers: Record<string, string>;
  body: string;
  maxRedirections?: number;
  proxy?: unknown;
}

const internals = () => (globalThis as any).window.__TAURI_INTERNALS__;

const ranked = (high: [number, number], max: [number, number], about = false) => ({
  medium: null,
  high: { rank: high[0], score: high[1], about },
  max: { rank: max[0], score: max[1], about: false },
});
const NO_RANKS = { medium: null, high: null, max: null };
const SCORES = { name: "BenchCAD", url: "https://benchcad.com/leaderboard", read_on: "2026-12-15" };

/** As the server sends them, with the board's scores of 15 Dec 2026. The server has newer ones since. */
export const MODELS = [
  { cli: "claude", id: "fable", label: "Claude Fable 5.2", ranks: ranked([2, 0.609], [1, 0.835], true) },
  { cli: "claude", id: "opus", label: "Claude Opus 5.5", ranks: ranked([3, 0.297], [3, 0.653]) },
  { cli: "claude", id: "sonnet", label: "Claude Sonnet 5.5", ranks: ranked([4, 0.165], [4, 0.609]) },
  { cli: "claude", id: "haiku", label: "Claude Haiku 5.5", ranks: ranked([5, 0.112], [5, 0.229]) },
  { cli: "codex", id: "gpt-6.3-astra", label: "GPT-6.3 Astra", ranks: NO_RANKS, is_new: true },
  { cli: "codex", id: "gpt-6.2-sol", label: "GPT-6.2 Sol", ranks: ranked([1, 0.64], [2, 0.731]) },
  { cli: "codex", id: "gpt-6.1-terra", label: "GPT-6.1 Terra", ranks: NO_RANKS },
  { cli: "codex", id: "gpt-6-luna", label: "GPT-6 Luna", ranks: NO_RANKS },
].map((model) => ({ is_new: false, ...model, scores_from: SCORES }));

/** What the server says about the plans: read 4 minutes ago, and good for some days more. */
export function plansNow() {
  const in3Days = new Date(Date.now() + 3 * 86_400_000).toISOString();
  const checked = { checked_at: new Date(Date.now() - 240_000).toISOString(), age_s: 240 };
  const week = (model: string | null, used_percent: number) => ({ window: "week", model, used_percent, resets_at: in3Days });
  return [
    { cli: "claude", label: "Claude", ...checked, limits: [week(null, 38), week("fable", 59)] },
    { cli: "codex", label: "GPT", ...checked, limits: [week(null, 12)] },
  ];
}

/** A vendor's part as the stand-in knows it. `offers`: the files it gets from the vendor when the part is fetched. */
export type FakePart = Part & { offers: PartFile[] };
export const CHANNEL: FakePart = {
  key: "gobilda:1120-series-u-channel-11-hole-288mm-length",
  vendor: "gobilda",
  name: "1120 Series U-Channel (11 Hole, 288 mm Length)",
  sku: "1120-0011-0288",
  url: "https://www.gobilda.com/1120-series-u-channel-11-hole-288mm-length/",
  files: [],
  offers: [{ name: "1120-0011-0288.STEP", file: "c1".repeat(32), bytes: 412_000 }],
};
export const CORE_HEX: FakePart = {
  key: "rev:rev-41-1300",
  vendor: "rev",
  name: "Core Hex Motor",
  sku: "REV-41-1300",
  url: "https://www.revrobotics.com/rev-41-1300/",
  files: [],
  offers: [{ name: "REV-41-1300.STEP", file: "c2".repeat(32), bytes: 988_000 }],
};

export const CLAW = "0b7e9c3a-52d1-4f8e-a6b4-7c2d9e1f3a85";
export const ARM = "1c8fad4b-63e2-4a9f-b7c5-8d3eaf204b96";
export const JOB = "4f6b1c52-8a0e-4d2b-9c7a-3e5d1b9f2a60";
export const JOB_2 = "5a7c2d63-9b1f-4e3c-8d8b-4f6e2caf3b71";

export const PERSON = "6f1c2a4e-8b3d-4e5f-9a7b-1c2d3e4f5a6b";
export const LAPTOP = "7a2d3b5f-9c4e-4f6a-8b8c-2d3e4f5a6b7c";
/** The server's sentences. */
export const REMOVED = "This laptop was removed from the team. Ask a mentor for a new code.";
export const WRONG_CODE = "This code isn't right. Check it, or ask a mentor for a new one.";
const NOT_VALID_KEY = "This laptop's key is not valid.";

/** A laptop's key and its hash, as the fake Rust made them. Not SHA-256: only the two fakes need to agree. */
const KEY_HASHES = new Map<string, string>();
const randomHex = () => [...crypto.getRandomValues(new Uint8Array(32))].map((b) => b.toString(16).padStart(2, "0")).join("");

/** The address in full, as check_server gives it. */
function fullAddress(address: string): string {
  if (address === "example.com") throw "Not that one.";
  return address.startsWith("http") ? address : `http://${address}:8787`;
}

export const REPORT: Report = {
  sizes: {},
  total_size: [60, 40, 6],
  parts: [],
  holes: [],
  poses: [],
  connections: 0,
};

/** What the app remembers of this server. */
export const savedSettings = (server: FakeServer): Settings => ({
  url: server.address,
  key: server.key,
  keepsKey: true,
  keyProblem: null,
  name: null,
  lastProject: CLAW,
  model: "opus",
  effort: "high",
});

export const proposalFor = (source: string): JobProposal => ({
  type: "job.proposal",
  job_id: JOB,
  project_id: CLAW,
  base_version: 1,
  source,
  report: REPORT,
});

export class FakeServer {
  address = "http://127.0.0.1:8787";
  key = "right-key";
  isUp = true;
  /** Whether the way to the server goes through Tailscale. */
  hasTailscale: boolean | "unknown" = true;
  models: unknown = MODELS;
  /** `null`: a server that does not know this address. */
  usage: unknown = plansNow();
  /** Each project's versions, oldest first. */
  projects: { id: string; name: string; kind?: "subsystem" | "robot"; versions: string[] }[] = [];
  /** The vendors' parts that it finds, fetched ones newest first. `null`: a server from before the parts library. */
  parts: FakePart[] | null = [CHANNEL, CORE_HEX];
  /** How many parts it says can be searched. */
  partCounts = { gobilda: 2422, rev: 1090 };
  /** Messages from the app, in order. */
  received: ClientMessage[] = [];
  /** Requests from the app, such as "GET /models". */
  requests: string[] = [];
  lastRequest: Request | null = null;
  /** Attempts to open a WebSocket. */
  attempts = 0;
  /** Answers a request in place of the server. "lost" does it and loses the answer. */
  intercept: (request: string) => Response | "lost" | "silent" | "unreachable" | null = () => null;
  /** Holds back the answer to the next attempts to connect. */
  connecting: Promise<void> = Promise.resolve();
  /** Holds back requests before the server reads them. */
  holdBack: Promise<void> = Promise.resolve();
  /** Holds back answers after the server did what was asked. */
  answerLater: () => Promise<void> = () => Promise.resolve();
  /** The next message from the app can't be written. */
  failsToWrite = false;
  /** The key's person, as `GET /me` gives it. The `me` message after each connect has the same. */
  person = {
    person_id: PERSON,
    name: "Vlad",
    position: "mentor" as Position,
    ai: true,
    is_owner: true,
    laptop_id: LAPTOP,
    laptop_name: "Vlad's laptop",
    laptops: [{ id: LAPTOP, name: "Vlad's laptop", seen_at: "2026-12-19T08:58:27+00:00" as string | null }],
    code_until: null as string | null,
  };
  /** As `GET /team` gives it. */
  team: { is_mentor: boolean; people: unknown[] } = {
    is_mentor: true,
    people: [{ id: PERSON, name: "Vlad", position: "mentor", is_owner: true, ai: true, seen_at: null, laptops: [], code: null, ran_out: false }],
  };
  teamChanges: { at: string; text: string }[] = [];
  /** The codes that work, by their normalized form. `usedBy`: the key hash that joined with it. */
  codes: Record<string, { name: string; position: Position; usedBy?: string }> = {};
  /** The bodies of `POST /join`, as they came. */
  joins: any[] = [];
  /** Whether it sends the `me` message right after each connect, as the server does. */
  sendsMe = false;
  /** This laptop was removed from the team, so its key gets the server's sentence for that. */
  isRemoved = false;
  /** Requests, and the commands of `FakeLaptop`, in order. */
  log: string[] = [];

  /** The keys that joined, by their hash. */
  #joined = new Set<string>();

  #sockets: Socket[] = [];
  #nextId = 1;
  #responses = new Map<number, Request | Response>();
  #cancelled = new Map<number, (reason: string) => void>();

  /** Other commands go to `rust`. */
  install(rust: (command: string, args: any) => unknown = () => null): void {
    mockIPC((command, args) => rust(command, args));
    // The mock of Tauri does not pass the options on, and the HTTP plugin uses them.
    const others = internals().invoke;
    internals().invoke = async (command: string, args: any, options?: InvokeOptions) => {
      if (command.startsWith("plugin:http|")) return this.#http(command.split("|")[1], args, options);
      if (command === "check_server") return fullAddress(args.address);
      if (command === "is_way_safe") {
        if (this.hasTailscale === "unknown") throw "the command failed";
        return this.hasTailscale && args.url === this.address;
      }
      if (command === "plugin:websocket|connect") return this.#connect(args);
      if (command === "plugin:websocket|send") return this.#receive(args);
      return others(command, args, options);
    };
  }

  // ---- what tests do ----

  get isConnected(): boolean {
    return this.#sockets.some(({ isOpen }) => isOpen);
  }

  get openSockets(): number {
    return this.#sockets.filter(({ isOpen }) => isOpen).length;
  }

  send(...messages: ServerMessage[]): void {
    for (const message of messages) this.sendRaw({ type: "Text", data: JSON.stringify(message) });
  }

  /** Speaks on the first connection, even if it was closed since. */
  oldestSocket(): (message: unknown) => void {
    const [socket] = this.#sockets;
    return (message) => this.#deliver(socket, message);
  }

  /** As the plugin passes it on. */
  sendRaw(message: unknown): void {
    for (const socket of this.#sockets.filter(({ isOpen }) => isOpen)) this.#deliver(socket, message);
  }

  ping(): void {
    this.sendRaw({ type: "Ping", data: [1, 2, 3, 4] });
  }

  /** The connection ends without a word, and the plugin notices. */
  drop(): void {
    this.sendRaw("IO error: Connection reset by peer (os error 54)");
    for (const socket of this.#sockets) socket.isOpen = false;
  }

  close(code: number): void {
    this.sendRaw({ type: "Close", data: { code, reason: "" } });
    for (const socket of this.#sockets) socket.isOpen = false;
  }

  /** The person's message, as the server sends it after each connect and after each change. */
  sendMe(change: Partial<FakeServer["person"]> = {}): void {
    Object.assign(this.person, change);
    this.send(this.meMessage());
  }

  meMessage(): ServerMessage {
    const { person_id, name, position, ai, is_owner, laptop_name } = this.person;
    return { type: "me", person_id, name, position, ai, is_owner, laptop_name };
  }

  /** Whether the server knows the key of this header, removed or not. */
  #knows(authorization: string | undefined): boolean {
    const key = authorization?.replace(/^Bearer /, "") ?? "";
    return key === this.key || this.#joined.has(KEY_HASHES.get(key) ?? "");
  }

  receivedOf<T extends ClientMessage["type"]>(type: T) {
    return this.received.filter((message): message is Extract<ClientMessage, { type: T }> => message.type === type);
  }

  // ---- WebSocket ----

  #deliver(socket: Socket, message: unknown): void {
    internals().runCallback(socket.channel, { index: socket.count++, message });
  }

  async #connect({ url, onMessage, config }: any): Promise<number> {
    this.attempts++;
    const socket: Socket = { id: this.#nextId++, channel: onMessage.id, count: 0, isOpen: true };
    const headers = Object.fromEntries(config.headers);
    if (!this.isUp || url !== `${this.address.replace("http", "ws")}/ws`) {
      throw "IO error: Connection refused (os error 61)";
    }
    if (!this.#knows(headers.Authorization) || this.isRemoved) throw "HTTP error: 401 Unauthorized";
    this.#sockets.push(socket);
    await this.connecting;
    if (this.sendsMe && socket.isOpen) this.#deliver(socket, { type: "Text", data: JSON.stringify(this.meMessage()) });
    return socket.id;
  }

  async #receive({ id, message }: any): Promise<null> {
    const socket = this.#sockets.find((socket) => socket.id === id);
    if (!socket?.isOpen) throw `connection not found for the given id: ${id}`;
    if (this.failsToWrite) {
      this.failsToWrite = false;
      throw "IO error: Broken pipe (os error 32)";
    }
    if (message.type === "Close") socket.isOpen = false;
    if (message.type !== "Text") return null;
    const parsed = parseClientMessage(message.data);
    if (!parsed) throw new Error(`the server would not understand ${message.data}`);
    this.received.push(parsed);
    return null;
  }

  // ---- HTTP ----

  async #http(command: string, args: any, options?: InvokeOptions): Promise<unknown> {
    const rid = args?.rid;
    if (command === "fetch") {
      const headers = options!.headers as Record<string, string>;
      const config = JSON.parse(decodeURIComponent(headers["client-config"]));
      const id = this.#nextId++;
      const body = new TextDecoder().decode(args);
      this.#responses.set(id, { ...config, headers: Object.fromEntries(config.headers), body });
      return id;
    }
    if (command === "fetch_cancel" || command === "fetch_cancel_body") {
      this.#cancelled.get(rid)?.("Request cancelled");
      return null;
    }
    if (command === "fetch_send") {
      const request = this.#responses.get(rid) as Request;
      const cancelled = new Promise<never>((_, reject) => this.#cancelled.set(rid, reject));
      const response = await Promise.race([this.#respond(request), cancelled]);
      this.#responses.set(rid, response);
      return { status: response.status, statusText: "", url: request.url, headers: [], rid };
    }
    const { body } = this.#responses.get(rid) as Response; // fetch_read_body: the last byte says if it is over
    this.#responses.set(rid, { status: 0, body: "" });
    return body ? [...new TextEncoder().encode(body), 0] : [1];
  }

  async #respond(request: Request): Promise<Response> {
    await this.holdBack;
    this.lastRequest = request;
    const { pathname, search, origin } = new URL(request.url);
    const name = `${request.method} ${pathname}${search}`;
    if (!this.isUp || origin !== this.address) throw "error sending request";
    this.requests.push(name);
    this.log.push(name);
    const other = this.intercept(name);
    if (other === "unreachable") throw "error sending request";
    if (other === "silent") return new Promise(() => {});
    if (other && other !== "lost") return other;
    const body = request.body ? JSON.parse(request.body) : null;
    const { authorization } = request.headers;
    let response: Response;
    if (name === "POST /join") response = this.#join(body);
    else if (!this.#knows(authorization)) response = json(401, { error: NOT_VALID_KEY });
    else if (this.isRemoved) response = json(401, { error: REMOVED });
    else response = this.#answerTeam(request.method, pathname, body) ?? this.#answer(request.method, pathname, body, search);
    if (other === "lost") throw "error sending request";
    await this.answerLater();
    return response;
  }

  /** Without a key, as the server: checks a code, or ties the key of `key_hash` to its person. */
  #join(body: any): Response {
    this.joins.push(body);
    const normalized = typeof body?.code === "string" ? normalizeCode(body.code) : null;
    const code = normalized === null ? undefined : this.codes[normalized];
    if (!code) return json(400, { error: WRONG_CODE, problem: "wrong" });
    if (body.check) return json(200, { name: code.name, position: code.position });
    if (code.usedBy !== undefined && code.usedBy !== body.key_hash) {
      return json(400, { error: "This code was already used.", problem: "used" });
    }
    const laptop_name = body.laptop_name || `${code.name}'s laptop`;
    if (code.usedBy === undefined) {
      code.usedBy = body.key_hash;
      if (body.old_key === this.key) this.key = ""; // its laptop entry from before is removed
      this.#joined.add(body.key_hash);
      this.isRemoved = false;
      const laptop_id = crypto.randomUUID();
      this.person = {
        person_id: crypto.randomUUID(),
        name: code.name,
        position: code.position,
        ai: false,
        is_owner: false,
        laptop_id,
        laptop_name,
        laptops: [{ id: laptop_id, name: laptop_name, seen_at: null }],
        code_until: null,
      };
    }
    return json(200, { name: code.name, position: code.position, ai: false, is_owner: false, laptop_name });
  }

  /** `/me` and `/team`; every change is a POST, and answers `{}` unless it makes a code. */
  #answerTeam(method: string, path: string, body: any): Response | null {
    const [, root, ...rest] = path.split("/");
    if (root !== "me" && root !== "team") return null;
    const newCode = (name: string, position: Position) =>
      json(200, { code: "KD7F-QX3M-PW9T", name, position, expires_at: "2026-12-21T10:42:00+00:00" });
    if (method === "GET") {
      if (root === "me" && rest.length === 0) return json(200, this.person);
      if (root === "team" && rest.length === 0) return json(200, this.team);
      if (root === "team" && rest[0] === "changes") return json(200, this.teamChanges);
      return json(404, { error: "There is nothing at this address." });
    }
    if (root === "team" && rest[0] === "invites") return newCode(body.name, body.position);
    if (root === "me" && rest.join("/") === "code") return newCode(this.person.name, this.person.position);
    if (root === "team" && rest[0] === "people" && rest[2] === "code") return newCode("Sam Lee", "builder");
    if (root === "me" && rest[0] === "laptops" && rest[2] === "remove" && rest[1] === this.person.laptop_id) {
      this.isRemoved = true;
    }
    return json(200, {});
  }

  /** `/parts/search` finds parts with every word; `/parts/fetch` gets the files of one, by its key, number or page. */
  #answerParts(what: string, body: any, search: URLSearchParams): Response {
    const parts = this.parts!;
    const shown = ({ offers: _, ...part }: FakePart): Part => part;
    if (what === "fetch") {
      const part = parts.find(({ key, sku, url }) => (body.key ? key === body.key : [sku, url].includes(body.text)));
      if (!part) return json(404, { error: `No part has the number ${body.text}.` });
      if (part.offers.length === 0) return json(502, { error: "This part's page has no STEP file." });
      const fetched = { ...part, files: part.offers };
      this.parts = [fetched, ...parts.filter((other) => other !== part)];
      return json(200, shown(fetched));
    }
    const words = search.get("q")!.toLowerCase().split(/\s+/).filter(Boolean);
    const vendor = search.get("vendor");
    const found = parts.filter(
      (part) =>
        (!vendor || part.vendor === vendor) &&
        (words.length > 0 ? words.every((word) => `${part.name} ${part.sku}`.toLowerCase().includes(word)) : part.files.length > 0),
    );
    const list = (id: "gobilda" | "rev", label: string) => ({ vendor: id, label, count: this.partCounts[id], read_on: "2026-12-27" });
    return json(200, {
      results: found.slice(0, Number(search.get("limit"))).map(shown),
      total: found.length,
      catalogue: [list("gobilda", "goBILDA"), list("rev", "REV")],
    });
  }

  #answer(method: string, path: string, body: any, search: string): Response {
    const [, root, id, part] = path.split("/");
    const info = ({ id, name, kind = "subsystem", versions }: (typeof this.projects)[number]) => ({
      id,
      name,
      kind,
      latest: versions.length,
    });
    if (root === "models") return json(200, this.models);
    if (root === "usage" && this.usage !== null) return json(200, this.usage);
    if (root === "usage") return json(404, { error: "There is nothing at this address." });
    if (root === "parts" && this.parts) return this.#answerParts(id, body, new URLSearchParams(search));
    if (root === "parts") return json(404, { error: "There is nothing at this address." });
    if (root === "projects" && !id && method === "GET") return json(200, this.projects.map(info));
    let project = this.projects.find((project) => project.id === id);
    if (root === "projects" && !id) {
      if (!body.name.trim()) return json(400, { error: "The project needs a name." });
      const kind = body.kind === "robot" ? "robot" : "subsystem";
      const first = kind === "robot" ? '{"robot": 1, "items": []}' : "start design";
      project = { id: crypto.randomUUID(), name: body.name.trim(), kind, versions: [first] };
      this.projects.push(project);
    }
    if (!project) return json(404, { error: "No such project." });
    const latest = project.versions.length;
    if (part === "versions") {
      if (body.base_version !== latest) {
        return json(409, { error: `The project is already at version ${latest}.`, latest });
      }
      return json(200, { n: project.versions.push(body.source) });
    }
    const n = Number(new URLSearchParams(search).get("version") ?? latest);
    if (!project.versions[n - 1]) return json(404, { error: "No such version." });
    const version = { n, source: project.versions[n - 1], created_at: "2026-12-17T08:58:27+00:00" };
    return json(200, { ...info(project), version });
  }
}

export const json = (status: number, body: unknown): Response => ({ status, body: JSON.stringify(body) });

/**
 * This laptop's own side of joining, as src-tauri/src/settings.rs: it makes the key, keeps it as the
 * pending one until the server's yes, and gives the web side only its hash. The settings are read and
 * saved through `saved`. Every command goes into the server's `log`.
 */
export class FakeLaptop {
  /** The join that the server has not said yes to. */
  pending: { url: string; code: string; key: string } | null = null;
  /** The next command of this name fails with this sentence. */
  refuses: Record<string, string> = {};

  constructor(
    readonly server: FakeServer,
    readonly saved: { get(): Settings; set(settings: Settings): void },
  ) {}

  /** For the commands of joining. Others are thrown back. */
  answer(command: string, args: any): unknown {
    if (!["begin_join", "finish_join", "cancel_join", "forget_key", "save_name"].includes(command)) {
      throw new Error(`unexpected command ${command}`);
    }
    this.server.log.push(command);
    const refusal = this.refuses[command];
    if (refusal !== undefined) {
      delete this.refuses[command];
      throw refusal;
    }
    const settings = this.saved.get();
    const save = (change: Partial<Settings>) => {
      this.saved.set({ ...settings, ...change });
      return { ...this.saved.get() };
    };
    const isPending = (keyHash: string) => this.pending !== null && KEY_HASHES.get(this.pending.key) === keyHash;
    if (command === "begin_join") {
      const url = fullAddress(args.address);
      const code = normalizeCode(args.code) ?? args.code;
      if (this.pending?.url !== url || this.pending.code !== code) {
        const key = randomHex();
        KEY_HASHES.set(key, randomHex());
        this.pending = { url, code, key };
      }
      return { url, keyHash: KEY_HASHES.get(this.pending.key) };
    }
    if (command === "finish_join") {
      if (!isPending(args.keyHash) || this.pending!.url !== fullAddress(args.address)) throw NO_JOIN;
      const { url, key } = this.pending!;
      this.pending = null;
      return save({ url, key });
    }
    if (command === "cancel_join") {
      if (!isPending(args.keyHash)) throw NO_JOIN;
      this.pending = null;
      return null;
    }
    if (command === "forget_key") return save({ key: null });
    const name = String(args.name).trim();
    if (!name) throw "Type your name first.";
    if ([...name].length > 40) throw "Use at most 40 characters for a name.";
    return save({ name });
  }
}

const NO_JOIN = "This computer lost its new key. Ask for a new code.";
