import { afterEach, expect, test, vi } from "vitest";
import { page } from "vitest/browser";
import { render } from "vitest-browser-react";
import "../App.css";
import { ImportProgress } from "./ImportProgress";

const NOW = 1_800_000_000_000;
const saving = { name: "Robot 12-20-26", stage: "save", since: NOW - 134_000 } as const;

afterEach(() => {
  vi.useRealTimers();
});

/** Only the clock and the one-second tick are faked: the page's own waits keep their timers. */
const fakeClock = () => vi.useFakeTimers({ now: NOW, toFake: ["Date", "setInterval", "clearInterval"] });

test("shows the stage, the time and the note", async () => {
  fakeClock();
  await render(<ImportProgress importing={saving} onCancel={() => {}} />);
  await expect.element(page.getByText("Saving a fast copy · 2:14")).toBeVisible();
  await expect.element(page.getByText("The first open of a big file takes a few minutes.")).toBeVisible();
  vi.advanceTimersByTime(1000);
  await expect.element(page.getByText("Saving a fast copy · 2:15")).toBeVisible();
  vi.advanceTimersByTime(45_000);
  await expect.element(page.getByText("Saving a fast copy · 3:00")).toBeVisible();
});

test("a new stage is shown with the time since the import began", async () => {
  fakeClock();
  const screen = await render(<ImportProgress importing={{ ...saving, stage: "copying", since: NOW - 5_000 }} onCancel={() => {}} />);
  await expect.element(page.getByText("Copying the file · 0:05")).toBeVisible();
  await screen.rerender(<ImportProgress importing={{ ...saving, stage: "model", since: NOW - 5_000 }} onCancel={() => {}} />);
  await expect.element(page.getByText("Making the 3D model · 0:05")).toBeVisible();
});

test("Cancel calls onCancel", async () => {
  const onCancel = vi.fn();
  await render(<ImportProgress importing={saving} onCancel={onCancel} />);
  await page.getByRole("button", { name: "Cancel" }).click();
  expect(onCancel).toHaveBeenCalledOnce();
});

test("the stage is a polite status, not read out every second", async () => {
  fakeClock();
  await render(<ImportProgress importing={saving} onCancel={() => {}} />);
  const statuses = page.getByRole("status").all();
  expect(statuses).toHaveLength(1);
  await expect.element(statuses[0]).toHaveTextContent(/^Saving a fast copy$/);
  expect(document.querySelectorAll("[aria-live], [role=alert], [role=log], [role=timer]")).toHaveLength(0);
});
