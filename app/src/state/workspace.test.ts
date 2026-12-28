import { afterEach, beforeEach, expect, test, vi } from "vitest";
import type { EngineError } from "../lib/engine";
import type { JobState, ServerMessage } from "../lib/protocol";
import type { Choices, Settings } from "../lib/settings";
import { moment } from "../lib/usage";
import { AI_OFF, NOT_A_CODE } from "../lib/team";
import {
  ARM,
  CLAW,
  FakeLaptop,
  FakeServer,
  JOB,
  JOB_2,
  LAPTOP,
  MODELS,
  REMOVED,
  REPORT as report,
  WRONG_CODE,
  json,
  plansNow,
  savedSettings,
} from "../testingServer";
import { CONFLICT, shownSource } from "./session";
import { type JoinProblem, REMOVED_HERE, ROBOT_NO_AI, Workspace, openSession, whyNoServer, whyNotSend } from "./workspace";

const CALL = "a91c3e7d-6b24-4c58-8f10-5d2e7a9b4c36";
const ODD = 'Say "hi"\nto the café 🤖 </script>';

const dismissed = (job_id: string) => ({ type: "job.dismiss", job_id });

let server: FakeServer;
let laptop: FakeLaptop;
let settings: Settings;
let saved: Choices[];
const runDesign = vi.fn();
const takePictures = vi.fn();
let workspace: Workspace;

beforeEach(() => {
  vi.useFakeTimers();
  vi.stubGlobal("window", globalThis);
  server = new FakeServer();
  server.projects = [
    { id: CLAW, name: "Claw", versions: ["claw 1"] },
    { id: ARM, name: "Arm", versions: ["arm 1", "arm 2"] },
  ];
  server.sendsMe = true;
  settings = savedSettings(server);
  saved = [];
  laptop = new FakeLaptop(server, { get: () => settings, set: (next) => (settings = next) });
  server.install((command, args) => {
    if (command === "load_settings") return { ...settings };
    if (command === "save_choices") return void saved.push(args.choices);
    return laptop.answer(command, args);
  });
  runDesign.mockReset().mockImplementation(async (_, source) => ({ report, glb: source }));
  takePictures.mockReset().mockResolvedValue([{ view: "iso", png_base64: "aaaa" }]);
  workspace = new Workspace({ runDesign, takePictures });
});

afterEach(() => {
  workspace.stop();
  vi.useRealTimers();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

const seconds = (count: number) => vi.advanceTimersByTimeAsync(count * 1000);
async function started() {
  workspace.start();
  await seconds(0);
}
const session = () => openSession(workspace.getState())!;
/** Joins `address` with a new code, which gives this laptop a new key. */
let codes = 0;
async function joinAgain(address = server.address) {
  const code = `ABCD${String(++codes).padStart(8, "0")}`;
  server.codes[code] = { name: "Vlad", position: "mentor" };
  return workspace.join(address, code);
}

const state = (value: JobState, { job = JOB, project = CLAW, reason }: { job?: string; project?: string; reason?: string } = {}) =>
  ({ type: "job.state", job_id: job, project_id: project, state: value, reason }) satisfies ServerMessage;
const text = (value: string, reset = false, job = JOB) =>
  ({ type: "job.text", job_id: job, text: value, reset }) satisfies ServerMessage;
const proposal = (source: string, { job = JOB, project = CLAW, base = 1 } = {}) =>
  ({ type: "job.proposal", job_id: job, project_id: project, base_version: base, source, report }) satisfies ServerMessage;
const toolCall = (tool = "run_design", call_id = CALL, source = "new") =>
  ({ type: "tool.call", call_id, job_id: JOB, project_id: CLAW, tool, source }) satisfies ServerMessage;

async function proposed() {
  await started();
  workspace.type("make it");
  workspace.send();
  await seconds(0);
  server.send(state("queued"), state("running"), text("Done."), proposal("claw new"), state("done"));
}

// ---- start and projects ----

test("it opens the last project, and knows the models and projects", async () => {
  await started();
  expect(workspace.getState()).toMatchObject({ connection: "on", openId: CLAW, model: "opus", effort: "high" });
  expect(workspace.getState().models.map(({ id }) => id)).toEqual(MODELS.map(({ id }) => id));
  expect(workspace.getState().projects.map(({ name }) => name)).toEqual(["Claw", "Arm"]);
  expect(session()).toMatchObject({ project: { name: "Claw" }, version: 1, source: "claw 1" });
  expect(saved).toEqual([]);
});

test("without an address or a key it does not connect", async () => {
  for (const missing of [{ url: null }, { key: null }]) {
    settings = { ...settings, url: server.address, key: server.key, ...missing };
    await started();
    expect(workspace.getState()).toMatchObject({ connection: "none", openId: null });
    workspace.stop();
  }
  expect(server.attempts).toBe(0);
});

test("if the server is off at the start, the last project opens once it is back", async () => {
  server.isUp = false;
  workspace.start();
  expect(workspace.getState().connection).toBe("none");
  await seconds(0);
  expect(workspace.getState()).toMatchObject({ connection: "off", openId: null });
  server.isUp = true;
  await seconds(1);
  expect(workspace.getState()).toMatchObject({ connection: "on", openId: CLAW });
});

test("the start waits a little for the last project, and not at all if there is none to wait for", async () => {
  const opening = Promise.withResolvers<void>();
  server.connecting = opening.promise;
  expect(workspace.getState().isOpening).toBe(true); // the settings are not loaded yet
  await started();
  expect(workspace.getState()).toMatchObject({ isOpening: true, connection: "connecting" });
  opening.resolve();
  await seconds(0);
  expect(workspace.getState()).toMatchObject({ isOpening: false, openId: CLAW });
  workspace.stop();

  for (const change of [{ url: null }, { key: null }, { lastProject: null }]) {
    settings = { ...savedSettings(server), ...change };
    workspace = new Workspace({ runDesign, takePictures });
    await started();
    expect(workspace.getState().isOpening, JSON.stringify(change)).toBe(false);
    workspace.stop();
  }

  settings = savedSettings(server);
  server.isUp = false;
  workspace = new Workspace({ runDesign, takePictures });
  await started();
  expect(workspace.getState()).toMatchObject({ isOpening: false, connection: "off" });
});

test("a server that says nothing does not hold up the start for long", async () => {
  server.connecting = new Promise(() => {});
  await started();
  await seconds(2);
  expect(workspace.getState().isOpening).toBe(true);
  await seconds(1);
  expect(workspace.getState()).toMatchObject({ isOpening: false, connection: "connecting" });
});

test("a server that is busy right after the connection is asked again", async () => {
  let busy = true;
  server.intercept = () => (busy ? json(503, { error: "The server is busy." }) : null);
  await started();
  expect(workspace.getState()).toMatchObject({ connection: "on", openId: null, models: [] });
  busy = false;
  await seconds(5);
  expect(workspace.getState().openId).toBe(CLAW);
  expect(workspace.getState().models).toHaveLength(MODELS.length);
});

test("refreshes that overlap ask again only once", async () => {
  await started();
  server.intercept = (request) => (request === "GET /models" ? json(503, { error: "Busy." }) : null);
  let answer!: () => void;
  server.holdBack = new Promise((resolve) => (answer = resolve));
  server.drop();
  await seconds(1);
  server.drop();
  await seconds(2);
  server.holdBack = Promise.resolve();
  answer();
  await seconds(0);
  server.requests = [];
  await seconds(20);
  expect(server.requests.filter((request) => request === "GET /models")).toHaveLength(4);
});

test("the last project of one server does not open on another", async () => {
  let answer!: () => void;
  workspace.start();
  while (!server.requests.includes("GET /projects")) await Promise.resolve();
  server.answerLater = () => new Promise((resolve) => (answer = resolve));
  await seconds(0);
  expect(server.requests).toContain(`GET /projects/${CLAW}`);
  server.answerLater = () => Promise.resolve();
  server.address = OTHER;
  server.projects = [];
  await joinAgain(OTHER);
  await seconds(0);
  answer();
  await seconds(0);
  expect(workspace.getState().openId).toBeNull();
});

test("what the server will never answer is not asked again and again", async () => {
  await started();
  server.projects = [];
  server.drop();
  await seconds(1);
  server.requests = [];
  await seconds(30);
  expect(server.requests).toEqual([]);
  expect(session().source).toBe("claw 1"); // still on screen
});

test("as long as there is no list of models, it says so", async () => {
  server.intercept = (request) => (request === "GET /models" ? json(503, { error: "Busy." }) : null);
  await started();
  await workspace.open(CLAW);
  expect(whyNotSend(workspace.getState())).toBe("The list of models has not arrived yet.");
});

test("a list of models that can't be read is asked for again", async () => {
  vi.spyOn(console, "error").mockReturnValue();
  server.models = [{ id: "opus" }];
  await started();
  expect(workspace.getState().models).toEqual([]);
  server.models = MODELS;
  await seconds(5);
  expect(workspace.getState().models).toHaveLength(MODELS.length);
});

test("a last project that is gone does not block the start", async () => {
  settings.lastProject = "../models";
  await started();
  expect(workspace.getState()).toMatchObject({ connection: "on", openId: null });
  await seconds(60);
  const asked = server.requests.filter((request) => request === "GET /projects/..%2Fmodels");
  expect(asked).toHaveLength(1);
  expect(await workspace.open(ARM)).toBeNull();
  expect(session().source).toBe("arm 2");
});

test("another project opens with its newest version, and is the last one from then on", async () => {
  await started();
  expect(await workspace.open(ARM)).toBeNull();
  expect(session()).toMatchObject({ project: { id: ARM, name: "Arm" }, version: 2, source: "arm 2" });
  expect(saved).toEqual([{ lastProject: ARM, model: "opus", effort: "high", knowsView: false }]);
});

test("a project that can't be opened says why, and the open one stays", async () => {
  await started();
  server.isUp = false;
  expect(await workspace.open(ARM)).toBe("The server can't be reached.");
  expect(workspace.getState().openId).toBe(CLAW);
});

test("a project that was open before opens without the server", async () => {
  await started();
  await workspace.open(ARM);
  server.isUp = false;
  expect(await workspace.open(CLAW)).toBeNull(); // the app does not know yet that the server is off
  expect(session().source).toBe("claw 1");
  server.drop();
  server.holdBack = new Promise(() => {}); // and nobody answers
  expect(await workspace.open(ARM)).toBeNull(); // without waiting
  expect(session().source).toBe("arm 2");
});

test("of two projects that are opened quickly, the last one counts", async () => {
  settings.lastProject = null;
  await started();
  await Promise.all([workspace.open(CLAW), workspace.open(ARM)]);
  expect(workspace.getState().openId).toBe(ARM);
});

test("what the user opens right at the start is not replaced by the last project", async () => {
  workspace.start();
  while (!server.requests.includes("GET /models")) await Promise.resolve();
  void workspace.create("New");
  await seconds(0);
  expect(session().project.name).toBe("New");
  expect(saved.at(-1)?.lastProject).toBe(session().project.id);
});

test("a new project is made, opened and listed", async () => {
  await started();
  expect(await workspace.create(ODD)).toBeNull();
  expect(session()).toMatchObject({ project: { name: ODD }, version: 1, source: "start design" });
  expect(workspace.getState().projects.map(({ name }) => name)).toEqual(["Claw", "Arm", ODD]);
  expect(saved.at(-1)?.lastProject).toBe(session().project.id);
  expect(await workspace.create(" ")).toBe("The project needs a name.");
});

test("if the answer to a new project gets lost, the list shows whether it was made", async () => {
  await started();
  server.intercept = (request) => (request === "POST /projects" ? "lost" : null);
  expect(await workspace.create("Slide")).toMatch(/can't be reached.*list/);
  await seconds(0);
  expect(workspace.getState().projects.map(({ name }) => name)).toContain("Slide");
  expect(workspace.getState().openId).toBe(CLAW);
});

test("createRobot tells whether the project may have been made all the same", async () => {
  await started();
  const maybe = "The project may have been made, so look at the list before you try again.";
  for (const [answer, told] of [
    ["lost", { problem: `The server can't be reached. ${maybe}`, mayBeMade: true }],
    [json(200, { id: 5 }), { problem: `The server's answer makes no sense to this app. ${maybe}`, mayBeMade: true }],
    [json(500, {}), { problem: "The server had a problem. Try again.", mayBeMade: true }],
    [json(403, { error: "Only leads can." }), { problem: "Only leads can." }],
  ] as const) {
    server.intercept = (request) => (request === "POST /projects" ? answer : null);
    expect(await workspace.createRobot("Robot")).toEqual(told);
  }
  server.intercept = () => null;
  server.hasTailscale = false;
  expect(await workspace.createRobot("Robot")).toEqual({ problem: "Turn on Tailscale to reach the server." }); // nothing was sent
});

test("createRobot asks for kind robot", async () => {
  await started();
  const made = await workspace.createRobot("Robot 12-20-26");
  expect(JSON.parse(server.lastRequest!.body)).toEqual({ name: "Robot 12-20-26", kind: "robot" });
  expect(made).toEqual({ id: expect.any(String) });
  const { id } = made as { id: string };
  expect(workspace.getState()).toMatchObject({ openId: id });
  expect(workspace.getState().projects.find((project) => project.id === id)).toMatchObject({ kind: "robot", latest: 1 });
  expect(session()).toMatchObject({ project: { id, name: "Robot 12-20-26" }, version: 1, source: '{"robot": 1, "items": []}' });
  expect(await workspace.createRobot(" ")).toEqual({ problem: "The project needs a name." });
  // Subsystems are still made as subsystems.
  await workspace.create("Claw 2");
  expect(JSON.parse(server.lastRequest!.body)).toEqual({ name: "Claw 2", kind: "subsystem" });
  expect(workspace.getState().projects.map(({ kind }) => kind)).toEqual(["subsystem", "subsystem", "robot", "subsystem"]);
});

test("the assistant can't be asked in a robot project", async () => {
  await started();
  expect(ROBOT_NO_AI).toBe("The assistant can't change a robot yet.");
  await workspace.createRobot("Robot");
  workspace.type("make it");
  expect(whyNotSend(workspace.getState())).toBe(ROBOT_NO_AI);
  workspace.send();
  expect(server.receivedOf("job.start")).toEqual([]);
  await workspace.open(CLAW);
  expect(whyNotSend(workspace.getState())).toBeNull();
});

test("a robot is kept directly, and a 409 says so and offers the newer version", async () => {
  await started();
  const { id } = (await workspace.createRobot("Robot")) as { id: string };
  const doc = '{"robot": 1, "items": [{"id": "x"}]}'; // the server checks it, not this side
  expect(await workspace.keepRobot(id, 1, doc)).toEqual({ n: 2 });
  expect(JSON.parse(server.lastRequest!.body)).toEqual({ base_version: 1, source: doc });
  expect(session()).toMatchObject({ version: 2, source: doc });
  expect(workspace.getState().projects.find((project) => project.id === id)?.latest).toBe(2);
  server.projects.find((project) => project.id === id)!.versions.push("from another laptop");
  expect(await workspace.keepRobot(id, 2, doc)).toEqual({ problem: CONFLICT, isConflict: true });
  expect(session()).toMatchObject({ version: 2, newer: { n: 3, source: "from another laptop" } });
  server.intercept = (request) => (request.startsWith("POST") ? "unreachable" : null);
  expect(await workspace.keepRobot(id, 3, doc)).toEqual({ problem: "The server can't be reached.", isConflict: false });
});

test("parts are asked of the server this laptop is joined to, and it is said why it can't be asked", async () => {
  await expect(workspace.searchParts("motor", null)).rejects.toMatchObject({ status: 0, message: "The server can't be reached." });
  await expect(workspace.fetchPart({ key: "rev:rev-41-1300" })).rejects.toMatchObject({ status: 0 });
  await started();
  expect(whyNoServer(workspace.getState())).toBeNull();
  expect(await workspace.searchParts("motor", "rev")).toMatchObject({ total: 1, results: [{ sku: "REV-41-1300" }] });
  expect(await workspace.fetchPart({ text: "REV-41-1300" })).toMatchObject({ files: [{ bytes: 988_000 }] });

  server.hasTailscale = false;
  server.drop();
  await seconds(2);
  expect(whyNoServer(workspace.getState())).toBe("Turn on Tailscale to reach the server.");
  server.hasTailscale = true;
  server.isUp = false;
  await seconds(20);
  expect(whyNoServer(workspace.getState())).toBe("The server can't be reached.");
  server.isUp = true;
  server.isRemoved = true;
  await seconds(20);
  expect(whyNoServer(workspace.getState())).toBe(REMOVED_HERE);
  expect(whyNoServer({ ...workspace.getState(), hasKey: false, connection: "none" })).toBe("Parts come from your team's server. Join with a code first.");
});

test("projectVersion gets a project's newest version or version n", async () => {
  await started();
  expect(await workspace.projectVersion(ARM)).toMatchObject({ id: ARM, name: "Arm", kind: "subsystem", version: { n: 2, source: "arm 2" } });
  expect(await workspace.projectVersion(ARM, 1)).toMatchObject({ version: { n: 1, source: "arm 1" } });
  await expect(workspace.projectVersion(ARM, 5)).rejects.toMatchObject({ status: 404 });
});

test("after a reconnect a newer version is offered, and only the button loads it", async () => {
  await started();
  workspace.type("wider");
  server.projects[0].versions.push("claw 2");
  server.drop();
  await seconds(1);
  expect(session()).toMatchObject({ version: 1, source: "claw 1", newer: { n: 2 } });
  expect(whyNotSend(workspace.getState())).toBe("Get the latest version first.");
  workspace.send();
  expect(server.received).toEqual([]);

  server.isUp = false; // it is here already
  server.drop();
  workspace.getLatest();
  expect(session()).toMatchObject({ version: 2, source: "claw 2", draft: "wider" });
  expect(session().newer).toBeUndefined();
  server.isUp = true;
  await seconds(2);
  workspace.send();
  expect(server.receivedOf("job.start")).toMatchObject([{ base_version: 2 }]);
});

test("a project that is opened again loads its newest version at once", async () => {
  await started();
  await workspace.open(ARM);
  server.projects[0].versions.push("claw 2");
  const seen: unknown[] = [];
  workspace.subscribe(() => {
    if (workspace.getState().openId === CLAW) seen.push(session().source);
  });
  await workspace.open(CLAW);
  expect(new Set(seen)).toEqual(new Set(["claw 2"])); // never the old one first
  expect(session().newer).toBeUndefined();
});

test.for(["busy", "unreachable"] as const)("a known project that can't be looked up (%s) says so, until it worked", async (kind) => {
  await started();
  await workspace.open(ARM);
  server.projects[0].versions.push("claw 2");
  server.intercept = (request) => {
    if (!request.startsWith("GET /projects/")) return null;
    return kind === "busy" ? json(503, { error: "Busy." }) : "unreachable";
  };
  expect(await workspace.open(CLAW)).toBeNull();
  expect(session()).toMatchObject({ version: 1, isUnchecked: true });
  await seconds(12);
  expect(session().isUnchecked).toBe(true);
  server.intercept = () => null;
  await seconds(5);
  expect(session()).toMatchObject({ version: 1, newer: { n: 2 }, isUnchecked: false }); // it was on screen already
});

test("a project that stays on screen while it is looked up says so too", async () => {
  await started();
  server.send(state("running"));
  server.intercept = (request) => (request.startsWith("GET /projects/") ? json(503, { error: "Busy." }) : null);
  await workspace.open(CLAW);
  await seconds(0);
  expect(session().isUnchecked).toBe(true);
  server.drop();
  await seconds(1);
  expect(session().isUnchecked).toBe(true); // the lookup after a reconnect fails as well
  server.intercept = () => null;
  await seconds(5);
  expect(session().isUnchecked).toBe(false);
});

test("a project with an open change or a running job keeps its version when it is opened again", async () => {
  await started();
  server.send(state("running"));
  await workspace.open(ARM);
  server.projects[0].versions.push("from the other laptop");
  await workspace.open(CLAW);
  await seconds(0);
  expect(session()).toMatchObject({ version: 1, source: "claw 1", newer: { n: 2 } });
  workspace.getLatest(); // not while the job runs: its change is based on version 1
  expect(session().version).toBe(1);
  server.send(proposal("claw new"), state("done"));
  await workspace.open(ARM);
  await workspace.open(CLAW);
  await seconds(0);
  expect(session()).toMatchObject({ version: 1, proposal: { source: "claw new" }, newer: { n: 2 } });
});

test("picking the project that is open already only offers a newer version", async () => {
  await started();
  server.projects[0].versions.push("claw 2");
  await workspace.open(CLAW);
  await seconds(0);
  expect(session()).toMatchObject({ version: 1, newer: { n: 2 } });
});

// ---- models ----

test("nothing is picked the first time", async () => {
  settings = { ...settings, model: null, effort: null };
  await started();
  expect(workspace.getState()).toMatchObject({ model: null, effort: "high" });
  workspace.type("hello");
  expect(whyNotSend(workspace.getState())).toBe("Pick a model.");
  workspace.send();
  expect(server.received).toEqual([]);
  workspace.choose({ model: "gpt-6.2-sol" });
  workspace.choose({ effort: "max" });
  expect(whyNotSend(workspace.getState())).toBeNull();
  expect(saved.at(-1)).toEqual({ lastProject: CLAW, model: "gpt-6.2-sol", effort: "max", knowsView: false });
});

test("a remembered model that is gone is not replaced by another", async () => {
  settings = { ...settings, model: "opus-4", effort: "turbo" };
  await started();
  expect(workspace.getState()).toMatchObject({ model: null, effort: "high" });
  expect(whyNotSend(workspace.getState())).toBe("Pick a model.");
});

test("a model that disappears while the app runs is not replaced either", async () => {
  await started();
  server.models = MODELS.filter(({ id }) => id !== "opus");
  server.drop();
  await seconds(1);
  expect(workspace.getState().model).toBeNull();
});

// ---- messages ----

test("a message goes out with the model, the speed and the version, and unchanged", async () => {
  await started();
  workspace.type(ODD);
  workspace.send();
  expect(server.received).toEqual([
    { type: "job.start", project_id: CLAW, base_version: 1, message: ODD, model: "opus", effort: "high" },
  ]);
  expect(whyNotSend(workspace.getState())).not.toBeNull();
  workspace.send(); // a second click
  expect(server.received).toHaveLength(1);
  server.send(state("queued"));
  expect(session()).toMatchObject({ draft: "", job: { message: ODD, state: "queued" } });
  expect(whyNotSend(workspace.getState())).not.toBeNull();
});

test("a message is not sent while nothing is written, or without a connection", async () => {
  await started();
  workspace.type("  \n");
  workspace.send();
  server.isUp = false;
  server.drop();
  workspace.type("hello");
  workspace.send();
  server.isUp = true;
  await seconds(60);
  expect(server.received).toEqual([]);
  expect(session()).toMatchObject({ draft: "hello", isSending: false });
});

test("a refused message stays in the box, with the server's reason", async () => {
  await started();
  workspace.type("hello");
  workspace.send();
  server.send({ type: "error", message: "This project already has a job running." });
  expect(session()).toMatchObject({
    draft: "hello",
    isSending: false,
    notice: "This project already has a job running.",
  });
});

test("a refusal at once keeps the message in the box and says why in the laptop's time", async () => {
  await started();
  const resets = Date.now() + 3 * 86_400_000 + 3_600_000;
  workspace.type("make a plate");
  workspace.send();
  const refusal = { kind: "share_used", cli: "claude", share: 50, window: "week", model: null, used: 50, resets_at: new Date(resets).toISOString() } as const;
  server.send({ type: "error", message: "FTC CAD has used its 50% of Claude this week.", refusal });
  expect(session()).toMatchObject({
    draft: "make a plate",
    isSending: false,
    notice: `Not started: FTC CAD has used its 50% of Claude this week. Starts again ${moment(resets, Date.now())}. Your message is still in the box.`,
  });
  expect(session().canRetry).toBeFalsy();
  expect(workspace.getState().model).toBe("opus"); // never another model
  // A refusal whose fixed form did not fit still says the server's words.
  workspace.send();
  server.send({ type: "error", message: "FTC CAD may not use Claude (share set to 0)." });
  expect(session().notice).toBe("Not started: FTC CAD may not use Claude (share set to 0). Your message is still in the box.");
});

test("Try again after 'can't check' sends the message again", async () => {
  await started();
  const can = "FTC CAD can't check its share of Claude right now. Try again in a few minutes.";
  workspace.type("make a plate");
  workspace.send();
  server.send({ type: "error", message: can, refusal: { kind: "share_unknown", cli: "claude", share: 50 } });
  expect(session()).toMatchObject({
    draft: "make a plate",
    canRetry: true,
    notice: `Not started: ${can} Your message is still in the box.`,
  });
  workspace.send(); // Try again
  expect(server.receivedOf("job.start").map(({ message }) => message)).toEqual(["make a plate", "make a plate"]);

  // When its turn came.
  server.send(state("queued"), state("checking"));
  expect(session()).toMatchObject({ draft: "", job: { state: "checking" } });
  server.send({ ...state("failed", { reason: can }), refusal: { kind: "share_unknown", cli: "claude", share: 50 } });
  expect(session()).toMatchObject({ draft: "make a plate", canRetry: true, job: { state: "failed" } });
  workspace.send();
  expect(server.receivedOf("job.start").map(({ message }) => message)).toEqual(Array(3).fill("make a plate"));
});

test("a refusal with a fixed form that does not fit keeps its reason, so the job does not look stuck", async () => {
  await started();
  workspace.type("make a plate");
  workspace.send();
  server.send(state("queued"), state("checking"));
  const reason = "FTC CAD has used its 50% of Claude this week.";
  server.send({ ...state("failed", { reason }), refusal: { kind: "tired", cli: "claude", share: 50 } } as unknown as ServerMessage);
  expect(session()).toMatchObject({ draft: "make a plate", job: { state: "failed", reason } });
  expect(session().job!.refusal).toBeUndefined();
});

test("a message that got lost with the connection comes back to the box, and is not sent again", async () => {
  await started();
  workspace.type("hello");
  workspace.send();
  server.received = [];
  server.drop();
  await seconds(1);
  expect(session().isSending).toBe(true); // its job may still show up
  await seconds(10);
  expect(session()).toMatchObject({ draft: "hello", isSending: false, notice: expect.stringMatching(/again/) });
  expect(server.received).toEqual([]);
  expect(whyNotSend(workspace.getState())).toBeNull();
});

test("a message that arrived although the connection was lost goes on as usual", async () => {
  await started();
  workspace.type("hello");
  workspace.send();
  server.drop();
  await seconds(1);
  server.send(state("running"), text("Working on it", true));
  await seconds(60);
  expect(session()).toMatchObject({ draft: "", job: { message: "hello", state: "running", text: "Working on it" } });
  expect(session().notice).toBeUndefined();
});

test("a server that never answers a message does not block the box forever", async () => {
  await started();
  workspace.type("hello");
  workspace.send();
  for (let i = 0; i < 3; i++) {
    await seconds(10);
    server.ping();
  }
  expect(session()).toMatchObject({ draft: "hello", isSending: false, notice: expect.stringMatching(/again/) });
});

test("a Stop that came too late is not the refusal of a message in another project", async () => {
  await started();
  server.send(state("running"));
  workspace.stopJob();
  await workspace.open(ARM);
  workspace.type("make the arm");
  workspace.send();
  server.send({ type: "error", message: "That job is not running." });
  expect(session()).toMatchObject({ isSending: true });
  expect(session().notice).toBeUndefined();
  server.send(state("queued", { job: JOB_2, project: ARM }));
  expect(session()).toMatchObject({ draft: "", job: { message: "make the arm" } });
});

test("an error that is not shown is in the log", async () => {
  const log = vi.spyOn(console, "error").mockReturnValue();
  await started();
  server.send({ type: "error", message: "Bad message: call_id." });
  expect(log).toHaveBeenCalledExactlyOnceWith("The server said:", "Bad message: call_id.");
  expect(session().notice).toBeUndefined();
  log.mockRestore();
});

test("a job of a message that was given up on keeps its own words", async () => {
  await started();
  workspace.type("first");
  workspace.send();
  for (let i = 0; i < 3; i++) {
    await seconds(10);
    server.ping();
  }
  workspace.type("second");
  workspace.send();
  // The first one had arrived after all, so the second is refused.
  server.send(state("queued"), { type: "error", message: "This project already has a job running." });
  expect(session()).toMatchObject({
    job: { message: "first" },
    draft: "second",
    notice: "This project already has a job running.",
  });
});

test("an old doubt in one project does not take another project's refusal", async () => {
  await started();
  await workspace.open(ARM);
  workspace.type("first");
  workspace.send();
  for (let i = 0; i < 3; i++) {
    await seconds(10);
    server.ping();
  }
  workspace.type("second");
  workspace.send();
  server.send(state("queued", { job: JOB_2, project: ARM }), state("running", { job: JOB_2, project: ARM }));
  expect(session()).toMatchObject({ draft: "", job: { message: "second" } });

  await workspace.open(CLAW);
  workspace.type("for the claw");
  workspace.send();
  server.send({ type: "error", message: "This project already has a job running." }); // another laptop's
  expect(session()).toMatchObject({ draft: "for the claw", isSending: false });
  expect(session().notice).toBe("This project already has a job running.");
  const arm = workspace.getState().sessions[ARM];
  expect(arm).toMatchObject({ draft: "", job: { message: "second" } });
  expect(arm.notice).toBeUndefined();
});

test("only one message is on its way at a time, so that a refusal can't end up in the wrong project", async () => {
  await started();
  workspace.type("for the claw");
  workspace.send();
  await workspace.open(ARM);
  workspace.type("for the arm");
  expect(whyNotSend(workspace.getState())).not.toBeNull();
  server.send({ type: "error", message: "Too long." });
  expect(session().notice).toBeUndefined();
  expect(whyNotSend(workspace.getState())).toBeNull();
  await workspace.open(CLAW);
  expect(session().notice).toBe("Too long.");
});

test("a removed laptop is told so, and its message comes back", async () => {
  await started();
  workspace.type("hello");
  workspace.send();
  server.close(1008);
  expect(workspace.getState().connection).toBe("bad_key");
  expect(session()).toMatchObject({ draft: "hello", isSending: false, notice: REMOVED_HERE });
  expect(whyNotSend(workspace.getState())).toBe(REMOVED_HERE);
});

test("without Tailscale it says so, and goes on once it is there", async () => {
  server.hasTailscale = false;
  await started();
  expect(workspace.getState()).toMatchObject({ connection: "no_tailscale", openId: null, isOpening: false });
  expect(whyNotSend(workspace.getState())).toBe("Turn on Tailscale to reach the server.");
  server.hasTailscale = true;
  await seconds(1);
  expect(workspace.getState()).toMatchObject({ connection: "on", openId: CLAW });
});

// ---- two projects ----

test("a job goes on while another project is open, and each keeps its own", async () => {
  await started();
  server.send(state("running"), text("claw text"));
  await workspace.open(ARM);
  server.send(
    state("running", { job: JOB_2, project: ARM }),
    text(" goes on"),
    text("arm text", false, JOB_2),
    proposal("claw new"),
    state("done"),
    state("failed", { job: JOB_2, project: ARM, reason: "Limit" }),
  );
  expect(session()).toMatchObject({ job: { text: "arm text", reason: "Limit" } });
  expect(session().proposal).toBeUndefined();
  expect(shownSource(session())).toBe("arm 2");
  await workspace.open(CLAW);
  expect(session()).toMatchObject({ job: { text: "claw text goes on", state: "done" } });
  expect(shownSource(session())).toBe("claw new");
});

// ---- stop ----

test("Stop asks the server once, and the job ends when the server says so", async () => {
  await started();
  server.send(state("running"));
  workspace.stopJob();
  workspace.stopJob();
  expect(server.received).toEqual([{ type: "job.stop", job_id: JOB }]);
  expect(session().job).toMatchObject({ isStopping: true, state: "running" });
  server.send(state("stopped"));
  expect(session().job).toMatchObject({ isStopping: false, state: "stopped" });
});

test("a Stop that came too late is no error on screen", async () => {
  await started();
  server.send(state("running"));
  workspace.stopJob();
  server.send(proposal("claw new"), state("done"), { type: "error", message: "That job is not running." });
  expect(session().notice).toBeUndefined();
  expect(session().proposal?.source).toBe("claw new");
});

test("a Stop that got lost with the connection can be pressed again", async () => {
  await started();
  server.send(state("running"));
  workspace.stopJob();
  server.drop();
  workspace.stopJob(); // nobody would hear it
  await seconds(1);
  server.send(state("running"));
  expect(session().job?.isStopping).toBe(false);
  workspace.stopJob();
  expect(server.received).toHaveLength(2);
});

// ---- keep and undo ----

test("Keep makes version 2 out of the change", async () => {
  await proposed();
  expect(whyNotSend(workspace.getState())).toBe("Keep or undo the change first.");
  const keeping = workspace.keep();
  expect(session().proposal?.isKeeping).toBe(true);
  void workspace.keep(); // a second click
  void workspace.undo();
  await keeping;
  expect(JSON.parse(server.lastRequest!.body)).toEqual({ base_version: 1, source: "claw new", job_id: JOB });
  expect(server.projects[0].versions).toEqual(["claw 1", "claw new"]);
  expect(session()).toMatchObject({ version: 2, source: "claw new", job: { settled: "kept", keptAs: 2 } });
  expect(whyNotSend(workspace.getState())).toBeNull();
  expect(server.receivedOf("job.dismiss")).toEqual([]); // the server does that itself
});

test("a change can be kept only once its job is over", async () => {
  await started();
  server.send(state("running"), proposal("claw new"));
  await workspace.keep();
  expect(server.projects[0].versions).toHaveLength(1);
  server.send(state("done"));
  await workspace.keep();
  expect(server.projects[0].versions).toHaveLength(2);
});

test("Undo brings the old design back and tells the server", async () => {
  await proposed();
  expect(shownSource(session())).toBe("claw new");
  await workspace.undo();
  expect(shownSource(session())).toBe("claw 1");
  expect(server.receivedOf("job.dismiss")).toEqual([dismissed(JOB)]);
  expect(server.projects[0].versions).toEqual(["claw 1"]);
});

test("Undo without a connection tells the server later, and the change does not come back", async () => {
  await proposed();
  server.drop();
  await workspace.undo();
  await seconds(1);
  server.send(state("done"), text("Done.", true), proposal("claw new"));
  expect(session().proposal).toBeUndefined();
  expect(shownSource(session())).toBe("claw 1");
  expect(server.receivedOf("job.dismiss")).toEqual([dismissed(JOB)]);
});

test("if the dismissal got lost, the server is told again when it sends the job again", async () => {
  await proposed();
  await workspace.undo();
  server.drop();
  await seconds(1);
  server.send(state("done"), text("Done.", true), proposal("claw new"));
  expect(session().proposal).toBeUndefined();
  expect(server.receivedOf("job.dismiss")).toHaveLength(2);
});

/** Another laptop saved version 2 while the job ran on version 1, and Keep was refused. */
async function inConflict() {
  await proposed();
  server.projects[0].versions.push("from the other laptop");
  await workspace.keep();
}

test("a 409 says which version another laptop saved, and Keep is not offered again", async () => {
  await inConflict();
  expect(session()).toMatchObject({
    version: 1,
    newer: { n: 2 },
    proposal: { source: "claw new", baseVersion: 1, isKeeping: false, conflict: { n: 2 } },
  });
  expect(session().notice).toBeUndefined();
  expect(shownSource(session())).toBe("claw new");
  expect(whyNotSend(workspace.getState())).toBe("Keep or undo the change first.");
  await workspace.keep(); // nothing to do there now
  expect(server.projects[0].versions).toEqual(["claw 1", "from the other laptop"]);
});

test("Ask again throws the change away, opens their version and puts the message back", async () => {
  await inConflict();
  await workspace.askAgain();
  expect(session()).toMatchObject({ version: 2, source: "from the other laptop", draft: "make it" });
  expect(session().proposal).toBeUndefined();
  expect(session().job).toMatchObject({ settled: "undone", undoneTo: 2 });
  expect(server.receivedOf("job.dismiss")).toEqual([dismissed(JOB)]);
  expect(whyNotSend(workspace.getState())).toBeNull();
});

test("Use theirs throws the change away and opens their version", async () => {
  await inConflict();
  workspace.type("something else");
  await workspace.useTheirs();
  expect(session()).toMatchObject({ version: 2, source: "from the other laptop", draft: "something else" });
  expect(session().proposal).toBeUndefined();
  expect(server.receivedOf("job.dismiss")).toEqual([dismissed(JOB)]);
});

test("Keep mine keeps the change on top of their version, which stays", async () => {
  await inConflict();
  await workspace.keepMine();
  expect(JSON.parse(server.lastRequest!.body)).toEqual({ base_version: 2, source: "claw new", job_id: JOB });
  expect(server.projects[0].versions).toEqual(["claw 1", "from the other laptop", "claw new"]);
  expect(session()).toMatchObject({ version: 3, source: "claw new", job: { settled: "kept", keptAs: 3 } });
  expect(session().newer).toBeUndefined();
});

test("a second 409 gives the same choice with the newer version", async () => {
  await inConflict();
  server.projects[0].versions.push("a third laptop");
  await workspace.keepMine();
  expect(session()).toMatchObject({ newer: { n: 3 }, proposal: { conflict: { n: 3 }, isKeeping: false } });
  await workspace.keepMine();
  expect(server.projects[0].versions).toEqual(["claw 1", "from the other laptop", "a third laptop", "claw new"]);
  expect(session()).toMatchObject({ version: 4, job: { keptAs: 4 } });
});

test("a Keep mine whose answer got lost is found as the version after theirs", async () => {
  await inConflict();
  server.intercept = (request) => (request.startsWith("POST") ? "lost" : null);
  await workspace.keepMine();
  expect(session().proposal).toMatchObject({ isUnsure: true, keptOn: 2 });
  server.intercept = () => null;
  await workspace.useTheirs(); // finds out first, and a kept version stays
  expect(session()).toMatchObject({ version: 3, source: "claw new", job: { settled: "kept", keptAs: 3 } });
});

test("A: after a restart the open version is already the other laptop's, and Keep still gives the choice", async () => {
  server.projects[0].versions.push("from the other laptop");
  await started(); // opens version 2
  server.send(state("done"), text("Done.", true), proposal("claw new")); // made on 1, sent again
  expect(session()).toMatchObject({ version: 2, proposal: { baseVersion: 1 } });
  expect(session().newer).toBeUndefined();
  await workspace.keep();
  expect(session().proposal).toMatchObject({ conflict: { n: 2 }, isKeeping: false });
  expect(session().notice).toBeUndefined();
  await workspace.keepMine();
  expect(server.projects[0].versions).toEqual(["claw 1", "from the other laptop", "claw new"]);
  expect(session()).toMatchObject({ version: 3, job: { keptAs: 3 } });
});

test("B: Use theirs, Bring it back, Keep gives the choice again", async () => {
  await inConflict();
  await workspace.useTheirs();
  workspace.bringBack();
  await workspace.keep();
  expect(session()).toMatchObject({ version: 2, proposal: { conflict: { n: 2 } } });
  await workspace.keepMine();
  expect(server.projects[0].versions).toEqual(["claw 1", "from the other laptop", "claw new"]);
});

test("D: Ask again, Bring it back before sending, Keep gives the choice again", async () => {
  await inConflict();
  await workspace.askAgain();
  workspace.bringBack();
  await workspace.keep();
  expect(session().proposal).toMatchObject({ conflict: { n: 2 } });
  await workspace.useTheirs();
  expect(session()).toMatchObject({ version: 2, source: "from the other laptop" });
});

// ---- an undone change can be brought back ----

test("an undone change can be brought back until the next message", async () => {
  await proposed();
  await workspace.undo();
  expect(session()).toMatchObject({ version: 1, job: { settled: "undone", undoneTo: 1 }, undone: { jobId: JOB } });
  workspace.bringBack();
  expect(session()).toMatchObject({ proposal: { source: "claw new", isBroughtBack: true } });
  expect(session().job?.settled).toBeUndefined();
  expect(shownSource(session())).toBe("claw new");
  // The server forgot the job when it was undone.
  await workspace.keep();
  expect(JSON.parse(server.lastRequest!.body)).toEqual({ base_version: 1, source: "claw new" });
  expect(session()).toMatchObject({ version: 2, source: "claw new", job: { settled: "kept", keptAs: 2 } });
  expect(server.receivedOf("job.dismiss")).toEqual([dismissed(JOB)]);
});

test("a brought back change that another laptop got ahead of gives the choice", async () => {
  await proposed();
  await workspace.undo();
  server.projects[0].versions.push("from the other laptop");
  workspace.bringBack();
  await workspace.keep();
  expect(session().proposal).toMatchObject({ conflict: { n: 2 } });
});

test("an undone change is forgotten at the next message and in another project", async () => {
  await proposed();
  await workspace.undo();
  workspace.type("next");
  workspace.send();
  expect(session().undone).toBeUndefined();
  workspace.bringBack();
  expect(session().proposal).toBeUndefined();

  workspace.stop();
  server.projects[0].versions = ["claw 1"];
  workspace = new Workspace({ runDesign, takePictures });
  await proposed();
  await workspace.undo();
  server.projects.push({ id: ARM, name: "Arm", versions: ["arm 1"] });
  await workspace.open(ARM);
  await workspace.open(CLAW);
  expect(session().undone).toBeUndefined();
});

test("a Keep whose answer got lost counts as kept at the next try", async () => {
  await proposed();
  server.intercept = (request) => (request.startsWith("POST") ? "lost" : null);
  await workspace.keep();
  expect(server.projects[0].versions).toHaveLength(2);
  expect(session()).toMatchObject({ proposal: { isKeeping: false }, notice: expect.stringMatching(/Keep again/) });
  server.intercept = () => null;
  await workspace.keep();
  expect(session()).toMatchObject({ version: 2, source: "claw new", job: { settled: "kept", keptAs: 2 } });
  expect(session().notice).toBeUndefined();
  expect(server.projects[0].versions).toHaveLength(2);
});

test("a Keep whose answer got lost is also noticed after a reconnect", async () => {
  await proposed();
  server.intercept = (request) => (request.startsWith("POST") ? "lost" : null);
  await workspace.keep();
  server.drop();
  await seconds(1);
  expect(session()).toMatchObject({ version: 2, source: "claw new", job: { settled: "kept" } });
});

test("a lookup that was asked before a lost Keep does not count as a no", async () => {
  await proposed();
  let answer!: () => void;
  server.answerLater = () => new Promise<void>((resolve) => (answer = resolve)); // the lookup's answer is late
  const looking = workspace.open(CLAW); // reads version 1, answers later
  await seconds(0);
  server.answerLater = () => Promise.resolve();
  server.intercept = (request) => (request.startsWith("POST") ? "lost" : null);
  await workspace.keep(); // kept as version 2, the answer is lost
  server.intercept = () => null;
  answer();
  await looking;
  await seconds(1);
  expect(session().proposal).toMatchObject({ isUnsure: true });
  await workspace.undo(); // asks again, and finds it kept
  expect(session()).toMatchObject({ version: 2, job: { settled: "kept" } });
  expect(server.projects[0].versions).toEqual(["claw 1", "claw new"]);
});

test("after a Keep without an answer, Undo first finds out whether the change was kept", async () => {
  await proposed();
  server.intercept = (request) => (request.startsWith("POST") ? "lost" : null);
  await workspace.keep();
  server.isUp = false;
  await workspace.undo();
  expect(session()).toMatchObject({ proposal: { source: "claw new" }, notice: expect.stringMatching(/may have/) });
  server.isUp = true;
  await workspace.undo();
  expect(session()).toMatchObject({ version: 2, job: { settled: "kept" } }); // a kept version is never deleted
});

test("after a Keep that never arrived, Undo works as usual", async () => {
  await proposed();
  server.intercept = (request) => (request.startsWith("POST") ? "unreachable" : null);
  await workspace.keep();
  await workspace.undo();
  expect(session()).toMatchObject({ version: 1, source: "claw 1", job: { settled: "undone" } });
});

test("a change that may have been kept stays in doubt until the server settles it", async () => {
  await proposed();
  server.intercept = (request) => (request.startsWith("POST") ? "lost" : null);
  await workspace.keep();
  server.intercept = (request) => (request.startsWith("POST") ? json(503, { error: "Busy." }) : null);
  await workspace.keep(); // says nothing about the first one
  server.intercept = () => null;
  await workspace.undo();
  expect(session()).toMatchObject({ version: 2, source: "claw new", job: { settled: "kept" } });
});

test("a Keep without an answer is found even under a newer version from another laptop", async () => {
  for (const decide of ["keep", "undo"] as const) {
    server.projects[0].versions = ["claw 1"];
    workspace = new Workspace({ runDesign, takePictures });
    await proposed();
    server.intercept = (request) => (request.startsWith("POST") ? "lost" : null);
    await workspace.keep();
    server.projects[0].versions.push("theirs on top of ours");
    server.intercept = () => null;
    await workspace[decide]();
    expect(session(), decide).toMatchObject({
      version: 2,
      source: "claw new",
      newer: { n: 3 },
      job: { settled: "kept", keptAs: 2 },
    });
    expect(session().notice).toBeUndefined();
    workspace.stop();
  }
});

test("Undo does not take an answer that never came for a no", async () => {
  await proposed();
  server.intercept = (request) => (request.startsWith("POST") ? "lost" : null);
  await workspace.keep();
  server.intercept = () => null;
  let answer!: () => void;
  server.answerLater = () => new Promise((resolve) => (answer = resolve));
  const undoing = workspace.undo(); // asks first whether it was kept
  await seconds(0);
  server.answerLater = () => Promise.resolve();
  workspace.start(); // a new connection
  answer();
  await undoing;
  await seconds(1);
  expect(session()).toMatchObject({ version: 2, job: { settled: "kept" } });
});

test("a late answer to Keep does not touch the next change", async () => {
  await proposed();
  let answer!: () => void;
  server.answerLater = () => new Promise((resolve) => (answer = resolve));
  const keeping = workspace.keep(); // the server does it, but its answer takes long
  await seconds(0);
  server.answerLater = () => Promise.resolve();
  server.drop();
  await seconds(1);
  expect(session()).toMatchObject({ version: 2, job: { settled: "kept" } });
  workspace.type("next");
  workspace.send();
  server.send(state("queued", { job: JOB_2 }), proposal("claw newer", { job: JOB_2, base: 2 }), state("done", { job: JOB_2 }));
  answer();
  await keeping;
  expect(session()).toMatchObject({ version: 2, source: "claw new", proposal: { source: "claw newer" } });
  expect(session().job!.settled).toBeUndefined();
});

test("Undo has to wait for the end of the job too", async () => {
  await started();
  server.send(state("running"), proposal("claw new"));
  await workspace.undo();
  expect(session().proposal?.source).toBe("claw new");
  server.send(state("done"));
  await workspace.undo();
  expect(session().job!.settled).toBe("undone");
});

test("other failures of Keep leave the change open", async () => {
  await proposed();
  server.intercept = () => json(503, { error: "The server is busy. Try again in a moment." });
  await workspace.keep();
  expect(session()).toMatchObject({
    notice: "The server is busy. Try again in a moment.",
    proposal: { source: "claw new", isKeeping: false },
  });
  server.intercept = () => null;
  await workspace.keep();
  expect(session().version).toBe(2);
});

// ---- results that were read ----

test("a failure counts as read once its project is open, and only then", async () => {
  await started();
  server.send(
    state("failed", { job: JOB_2, project: ARM, reason: "Limit" }),
    state("stopped"),
    text("Half", true),
  );
  expect(server.receivedOf("job.dismiss")).toEqual([dismissed(JOB)]);
  expect(session().job).toMatchObject({ state: "stopped", text: "Half" }); // still on screen
  await seconds(60);
  expect(server.receivedOf("job.dismiss")).toHaveLength(1);
  await workspace.open(ARM);
  expect(server.receivedOf("job.dismiss")).toEqual([dismissed(JOB), dismissed(JOB_2)]);
  expect(session().job?.reason).toBe("Limit");
});

test("an answer without a change counts as read after a while", async () => {
  await started();
  server.send(state("done"), text("It is 60 mm wide.", true));
  await seconds(5);
  expect(server.receivedOf("job.dismiss")).toEqual([]);
  await seconds(5);
  expect(server.receivedOf("job.dismiss")).toEqual([dismissed(JOB)]);
});

test("after a reconnect `done` comes before the change, which must not count as read", async () => {
  await started();
  server.send(state("done"), text("Done.", true));
  await seconds(3);
  server.send(proposal("claw new"));
  await seconds(60);
  expect(session().proposal?.source).toBe("claw new");
  expect(server.receivedOf("job.dismiss")).toEqual([]);
});

test("a line that breaks between `done` and the change does not cost the change", async () => {
  await started();
  server.send(state("done"), text("Done.", true)); // after a reconnect, cut before the change
  await seconds(2);
  server.isUp = false;
  server.drop();
  await seconds(60);
  server.isUp = true;
  await seconds(15);
  expect(server.received).toEqual([]); // the server still has it
  server.send(state("done"), text("Done.", true), proposal("claw new"));
  await seconds(60);
  expect(session().proposal?.source).toBe("claw new");
  expect(server.received).toEqual([]);
});

test("an answer without a change counts as read after the next connection too", async () => {
  await started();
  server.send(state("done"), text("It is 60 mm wide.", true));
  server.drop();
  await seconds(40); // the server takes its time, so nobody knows yet what it still has
  expect(server.received).toEqual([]);
  server.send(state("done"), text("It is 60 mm wide.", true));
  await seconds(9);
  expect(server.received).toEqual([]);
  await seconds(1);
  expect(server.receivedOf("job.dismiss")).toEqual([dismissed(JOB)]);
});

test("a change that was read does not count as dealt with when another project is opened and closed", async () => {
  await proposed();
  await workspace.open(ARM);
  await seconds(60);
  await workspace.open(CLAW);
  await seconds(60);
  expect(session().proposal?.source).toBe("claw new");
  expect(server.receivedOf("job.dismiss")).toEqual([]);
});

// ---- tool calls ----

test("a tool call is answered, also for a project that is not open", async () => {
  await started();
  await workspace.open(ARM);
  server.send(toolCall());
  await seconds(0);
  expect(server.received).toEqual([{ type: "tool.result", call_id: CALL, ok: true, report }]);
  expect(runDesign).toHaveBeenCalledExactlyOnceWith(CLAW, "new");
});

test("an engine error goes back to the assistant", async () => {
  const error: EngineError = { kind: "build", message: ODD, line: 3 };
  runDesign.mockRejectedValue(error);
  await started();
  server.send(toolCall());
  await seconds(0);
  expect(server.received).toEqual([{ type: "tool.result", call_id: CALL, ok: false, error }]);
});

test("a call that comes again while it runs is run once and answered once", async () => {
  const run = Promise.withResolvers();
  runDesign.mockReturnValue(run.promise);
  await started();
  server.send(toolCall(), toolCall());
  run.resolve({ report, glb: "" });
  await seconds(0);
  expect(runDesign).toHaveBeenCalledOnce();
  expect(server.received).toHaveLength(1);
});

test("an answer that got ready while the connection was away goes out on the new one, once", async () => {
  const run = Promise.withResolvers();
  runDesign.mockReturnValue(run.promise);
  await started();
  server.send(toolCall());
  server.drop();
  run.resolve({ report, glb: "" });
  await seconds(1);
  server.send(toolCall()); // the server asks again
  await seconds(0);
  expect(server.received).toEqual([{ type: "tool.result", call_id: CALL, ok: true, report }]);
  expect(runDesign).toHaveBeenCalledOnce();
});

test("a call from before a reconnect that is still running is answered on the new connection", async () => {
  const run = Promise.withResolvers();
  runDesign.mockReturnValue(run.promise);
  await started();
  server.send(toolCall());
  server.drop();
  await seconds(1);
  server.send(toolCall());
  expect(server.received).toEqual([]);
  run.resolve({ report, glb: "" });
  await seconds(0);
  expect(server.received).toHaveLength(1);
  expect(runDesign).toHaveBeenCalledOnce();
});

test("an answer that got lost on its way is given again without another run", async () => {
  await started();
  server.send(toolCall());
  await seconds(0);
  server.received = [];
  server.drop();
  await seconds(1);
  server.send(toolCall());
  await seconds(0);
  expect(server.received).toHaveLength(1);
  expect(runDesign).toHaveBeenCalledOnce();
});

// ---- settings ----

const OTHER = "http://100.101.102.103:8787";

test("another address asks first if something would leave the screen, and then starts afresh", async () => {
  await proposed();
  workspace.type("my long message");
  await workspace.open(ARM);
  server.send(state("running", { job: JOB_2, project: ARM }));
  expect(await workspace.leavesScreen(server.address)).toBeNull(); // the same server keeps it all
  server.address = OTHER;
  server.projects = [];

  expect(await workspace.leavesScreen(OTHER)).toBe(
    "This is another server. This leaves the screen: the open change in Claw, the typed message in Claw, the running job in Arm.",
  );
  expect(await workspace.leavesScreen("example.com")).toBeNull(); // the join tells what is wrong
  expect(workspace.getState().sessions[CLAW]).toMatchObject({ draft: "my long message", proposal: {} });
  expect(settings.url).not.toBe(OTHER);

  expect(await joinAgain(OTHER)).not.toHaveProperty("problem");
  expect(workspace.getState().sessions).toEqual({});
  await seconds(0);
  expect(server.openSockets).toBe(1);
  expect(workspace.getState()).toMatchObject({ connection: "on", openId: null, projects: [] });
});

test("another address needs no question if nothing is lost", async () => {
  await started();
  server.address = OTHER;
  expect(await workspace.leavesScreen(OTHER)).toBeNull();
  expect(await joinAgain(OTHER)).not.toHaveProperty("problem");
  await seconds(0);
  expect(workspace.getState()).toMatchObject({ connection: "on", openId: CLAW });
});

test("a new key keeps the open change and the typed message, and Keep does not name the old job", async () => {
  await proposed();
  workspace.type("my long message");
  server.close(1008); // the laptop was removed
  expect(await joinAgain()).not.toHaveProperty("problem");
  await seconds(60); // the server has nothing for the new key
  expect(session()).toMatchObject({ draft: "my long message", proposal: { source: "claw new" } });
  await workspace.keep();
  // The server refuses a job of another key with 400.
  expect(JSON.parse(server.lastRequest!.body)).toEqual({ base_version: 1, source: "claw new" });
  expect(session()).toMatchObject({ version: 2, source: "claw new", draft: "my long message" });
});

test("a job of the old key is not followed any more, and says so", async () => {
  await started();
  workspace.type("make it");
  workspace.send();
  server.send(state("running"));
  await workspace.open(ARM);
  workspace.type("for the arm");
  workspace.send();
  await joinAgain();
  await seconds(1);
  expect(session()).toMatchObject({ draft: "for the arm", isSending: false, notice: expect.stringMatching(/again/) });
  await workspace.open(CLAW);
  expect(session().job).toMatchObject({ state: "failed", reason: expect.stringMatching(/new key/) });
  expect(server.receivedOf("job.dismiss")).toEqual([]); // it means nothing to the server now
});

test("a message on its way does not stay there if the laptop joins meanwhile", async () => {
  await started();
  workspace.type("hello");
  workspace.send();
  server.isUp = false;
  server.drop();
  server.isUp = true;
  await joinAgain();
  server.isUp = false;
  await seconds(40);
  expect(session()).toMatchObject({ draft: "hello", isSending: false });
});

test("once the user has turned the 3D view, that is remembered", async () => {
  await started();
  expect(workspace.getState().knowsView).toBe(false);
  workspace.viewTurned();
  workspace.viewTurned();
  expect(workspace.getState().knowsView).toBe(true);
  expect(saved).toHaveLength(1);
  expect(saved[0]).toMatchObject({ knowsView: true, lastProject: CLAW, model: "opus" });
  workspace.stop();
  settings = { ...settings, knowsView: true };
  workspace = new Workspace({ runDesign, takePictures });
  await started();
  expect(workspace.getState().knowsView).toBe(true);
});

test("a removed laptop connects again after joining with a code", async () => {
  server.isRemoved = true;
  await started();
  expect(workspace.getState().connection).toBe("bad_key");
  expect(await joinAgain()).not.toHaveProperty("problem");
  await seconds(0);
  expect(workspace.getState()).toMatchObject({ connection: "on", openId: CLAW });
});

test("a late answer to the old key does not count against the new one", async () => {
  await started();
  let refuse!: () => void;
  const late = new Promise<void>((resolve) => (refuse = resolve));
  server.holdBack = late;
  void workspace.open(ARM);
  await seconds(0);
  server.holdBack = Promise.resolve();
  const oldKey = server.key;
  await joinAgain(); // the server forgets the old key
  await seconds(0);
  refuse();
  await seconds(0);
  expect(server.requests).toContain(`GET /projects/${ARM}`);
  expect(workspace.getState()).toMatchObject({ connection: "on", openId: CLAW });
  expect(server.key).not.toBe(oldKey);
});

test("a project that was still opening does not open on another server", async () => {
  await started();
  let answer!: () => void;
  server.holdBack = new Promise<void>((resolve) => (answer = resolve));
  void workspace.open(ARM);
  await seconds(0);
  settings.lastProject = null;
  server.holdBack = Promise.resolve();
  server.address = OTHER;
  const joining = joinAgain(OTHER);
  await seconds(0);
  expect(await joining).not.toHaveProperty("problem");
  answer();
  await seconds(0);
  expect(workspace.getState().openId).toBeNull();
});

test("joining the same server again keeps an open change", async () => {
  await proposed();
  expect(await joinAgain()).not.toHaveProperty("problem");
  await seconds(0);
  expect(workspace.getState().connection).toBe("on");
  expect(server.openSockets).toBe(1);
  expect(session().proposal?.source).toBe("claw new");
});

test("the key is not part of the state", async () => {
  await started();
  expect(JSON.stringify(workspace.getState())).not.toContain(server.key);
});

test("stop and start again leaves one connection", async () => {
  workspace.start();
  workspace.stop();
  await started();
  await seconds(60);
  expect(server.openSockets).toBe(1);
  workspace.stop();
  expect(server.openSockets).toBe(0);
});

// ---- the name, joining and the person ----

const CODE = "KD7FQX3MPW9T";
const CANT_REACH = "This laptop can't reach the team's server. Is Tailscale on and signed in? Vlad can add you.";
/** The laptop's commands and the requests of a join, in order. */
const joinLog = () => server.log.filter((entry) => /_join|forget_key|\/join|\/remove$/.test(entry));

test("a laptop without a name is asked for one first", async () => {
  settings = { ...settings, url: null, key: null, name: null };
  await started();
  expect(workspace.getState()).toMatchObject({ name: null, me: null, connection: "none" });
  expect(await workspace.saveName("  ")).toBe("Type your name first.");
  expect(workspace.getState().name).toBeNull();
  expect(await workspace.saveName(" Sam ")).toBeNull();
  expect(workspace.getState().name).toBe("Sam");
  expect(settings.name).toBe("Sam");
  workspace.stop();

  workspace = new Workspace({ runDesign, takePictures });
  await started();
  expect(workspace.getState().name).toBe("Sam");
});

test("a laptop with a key from before gets the Jetson's name to start from", async () => {
  settings = { ...settings, name: null };
  await started();
  expect(workspace.getState().name).toBeNull();
  expect(workspace.getState().me).toMatchObject({ name: "Vlad", position: "mentor", laptopId: LAPTOP, laptopName: "Vlad's laptop" });
  expect(server.requests).toContain("GET /me");
});

test("joining makes the key in Rust and the key is never in the state", async () => {
  settings = { ...settings, url: null, key: null, name: "Sam" };
  server.codes[CODE] = { name: "Sam Lee", position: "builder" };
  await started();
  expect(await workspace.checkCode(server.address, "kd7f qx3m pw9t")).toEqual({ name: "Sam Lee", position: "builder" });
  expect(await workspace.join(server.address, "kd7f qx3m pw9t")).not.toHaveProperty("problem");
  expect(joinLog()).toEqual(["POST /join", "begin_join", "POST /join", "finish_join"]);
  const [check, join] = server.joins;
  // Always the code as the server writes it, so the server and Rust only ever read a clean one.
  expect(check).toEqual({ code: "KD7F-QX3M-PW9T", check: true });
  expect(join).toEqual({ code: "KD7F-QX3M-PW9T", laptop_name: "Sam's laptop", key_hash: expect.stringMatching(/^[0-9a-f]{64}$/) });
  expect(settings.key).toMatch(/^[0-9a-f]{64}$/);
  expect(settings.url).toBe(server.address);
  await seconds(0);
  expect(workspace.getState()).toMatchObject({ connection: "on", name: "Sam", me: { name: "Sam Lee", position: "builder", ai: false } });
  expect(JSON.stringify(workspace.getState())).not.toContain(settings.key);
  expect(laptop.pending).toBeNull();
});

test("a code and an address pasted with a comma or a word before them are sent clean", async () => {
  settings = { ...settings, url: null, key: null, name: "Sam" };
  server.codes[CODE] = { name: "Sam Lee", position: "builder" };
  await started();
  const address = `server ${server.address},`;
  expect(await workspace.checkCode(address, "KD7F–QX3M–PW9T,")).toEqual({ name: "Sam Lee", position: "builder" });
  expect(await workspace.leavesScreen(address)).toBeNull();
  expect(await workspace.join(address, "KD7F–QX3M–PW9T,")).not.toHaveProperty("problem");
  expect(server.joins.map(({ code }) => code)).toEqual(["KD7F-QX3M-PW9T", "KD7F-QX3M-PW9T"]);
  expect(settings.url).toBe(server.address);
});

test("text that can't be a code is told by the app, and nothing is sent", async () => {
  settings = { ...settings, url: null, key: null, name: "Sam" };
  await started();
  const before = server.requests.length;
  for (const typed of ["KD7F-QX3M", "FTC CAD invite for Ana Cruz: server 100.104.22.23, works once"]) {
    expect(await workspace.checkCode(server.address, typed)).toEqual({ problem: NOT_A_CODE, field: "code" });
    expect(await workspace.join(server.address, typed)).toEqual({ problem: NOT_A_CODE, field: "code" });
  }
  expect(server.requests.length).toBe(before);
  expect(joinLog()).toEqual([]);
});

test("a cut-off join is sent again with the same hash", async () => {
  settings = { ...settings, url: null, key: null, name: "Sam" };
  server.codes[CODE] = { name: "Sam Lee", position: "builder" };
  await started();
  server.intercept = (request) => (request === "POST /join" ? "lost" : null);
  expect(await workspace.join(server.address, CODE)).toEqual({ problem: CANT_REACH, field: "address" });
  expect(laptop.pending).not.toBeNull();
  expect(settings.key).toBeNull();
  server.intercept = () => null;
  expect(await workspace.join(server.address, "KD7F-QX3M-PW9T")).not.toHaveProperty("problem");
  const [first, again] = server.joins;
  expect(again.key_hash).toBe(first.key_hash);
  expect(joinLog()).toEqual(["begin_join", "POST /join", "begin_join", "POST /join", "finish_join"]);
  await seconds(0);
  expect(workspace.getState()).toMatchObject({ connection: "on", me: { name: "Sam Lee" } });
});

test("a laptop that had a key sends it as old_key", async () => {
  const oldKey = server.key;
  server.codes[CODE] = { name: "Sam Lee", position: "builder" };
  await started();
  expect(await workspace.join(server.address, CODE)).not.toHaveProperty("problem");
  expect(server.joins[0]).toMatchObject({ laptop_name: "Vlad's laptop", old_key: oldKey });
  await seconds(0);
  expect(workspace.getState()).toMatchObject({ connection: "on", me: { name: "Sam Lee" } });
  expect(server.key).not.toBe(oldKey); // the server removed its laptop entry

  // Never to another server: the key is this one's.
  server.address = "http://100.101.102.103:8787";
  server.codes.ABCD1234EFGH = { name: "Sam Lee", position: "builder" };
  const keyNow = settings.key;
  expect(await workspace.join(server.address, "ABCD-1234-EFGH")).not.toHaveProperty("problem");
  expect(server.joins[1]).not.toHaveProperty("old_key");
  expect(JSON.stringify(server.joins[1])).not.toContain(keyNow);
});

test("a join gives who joined as the server answered, with the laptop name it picked", async () => {
  settings = { ...settings, url: null, key: null, name: "Sam" };
  await started();
  const answer = { name: "Sam Lee", position: "builder", ai: false, is_owner: false, laptop_name: "Sam's laptop 2" };
  server.intercept = (request) => (request === "POST /join" ? json(200, answer) : null);
  expect(await workspace.join(server.address, CODE)).toEqual({ name: "Sam Lee", position: "builder", laptopName: "Sam's laptop 2" });
  expect(JSON.parse(server.lastRequest!.body).laptop_name).toBe("Sam's laptop"); // what was asked for
});

test("this laptop's name on one server never goes to another one", async () => {
  settings = { ...settings, name: "Vlad" };
  server.person = { ...server.person, laptop_name: "Vlad's laptop 2" };
  await started();
  expect(workspace.getState().me?.laptopName).toBe("Vlad's laptop 2");
  server.codes[CODE] = { name: "Vlad", position: "mentor" };
  expect(await workspace.join(server.address, CODE)).not.toHaveProperty("problem");
  expect(server.joins.at(-1).laptop_name).toBe("Vlad's laptop 2"); // the same server keeps it

  server.address = OTHER;
  server.codes.ABCD1234EFGH = { name: "Vlad", position: "mentor" };
  expect(await workspace.join(OTHER, "ABCD-1234-EFGH")).not.toHaveProperty("problem");
  expect(server.joins.at(-1).laptop_name).toBe("Vlad's laptop"); // made from the name, as on a first join
  server.codes.ABCD1234EFGJ = { name: "Vlad", position: "mentor" };
  expect(await workspace.join(OTHER, "ABCD-1234-EFGJ", " Shop laptop ")).toMatchObject({ laptopName: "Shop laptop" }); // chosen
});

test("an unreachable server is a problem of the address, not a wrong code", async () => {
  settings = { ...settings, url: null, key: null, name: "Sam" };
  server.codes[CODE] = { name: "Sam Lee", position: "builder" };
  await started();
  for (const cut of ["down", "no Tailscale", "silent"]) {
    server.isUp = cut !== "down";
    server.hasTailscale = cut !== "no Tailscale";
    server.intercept = (request) => (cut === "silent" && request === "POST /join" ? "silent" : null);
    const asked = Promise.all([workspace.checkCode(server.address, CODE), workspace.join(server.address, CODE)]);
    await seconds(20);
    expect(await asked, cut).toEqual([
      { problem: CANT_REACH, field: "address" },
      { problem: CANT_REACH, field: "address" },
    ]);
    expect(laptop.pending, cut).not.toBeNull(); // the code may still be good
  }
  expect(joinLog()).not.toContain("cancel_join");
  expect(await workspace.join("example.com", CODE)).toEqual({ problem: "Not that one.", field: "address" });
});

test("a definite no drops the join's key and says why under the code", async () => {
  settings = { ...settings, url: null, key: null, name: "Sam" };
  await started();
  expect(await workspace.checkCode(server.address, CODE)).toEqual({ problem: WRONG_CODE, field: "code" });
  laptop.refuses.cancel_join = "Windows could not remove the key. Try again.";
  expect(await workspace.join(server.address, CODE)).toEqual({ problem: WRONG_CODE, field: "code" });
  expect(joinLog()).toEqual(["POST /join", "begin_join", "POST /join", "cancel_join"]);
  expect(await workspace.join(server.address, CODE)).toEqual({ problem: WRONG_CODE, field: "code" });
  expect(laptop.pending).toBeNull();
  expect(settings.key).toBeNull();
});

test("a wait or a refused address keeps the join's key for the same code", async () => {
  settings = { ...settings, url: null, key: null, name: "Sam" };
  await started();
  const at = new Date(Date.now() + 600_000);
  const hashes = new Set<string>();
  for (const [status, body] of [
    [429, { error: "Too many wrong codes from this laptop. Try again at 10:40.", problem: "too_many", at: at.toISOString() }],
    [403, { error: "This address can't join." }],
    [503, { error: "The server had a problem." }],
  ] as const) {
    server.intercept = (request) => (request === "POST /join" ? json(status, body) : null);
    const answer = await workspace.join(server.address, CODE);
    expect((answer as JoinProblem).field, String(status)).toBe({ 429: "code", 403: "address", 503: undefined }[status]);
    expect(laptop.pending, String(status)).not.toBeNull();
    hashes.add(JSON.parse(server.lastRequest!.body).key_hash);
  }
  expect(joinLog()).not.toContain("cancel_join");
  expect(hashes.size).toBe(1);
});

test("a second press while a join is out does nothing", async () => {
  settings = { ...settings, url: null, key: null, name: "Sam" };
  server.codes[CODE] = { name: "Sam Lee", position: "builder" };
  await started();
  const first = workspace.join(server.address, CODE);
  const second = workspace.join(server.address, CODE);
  expect(await second).not.toHaveProperty("problem");
  expect(await first).not.toHaveProperty("problem");
  expect(joinLog()).toEqual(["begin_join", "POST /join", "finish_join"]);
});

test("a me message changes what may be done without a restart", async () => {
  await started();
  workspace.type("make it");
  expect(whyNotSend(workspace.getState())).toBeNull();
  server.sendMe({ position: "none" });
  expect(whyNotSend(workspace.getState())).toBe("Builders and up can use the AI. Your position: No position yet.");
  workspace.send();
  expect(server.receivedOf("job.start")).toEqual([]);
  // What GET /me added stays: the message is about the same person.
  expect(workspace.getState().me).toMatchObject({ position: "none", laptopId: LAPTOP, laptops: [{ id: LAPTOP }] });
  server.sendMe({ position: "builder" });
  expect(whyNotSend(workspace.getState())).toBeNull();
});

test("with the AI off, sending says why", async () => {
  await started();
  workspace.type("make it");
  server.sendMe({ ai: false });
  expect(whyNotSend(workspace.getState())).toBe(AI_OFF);
  workspace.send();
  expect(server.receivedOf("job.start")).toEqual([]);
});

test("a me message that changes the position or the AI loads the team again, if it was loaded", async () => {
  await started();
  server.sendMe({ name: "Vlad K." });
  await seconds(0);
  expect(server.requests).not.toContain("GET /team");
  await workspace.refreshTeam();
  expect(workspace.getState().team).toMatchObject({ isMentor: true, people: [{ name: "Vlad" }] });
  server.team = { is_mentor: false, people: [{ id: LAPTOP, name: "Vlad", position: "builder", is_owner: true }] };
  server.sendMe({ laptop_name: "Desk" });
  await seconds(0);
  expect(workspace.getState().team?.isMentor).toBe(true);
  server.sendMe({ position: "builder" });
  await seconds(0);
  expect(workspace.getState().team).toEqual({ isMentor: false, people: [{ id: LAPTOP, name: "Vlad", position: "builder", isOwner: true }] });
});

test("the team's changes give the server's sentence, or null", async () => {
  await started();
  expect(await workspace.invite("Ana Cruz", "lead")).toMatchObject({ code: "KD7F-QX3M-PW9T", name: "Ana Cruz", position: "lead" });
  expect(JSON.parse(server.lastRequest!.body)).toEqual({ name: "Ana Cruz", position: "lead" });
  expect(await workspace.setPosition("p1", "builder")).toBeNull();
  expect(server.lastRequest!.url).toMatch(/\/team\/people\/p1\/position$/);
  server.intercept = (request) => (request.startsWith("POST") ? json(403, { error: "Only mentors can change the team. Your position: Builder." }) : null);
  expect(await workspace.aiOff("p1")).toBe("Only mentors can change the team. Your position: Builder.");
  expect(await workspace.newCode("p1")).toBe("Only mentors can change the team. Your position: Builder.");
  expect(workspace.getState().connection).toBe("on");
});

test("a refused team change loads the team again, if it was loaded, so the list is not left out of date", async () => {
  await started();
  await workspace.refreshTeam();
  expect(workspace.getState().team?.people).toHaveLength(1);
  // Another mentor removed this person a moment ago.
  server.team = { is_mentor: true, people: [] };
  server.intercept = (request) => (request.startsWith("POST") ? json(404, { error: "Nobody like that is on the team." }) : null);
  expect(await workspace.newCode("p1")).toBe("Nobody like that is on the team.");
  await vi.waitFor(() => expect(workspace.getState().team?.people).toEqual([]));
  server.team = { is_mentor: true, people: [{ id: LAPTOP, name: "Vlad", position: "mentor", is_owner: true }] };
  expect(await workspace.setPosition("p1", "lead")).toBe("Nobody like that is on the team.");
  await vi.waitFor(() => expect(workspace.getState().team?.people).toHaveLength(1));
});

test("a removed laptop hears that it was removed", async () => {
  await started();
  server.isRemoved = true;
  expect(await workspace.invite("Ana Cruz", "builder")).toBe(REMOVED_HERE);
  expect(workspace.getState().connection).toBe("bad_key");
  expect(whyNotSend(workspace.getState())).toBe(REMOVED_HERE);
  expect(session().notice).toBeUndefined(); // nothing was on its way
  workspace.stop();

  // A team change in the moment of the removal answers 403 with the same sentence.
  server.isRemoved = false;
  workspace = new Workspace({ runDesign, takePictures });
  await started();
  server.intercept = (request) => (request.startsWith("POST /team") ? json(403, { error: REMOVED }) : null);
  expect(await workspace.removePerson("p1")).toBe(REMOVED_HERE);
  expect(workspace.getState().connection).toBe("bad_key");
  expect(whyNotSend(workspace.getState())).toBe(REMOVED_HERE);
});

test("removing this laptop forgets its key and keeps the name", async () => {
  settings = { ...settings, name: "Vlad" };
  await started();
  expect(await workspace.removeThisLaptop()).toBeNull();
  expect(joinLog()).toEqual([`POST /me/laptops/${LAPTOP}/remove`, "forget_key"]);
  expect(settings).toMatchObject({ key: null, name: "Vlad", url: server.address });
  expect(workspace.getState()).toMatchObject({ connection: "none", name: "Vlad", me: null, team: null, hasKey: false });

  // Without the server's yes the key stays.
  settings = { ...settings, key: "right-key" };
  server.isRemoved = false;
  server.log = [];
  workspace = new Workspace({ runDesign, takePictures });
  await started();
  server.intercept = (request) => (request.endsWith("/remove") ? "unreachable" : null);
  expect(await workspace.removeThisLaptop()).toBe("The server can't be reached.");
  expect(joinLog()).not.toContain("forget_key");
  expect(workspace.getState()).toMatchObject({ connection: "on", hasKey: true });
});

// ---- steps, times and usage ----

test("every answered tool call is a step of its job, once", async () => {
  await started();
  workspace.type("make it");
  workspace.send();
  server.send(state("queued"), state("running"), toolCall());
  await seconds(0);
  runDesign.mockRejectedValueOnce({ kind: "build", message: "x", line: 1 } satisfies EngineError);
  server.send(toolCall("run_design", "a91c3e7d-6b24-4c58-8f10-5d2e7a9b4c37", "bad"));
  await seconds(0);
  server.send(toolCall("take_pictures", "a91c3e7d-6b24-4c58-8f10-5d2e7a9b4c38"), toolCall());
  await seconds(120);
  server.send(state("done"));
  const { job } = session();
  expect(job!.steps.map(({ tool, isOk, pictures }) => [tool, isOk, pictures])).toEqual([
    ["run_design", true, 0],
    ["run_design", false, 0],
    ["take_pictures", true, 1],
  ]);
  expect(job!.model).toBe("opus");
  expect(job!.startedAt).toBeGreaterThan(0);
});

test("steps go to their own project", async () => {
  await started();
  server.send(state("running"));
  await workspace.open(ARM);
  server.send(state("running", { job: JOB_2, project: ARM }), toolCall());
  await seconds(0);
  expect(session().job!.steps).toEqual([]);
  expect(workspace.getState().sessions[CLAW].job!.steps).toHaveLength(1);
});

const usageRequests = () => server.requests.filter((request) => request === "GET /usage").length;

test("the usage is asked for after connecting and for the list, and not on a timer", async () => {
  await started();
  expect(usageRequests()).toBe(1);
  expect(workspace.getState().usage).toMatchObject({ plans: server.usage, receivedAt: Date.now() });
  for (let i = 0; i < 20; i++) {
    await seconds(30);
    server.ping();
  }
  expect(usageRequests()).toBe(1);
  void workspace.refreshUsage(); // the list of models opens
  await seconds(0);
  expect(usageRequests()).toBe(2);
});

test("a refusal at FTC CAD's share asks for the usage again, and keeps the refusal to say it later", async () => {
  await started();
  workspace.type("make a plate");
  const before = usageRequests();
  workspace.send();
  const refusal = { kind: "share_used", cli: "claude", share: 50, window: "week", model: null, used: 50, resets_at: new Date(Date.now() + 60_000).toISOString() } as const;
  server.send({ type: "error", message: "FTC CAD has used its 50% of Claude this week.", refusal });
  await seconds(0);
  expect(usageRequests()).toBe(before + 1);
  expect(session().refusal).toEqual(refusal);
  // Another refusal, or typing, takes it away with its sentence.
  workspace.type("make a plate with a hole");
  expect(session()).toMatchObject({ notice: undefined, refusal: undefined });
  // A refusal for another reason asks for nothing.
  workspace.send();
  server.send({ type: "error", message: "This project already has a job running." });
  await seconds(0);
  expect(usageRequests()).toBe(before + 1);
  expect(session().refusal).toBeUndefined();
});

const aged = (age_s: number | null) =>
  plansNow().map((plan) => ({ ...plan, age_s, ...(age_s === null && { checked_at: null, limits: [] }) }));

test.for([[null], [301]])("if the server's numbers are old (%s), it is asked twice more, and not again", async ([age]) => {
  server.usage = aged(age);
  await started();
  expect(usageRequests()).toBe(1);
  await seconds(3);
  expect(usageRequests()).toBe(2);
  await seconds(10);
  expect(usageRequests()).toBe(3);
  await seconds(30);
  expect(usageRequests()).toBe(3);
});

test("it stops asking as soon as the numbers are new", async () => {
  server.usage = aged(null);
  await started();
  server.usage = aged(2);
  await seconds(3);
  expect(workspace.getState().usage!.plans[0].age_s).toBe(2);
  await seconds(30);
  expect(usageRequests()).toBe(2);
});

test("after a job it asks until the numbers are from after its end", async () => {
  await started();
  workspace.type("make it");
  workspace.send();
  server.send(state("queued"), state("running"), state("done"));
  await seconds(0);
  expect(usageRequests()).toBe(2); // read 4 minutes ago, before the job ended
  await seconds(2);
  const [claude, gpt] = plansNow();
  server.usage = [{ ...claude, age_s: 1 }, gpt]; // the job ran on Claude
  await seconds(1);
  expect(usageRequests()).toBe(3);
  await seconds(30);
  expect(usageRequests()).toBe(3);
  server.send(state("done")); // once more, after a reconnect for example
  await seconds(30);
  expect(usageRequests()).toBe(3);
});

test("a usage that can't be read leaves the last one, and does not disturb anything else", async () => {
  await started();
  const last = workspace.getState().usage;
  server.intercept = (request) => (request === "GET /usage" ? json(500, { error: "Broken." }) : null);
  await workspace.refreshUsage();
  expect(workspace.getState().usage).toBe(last);
  workspace.stop();

  workspace = new Workspace({ runDesign, takePictures });
  server.usage = null; // a server that does not know it
  server.intercept = () => null;
  await started();
  expect(workspace.getState()).toMatchObject({ usage: null, connection: "on", openId: CLAW });
  server.requests = [];
  await seconds(30);
  expect(usageRequests()).toBe(0);
  // Nor when the list opens or a job ends (both call this), until the next connection.
  await workspace.refreshUsage();
  expect(usageRequests()).toBe(0);
  server.drop();
  await seconds(2);
  expect(workspace.getState().connection).toBe("on");
  expect(usageRequests()).toBe(1);
  await workspace.refreshUsage();
  expect(usageRequests()).toBe(1);
});
