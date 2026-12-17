import { afterEach, beforeEach, expect, test, vi } from "vitest";
import type { EngineError } from "../lib/engine";
import type { JobState, ServerMessage } from "../lib/protocol";
import type { Choices, Settings } from "../lib/settings";
import { ARM, CLAW, FakeServer, JOB, JOB_2, MODELS, REPORT as report, json, savedSettings } from "../testingServer";
import { shownSource } from "./session";
import { CONFLICT, Workspace, openSession, whyNotSend } from "./workspace";

const CALL = "a91c3e7d-6b24-4c58-8f10-5d2e7a9b4c36";
const ODD = 'Say "hi"\nto the café 🤖 </script>';

const dismissed = (job_id: string) => ({ type: "job.dismiss", job_id });

let server: FakeServer;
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
  settings = savedSettings(server);
  saved = [];
  server.install((command, args) => {
    if (command === "load_settings") return { ...settings };
    if (command === "save_choices") return void saved.push(args.choices);
    if (command === "save_server") {
      if (args.address === "example.com") throw "Not that one.";
      settings = { ...settings, url: args.address, key: args.key ?? settings.key };
      return { ...settings };
    }
    throw new Error(`unexpected command ${command}`);
  });
  runDesign.mockReset().mockImplementation(async (_, source) => ({ report, glb: source }));
  takePictures.mockReset().mockResolvedValue([{ view: "iso", png_base64: "aaaa" }]);
  workspace = new Workspace({ runDesign, takePictures });
});

afterEach(() => {
  workspace.stop();
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

const seconds = (count: number) => vi.advanceTimersByTimeAsync(count * 1000);
async function started() {
  workspace.start();
  await seconds(0);
}
const session = () => openSession(workspace.getState())!;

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
  expect(workspace.getState().models).toEqual(MODELS);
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
  expect(workspace.getState()).toMatchObject({ openId: CLAW, models: MODELS });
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
  expect(saved).toEqual([{ lastProject: ARM, model: "opus", effort: "high" }]);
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
  void workspace.open(ARM);
  expect(session().source).toBe("arm 2"); // at once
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

test("a project with an open change or a running job keeps its version when it is opened again", async () => {
  await started();
  server.send(state("running"));
  await workspace.open(ARM);
  server.projects[0].versions.push("from the other laptop");
  await workspace.open(CLAW);
  await seconds(0);
  expect(session()).toMatchObject({ version: 1, source: "claw 1", newer: { n: 2 } });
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
  expect(saved.at(-1)).toEqual({ lastProject: CLAW, model: "gpt-6.2-sol", effort: "max" });
});

test("a remembered model that is gone is not replaced by another", async () => {
  settings = { ...settings, model: "opus-4", effort: "turbo" };
  await started();
  expect(workspace.getState()).toMatchObject({ model: null, effort: "high" });
  expect(whyNotSend(workspace.getState())).toBe("Pick a model.");
});

test("a model that disappears while the app runs is not replaced either", async () => {
  await started();
  server.models = [MODELS[1]];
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
  expect(session()).toMatchObject({ draft: "hello", isSending: false });
  expect(whyNotSend(workspace.getState())).toMatch(/key/);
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

test("a 409 keeps the change open, and after Undo the other laptop's version is offered", async () => {
  await proposed();
  server.projects[0].versions.push("from the other laptop");
  await workspace.keep();
  expect(session()).toMatchObject({ notice: CONFLICT, proposal: { source: "claw new", isKeeping: false } });
  expect(CONFLICT).toBe("This project changed on another laptop. Your change was not saved over it.");
  expect(shownSource(session())).toBe("claw new");
  await workspace.keep();
  expect(session().notice).toBe(CONFLICT);
  expect(server.projects[0].versions).toEqual(["claw 1", "from the other laptop"]);
  expect(whyNotSend(workspace.getState())).toBe("Keep or undo the change first.");
  await workspace.undo();
  expect(session()).toMatchObject({ version: 1, source: "claw 1", newer: { n: 2 } });
  expect(session().notice).toBeUndefined();
  workspace.getLatest();
  expect(session()).toMatchObject({ version: 2, source: "from the other laptop" });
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

test("a new address starts afresh", async () => {
  await proposed();
  server.address = "http://jetson:8787";
  server.key = "other-key";
  server.projects = [];
  expect(await workspace.saveServer("http://jetson:8787", "other-key")).toBeNull();
  expect(workspace.getState().sessions).toEqual({});
  await seconds(0);
  expect(server.openSockets).toBe(1);
  expect(workspace.getState()).toMatchObject({ connection: "on", openId: null, projects: [] });
});

test("a refused address is told in plain words and changes nothing", async () => {
  await started();
  expect(await workspace.saveServer("example.com", "")).toBe("Not that one.");
  expect(workspace.getState()).toMatchObject({ connection: "on", openId: CLAW });
  expect(server.attempts).toBe(1);
});

test("a corrected key connects again after a bad one", async () => {
  settings.key = "old-key";
  await started();
  expect(workspace.getState().connection).toBe("bad_key");
  expect(await workspace.saveServer(server.address, server.key)).toBeNull();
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
  server.key = "new-key";
  await workspace.saveServer(server.address, "new-key");
  await seconds(0);
  refuse();
  await seconds(0);
  expect(server.lastRequest?.headers.authorization).toBe(`Bearer ${oldKey}`);
  expect(workspace.getState()).toMatchObject({ connection: "on", openId: CLAW });
});

test("a project that was still opening does not open on another server", async () => {
  await started();
  let answer!: () => void;
  server.holdBack = new Promise<void>((resolve) => (answer = resolve));
  void workspace.open(ARM);
  await seconds(0);
  settings.lastProject = null;
  await workspace.saveServer("http://jetson:8787", "other-key");
  answer();
  await seconds(0);
  expect(workspace.getState().openId).toBeNull();
});

test("saving the same settings again keeps an open change", async () => {
  await proposed();
  expect(await workspace.saveServer(server.address, "")).toBeNull();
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
