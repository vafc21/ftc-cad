/**
 * Connects the sessions with the server, the engine and the settings. The screen reads the state
 * with `useSyncExternalStore` and calls the methods; it does not wait for anything itself.
 */
import { type Report, runDesign } from "../lib/engine";
import { NOT_STARTED, STILL_IN_BOX, isLimit, shareRefusalOf } from "../lib/failure";
import type { Part, PartAsk, PartSearch, Vendor } from "../lib/parts";
import type { Effort, ErrorMessage, MeMessage, ServerMessage, ToolCall, ToolResult } from "../lib/protocol";
import {
  JoinError,
  type Model,
  NO_TAILSCALE,
  type Project,
  type ProjectInfo,
  type ProjectKind,
  ServerClient,
  ServerError,
  type Status,
  UNREACHABLE,
  checkCode,
  joinTeam,
} from "../lib/serverClient";
import {
  type Settings,
  beginJoin,
  cancelJoin,
  checkServer,
  finishJoin,
  forgetKey,
  loadSettings,
  saveChoices,
  saveName,
} from "../lib/settings";
import {
  type Me,
  type Member,
  NOT_A_CODE,
  type NewCode,
  type Position,
  type Right,
  joinProblem,
  laptopNameFor,
  normalizeCode,
  readAddress,
  showCode,
  whyNot,
} from "../lib/team";
import { type ToolDeps, handleToolCall } from "../lib/toolCalls";
import { type Plan, type Usage, refusalText, shareUsedUp } from "../lib/usage";
import { takePictures } from "../view/pictures";
import { CONFLICT, type SessionEvent, type SessionState, type Sessions, isBusy, isFinal, reduce } from "./session";

export interface WorkspaceState {
  /** The address that was saved. `undefined` until the settings are loaded. */
  url?: string | null;
  hasKey: boolean;
  /** Whether the key is still there after a restart of the app. */
  keepsKey: boolean;
  /** Why a saved key can't be used. */
  keyProblem: string | null;
  /** "none": there is no address or no key yet. "connecting": the first try is not over. */
  connection: "none" | "connecting" | Status;
  /** When the app tries to reach the server next, by this computer's clock. `null`: now, or never. */
  nextTry: number | null;
  models: Model[];
  projects: ProjectInfo[];
  openId: string | null;
  /** The last project is on its way, so it is too early for the example. */
  isOpening: boolean;
  sessions: Sessions;
  model: string | null;
  effort: Effort;
  /** What the server told last about the plans. `null` if it never did. */
  usage: Usage | null;
  /** The user has turned the 3D view once, so it no longer says how. */
  knowsView: boolean;
  /** The name typed at the first start. `null`: it has to be asked for. */
  name: string | null;
  /** The person of this laptop's key, from `GET /me` and every `me` message. `null`: not known yet. */
  me: Me | null;
  /** The Team list, once it was asked for. */
  team: Team | null;
}

export interface Team {
  isMentor: boolean;
  people: Member[];
}

/** Why a code can't be used, or a join did not work. `field`: where the problem is. */
export interface JoinProblem {
  problem: string;
  field?: "address" | "code";
}

/** Who this laptop joined as, by the server's answer: it may give the laptop another name. */
export interface Joined {
  name: string;
  position: Position;
  laptopName: string;
}

/** Whose code it is, or why it can't be used. */
export type CodeCheck = { name: string; position: Position } | JoinProblem;

/** The server's own sentence for a laptop that was removed. Any key it refuses was. */
export const REMOVED_HERE = "This laptop was removed from the team. Ask a mentor for a new code.";
/** This laptop has no key: it has not joined, or it left the team. */
export const NOT_JOINED = "The assistant runs on your team's server. Join with a code to use it.";
/** The server refuses a job in a robot project with the same sentence: a robot's versions are lists, not designs. */
export const ROBOT_NO_AI = "The assistant can't change a robot yet.";
const NO_PARTS_YET = "Parts come from your team's server. Join with a code first.";
const KEEP_AGAIN = "The server didn't answer. Your change is still here: press Keep again.";
const MAYBE_KEPT = "The server may have kept this change already. Try again when it can be reached.";
const MAYBE_MADE = "The project may have been made, so look at the list before you try again.";
const SEND_AGAIN = "The server didn't answer your message. Send it again.";
const APP_PROBLEM = "Something went wrong in the app. Try again.";

/** Two of the server's own sentences, which it sends without saying what they are about. */
const STOP_TOO_LATE = "That job is not running.";
const JOB_RUNS = "This project already has a job running.";

/** For the answer to a message. */
const ANSWER_MS = 30_000;
/** After a reconnect the server first sends all that it has. If a message got there, its job is among it. */
const REPLAY_MS = 10_000;
/** A change can come some time after `done`, so an answer without one is not read at once. */
const READ_MS = 10_000;
const RETRY_MS = 5_000;
/** How long the start waits for the last project before the example is shown. */
const OPENING_MS = 3_000;
/** Answers to tool calls that are kept, in case the server asks again. Pictures have up to 1 MB. */
const MAX_ANSWERS = 8;

/** The server takes some seconds to read the usage again, so it is asked twice more, after these. */
const USAGE_WAITS_MS = [3_000, 10_000];
/** From this age on the server reads it again when it is asked. */
const USAGE_OLD_S = 300;

/** The server's words for a definite no about the code itself, rather than about the laptop or the server. */
const CODE_PROBLEMS = ["wrong", "used", "ran_out", "cancelled", "too_many"];

/**
 * The code as the server writes it ("KD7F-QX3M-PW9T"), whatever was typed or pasted, so the server and
 * Rust only ever get a clean one. `null` if it can't be a code: the app says so, and nothing is sent.
 */
function cleanCode(typed: string): string | null {
  const normalized = normalizeCode(typed);
  return normalized === null ? null : showCode(normalized);
}

const isEffort = (value: string | null): value is Effort => ["medium", "high", "max"].includes(value!);

export const openSession = ({ openId, sessions }: WorkspaceState): SessionState | null =>
  (openId !== null && sessions[openId]) || null;

/** The hint under the box when FTC CAD's share of the picked model's plan is used up, as far as the app knows. */
export function shareHint({ models, model, usage }: WorkspaceState, now = Date.now()): string | null {
  const picked = models.find(({ id }) => id === model);
  return picked ? shareUsedUp(usage, picked, models, now) : null;
}

/**
 * Why this laptop's person may not do it, by their position or AI switch, in the server's words, or
 * `null`. A laptop that is not on the team gets `null`: it is pointed to joining with a code instead,
 * whatever position it had.
 */
export function whyNotHere(state: WorkspaceState, right: Right): string | null {
  return state.hasKey && state.connection !== "bad_key" ? whyNot(state.me, right) : null;
}

/** Why the server can't be asked for parts, in words for the user, or `null`. */
export function whyNoServer({ connection, hasKey }: WorkspaceState): string | null {
  if (connection === "on") return null;
  if (connection === "bad_key") return REMOVED_HERE;
  if (!hasKey) return NO_PARTS_YET;
  return connection === "no_tailscale" ? NO_TAILSCALE : UNREACHABLE;
}

/** Why no robot project can be made now, in words for the user, or `null`. */
export function whyNotStart(state: WorkspaceState): string | null {
  if (state.connection === "bad_key") return REMOVED_HERE;
  if (!state.hasKey) return "Projects are on your team's server. Join your team with a code first.";
  if (state.connection === "no_tailscale") return NO_TAILSCALE;
  return whyNotHere(state, "make_robot") ?? (state.connection === "on" ? null : UNREACHABLE);
}

/** Why no project came of it. `mayBeMade`: nobody knows whether the server made it all the same. */
export interface NotMade {
  problem: string;
  mayBeMade?: true;
}

/** In words for the user. `null` if a message can be sent. */
export function whyNotSend(state: WorkspaceState, now = Date.now()): string | null {
  const session = openSession(state);
  if (state.connection === "bad_key") return REMOVED_HERE;
  if (!state.hasKey) return NOT_JOINED;
  if (state.connection === "no_tailscale") return NO_TAILSCALE;
  if (state.connection !== "on") return UNREACHABLE;
  if (!session || session.version === null) return "Open a project first.";
  if (state.projects.some(({ id, kind }) => id === session.project.id && kind === "robot")) return ROBOT_NO_AI;
  if (isBusy(session)) return "You can send the next message when this one is done.";
  if (Object.values(state.sessions).some(({ isSending }) => isSending)) {
    return "Your message in another project is still on its way.";
  }
  if (session.proposal) return "Keep or undo the change first.";
  if (session.newer) return "Get the latest version first."; // Keep would be refused
  if (state.models.length === 0) return "The list of models has not arrived yet.";
  if (state.model === null) return "Pick a model.";
  return whyNot(state.me, "use_ai") ?? shareHint(state, now);
}

export class Workspace {
  #state: WorkspaceState = {
    hasKey: false,
    keepsKey: true,
    keyProblem: null,
    connection: "none",
    nextTry: null,
    models: [],
    projects: [],
    openId: null,
    isOpening: true,
    sessions: {},
    model: null,
    effort: "high",
    usage: null,
    knowsView: false,
    name: null,
    me: null,
    team: null,
  };
  #listeners = new Set<() => void>();
  #client: ServerClient | null = null;
  /** Not in the state, so that the screen can't show it. */
  #key: string | null = null;
  /** Changes with every start, so that the answer to an older one does not count. */
  #currentStart: object | null = null;
  #lastProject: string | null = null;
  /** Counts what was opened, so that a slow answer does not open an older choice. */
  #opened = 0;
  #tools: ToolDeps;
  #answers = new Map<string, Promise<ToolResult>>();
  /** The finished job on screen that will count as read soon. */
  #reading: string | null = null;
  /** The jobs whose end was told on this connection. */
  #ended = new Set<string>();
  #timers: { answer?: Timer; read?: Timer; retry?: Timer; opening?: Timer; usage?: Timer } = {};
  /** Counts the tries to keep, so that a lookup knows whether one began after it asked. */
  #keepTries = 0;
  /** An older server without usage is not asked again until the next connection. */
  #hasNoUsage = false;
  /** The last job that ended, until the usage was read after it. `cli` is the program that ran it. */
  #lastEnd: { at: number; cli?: string } | null = null;
  /** The join that is on its way. There is one at a time. */
  #joining: Promise<Joined | JoinProblem> | null = null;

  constructor(tools: Pick<ToolDeps, "runDesign" | "takePictures"> = { runDesign, takePictures }) {
    this.#tools = { ...tools, lastRuns: new Map() };
  }

  getState = (): WorkspaceState => this.#state;

  subscribe = (listener: () => void): (() => void) => {
    this.#listeners.add(listener);
    return () => void this.#listeners.delete(listener);
  };

  start(): void {
    const start = {};
    this.#currentStart = start;
    loadSettings().then(
      (settings) => {
        if (this.#currentStart === start) this.#use(settings);
      },
      (error) => {
        console.error(error);
        this.#set({ url: null, isOpening: false });
      },
    );
  }

  stop(): void {
    this.#currentStart = null;
    this.#disconnect();
    clearTimeout(this.#timers.answer);
    this.#set({ connection: "none" });
  }

  // ---- settings ----

  /**
   * The question to ask before joining the server at `address`: another server than this one starts
   * afresh, and what would leave the screen is named. `null`: nothing would, or the address is wrong,
   * which the join itself tells.
   */
  async leavesScreen(address: string): Promise<string | null> {
    let url: string;
    try {
      url = await checkServer(readAddress(address));
    } catch {
      return null;
    }
    const lost = url === this.#state.url ? [] : this.#onScreen();
    return lost.length > 0 ? `This is another server. This leaves the screen: ${lost.join(", ")}.` : null;
  }

  /** What another server does not have. */
  #onScreen(): string[] {
    return Object.values(this.#state.sessions).flatMap(({ project: { name }, proposal, draft, job, isSending }) => [
      ...(proposal ? [`the open change in ${name}`] : []),
      ...(draft.trim() ? [`the typed message in ${name}`] : []),
      ...(!isSending && job && !isFinal(job.state) ? [`the running job in ${name}`] : []),
    ]);
  }

  /** After a join or a forgotten key. On the same server, an open change stays. */
  #switchTo(settings: Settings): void {
    if (settings.url !== this.#state.url) {
      this.#opened++;
      this.#set({ sessions: {}, openId: null, models: [], projects: [], usage: null });
    } else {
      this.#dispatch({ type: "disconnected" });
      if (settings.key !== this.#key) {
        this.#dispatch({ type: "unanswered", notice: SEND_AGAIN });
        this.#dispatch({ type: "newKey" });
      }
    }
    this.#use(settings);
  }

  // ---- the name, and joining with a code ----

  /** Returns what is wrong. */
  async saveName(name: string): Promise<string | null> {
    try {
      const settings = await saveName(name);
      this.#set({ name: settings.name });
      return null;
    } catch (error) {
      return typeof error === "string" ? error : APP_PROBLEM;
    }
  }

  /** Whose code it is, without using it up. */
  async checkCode(address: string, typed: string): Promise<CodeCheck> {
    const code = cleanCode(typed);
    if (code === null) return { problem: NOT_A_CODE, field: "code" };
    let url: string;
    try {
      url = await checkServer(readAddress(address));
    } catch (error) {
      return { problem: typeof error === "string" ? error : APP_PROBLEM, field: "address" };
    }
    try {
      return await checkCode(url, code);
    } catch (error) {
      return error instanceof JoinError ? joinProblemOf(error) : { problem: APP_PROBLEM };
    }
  }

  /**
   * Joins with a code: this laptop makes its key in Rust, the server ties its SHA-256 to the code's
   * person, and the key becomes this laptop's. A second press while a join is on its way does nothing.
   */
  join(address: string, code: string, laptopName?: string): Promise<Joined | JoinProblem> {
    this.#joining ??= this.#join(address, code, laptopName?.trim()).finally(() => (this.#joining = null));
    return this.#joining;
  }

  /**
   * `chosenName`: the laptop's name as the user changed it before joining. Without it, the name this
   * laptop has on the same server, or else one made from the user's name: a name from another server
   * never goes to a new one.
   */
  async #join(address: string, typed: string, chosenName?: string): Promise<Joined | JoinProblem> {
    const code = cleanCode(typed);
    if (code === null) return { problem: NOT_A_CODE, field: "code" };
    let url: string;
    try {
      url = await checkServer(readAddress(address));
    } catch (error) {
      return { problem: typeof error === "string" ? error : APP_PROBLEM, field: "address" };
    }
    let keyHash: string;
    try {
      ({ keyHash } = await beginJoin(url, code));
    } catch (error) {
      return { problem: typeof error === "string" ? error : APP_PROBLEM };
    }
    // This laptop's key and name from before belong to this server only, never to another one.
    const { me, name } = this.#state;
    const isSameServer = url === this.#state.url;
    const oldKey = isSameServer ? this.#key : null;
    const laptopName =
      chosenName || ((isSameServer ? me?.laptopName : undefined) ?? (name === null ? "" : laptopNameFor(name)));
    let joined: Joined;
    try {
      const body = { code, laptop_name: laptopName, key_hash: keyHash, ...(oldKey === null ? {} : { old_key: oldKey }) };
      const { name: person, position, laptopName: named } = await joinTeam(url, body);
      joined = { name: person, position, laptopName: named };
    } catch (error) {
      if (!(error instanceof JoinError)) return { problem: APP_PROBLEM };
      // A definite no: that key will never be used. Without an answer, after a wait, or from an address
      // that can't join, the same code may still work, and then it has to send the same key.
      if (error.status === 400 && error.problem !== null) await cancelJoin(keyHash).catch(() => {});
      return joinProblemOf(error);
    }
    let settings: Settings;
    try {
      settings = await finishJoin(url, keyHash);
    } catch (error) {
      return { problem: typeof error === "string" ? error : APP_PROBLEM }; // the pending key stays for another try
    }
    this.#switchTo(settings);
    return joined;
  }

  // ---- the team; a returned text is the server's sentence ----

  /** Keeps the last list if it can't be asked. */
  async refreshTeam(): Promise<void> {
    const client = this.#client;
    const team = await this.#ask((asked) => asked.team()).catch(() => null);
    if (team && this.#client === client) this.#set({ team });
  }

  /** The team's changes, newest first. Rejects with a ServerError that says why. */
  changes(): Promise<{ at: string; text: string }[]> {
    return this.#ask((client) => client.changes());
  }

  invite(name: string, position: Position): Promise<NewCode | string> {
    return this.#made((client) => client.invite(name, position));
  }

  /** For another laptop of this person. */
  newCode(personId: string): Promise<NewCode | string> {
    return this.#made((client) => client.newCode(personId));
  }

  /** For another laptop of this laptop's own person. */
  myCode(): Promise<NewCode | string> {
    return this.#made((client) => client.myCode());
  }

  cancelCode(personId: string): Promise<string | null> {
    return this.#change((client) => client.cancelCode(personId));
  }

  cancelMyCode(): Promise<string | null> {
    return this.#change((client) => client.cancelMyCode());
  }

  setPosition(personId: string, position: Position): Promise<string | null> {
    return this.#change((client) => client.setPosition(personId, position));
  }

  rename(personId: string, name: string): Promise<string | null> {
    return this.#change((client) => client.rename(personId, name));
  }

  aiOff(personId: string): Promise<string | null> {
    return this.#change((client) => client.aiOff(personId));
  }

  removePerson(personId: string): Promise<string | null> {
    return this.#change((client) => client.removePerson(personId));
  }

  removeLaptop(laptopId: string): Promise<string | null> {
    return this.#change((client) => client.removeLaptop(laptopId));
  }

  /** Another laptop of this laptop's own person. Their list of laptops is read again afterwards. */
  async removeMyLaptop(laptopId: string): Promise<string | null> {
    const problem = await this.#change((client) => client.removeMyLaptop(laptopId));
    if (problem === null) await this.#refreshMe();
    return problem;
  }

  /** After the server's yes, this laptop forgets its key. The name and the address stay. */
  async removeThisLaptop(): Promise<string | null> {
    try {
      const laptopId = this.#state.me?.laptopId ?? (await this.#ask((client) => client.me())).laptopId!;
      await this.#ask((client) => client.removeMyLaptop(laptopId));
    } catch (error) {
      return sentenceOf(error);
    }
    let settings: Settings;
    try {
      settings = await forgetKey();
    } catch (error) {
      return typeof error === "string" ? error : APP_PROBLEM;
    }
    this.#switchTo(settings);
    return null;
  }

  async #made(ask: (client: ServerClient) => Promise<NewCode>): Promise<NewCode | string> {
    try {
      const code = await this.#ask(ask);
      if (this.#state.team) void this.refreshTeam();
      return code;
    } catch (error) {
      this.#refreshAfterRefusal();
      return sentenceOf(error);
    }
  }

  async #change(ask: (client: ServerClient) => Promise<void>): Promise<string | null> {
    try {
      await this.#ask(ask);
    } catch (error) {
      this.#refreshAfterRefusal();
      return sentenceOf(error);
    }
    if (this.#state.team) void this.refreshTeam();
    return null;
  }

  /**
   * A refusal often means the list on screen was out of date: someone was removed or renamed, or a
   * position changed elsewhere. So the list is read again, as after a change. Not once this laptop
   * was removed: its key is no good any more.
   */
  #refreshAfterRefusal(): void {
    if (this.#state.team && this.#state.connection !== "bad_key") void this.refreshTeam();
  }

  /**
   * Rejects with a ServerError. A key that the server refuses was removed from the team, and a team
   * change at the moment of the removal is refused with the same sentence: either way the laptop
   * stops, as for a closed connection.
   */
  async #ask<T>(ask: (client: ServerClient) => Promise<T>): Promise<T> {
    const client = this.#client;
    if (!client) throw new ServerError(0, UNREACHABLE);
    try {
      return await ask(client);
    } catch (error) {
      const { status, message } = error as ServerError;
      if (status !== 401 && !(status === 403 && message === REMOVED_HERE)) throw error;
      if (this.#client === client && this.#state.connection !== "bad_key") {
        client.close();
        this.#connectionIs("bad_key");
      }
      throw new ServerError(status, REMOVED_HERE);
    }
  }

  /** Who this laptop's person is now. A new position or AI switch can change the Team list too. */
  #setMe(me: Me): void {
    const before = this.#state.me;
    this.#set({ me });
    const isChanged = before !== null && (before.position !== me.position || before.ai !== me.ai);
    if (isChanged && this.#state.team) void this.refreshTeam();
  }

  async #refreshMe(): Promise<void> {
    const client = this.#client;
    const me = await client?.me().catch(() => null);
    if (me && this.#client === client) this.#setMe(me);
  }

  /** It says nothing of the laptops, so those stay from `GET /me` while it is the same person. */
  #hearMe({ person_id, name, position, ai, is_owner, laptop_name }: MeMessage): void {
    const before = this.#state.me;
    const known = before?.personId === person_id ? before : {};
    this.#setMe({ ...known, personId: person_id, name, position, ai, isOwner: is_owner, laptopName: laptop_name });
  }

  choose(choice: { model?: string | null; effort?: Effort }): void {
    this.#set(choice);
    this.#saveChoices();
  }

  #use({ url, key, keepsKey, keyProblem, name, lastProject, model, effort, knowsView = false }: Settings): void {
    // Another server or key may belong to another person.
    const person = url === this.#state.url && key === this.#key ? {} : { me: null, team: null };
    this.#disconnect();
    this.#key = key;
    this.#lastProject = lastProject;
    const effortNow = isEffort(effort) ? effort : "high";
    this.#set({ url, hasKey: key !== null, keepsKey, keyProblem, name: name ?? null, model, effort: effortNow, knowsView, ...person });
    if (url === null || key === null) return this.#set({ connection: "none", isOpening: false });
    const client = new ServerClient({ url, key });
    this.#client = client;
    client.on((message) => this.#receive(client, message));
    client.onStatus((status) => {
      if (this.#client === client) this.#connectionIs(status); // an older one may still get an answer
    });
    this.#set({ connection: "connecting", isOpening: lastProject !== null && this.#state.openId === null });
    this.#timers.opening = setTimeout(() => this.#set({ isOpening: false }), OPENING_MS);
    client.connect();
  }

  /** The user turned the 3D view. */
  viewTurned = (): void => {
    if (this.#state.knowsView) return;
    this.#set({ knowsView: true });
    this.#saveChoices();
  };

  #saveChoices(): void {
    const { model, effort, knowsView } = this.#state;
    saveChoices({ lastProject: this.#lastProject, model, effort, knowsView }).catch(console.error);
  }

  // ---- connection ----

  /** Rather than wait for the next try. */
  tryNow(): void {
    this.#client?.tryNow();
    this.#set({ nextTry: null });
  }

  /** A message that is on its way is still given up on after its time. */
  #disconnect(): void {
    this.#client?.close();
    this.#client = null;
    const { answer, ...others } = this.#timers;
    for (const timer of Object.values(others)) clearTimeout(timer);
    this.#reading = null;
    this.#ended.clear();
  }

  #connectionIs(status: Status): void {
    this.#set({ connection: status, nextTry: this.#client?.nextTryAt ?? null });
    clearTimeout(this.#timers.retry);
    clearTimeout(this.#timers.usage);
    if (status === "on") {
      this.#giveUpOnMessageAfter(REPLAY_MS);
      void this.#refresh();
      void this.#refreshMe();
      this.#hasNoUsage = false; // it may have been updated
      void this.refreshUsage();
      return;
    }
    this.#set({ isOpening: false });
    clearTimeout(this.#timers.read);
    this.#reading = null;
    this.#ended.clear();
    this.#dispatch({ type: "disconnected" });
    if (status === "bad_key") this.#dispatch({ type: "unanswered", notice: REMOVED_HERE });
  }

  /** Asks for all that may have changed while there was no connection. */
  async #refresh(): Promise<void> {
    const client = this.#client!;
    try {
      const [models, projects] = await Promise.all([client.models(), client.projects()]);
      if (this.#client !== client) return;
      const { model, openId } = this.#state;
      this.#set({ models, projects, model: models.some(({ id }) => id === model) ? model : null });
      if (openId !== null) await this.#lookUp(openId, "lookedUp");
      else if (this.#lastProject !== null) await this.#openLast(this.#lastProject);
      this.#set({ isOpening: false });
    } catch (error) {
      if (this.#client !== client) return;
      this.#set({ isOpening: false });
      const { openId, sessions } = this.#state;
      if (openId !== null && sessions[openId]) this.#dispatch({ type: "unchecked", projectId: openId });
      this.#refreshLater(error as ServerError);
    }
  }

  /** Unless it would fail again. Without a connection, the next one does it. */
  #refreshLater({ isPassing }: ServerError): void {
    clearTimeout(this.#timers.retry);
    if (this.#client?.status !== "on" || !isPassing) return;
    this.#timers.retry = setTimeout(() => void this.#refresh(), RETRY_MS);
  }

  /**
   * The server answers at once with what it read last, and reads again if that is old. If it can't be
   * asked, the last numbers stay and show their age.
   */
  refreshUsage(): Promise<void> {
    return this.#askUsage(USAGE_WAITS_MS);
  }

  /** Asks again after each of these times, as long as the answer is old. */
  async #askUsage(waits: number[]): Promise<void> {
    clearTimeout(this.#timers.usage);
    const client = this.#client;
    if (!client || this.#hasNoUsage) return;
    let plans: Plan[] | null = null;
    try {
      plans = await client.usage();
    } catch (error) {
      if ((error as ServerError).status === 404) {
        if (this.#client === client) this.#hasNoUsage = true;
        return;
      }
    }
    if (this.#client !== client) return;
    if (plans) {
      this.#set({ usage: { plans, receivedAt: Date.now() } });
      if (this.#isNew(plans)) return;
    }
    const [wait, ...others] = waits;
    if (wait === undefined || client.status !== "on") return;
    clearTimeout(this.#timers.usage);
    this.#timers.usage = setTimeout(() => void this.#askUsage(others), wait);
  }

  /** Whether another answer, a few seconds later, would not tell more. */
  #isNew(plans: Plan[]): boolean {
    const ended = this.#lastEnd;
    if (ended) {
      const ofJob = plans.filter(({ cli }) => cli === (ended.cli ?? cli));
      const isLater = ({ age_s }: Plan) => age_s !== null && age_s * 1000 <= Date.now() - ended.at;
      if (!ofJob.every(isLater)) return false;
      this.#lastEnd = null;
    }
    return plans.every(({ age_s }) => age_s !== null && age_s <= USAGE_OLD_S);
  }

  async #openLast(id: string): Promise<void> {
    const client = this.#client;
    try {
      await this.#lookUp(id, "opened");
    } catch (error) {
      if ((error as ServerError).status !== 404) throw error;
      if (this.#client === client) this.#lastProject = null;
      return;
    }
    if (this.#client === client && this.#state.openId === null) this.#show(id);
  }

  // ---- projects; a returned text says what is wrong ----

  async open(id: string): Promise<string | null> {
    const opened = ++this.#opened;
    const { openId, sessions, connection } = this.#state;
    const known = (sessions[id]?.version ?? null) !== null ? sessions[id] : null;
    const stays = known && (id === openId || known.proposal || isBusy(known) || connection !== "on");
    const failed = (error: ServerError) => {
      if (this.#state.sessions[id]) this.#dispatch({ type: "unchecked", projectId: id });
      if (this.#opened === opened) this.#refreshLater(error);
    };
    if (stays) {
      this.#show(id);
      this.#lookUp(id, "lookedUp").catch(failed); // nobody has to wait for it
      return null;
    }
    try {
      await this.#lookUp(id, "opened");
    } catch (error) {
      if (!known) return (error as Error).message;
      failed(error as ServerError);
    }
    if (this.#opened === opened) this.#show(id);
    return null;
  }

  async create(name: string): Promise<string | null> {
    const made = await this.#make(name, "subsystem");
    return "problem" in made ? made.problem : null;
  }

  /**
   * Makes a robot project, whose first version is an empty robot list. `onMade` hears its id before the screen can
   * show it. `opens`, asked then: whether it opens; else it is only in the list.
   */
  createRobot(name: string, onMade?: (id: string) => void, opens = () => true): Promise<{ id: string } | NotMade> {
    return this.#make(name, "robot", onMade, opens);
  }

  async #make(name: string, kind: ProjectKind, onMade?: (id: string) => void, opens = () => true): Promise<{ id: string } | NotMade> {
    const opened = opens() ? ++this.#opened : this.#opened;
    const client = this.#client;
    if (!client) return { problem: UNREACHABLE };
    let project: Project;
    try {
      project = await client.createProject(name, kind);
    } catch (error) {
      const { status, message, isPassing } = error as ServerError;
      void this.refreshProjects();
      if (!isPassing || message === NO_TAILSCALE) return { problem: message }; // the server said no, or got nothing
      return { problem: status >= 500 ? message : `${message} ${MAYBE_MADE}`, mayBeMade: true };
    }
    onMade?.(project.id);
    if (this.#client !== client) return { id: project.id };
    this.#set({ projects: [...this.#state.projects.filter(({ id }) => id !== project.id), project] });
    this.#dispatch({ type: "opened", project, version: project.version });
    if (this.#opened === opened && opens()) this.#show(project.id);
    return { id: project.id };
  }

  /** A project's newest version, or version `n`, without opening it. Rejects with a ServerError. */
  projectVersion = (id: string, n?: number): Promise<Project> =>
    this.#client ? this.#client.project(id, n) : Promise.reject(new ServerError(0, UNREACHABLE));

  /** goBILDA's and REV's parts, for the parts library (parts.ts). They reject with a ServerError. */
  searchParts = (typed: string, vendor: Vendor | null): Promise<PartSearch> =>
    this.#client ? this.#client.searchParts(typed, vendor) : Promise.reject(new ServerError(0, UNREACHABLE));

  fetchPart = (ask: PartAsk): Promise<Part> =>
    this.#client ? this.#client.fetchPart(ask) : Promise.reject(new ServerError(0, UNREACHABLE));

  /**
   * Keeps a robot's list directly: a robot has no assistant's change. A 409 means another laptop kept a
   * newer version, which is then offered.
   */
  keepRobot = async (
    projectId: string,
    base: number,
    source: string,
  ): Promise<{ n: number } | { problem: string; isConflict: boolean }> => {
    const client = this.#client;
    let n: number;
    try {
      if (!client) throw new ServerError(0, UNREACHABLE);
      n = await client.keep(projectId, { base_version: base, source });
    } catch (error) {
      const { status, message } = error as ServerError;
      if (status !== 409) return { problem: message, isConflict: false };
      await this.#lookUp(projectId, "lookedUp").catch(() => {}); // the offer can come with the next lookup too
      return { problem: CONFLICT, isConflict: true };
    }
    if (this.#client === client) {
      const projects = this.#state.projects.map((info) => (info.id === projectId ? { ...info, latest: Math.max(info.latest, n) } : info));
      this.#set({ projects });
      const session = this.#state.sessions[projectId];
      if (session) this.#dispatch({ type: "opened", project: session.project, version: { n, source } });
    }
    return { n };
  };

  async refreshProjects(): Promise<void> {
    const client = this.#client;
    const projects = await client?.projects().catch(() => null);
    if (projects && this.#client === client) this.#set({ projects });
  }

  /**
   * Asks for the newest version, see `SessionEvent`. Rejects with a ServerError, also if the answer
   * belongs to a connection that was replaced: then it says nothing.
   */
  async #lookUp(id: string, type: "opened" | "lookedUp"): Promise<number> {
    const client = this.#client;
    const ask = async (n?: number) => {
      const project = await client?.project(id, n);
      if (!project || this.#client !== client) throw new ServerError(0, UNREACHABLE);
      return project;
    };
    // Only an answer to a question asked after the lost Keep can tell whether it was kept.
    const before = this.#state.sessions[id]?.proposal;
    const tries = this.#keepTries;
    const project = await ask();
    const newest = project.version;
    const { job, proposal } = this.#state.sessions[id] ?? {};
    if (job && proposal?.isUnsure && proposal === before && tries === this.#keepTries) {
      // If it was kept, then as the version after its base, and others may have come after it.
      const n = (proposal.keptOn ?? proposal.baseVersion) + 1;
      const next = newest.n > n ? (await ask(n)).version : newest;
      const isOurs = next.n === n && next.source === proposal.source;
      const about = { projectId: id, jobId: job.id };
      this.#dispatch(isOurs ? { type: "kept", ...about, n } : { type: "surelyNotKept", ...about });
    }
    this.#dispatch({ type, project, version: newest });
    return newest.n;
  }

  #show(id: string): void {
    const { openId } = this.#state;
    if (openId !== null && openId !== id) this.#dispatch({ type: "left", projectId: openId });
    this.#set({ openId: id });
    this.#watchReading();
    if (this.#lastProject === id) return;
    this.#lastProject = id;
    this.#saveChoices();
  }

  /** The engine ran this design for the screen. */
  measured = (projectId: string, source: string, report: Report): void => {
    if (this.#state.sessions[projectId]) this.#dispatch({ type: "measured", projectId, source, report });
  };

  // ---- what the user does with the open project ----

  type(text: string): void {
    const session = openSession(this.#state);
    if (session && !session.isSending) this.#dispatch({ type: "typed", projectId: session.project.id, text });
  }

  send(): void {
    const session = openSession(this.#state);
    const { model, effort } = this.#state;
    if (!session?.draft.trim() || whyNotSend(this.#state) !== null) return;
    const { project, version, draft: message } = session;
    this.#dispatch({ type: "sent", projectId: project.id, model: model!, effort });
    this.#giveUpOnMessageAfter(ANSWER_MS);
    const start = { project_id: project.id, base_version: version!, message, model: model!, effort };
    this.#client!.send({ type: "job.start", ...start });
  }

  /** Opens the newer version that is offered. */
  getLatest(): void {
    const session = openSession(this.#state);
    if (session && !session.proposal && !isBusy(session)) this.#dispatch({ type: "gotLatest", projectId: session.project.id });
  }

  stopJob(): void {
    const session = openSession(this.#state);
    const job = session?.job;
    if (!job || isFinal(job.state) || job.isStopping || this.#state.connection !== "on") return;
    this.#dispatch({ type: "stopping", projectId: session.project.id });
    this.#client!.send({ type: "job.stop", job_id: job.id });
  }

  keep(): Promise<void> {
    const proposal = openSession(this.#state)?.proposal;
    return proposal && !proposal.conflict ? this.#keep(proposal.baseVersion) : Promise.resolve();
  }

  /** After a conflict: on top of the other laptop's version, which stays saved. */
  keepMine(): Promise<void> {
    const conflict = openSession(this.#state)?.proposal?.conflict;
    return conflict ? this.#keep(conflict.n) : Promise.resolve();
  }

  async #keep(on: number): Promise<void> {
    const session = openSession(this.#state);
    if (!session?.proposal || !session.job || session.proposal.isKeeping || !isFinal(session.job.state)) return;
    const { proposal, job } = session;
    const projectId = session.project.id;
    const about = { projectId, jobId: job.id };
    const failed = (notice: string, isUnsure?: boolean) =>
      this.#dispatch({ type: "notKept", ...about, notice, isUnsure });
    this.#keepTries++;
    this.#dispatch({ type: "keeping", ...about, on });
    try {
      if (!this.#client) throw new ServerError(0, UNREACHABLE);
      const { source, isOfOldKey, isBroughtBack } = proposal;
      const version = { base_version: on, source, job_id: isOfOldKey || isBroughtBack ? undefined : job.id };
      this.#dispatch({ type: "kept", ...about, n: await this.#client.keep(projectId, version) });
    } catch (error) {
      const { status, message } = error as ServerError;
      if (status === 0) return failed(KEEP_AGAIN, true);
      if (status !== 409) return failed(message);
      // Either another laptop was faster, or an earlier Keep had worked and only its answer got lost.
      // Then the change is settled by the lookup, and `conflict` does nothing.
      await this.#lookUp(projectId, "lookedUp").then(
        (n) => this.#dispatch({ type: "conflict", ...about, n }),
        () => failed(KEEP_AGAIN, true),
      );
    }
  }

  undo(): Promise<void> {
    return this.#throwAway(false);
  }

  /** After a conflict: the other laptop's version instead of this change. */
  useTheirs(): Promise<void> {
    return openSession(this.#state)?.proposal?.conflict ? this.#throwAway(true) : Promise.resolve();
  }

  /** After a conflict: their version, with the message of this change in the box to send again. */
  async askAgain(): Promise<void> {
    const session = openSession(this.#state);
    if (!session?.proposal?.conflict) return;
    const message = session.job?.message;
    await this.#throwAway(true);
    const now = openSession(this.#state); // the user may have opened another project meanwhile
    if (message !== undefined && now?.project.id === session.project.id && !now.proposal) this.type(message);
  }

  /** `andLatest`: and opens the newer version that is offered. */
  async #throwAway(andLatest: boolean): Promise<void> {
    const session = openSession(this.#state);
    if (!session?.proposal || !session.job || session.proposal.isKeeping || !isFinal(session.job.state)) return;
    const projectId = session.project.id;
    const about = { projectId, jobId: session.job.id };
    if (session.proposal.isUnsure) {
      this.#dispatch({ type: "keeping", ...about, on: session.proposal.keptOn ?? session.proposal.baseVersion });
      try {
        await this.#lookUp(projectId, "lookedUp");
      } catch {
        return this.#dispatch({ type: "notKept", ...about, notice: MAYBE_KEPT, isUnsure: true });
      }
      const { job, proposal } = this.#state.sessions[projectId] ?? {};
      if (!proposal || job?.id !== about.jobId) return; // it was kept, and a kept version stays
    }
    const wasForgotten = session.proposal.isBroughtBack;
    this.#dispatch({ type: "undone", ...about, andLatest });
    if (!wasForgotten) this.#client?.send({ type: "job.dismiss", job_id: about.jobId });
  }

  /** The change that was undone last, as it was before. */
  bringBack(): void {
    const session = openSession(this.#state);
    if (session?.undone) this.#dispatch({ type: "broughtBack", projectId: session.project.id, jobId: session.undone.jobId });
  }

  // ---- messages from the server ----

  #receive(client: ServerClient, message: ServerMessage): void {
    if (message.type === "tool.call") return this.#answer(client, message);
    if (message.type === "error") return this.#hearError(message);
    if (message.type === "me") return this.#hearMe(message);
    const before = message.type === "job.state" ? this.#state.sessions[message.project_id]?.job : undefined;
    this.#dispatch({ type: "message", message, at: Date.now() });
    if (message.type === "job.state" && message.state === "failed" && message.reason && isLimit(message.reason)) {
      // The screen has a sentence of the app's own for it.
      if (before?.id === message.job_id && before.state !== "failed") console.info(`The AI program said: ${message.reason}`);
    }
    if (message.type === "job.state" && isFinal(message.state)) {
      this.#ended.add(message.job_id);
      if (before?.id === message.job_id && !isFinal(before.state)) {
        const cli = this.#state.models.find(({ id }) => id === before.model)?.cli;
        this.#lastEnd = { at: Date.now(), cli };
        void this.refreshUsage();
      }
      const { job, earlier } = this.#state.sessions[message.project_id];
      const isSettled = [...earlier, job].some((known) => known?.id === message.job_id && known.settled);
      // The server still has it, so it did not hear of that.
      if (isSettled) client.send({ type: "job.dismiss", job_id: message.job_id });
    }
    this.#watchReading();
  }

  /** It does not say what it is about. Only one message is on its way at a time, see `whyNotSend`. */
  #hearError({ message: said, refusal }: ErrorMessage): void {
    const sessions = Object.values(this.#state.sessions);
    // The end of that job comes as usual, or has come.
    if (said === STOP_TOO_LATE) return this.#dispatch({ type: "stopRefused" });
    const isAnswer = sessions.some(({ isSending }) => isSending);
    if (said === JOB_RUNS && (isAnswer || sessions.some(({ doubtful }) => doubtful))) {
      return this.#dispatch({ type: "refusedForJob", notice: said });
    }
    const share = shareRefusalOf(said, refusal);
    if (isAnswer && share) {
      // The box can't be changed while the message is on its way, so it still holds it.
      const words = refusal ? refusalText(refusal, this.#state.models, Date.now()) : said.trim();
      const notice = `${NOT_STARTED} ${words} ${STILL_IN_BOX}`;
      this.#dispatch({ type: "refused", notice, canRetry: share === "unknown", refusal: refusal ?? undefined });
      void this.refreshUsage(); // the server's numbers were newer than the app's
      return;
    }
    if (isAnswer) return this.#dispatch({ type: "refused", notice: said });
    console.error("The server said:", said);
  }

  /** The same call can come again after a reconnect, also while it still runs. */
  #answer(client: ServerClient, call: ToolCall): void {
    let answer = this.#answers.get(call.call_id);
    if (!answer) {
      answer = handleToolCall(call, this.#tools);
      this.#answers.set(call.call_id, answer);
      if (this.#answers.size > MAX_ANSWERS) this.#answers.delete(this.#answers.keys().next().value!);
    }
    void answer.then((result) => {
      client.send(result);
      const { call_id: callId, project_id: projectId, job_id: jobId, tool } = call;
      const pictures = result.ok && "pictures" in result ? result.pictures.length : 0;
      const step = { callId, tool, isOk: result.ok, pictures };
      this.#dispatch({ type: "stepped", projectId, jobId, step });
    });
  }

  #giveUpOnMessageAfter(ms: number): void {
    clearTimeout(this.#timers.answer);
    this.#timers.answer = setTimeout(() => this.#dispatch({ type: "unanswered", notice: SEND_AGAIN }), ms);
  }

  /** The end of a job without a change counts as read once it was on screen. Then the server forgets it. */
  #watchReading(): void {
    const session = openSession(this.#state);
    const job = session?.job;
    // If the connection was away since, the change may be missing until the server has told all of it
    // again. Servers before 7f3ded1 also sent it after `done` then.
    const mayLackChange = job?.state === "done" && !this.#ended.has(job.id);
    const isUnread = job && isFinal(job.state) && !job.settled && !session.proposal && !mayLackChange;
    if (isUnread && this.#reading === job.id) return;
    clearTimeout(this.#timers.read);
    this.#reading = isUnread ? job.id : null;
    if (!isUnread) return;
    const client = this.#client;
    const read = () => {
      this.#reading = null;
      this.#dispatch({ type: "read", projectId: session.project.id });
      client?.send({ type: "job.dismiss", job_id: job.id });
    };
    if (job.state === "done") this.#timers.read = setTimeout(read, READ_MS);
    else read();
  }

  // ---- state ----

  #dispatch(event: SessionEvent): void {
    this.#set({ sessions: reduce(this.#state.sessions, event) });
  }

  #set(change: Partial<WorkspaceState>): void {
    this.#state = { ...this.#state, ...change };
    for (const listener of [...this.#listeners]) listener();
  }
}

type Timer = ReturnType<typeof setTimeout>;

const sentenceOf = (error: unknown): string => (error instanceof ServerError ? error.message : APP_PROBLEM);

/**
 * Under the field it is about. No answer, or an address that may not join, is about the address and
 * never a wrong code.
 */
function joinProblemOf(error: JoinError): JoinProblem {
  const problem = joinProblem(error, Date.now());
  if (error.status === 0 || error.status === 403) return { problem, field: "address" };
  return error.problem !== null && CODE_PROBLEMS.includes(error.problem) ? { problem, field: "code" } : { problem };
}
