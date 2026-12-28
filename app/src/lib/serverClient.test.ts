import { afterEach, beforeEach, expect, test, vi } from "vitest";
import { CHANNEL, CORE_HEX, FakeServer, MODELS, json, plansNow } from "../testingServer";
import type { JobStart, ServerMessage, ToolResult } from "./protocol";
import { JoinError, ServerClient, ServerError, checkCode, joinTeam } from "./serverClient";

const PROJECT = "0b7e9c3a-52d1-4f8e-a6b4-7c2d9e1f3a85";
const JOB = "4f6b1c52-8a0e-4d2b-9c7a-3e5d1b9f2a60";
const CALL = "a91c3e7d-6b24-4c58-8f10-5d2e7a9b4c36";
const ODD = 'Say "hi"\nto the café 🤖 </script>';

const start: JobStart = {
  type: "job.start",
  project_id: PROJECT,
  base_version: 1,
  message: ODD,
  model: "opus",
  effort: "high",
};
const result: ToolResult = {
  type: "tool.result",
  call_id: CALL,
  ok: false,
  error: { kind: "build", message: ODD, line: 2 },
};
const CORE_HEX_FILES = CORE_HEX.offers;
const running: ServerMessage = { type: "job.state", job_id: JOB, project_id: PROJECT, state: "running" };

let server: FakeServer;
let client: ServerClient;
let messages: ServerMessage[];

beforeEach(() => {
  vi.useFakeTimers();
  vi.stubGlobal("window", globalThis);
  server = new FakeServer();
  server.install();
  client = new ServerClient({ url: server.address, key: server.key });
  messages = [];
  client.on((message) => messages.push(message));
});

afterEach(() => {
  client.close();
  vi.useRealTimers();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

const seconds = (count: number) => vi.advanceTimersByTimeAsync(count * 1000);
async function connected() {
  client.connect();
  await seconds(0);
  expect(client.status).toBe("on");
}

test("it connects with the key and passes messages on, without those that it can't read", async () => {
  const log = vi.spyOn(console, "error").mockReturnValue();
  expect(client.status).toBe("off");
  await connected();
  server.send(running, { type: "job.news" } as any, { ...running, state: 5 } as any, {
    type: "job.text",
    job_id: JOB,
    text: ODD,
  });
  server.sendRaw({ type: "Binary", data: [1] });
  expect(messages).toEqual([running, { type: "job.text", job_id: JOB, text: ODD }]);
  // What it could not read is in the log, without what it said.
  expect(log.mock.calls).toEqual([
    ["The server sent a message that this app can't read: job.news"],
    ["The server sent a message that this app can't read: job.state"],
  ]);
});

test("a tool call that can't be read is answered, or the assistant would wait forever", async () => {
  vi.spyOn(console, "error").mockReturnValue();
  await connected();
  server.send({ type: "tool.call", call_id: CALL, job_id: JOB, source: 5 } as any);
  expect(server.received).toEqual([
    {
      type: "tool.result",
      call_id: CALL,
      ok: false,
      error: { kind: "bad_call", message: "The app can't read this call. Update the app and the server.", line: null },
    },
  ]);
  server.send({ type: "tool.call", call_id: "x" } as any); // nothing to answer to
  expect(server.received).toHaveLength(1);
});

test("messages that come before the connection has its number are not lost", async () => {
  const opening = Promise.withResolvers<void>();
  server.connecting = opening.promise;
  client.connect();
  await seconds(0);
  server.send(running);
  opening.resolve();
  await seconds(0);
  expect(client.status).toBe("on");
  expect(messages).toEqual([running]);
});

test("it waits 1, 2, 4, 8 and then 15 seconds between its tries", async () => {
  server.isUp = false;
  client.connect();
  await seconds(0);
  expect(server.attempts).toBe(1);
  let count = 1;
  for (const wait of [1, 2, 4, 8, 15, 15, 15]) {
    await seconds(wait - 0.01);
    expect(server.attempts, `before ${wait} s`).toBe(count);
    await seconds(0.01);
    expect(server.attempts, `after ${wait} s`).toBe(++count);
  }
  expect(client.status).toBe("off");
});

test("it tells when it tries next, and tries at once when asked to", async () => {
  server.isUp = false;
  client.connect();
  await seconds(0);
  expect(client.nextTryAt).toBe(Date.now() + 1000);
  await seconds(1 + 2 + 4);
  expect(client.nextTryAt).toBe(Date.now() + 8000);
  const before = server.attempts;
  server.isUp = true;
  client.tryNow();
  await seconds(0);
  expect(server.attempts).toBe(before + 1);
  expect(client.status).toBe("on");
  expect(client.nextTryAt).toBeNull();
  client.tryNow(); // nothing to do
  await seconds(0);
  expect(server.attempts).toBe(before + 1);
});

test("after a connection that worked it starts again with 1 second", async () => {
  server.isUp = false;
  client.connect();
  await seconds(1 + 2 + 4);
  server.isUp = true;
  await seconds(8);
  expect(client.status).toBe("on");
  await seconds(30);
  server.drop();
  expect(client.status).toBe("off");
  await seconds(1);
  expect(client.status).toBe("on");
});

test("a server that takes connections and drops them at once is not asked every second", async () => {
  client.connect();
  await seconds(0);
  for (const wait of [1, 2, 4, 8, 15, 15]) {
    server.drop();
    await seconds(wait - 0.01);
    expect(client.status, `before ${wait} s`).toBe("off");
    await seconds(0.01);
    expect(client.status, `after ${wait} s`).toBe("on");
  }
});

test.for([
  ["the server stops (1012)", () => server.close(1012)],
  ["another connection takes over (1000)", () => server.close(1000)],
  ["the line breaks", () => server.drop()],
] as const)("it connects again when %s", async ([, end]) => {
  await connected();
  end();
  expect(client.status).toBe("off");
  await seconds(1);
  expect(client.status).toBe("on");
  expect(server.openSockets).toBe(1);
});

test("bad_key stops reconnecting", async () => {
  server.key = "another-key";
  client.connect();
  await seconds(0);
  expect(client.status).toBe("bad_key");
  await seconds(120);
  expect(server.attempts).toBe(1);
  expect(client.status).toBe("bad_key");
});

test("a laptop that was removed stops reconnecting (1008)", async () => {
  await connected();
  server.close(1008);
  expect(client.status).toBe("bad_key");
  await seconds(120);
  expect(server.attempts).toBe(1);
});

test("a 401 on any request counts as a bad key too, and ends the connection", async () => {
  await connected();
  server.key = "another-key";
  await expect(client.models()).rejects.toMatchObject({ status: 401 });
  expect(client.status).toBe("bad_key");
  expect(server.isConnected).toBe(false);
  await seconds(120);
  expect(server.attempts).toBe(1);
});

test("a busy server (503) does not look like a bad key", async () => {
  await connected();
  server.intercept = () => json(503, { error: "The server is busy. Try again in a moment." });
  await expect(client.models()).rejects.toMatchObject({
    status: 503,
    message: "The server is busy. Try again in a moment.",
  });
  expect(client.status).toBe("on");
});

test("50 seconds without anything, pings included, count as a dead connection", async () => {
  await connected();
  for (let i = 0; i < 5; i++) {
    await seconds(20);
    server.ping();
  }
  expect(server.attempts).toBe(1);
  await seconds(49);
  expect(client.status).toBe("on");
  await seconds(1);
  expect(client.status).toBe("off");
  expect(server.openSockets).toBe(0); // the old one is closed, not left behind
  await seconds(1);
  expect(client.status).toBe("on");
  expect(server.attempts).toBe(2);
});

test("a try that nobody answers is given up after 20 seconds, and closed if it still works later", async () => {
  const opening = Promise.withResolvers<void>();
  server.connecting = opening.promise;
  client.connect();
  await seconds(20);
  server.connecting = Promise.resolve();
  await seconds(1);
  expect(client.status).toBe("on");
  expect(server.openSockets).toBe(2);
  opening.resolve();
  await seconds(0);
  expect(server.openSockets).toBe(1);
  server.send(running);
  expect(messages).toEqual([running]);
});

test("what is sent arrives unchanged", async () => {
  await connected();
  client.send(start);
  client.send(result);
  expect(server.received).toEqual([start, result]);
});

test("a job.start without a connection is refused at once, and never sent later", async () => {
  client.send(start);
  expect(messages).toEqual([{ type: "error", message: expect.stringMatching(/can't be reached.*not sent/) }]);
  await connected();
  await seconds(60);
  expect(server.received).toEqual([]);
});

test("a tool result and a dismissal wait for the next connection, and go out once", async () => {
  const dismiss = { type: "job.dismiss", job_id: JOB } as const;
  client.send(result);
  client.send(result);
  client.send(dismiss);
  expect(messages).toEqual([]);
  await connected();
  expect(server.received).toEqual([result, dismiss]);
  client.send(result); // the server asked again before it had read the answer
  expect(server.received).toHaveLength(2);
  server.drop();
  await seconds(1);
  expect(server.received).toHaveLength(2); // they don't wait any more
});

test("on a new connection a result can go out again, because the first one may be lost", async () => {
  await connected();
  client.send(result);
  server.drop();
  await seconds(1);
  expect(server.received).toEqual([result]);
  client.send(result);
  expect(server.received).toEqual([result, result]);
});

test("a result that can't be written waits for the next connection", async () => {
  await connected();
  server.failsToWrite = true;
  client.send(result);
  await seconds(0);
  expect(client.status).toBe("off");
  expect(server.received).toEqual([]);
  await seconds(1);
  expect(server.received).toEqual([result]);
});

test("a job.start that can't be written is not sent again", async () => {
  await connected();
  server.failsToWrite = true;
  client.send(start);
  await seconds(60);
  expect(server.received).toEqual([]);
});

test("what an older connection still says does not count", async () => {
  await connected();
  const speak = server.oldestSocket();
  for (let i = 0; i < 2; i++) await seconds(25); // nothing came, so there is a new connection
  await seconds(1);
  expect(client.status).toBe("on");
  speak({ type: "Text", data: JSON.stringify(running) });
  speak({ type: "Close", data: { code: 1008, reason: "" } });
  expect(messages).toEqual([]);
  expect(client.status).toBe("on");
});

test("close ends everything, and connect starts it again", async () => {
  await connected();
  client.close();
  expect(server.isConnected).toBe(false);
  await seconds(120);
  expect(server.attempts).toBe(1);
  await connected();
  expect(server.attempts).toBe(2);
});

test("close while it waits or connects leaves nothing open", async () => {
  for (const steps of [0, 1, 2, 3]) {
    client.connect();
    for (let i = 0; i < steps; i++) await Promise.resolve();
    client.close();
    const { attempts } = server;
    await seconds(120);
    expect(server.attempts).toBe(attempts);
    expect(server.isConnected).toBe(false);
  }
});

test("nothing leaves the computer while the way does not go through Tailscale", async () => {
  server.hasTailscale = false;
  client.connect();
  await seconds(0);
  expect(client.status).toBe("no_tailscale");
  await expect(client.models()).rejects.toMatchObject({
    status: 0,
    message: "Turn on Tailscale to reach the server.",
  });
  await seconds(1 + 2 + 4);
  expect(server.attempts).toBe(0);
  expect(server.requests).toEqual([]);
  expect(server.lastRequest).toBeNull();
  client.send(result); // waits, as without any connection
  server.hasTailscale = true;
  await seconds(8); // it tries again as after any failed connection
  expect(client.status).toBe("on");
  expect(server.received).toEqual([result]);
});

test("the way is checked again before each request and each connection", async () => {
  await connected();
  server.hasTailscale = false;
  await expect(client.models()).rejects.toMatchObject({ status: 0 });
  expect(server.requests).toEqual([]);
  server.drop();
  await seconds(1);
  expect(client.status).toBe("no_tailscale");
  expect(server.attempts).toBe(1);
});

test("if the way can't be checked, nothing is sent either", async () => {
  server.hasTailscale = "unknown";
  client.connect();
  await seconds(0);
  expect(client.status).toBe("no_tailscale");
  expect(server.attempts).toBe(0);
});

test("whoever watches the status hears of every failed try", async () => {
  const statuses: string[] = [];
  client.onStatus((status) => statuses.push(status));
  server.isUp = false;
  client.connect();
  await seconds(0);
  server.isUp = true;
  await seconds(1);
  expect(statuses).toEqual(["off", "on"]);
});

test("the routes", async () => {
  expect(await client.models()).toMatchObject(MODELS.map(({ cli, id, label }) => ({ cli, id, label })));
  const created = await client.createProject(ODD, "subsystem");
  expect(created).toMatchObject({ name: ODD, kind: "subsystem", latest: 1, version: { n: 1, source: "start design" } });
  expect(JSON.parse(server.lastRequest!.body)).toEqual({ name: ODD, kind: "subsystem" });
  expect(await client.keep(created.id, { base_version: 1, source: ODD, job_id: JOB })).toBe(2);
  expect(JSON.parse(server.lastRequest!.body)).toEqual({ base_version: 1, source: ODD, job_id: JOB });
  expect(await client.project(created.id)).toMatchObject({ latest: 2, version: { n: 2, source: ODD } });
  expect(await client.projects()).toMatchObject([{ id: created.id, name: ODD, latest: 2 }]);
  expect(server.requests).toEqual([
    "GET /models",
    "POST /projects",
    `POST /projects/${created.id}/versions`,
    `GET /projects/${created.id}`,
    "GET /projects",
  ]);
});

test("projects say whether they are a robot; an older server's are subsystems", async () => {
  const robot = await client.createProject("Robot", "robot");
  expect(JSON.parse(server.lastRequest!.body)).toEqual({ name: "Robot", kind: "robot" });
  expect(robot).toMatchObject({ kind: "robot", version: { n: 1, source: '{"robot": 1, "items": []}' } });
  server.projects.push({ id: "0b7e9c3a-52d1-4f8e-a6b4-7c2d9e1f3a85", name: "Old", versions: ["x"] });
  server.intercept = (request) =>
    request === "GET /projects" ? json(200, [{ id: "0b7e9c3a-52d1-4f8e-a6b4-7c2d9e1f3a85", name: "Old", latest: 1 }]) : null;
  expect(await client.projects()).toEqual([{ id: "0b7e9c3a-52d1-4f8e-a6b4-7c2d9e1f3a85", name: "Old", latest: 1, kind: "subsystem" }]);
  server.intercept = () => null;
  expect((await client.projects()).map(({ kind }) => kind)).toEqual(["robot", "subsystem"]);
  expect(await client.project(robot.id)).toMatchObject({ kind: "robot" });
  vi.spyOn(console, "error").mockReturnValue();
  server.intercept = (request) =>
    request === "GET /projects" ? json(200, [{ id: robot.id, name: "Robot", latest: 1, kind: "arm" }]) : null;
  await expect(client.projects()).rejects.toMatchObject({ status: 200 });
});

test("a server may know less about its models, or more", async () => {
  const [{ cli, id, label }] = MODELS;
  server.models = [{ cli, id, label, price: { input: 5 } }];
  expect(await client.models()).toEqual([{ cli, id, label, ranks: null, isNew: false, scoresFrom: null }]);
});

test("the usage of the plans", async () => {
  expect(await client.usage()).toEqual(server.usage);
  const [claude, gpt] = plansNow();
  const limit = claude.limits[0];
  for (const broken of [
    [{ ...claude, limits: [{ ...limit, used_percent: 130 }] }, gpt],
    [{ ...claude, limits: [{ ...limit, used_percent: "38" }] }],
    [{ ...claude, limits: [{ ...limit, resets_at: "soon" }] }],
    [{ ...claude, age_s: -5 }],
    [{ ...claude, share: 120 }],
    [{ ...claude, share: "50" }],
    [{ ...claude, limits: [{ ...limit, ftccad_used: 2.5 }] }],
    [{ ...claude, limits: [{ ...limit, ftccad_used: -1 }] }],
  ]) {
    server.usage = broken; // a limit that is left out could be the one that counts
    await expect(client.usage()).rejects.toMatchObject({ status: 200 });
  }
  server.usage = [{ cli: "codex", label: "GPT", checked_at: null, age_s: null, limits: [] }];
  expect(await client.usage()).toEqual(server.usage);
  // FTC CAD's share, and its count, which can go over the share.
  server.usage = [{ ...claude, share: 50, limits: [{ ...limit, ftccad_used: 52 }] }, { ...gpt, share: 0 }];
  expect(await client.usage()).toEqual(server.usage);
  server.usage = null; // an older server
  await expect(client.usage()).rejects.toMatchObject({ status: 404 });
});

test("a request has the key in its header only, follows no redirect and uses no proxy", async () => {
  await client.models();
  const { url, headers, maxRedirections, proxy } = server.lastRequest!;
  expect(headers.authorization).toBe("Bearer right-key");
  expect(url).toBe("http://127.0.0.1:8787/models");
  expect(maxRedirections).toBe(0);
  expect(proxy).toEqual({ https: expect.any(String) });
});

test("a project id can't lead to another address", async () => {
  await expect(client.project("../models")).rejects.toMatchObject({ status: 404 });
  expect(server.requests).toEqual(["GET /projects/..%2Fmodels"]);
});

test("a version conflict can be told from other refusals", async () => {
  const { id } = await client.createProject("Claw", "subsystem");
  server.projects[0].versions.push("from another laptop");
  const keeping = client.keep(id, { base_version: 1, source: "mine", job_id: JOB });
  await expect(keeping).rejects.toMatchObject({ status: 409 });
  expect(server.projects[0].versions).toEqual(["start design", "from another laptop"]);
});

test.for([
  ["no server", "unreachable", 0, "The server can't be reached."],
  ["an answer that got lost", "lost", 0, "The server can't be reached."],
  ["a redirect", { status: 302, body: "" }, 302, "The server had a problem. Try again."],
  ["an error page", { status: 502, body: "<html>Bad gateway at /srv/app.py" }, 502, "The server had a problem. Try again."],
  ["nonsense", { status: 200, body: "{" }, 200, "The server's answer makes no sense to this app."],
  ["another shape", json(200, [{ id: 5 }]), 200, "The server's answer makes no sense to this app."],
] as const)("%s is told in plain words", async ([, answer, status, message]) => {
  const log = vi.spyOn(console, "error").mockReturnValue();
  server.intercept = () => answer;
  const error = await client.models().catch((error) => error);
  expect(error).toBeInstanceOf(ServerError);
  expect(error).toMatchObject({ status, message });
  if (status === 200) expect(log).toHaveBeenCalledExactlyOnceWith("The server's answer to GET /models has another shape.");
});

test("a request that nobody answers ends after 20 seconds", async () => {
  server.intercept = () => "silent";
  const failed = vi.fn();
  client.models().catch(failed);
  await seconds(19);
  expect(failed).not.toHaveBeenCalled();
  await seconds(2);
  expect(failed).toHaveBeenCalledWith(expect.objectContaining({ status: 0 }));
});

// ---- the vendors' parts ----

test("a search asks for the text and the vendor, and says how many parts there are", async () => {
  const found = await client.searchParts("u-channel & more", "gobilda");
  expect(server.requests).toEqual(["GET /parts/search?q=u-channel+%26+more&vendor=gobilda&limit=50"]);
  expect(found.results).toEqual([]);
  const { offers: _, ...channel } = CHANNEL;
  expect((await client.searchParts("channel", null)).results).toEqual([channel]);
  expect(server.requests[1]).toBe("GET /parts/search?q=channel&limit=50");
  // Nothing typed: the parts the team has.
  server.parts = [{ ...CORE_HEX, files: CORE_HEX_FILES }, CHANNEL];
  const own = await client.searchParts("", null);
  expect(own).toMatchObject({ results: [{ key: CORE_HEX.key, files: CORE_HEX_FILES }], total: 1 });
  expect(own.catalogue).toMatchObject([
    { vendor: "gobilda", label: "goBILDA", count: 2422 },
    { vendor: "rev", label: "REV", count: 1090 },
  ]);
});

test("a server from before the parts answers 404, and an answer of another shape is refused", async () => {
  vi.spyOn(console, "error").mockReturnValue();
  server.parts = null;
  await expect(client.searchParts("channel", null)).rejects.toMatchObject({ status: 404 });
  for (const broken of [
    { results: [{ ...CHANNEL, files: [{ name: "x", file: "../../etc", bytes: 1 }] }], total: 1, catalogue: [] },
    { results: [{ ...CHANNEL, vendor: "evil" }], total: 1, catalogue: [] },
    { results: [], total: -1, catalogue: [] },
  ]) {
    server.intercept = () => json(200, broken);
    await expect(client.searchParts("channel", null)).rejects.toMatchObject({ status: 200 });
  }
});

test("a part is fetched by its key or by what was typed, and a refusal keeps its sentence", async () => {
  expect(await client.fetchPart({ key: CORE_HEX.key })).toMatchObject({ key: CORE_HEX.key, files: CORE_HEX_FILES });
  expect(JSON.parse(server.lastRequest!.body)).toEqual({ key: CORE_HEX.key });
  expect(await client.fetchPart({ text: "REV-41-1300" })).toMatchObject({ key: CORE_HEX.key });
  expect(JSON.parse(server.lastRequest!.body)).toEqual({ text: "REV-41-1300" });
  await expect(client.fetchPart({ text: "9999-0000-0000" })).rejects.toMatchObject({ message: "No part has the number 9999-0000-0000." });
});

test("fetching a part may take 90 seconds, as the server asks the vendor", async () => {
  server.intercept = () => "silent";
  const failed = vi.fn();
  client.fetchPart({ key: CORE_HEX.key }).catch(failed);
  await seconds(95);
  expect(failed).not.toHaveBeenCalled();
  await seconds(15);
  expect(failed).toHaveBeenCalledWith(expect.objectContaining({ status: 0 }));
});

// ---- joining and the team ----

const CODE = "kd7f qx3m pw9t";
const KEY_HASH = "a".repeat(64);
const CANT_REACH = "This laptop can't reach the team's server. Is Tailscale on and signed in? Vlad can add you.";
const PERSON = "6f1c2a4e-8b3d-4e5f-9a7b-1c2d3e4f5a6b";
const LAPTOP = "7a2d3b5f-9c4e-4f6a-8b8c-2d3e4f5a6b7c";
const joined = { name: "Zoë O'Brien", position: "lead", ai: false, is_owner: false, laptop_name: "Zoë's laptop" };

test("joining sends no key, puts the code only in the body, and posts to /join", async () => {
  await connected();
  server.intercept = (request) =>
    request === "POST /join" ? json(200, server.lastRequest!.body.includes('"check":true') ? { name: "Sam Lee", position: "builder" } : joined) : null;
  expect(await checkCode(server.address, CODE)).toEqual({ name: "Sam Lee", position: "builder" });
  const checked = server.lastRequest!;
  expect(checked.url).toBe(`${server.address}/join`);
  expect(checked.method).toBe("POST");
  expect(checked.headers.authorization).toBeUndefined();
  expect(JSON.parse(checked.body)).toEqual({ code: CODE, check: true });
  expect(checked.maxRedirections).toBe(0);
  expect(checked.proxy).toEqual({ https: expect.any(String) });

  const body = { code: CODE, laptop_name: "Zoë's laptop", key_hash: KEY_HASH, old_key: server.key };
  expect(await joinTeam(server.address, body)).toEqual({
    name: "Zoë O'Brien",
    position: "lead",
    ai: false,
    isOwner: false,
    laptopName: "Zoë's laptop",
  });
  const join = server.lastRequest!;
  expect(join.url).toBe(`${server.address}/join`);
  expect(join.headers.authorization).toBeUndefined();
  expect(JSON.parse(join.body)).toEqual(body);
  expect(server.requests).toEqual(["POST /join", "POST /join"]);
  for (const { url } of [checked, join]) expect(url).not.toMatch(/kd7f|qx3m|KD7F/i);

  // Nothing leaves the computer while the way does not go through Tailscale.
  server.hasTailscale = false;
  await expect(joinTeam(server.address, body)).rejects.toMatchObject({ status: 0, message: CANT_REACH });
  await expect(checkCode(server.address, CODE)).rejects.toBeInstanceOf(JoinError);
  expect(server.requests).toHaveLength(2);
});

test("a 401 while joining does not mark this laptop's key as bad", async () => {
  await connected();
  server.intercept = (request) => (request === "POST /join" ? json(401, { error: "This laptop's key is not valid." }) : null);
  const body = { code: CODE, laptop_name: "Sam's laptop", key_hash: KEY_HASH };
  await expect(joinTeam(server.address, body)).rejects.toMatchObject({ status: 401 });
  await expect(checkCode(server.address, CODE)).rejects.toMatchObject({ status: 401 });
  expect(client.status).toBe("on");
  expect(server.isConnected).toBe(true);
  await seconds(30);
  expect(client.status).toBe("on");
  expect(server.attempts).toBe(1);
});

test("a wrong code is a JoinError with its problem, and no answer is about the address", async () => {
  const body = { code: CODE, laptop_name: "Sam's laptop", key_hash: KEY_HASH };
  const wrong = "This code isn't right. Check it, or ask a mentor for a new one.";
  server.intercept = () => json(400, { error: wrong, problem: "wrong" });
  let error = await joinTeam(server.address, body).catch((error) => error);
  expect(error).toBeInstanceOf(JoinError);
  expect(error).toBeInstanceOf(ServerError);
  expect(error).toMatchObject({ status: 400, message: wrong, problem: "wrong", at: null, isPassing: false });

  const at = "2026-12-19T18:40:00+00:00";
  server.intercept = () => json(429, { error: "Too many wrong codes from this laptop. Try again at 18:40.", problem: "too_many", at });
  error = await checkCode(server.address, CODE).catch((error) => error);
  expect(error).toMatchObject({ status: 429, problem: "too_many", at });

  // Something that is not the server's refusal has no problem.
  server.intercept = () => json(403, { error: "This address can't join." });
  expect(await checkCode(server.address, CODE).catch((error) => error)).toMatchObject({
    status: 403,
    message: "This address can't join.",
    problem: null,
    at: null,
  });
  server.intercept = () => json(400, { error: "The request is not valid.", problem: 5, at: ["x"] });
  expect(await checkCode(server.address, CODE).catch((error) => error)).toMatchObject({ problem: null, at: null });

  // No answer is about the way to the server, whatever happened.
  for (const answer of ["unreachable", "lost"] as const) {
    server.intercept = () => answer;
    error = await joinTeam(server.address, body).catch((error) => error);
    expect(error, answer).toBeInstanceOf(JoinError);
    expect(error, answer).toMatchObject({ status: 0, message: CANT_REACH, problem: null, isPassing: true });
  }
  server.intercept = () => "silent";
  const failed = vi.fn();
  joinTeam(server.address, body).catch(failed);
  await seconds(21);
  expect(failed).toHaveBeenCalledWith(expect.objectContaining({ status: 0, message: CANT_REACH }));
  // An answer that makes no sense is not a refusal: the join may have worked.
  vi.spyOn(console, "error").mockReturnValue();
  server.intercept = () => json(200, { name: "Sam" });
  expect(await joinTeam(server.address, body).catch((error) => error)).toMatchObject({ status: 200, problem: null, isPassing: true });
});

test("the team routes use POST for every change and never DELETE", async () => {
  const me = {
    person_id: PERSON,
    name: "Sam Lee",
    position: "builder",
    ai: false,
    is_owner: false,
    laptop_id: LAPTOP,
    laptop_name: "Sam's laptop",
    laptops: [{ id: LAPTOP, name: "Sam's laptop", seen_at: "2026-12-17T10:05:00+00:00" }],
    code_until: null,
  };
  const sam = {
    id: PERSON,
    name: "Sam Lee",
    position: "builder",
    ai: false,
    is_owner: false,
    laptops: me.laptops,
    seen_at: "2026-12-17T10:05:00+00:00",
    code: { for_new_person: 0, expires_at: "2026-12-18T10:05:00+00:00", made_by_laptop: LAPTOP },
    ran_out: false,
  };
  const made = { code: "KD7F-QX3M-PW9T", name: "Ana Cruz", position: "lead", expires_at: "2026-12-18T10:42:00+00:00" };
  const changes = [{ at: "2026-12-17T10:05:00+00:00", text: "Rachael invited Sam as a Builder" }];
  server.intercept = (request) => {
    if (request === "GET /me") return json(200, me);
    if (request === "GET /team") return json(200, { is_mentor: true, people: [sam] });
    if (request === "GET /team/changes") return json(200, changes);
    if (/^POST .*(\/code|\/invites)$/.test(request)) return json(200, made);
    return json(200, {});
  };
  expect(await client.me()).toEqual({
    personId: PERSON,
    name: "Sam Lee",
    position: "builder",
    ai: false,
    isOwner: false,
    laptopId: LAPTOP,
    laptopName: "Sam's laptop",
    laptops: [{ id: LAPTOP, name: "Sam's laptop", seenAt: "2026-12-17T10:05:00+00:00" }],
    codeUntil: null,
  });
  expect(await client.team()).toEqual({
    isMentor: true,
    people: [
      {
        id: PERSON,
        name: "Sam Lee",
        position: "builder",
        isOwner: false,
        ai: false,
        seenAt: "2026-12-17T10:05:00+00:00",
        laptops: [{ id: LAPTOP, name: "Sam's laptop", seenAt: "2026-12-17T10:05:00+00:00" }],
        code: { forNewPerson: false, expiresAt: "2026-12-18T10:05:00+00:00" },
        ranOut: false,
      },
    ],
  });
  expect(await client.changes()).toEqual(changes);
  const newCode = { code: "KD7F-QX3M-PW9T", name: "Ana Cruz", position: "lead", expiresAt: "2026-12-18T10:42:00+00:00" };
  expect(await client.invite("Ana Cruz", "lead")).toEqual(newCode);
  expect(JSON.parse(server.lastRequest!.body)).toEqual({ name: "Ana Cruz", position: "lead" });
  expect(await client.newCode(PERSON)).toEqual(newCode);
  expect(await client.myCode()).toEqual(newCode);
  await client.cancelCode(PERSON);
  await client.cancelMyCode();
  await client.setPosition(PERSON, "mentor");
  expect(JSON.parse(server.lastRequest!.body)).toEqual({ position: "mentor" });
  await client.rename(PERSON, "Sam L.");
  expect(JSON.parse(server.lastRequest!.body)).toEqual({ name: "Sam L." });
  await client.aiOff(PERSON);
  expect(JSON.parse(server.lastRequest!.body)).toEqual({ on: false });
  await client.removePerson(PERSON);
  await client.removeLaptop(LAPTOP);
  await client.removeMyLaptop(LAPTOP);
  await client.removeLaptop("../../projects");
  expect(server.requests).toEqual([
    "GET /me",
    "GET /team",
    "GET /team/changes",
    "POST /team/invites",
    `POST /team/people/${PERSON}/code`,
    "POST /me/code",
    `POST /team/people/${PERSON}/cancel`,
    "POST /me/code/cancel",
    `POST /team/people/${PERSON}/position`,
    `POST /team/people/${PERSON}/name`,
    `POST /team/people/${PERSON}/ai`,
    `POST /team/people/${PERSON}/remove`,
    `POST /team/laptops/${LAPTOP}/remove`,
    `POST /me/laptops/${LAPTOP}/remove`,
    "POST /team/laptops/..%2F..%2Fprojects/remove",
  ]);
  expect(server.lastRequest!.headers.authorization).toBe("Bearer right-key");

  // Who is not a mentor sees names and positions only.
  server.intercept = () => json(200, { is_mentor: false, people: [{ id: PERSON, name: "Sam Lee", position: "builder", is_owner: false }] });
  expect(await client.team()).toEqual({
    isMentor: false,
    people: [{ id: PERSON, name: "Sam Lee", position: "builder", isOwner: false }],
  });
  // A refusal is the server's sentence.
  const refusal = "Only mentors can change the team. Your position: Builder.";
  server.intercept = () => json(403, { error: refusal });
  await expect(client.setPosition(PERSON, "mentor")).rejects.toMatchObject({ status: 403, message: refusal });
  expect(client.status).toBe("off"); // a 403 is not a bad key
  // A position this app does not know makes no sense to it.
  vi.spyOn(console, "error").mockReturnValue();
  server.intercept = () => json(200, { ...me, position: "captain" });
  await expect(client.me()).rejects.toMatchObject({ status: 200 });
});
