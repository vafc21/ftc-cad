/** A server for tests. It takes the place of Tauri's HTTP and WebSocket plugins and of the network. */
import { mockIPC } from "@tauri-apps/api/mocks";
import type { InvokeOptions } from "@tauri-apps/api/core";
import type { Report } from "./lib/engine";
import { type ClientMessage, type JobProposal, type ServerMessage, parseClientMessage } from "./lib/protocol";
import type { Settings } from "./lib/settings";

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

export const MODELS = [
  { cli: "claude", id: "opus", label: "Claude Opus 5.5" },
  { cli: "codex", id: "gpt-6.2-sol", label: "GPT-6.2 Sol" },
];

export const CLAW = "0b7e9c3a-52d1-4f8e-a6b4-7c2d9e1f3a85";
export const ARM = "1c8fad4b-63e2-4a9f-b7c5-8d3eaf204b96";
export const JOB = "4f6b1c52-8a0e-4d2b-9c7a-3e5d1b9f2a60";
export const JOB_2 = "5a7c2d63-9b1f-4e3c-8d8b-4f6e2caf3b71";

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
  models: unknown = MODELS;
  /** Each project's versions, oldest first. */
  projects: { id: string; name: string; versions: string[] }[] = [];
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
  /** The next message from the app can't be written. */
  failsToWrite = false;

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
    if (headers.Authorization !== `Bearer ${this.key}`) throw "HTTP error: 401 Unauthorized";
    this.#sockets.push(socket);
    await this.connecting;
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
    const other = this.intercept(name);
    if (other === "unreachable") throw "error sending request";
    if (other === "silent") return new Promise(() => {});
    if (other && other !== "lost") return other;
    const response =
      request.headers.authorization === `Bearer ${this.key}`
        ? this.#answer(request.method, pathname, request.body ? JSON.parse(request.body) : null)
        : json(401, { error: "This laptop's key is not valid." });
    if (other === "lost") throw "error sending request";
    return response;
  }

  #answer(method: string, path: string, body: any): Response {
    const [, root, id, part] = path.split("/");
    const info = ({ id, name, versions }: (typeof this.projects)[number]) => ({
      id,
      name,
      kind: "subsystem",
      latest: versions.length,
    });
    if (root === "models") return json(200, this.models);
    if (root === "projects" && !id && method === "GET") return json(200, this.projects.map(info));
    let project = this.projects.find((project) => project.id === id);
    if (root === "projects" && !id) {
      if (!body.name.trim()) return json(400, { error: "The project needs a name." });
      project = { id: crypto.randomUUID(), name: body.name.trim(), versions: ["start design"] };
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
    const version = { n: latest, source: project.versions[latest - 1], created_at: "2026-12-17T08:58:27+00:00" };
    return json(200, { ...info(project), version });
  }
}

export const json = (status: number, body: unknown): Response => ({ status, body: JSON.stringify(body) });
