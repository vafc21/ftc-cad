import { afterEach, beforeEach, expect, test, vi } from "vitest";
import { FakeServer, MODELS, json, plansNow } from "../testingServer";
import type { JobStart, ServerMessage, ToolResult } from "./protocol";
import { ServerClient, ServerError } from "./serverClient";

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
  const created = await client.createProject(ODD);
  expect(created).toMatchObject({ name: ODD, latest: 1, version: { n: 1, source: "start design" } });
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
  const { id } = await client.createProject("Claw");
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
