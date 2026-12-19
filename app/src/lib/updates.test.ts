import { afterEach, beforeEach, expect, test, vi } from "vitest";
import { AUTO_CHECK_MS, type UpdateCheck, Updates } from "./updates";

const NEWER: UpdateCheck = { kind: "newer", version: "0.1.1" };
const NEWEST: UpdateCheck = { kind: "newest", version: "0.1.0" };

/** Stands in for the Rust command check_for_updates. */
const rust = vi.fn<() => Promise<UpdateCheck>>();
let updates: Updates;

beforeEach(() => {
  vi.useFakeTimers();
  rust.mockReset().mockResolvedValue(NEWEST);
  updates = new Updates(rust);
});

afterEach(() => {
  updates.stop();
  vi.useRealTimers();
});

const after = (ms: number) => vi.advanceTimersByTimeAsync(ms);

test("the automatic check waits a few seconds after opening, so that opening is never slower", async () => {
  expect(AUTO_CHECK_MS).toBeGreaterThanOrEqual(2000);
  expect(AUTO_CHECK_MS).toBeLessThanOrEqual(5000);
  updates.start();
  expect(rust).not.toHaveBeenCalled();
  await after(AUTO_CHECK_MS - 1);
  expect(rust).not.toHaveBeenCalled();
  await after(1);
  expect(rust).toHaveBeenCalledOnce();
});

test("it runs once, also when started again, as React's strict mode does", async () => {
  updates.start();
  updates.stop();
  updates.start();
  updates.start();
  await after(AUTO_CHECK_MS);
  expect(rust).toHaveBeenCalledOnce();
  updates.stop();
  updates.start();
  await after(3_600_000);
  expect(rust).toHaveBeenCalledOnce();
});

test("closed before the time, it doesn't check", async () => {
  updates.start();
  updates.stop();
  await after(3_600_000);
  expect(rust).not.toHaveBeenCalled();
});

test("a newer version is kept for the top bar, and the screen is told", async () => {
  rust.mockResolvedValue(NEWER);
  const told = vi.fn();
  updates.subscribe(told);
  expect(updates.getState().newer).toBeNull();
  updates.start();
  await after(AUTO_CHECK_MS);
  expect(updates.getState().newer).toBe("0.1.1");
  expect(told).toHaveBeenCalled();
});

test("up to date, nothing is shown", async () => {
  updates.start();
  await after(AUTO_CHECK_MS);
  expect(rust).toHaveBeenCalledOnce();
  expect(updates.getState().newer).toBeNull();
});

test("the automatic check says nothing when GitHub can't be reached", async () => {
  rust.mockRejectedValue("error sending request");
  const unhandled = vi.fn();
  process.on("unhandledRejection", unhandled);
  try {
    updates.start();
    await after(AUTO_CHECK_MS);
    await after(0);
    expect(rust).toHaveBeenCalledOnce();
    expect(updates.getState().newer).toBeNull();
    expect(unhandled).not.toHaveBeenCalled();
  } finally {
    process.off("unhandledRejection", unhandled);
  }
});

test("the button's check answers, and fails, for the dialog to say", async () => {
  rust.mockResolvedValueOnce(NEWEST).mockResolvedValueOnce(NEWER).mockRejectedValueOnce("offline");
  await expect(updates.check()).resolves.toEqual(NEWEST);
  expect(updates.getState().newer).toBeNull();
  await expect(updates.check()).resolves.toEqual(NEWER);
  expect(updates.getState().newer).toBe("0.1.1");
  await expect(updates.check()).rejects.toBe("offline");
  expect(updates.getState().newer).toBe("0.1.1"); // still newer than this one
});

test("at most one check runs at a time", async () => {
  let answer!: (check: UpdateCheck) => void;
  rust.mockReturnValueOnce(new Promise((resolve) => (answer = resolve)));
  updates.start();
  await after(AUTO_CHECK_MS);
  const pressed = updates.check();
  const pressedAgain = updates.check();
  expect(rust).toHaveBeenCalledOnce();
  answer(NEWER);
  await expect(pressed).resolves.toEqual(NEWER);
  await expect(pressedAgain).resolves.toEqual(NEWER);
  await updates.check();
  expect(rust).toHaveBeenCalledTimes(2);
});
