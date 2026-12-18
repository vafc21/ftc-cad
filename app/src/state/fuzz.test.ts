/**
 * Random orders of what users, networks and the server do, with checks that nothing is lost or
 * untrue. Written by the reviewer of task 10. More: RUNS=2000 FAULTS=drop,cut npx vitest run fuzz
 * SEED=7 prints one run step by step.
 */
import { expect, test, vi } from "vitest";
import type { ClientMessage, ServerMessage } from "../lib/protocol";
import { ARM, CLAW, FakeServer, REPORT as report, json, savedSettings } from "../testingServer";
import { CONFLICT } from "./session";
import { Workspace, openSession, whyNotSend } from "./workspace";

const FAULTS = new Set((process.env.FAULTS ?? "drop,cut,down,restart,http,slow,slowread,other,settings,conflict").split(","));
const WEIGHTS = ['send', 'send', 'send', 'send', 'step', 'step', 'step', 'step', 'step', 'step', 'step', 'step', 'keep', 'keep', 'latest', 'latest', 'latest', 'undo'];
const RUNS = Number(process.env.RUNS ?? 150);
const STEPS = Number(process.env.STEPS ?? 45);

function random(seed: number) {
  return () => {
    seed = (seed + 0x6d2b79f5) | 0;
    let t = Math.imul(seed ^ (seed >>> 15), 1 | seed);
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}
interface SJob { id: string; project: string; message: string; base: number; state: string; text: string; change?: string; forgotten?: string; stop?: boolean }

const stats = { jobs: 0, changes: 0, kept: 0, dismissed: 0, attempts: 0, sent: 0 };
let tracing = false;
const trace = (...x: unknown[]) => void (tracing && console.log(...x));
async function run(seed: number): Promise<string[]> {
  const rnd = random(seed);
  const chance = (p: number) => rnd() < p;
  const pick = <T>(list: T[]) => list[Math.floor(rnd() * list.length)];
  const trail: string[] = [];
  const problems = new Set<string>();
  vi.useFakeTimers();
  vi.stubGlobal("window", globalThis);
  const server = new FakeServer();
  server.projects = [{ id: CLAW, name: "Claw", versions: ["c1"] }, { id: ARM, name: "Arm", versions: ["a1"] }];
  let settings = savedSettings(server);
  server.install((command, args) => {
    if (command === "load_settings") return { ...settings };
    if (command === "save_choices") return null;
    return { ...(settings = { ...settings, url: args.address }) };
  });
  const make = () => new Workspace({ runDesign: async () => ({ report, glb: new ArrayBuffer(0) }), takePictures: async () => [] });
  let workspace = make();
  const jobs: SJob[] = [];
  const newest = new Map<string, SJob>();
  const undone = new Set<string>(), keptByUser = new Set<string>();
  let seen = 0, attempts = 0, cut = false, counter = 0;
  const seconds = (n: number) => vi.advanceTimersByTimeAsync(n * 1000);
  const stateOf = (j: SJob) => ({ type: "job.state", job_id: j.id, project_id: j.project, state: j.state, reason: j.state === "failed" ? "Why" : undefined }) as ServerMessage;
  const changeOf = (j: SJob) => ({ type: "job.proposal", job_id: j.id, project_id: j.project, base_version: j.base, source: j.change!, report }) as ServerMessage;
  const isOver = (j: SJob) => ["done", "failed", "stopped"].includes(j.state);
  const tell = (m: ServerMessage) => { if (server.isConnected) { trace('      <- ', m.type, (m as any).state ?? '', (m as any).job_id?.slice(0, 4) ?? ''); server.send(m); } else trace('      (off) ', m.type, (m as any).state ?? ''); };
  function obey(m: ClientMessage) {
    trace('      app ->', m.type, 'job_id' in m ? m.job_id.slice(0, 4) : '');
    if (m.type === "job.start") {
      if (jobs.some((j) => j.project === m.project_id && !isOver(j))) return tell({ type: "error", message: "This project already has a job running." });
      const j: SJob = { id: crypto.randomUUID(), project: m.project_id, message: m.message, base: m.base_version, state: "queued", text: "" };
      jobs.push(j); newest.set(j.project, j); tell(stateOf(j));
    } else if (m.type === "job.stop") {
      const j = jobs.find(({ id }) => id === m.job_id);
      if (!j || isOver(j)) return tell({ type: "error", message: "That job is not running." });
      j.stop = true;
    } else if (m.type === "job.dismiss") {
      const j = jobs.find(({ id }) => id === m.job_id);
      if (j && isOver(j)) { j.forgotten ??= "dismissed"; if (newest.get(j.project) === j) newest.delete(j.project); }
    }
  }
  function sync() {
    if (server.attempts !== attempts && server.isConnected) {
      attempts = server.attempts;
      const replay: ServerMessage[] = [];
      for (const j of newest.values()) {
        replay.push(stateOf(j));
        if (j.text) replay.push({ type: "job.text", job_id: j.id, text: j.text, reset: true });
        if (j.change && isOver(j)) replay.push(changeOf(j));
      }
      if (cut && replay.length) { // the line breaks in the middle of it
        cut = false;
        const part = replay.slice(0, Math.floor(rnd() * replay.length));
        trace('      <- CUT replay', part.map((m: any) => `${m.type} ${m.state ?? ''} ${m.job_id.slice(0, 4)}`).join(', '), 'of', replay.length);
        server.send(...part);
        server.drop();
        return;
      }
      trace('      <- replay', replay.map((m: any) => `${m.type} ${m.state ?? ''} ${m.job_id.slice(0, 4)}`).join(', '));
      server.send(...replay);
    }
    while (seen < server.received.length) obey(server.received[seen++]);
  }
  const settle = async () => { await seconds(0); sync(); await seconds(0); sync(); };
  const note = (what: string) => trail.push(what);
  const session = () => openSession(workspace.getState());
  const actions: Record<string, () => unknown> = {
    type: () => workspace.type(`m${++counter}`),
    send: () => { if (!session()?.draft) workspace.type(`m${++counter}`); workspace.send(); },
    stop: () => workspace.stopJob(),
    keep: () => { const s = session(); if (s?.proposal && s.job) keptByUser.add(s.job.id); void workspace.keep(); },
    undo: () => { const s = session(); if (s?.proposal && s.job) undone.add(s.job.id); void workspace.undo(); },
    latest: () => workspace.getLatest(),
    // After a conflict, and an undone change that comes back.
    keepMine: () => { const s = session(); if (s?.proposal?.conflict && s.job) keptByUser.add(s.job.id); void workspace.keepMine(); },
    useTheirs: () => { const s = session(); if (s?.proposal?.conflict && s.job) undone.add(s.job.id); void workspace.useTheirs(); },
    askAgain: () => { const s = session(); if (s?.proposal?.conflict && s.job) undone.add(s.job.id); void workspace.askAgain(); },
    bringBack: () => workspace.bringBack(),
    claw: () => void workspace.open(CLAW),
    arm: () => void workspace.open(ARM),
    step: () => {
      for (const j of jobs.filter((j) => !isOver(j))) {
        if (j.stop) j.state = "stopped";
        else if (j.state === "queued") j.state = "running";
        else if (chance(0.5)) { j.text += "t"; tell({ type: "job.text", job_id: j.id, text: "t" }); continue; }
        else if (chance(0.7)) { j.change = `${j.message} change ${j.id.slice(0, 4)}`; j.state = "done"; tell(changeOf(j)); }
        else j.state = chance(0.5) ? "done" : "failed";
        tell(stateOf(j));
      }
    },
    wait: () => seconds(pick([1, 3, 11, 31])),
  };
  if (FAULTS.has("drop")) Object.assign(actions, { drop: () => server.drop(), lose: () => { seen = server.received.length; server.drop(); } });
  if (FAULTS.has("cut")) actions.cut = () => { cut = true; server.drop(); };
  if (FAULTS.has("down")) actions.down = async () => { server.isUp = false; server.drop(); await seconds(pick([2, 14, 40])); server.isUp = true; };
  if (FAULTS.has("restart")) actions.restart = () => { for (const j of jobs) if (!isOver(j)) { j.state = "failed"; tell(stateOf(j)); } server.close(1012); };
  if (FAULTS.has("http")) actions.http = () => {
    const kind = pick(["lost", "unreachable", "busy"] as const); trace('      next request:', kind);
    const which = pick(["POST", "GET /projects/"]);
    server.intercept = (r) => { if (!r.startsWith(which)) return null; server.intercept = () => null; return kind === "busy" ? json(503, { error: "Busy." }) : kind; };
  };
  if (FAULTS.has("slow")) actions.slow = () => { const ms = pick([0, 2000, 8000, 15000, 19000]); server.answerLater = () => new Promise((r) => setTimeout(r, ms)); };
  if (FAULTS.has("slowread")) actions.slowread = () => { const ms = pick([0, 2000, 8000, 15000]); server.holdBack = new Promise((r) => setTimeout(r, ms)); };
  if (FAULTS.has("other")) actions.other = () => void pick(server.projects).versions.push(`other ${++counter}`);
  // Another laptop saves while a change waits here, and the app is closed and opened while one waits.
  if (FAULTS.has("conflict")) actions.otherWhileReady = () => { const s = session(); if (s?.proposal) versions0(s.project.id).push(`other ${++counter}`); };
  if (FAULTS.has("conflict")) actions.appRestart = async () => { if (!session()?.proposal) return; workspace.stop(); workspace = make(); workspace.start(); await settle(); };
  if (FAULTS.has("settings")) actions.settings = () => void workspace.saveServer(server.address, "");

  const versions0 = (id: string) => server.projects.find((p) => p.id === id)!.versions;
  const afterKeep = () => { // the server forgets a job whose change was kept
    for (const j of jobs) if (j.change && server.projects.some(({ versions }) => versions.includes(j.change!))) { j.forgotten ??= "kept"; if (newest.get(j.project) === j) newest.delete(j.project); }
  };
  const check = (when: string) => {
    for (const s of Object.values(workspace.getState().sessions)) {
      const versions = server.projects.find(({ id }) => id === s.project.id)!.versions;
      if (s.version !== null && versions[s.version - 1] !== s.source) problems.add(`${when}: shows a version that the server does not have`);
      for (const j of [...s.earlier, ...(s.job ? [s.job] : [])]) {
        const real = jobs.find(({ id }) => id === j.id)!;
        if (real.project !== s.project.id) problems.add(`${when}: job in the wrong project`);
        if (j.message !== undefined && j.message !== real.message) problems.add(`${when}: the chat shows another message than the one the AI got`);
        if (j.settled === "kept" && !versions.includes(real.change!)) problems.add(`${when}: "kept" but not on the server`);
        if (j.settled === "undone" && versions.includes(real.change!)) problems.add(`${when}: "undone" but on the server`);
      }
      if (s.proposal && s.proposal.source !== jobs.find(({ id }) => id === s.job!.id)!.change) problems.add(`${when}: change of another job`);
      if (s.proposal && s.notice === CONFLICT) problems.add(`${when}: Keep refused without the choice of what to do`);
    }
    for (const j of jobs) if (j.change && j.forgotten === "dismissed" && !undone.has(j.id) && !server.projects.some(({ versions }) => versions.includes(j.change!))) problems.add(`${when}: the server forgot a change that the user did not decide on`);
  };
  try {
    workspace.start();
    await settle();
    for (let i = 0; i < STEPS; i++) {
      const name = pick([...Object.keys(actions), ...WEIGHTS]);
      note(name);
      { const s = session(); trace(`${i} ${name}   [${workspace.getState().connection} ${s?.project.name} v${s?.version} job ${s?.job?.id.slice(0, 4)} ${s?.job?.state} ${s?.job?.settled ?? ''} ${s?.proposal ? `CHANGE${s.proposal.isUnsure ? ' unsure' : ''}${s.proposal.isKeeping ? ' keeping' : ''} server v${versions0(s.project.id).length} \"${s.notice ?? ''}\"` : ''} ${s?.isSending ? 'sending' : ''}]`); }
      await actions[name]();
      if (chance(0.8)) await settle();
      afterKeep();
      check("during");
    }
    // everything works again, and all jobs end
    server.isUp = true; cut = false; server.intercept = () => null; server.answerLater = () => Promise.resolve(); await seconds(25);
    for (let i = 0; i < 12; i++) { await seconds(10); server.ping(); await settle(); afterKeep(); }
    const t = session();
    const real = t?.job && jobs.find(({ id }) => id === t.job!.id);
    if (t?.job?.isStopping && real && !real.stop && !isOver(real)) problems.add("end: Stop is stuck");
    for (let i = 0; i < 40; i++) actions.step();
    await settle(); afterKeep();
    for (let i = 0; i < 3; i++) { await seconds(10); server.ping(); await settle(); }
    check("end");
    const { connection, sessions } = workspace.getState();
    if (connection !== "on") problems.add("end: not connected");
    if (Object.values(sessions).some((s) => s.isSending)) problems.add("end: still sending");
    for (const id of [CLAW, ARM]) {
      await workspace.open(id); await settle(); await seconds(1);
      const s = session()!;
      const j = newest.get(id);
      for (const job of jobs) if (job.project === id && job.change && job.forgotten === 'dismissed' && !undone.has(job.id) && !versions0(id).includes(job.change) && s.proposal?.source !== job.change) problems.add('end: A CHANGE IS GONE, not on screen and not on the server');
      if (j?.change && !undone.has(j.id) && s.proposal?.source !== j.change) problems.add("end: a change on the server is not shown");
      const versions = server.projects.find((p) => p.id === id)!.versions;
      if (!s.proposal && s.version !== versions.length && s.newer?.n !== versions.length) problems.add("end: an old version without an offer");
      workspace.type("x");
      const why = whyNotSend(workspace.getState());
      if (why && !s.proposal && !s.newer) problems.add(`end: can't send: ${why}`);
    }
  } catch (error) {
    problems.add(`threw ${(error as Error).stack?.split("\n").slice(0, 3).join(" | ")}`);
  } finally {
    workspace.stop();
    vi.useRealTimers();
    vi.unstubAllGlobals();
  }
  stats.jobs += jobs.length; stats.changes += jobs.filter((j) => j.change).length; stats.kept += jobs.filter((j) => j.forgotten === 'kept').length; stats.dismissed += jobs.filter((j) => j.forgotten === 'dismissed').length; stats.attempts += server.attempts; stats.sent += seen;
  return [...problems].map((p) => `${p} ## ${trail.join(" ")}`);
}

test.runIf(process.env.SEED)("one seed", async () => { tracing = true; for (const line of await run(Number(process.env.SEED))) console.log("FOUND", line.split(" ## ")[0]); tracing = false; });
test.skipIf(process.env.SEED)("random orders", { timeout: 100_000 }, async () => {
  const found = new Map<string, { count: number; shortest: string; seed: number }>();
  for (let seed = 1; seed <= RUNS; seed++) {
    for (const line of await run(seed)) {
      const [what, trail] = line.split(" ## ");
      const entry = found.get(what) ?? { count: 0, shortest: trail, seed };
      entry.count++;
      if (trail.length < entry.shortest.length) Object.assign(entry, { shortest: trail, seed });
      found.set(what, entry);
    }
  }
  const lines = [...found].sort((a, b) => b[1].count - a[1].count);
  if (process.env.RUNS) {
    for (const [what, { count, seed }] of lines) console.log(`${count} of ${RUNS}  ${what}  (seed ${seed})`);
    console.log(stats);
  }
  expect(lines.map(([what, { seed }]) => `${what} (seed ${seed})`)).toEqual([]);
});
