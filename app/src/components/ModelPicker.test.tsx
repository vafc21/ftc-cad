import { useRef } from "react";
import { beforeEach, expect, test, vi } from "vitest";
import { page, userEvent } from "vitest/browser";
import { render } from "vitest-browser-react";
import "../App.css";
import type { Effort } from "../lib/protocol";
import { toModels } from "../lib/serverClient";
import { MODELS, plansNow } from "../testingServer";
import { ModelPicker } from "./ModelPicker";

const choose = vi.fn();
const refreshUsage = vi.fn();
const models = toModels(MODELS);
const usage = { plans: plansNow() as any, receivedAt: Date.now() };
const state = { models, model: "opus" as string | null, effort: "high" as Effort, usage };

/** As in the spec's mock-up: FTC CAD may use 50% of each limit. */
function shares(change: { claude?: object[] } = {}) {
  const [claude, gpt] = plansNow() as any[];
  const in5Hours = new Date(Date.now() + 5 * 3_600_000).toISOString();
  const limits = change.claude ?? [
    { ...claude.limits[0], ftccad_used: 31 },
    { ...claude.limits[1], ftccad_used: 40 },
    { window: "session", model: null, used_percent: 30, resets_at: in5Hours, ftccad_used: 4 },
  ];
  return {
    plans: [
      { ...claude, share: 50, limits },
      { ...gpt, share: 50, limits: [{ ...gpt.limits[0], ftccad_used: 0 }] },
    ],
    receivedAt: Date.now(),
  };
}
const COMMAND =
  "Only on the Jetson: sudo ftccad-server limit 50 (both plans), or sudo ftccad-server limit claude 60 (one plan)";

beforeEach(() => {
  choose.mockReset();
  refreshUsage.mockReset();
});

type Running = { model?: string; effort?: Effort };
function Dock({ running, isTall, ...change }: Partial<typeof state> & { running?: Running; isTall?: boolean }) {
  const dock = useRef<HTMLDivElement>(null);
  const message = useRef<HTMLTextAreaElement>(null);
  return (
    <div className="app">
      <header className="top" />
      <aside className="assistant">
        <div className="chat" />
        <div className="dock" ref={dock}>
          <div className="strip">
            <button type="button">Stop</button>
            {isTall && <p style={{ height: 220 }}>Change ready, with many lines.</p>}
          </div>
          <textarea aria-label="Message" ref={message} />
          <div className="send">
            <ModelPicker
              state={{ ...state, ...change }}
              workspace={{ choose, refreshUsage }}
              running={running}
              dock={dock}
              message={message}
            />
          </div>
        </div>
      </aside>
    </div>
  );
}

const button = page.getByRole("button", { name: /Model and speed/ });
const list = page.getByRole("dialog", { name: "Model and speed" });
const message = page.getByRole("textbox", { name: "Message" });
const rows = () => [...document.querySelectorAll(".row")].map((row) => [...row.querySelectorAll("span")].map((cell) => cell.textContent));
const open = async () => {
  await button.click();
  await expect.element(list).toBeVisible();
};

test("the button shows the choice, and nothing is picked for the user", async () => {
  const { rerender } = await render(<Dock />);
  await expect.element(button).toHaveTextContent("Claude Opus 5.5 Normal");
  await rerender(<Dock model={null} effort="max" />);
  await expect.element(button).toHaveTextContent("Pick a model Best");
  await open();
  expect(list.getByRole("radio", { checked: true }).elements()).toHaveLength(1); // the speed
  expect(choose).not.toHaveBeenCalled();
});

test("the list shows ranks and scores for the speed, and asks for the usage when it opens", async () => {
  const { rerender } = await render(<Dock />);
  expect(refreshUsage).not.toHaveBeenCalled();
  await open();
  await vi.waitFor(() => expect(refreshUsage).toHaveBeenCalledOnce());
  expect(rows().slice(0, 4)).toEqual([
    ["New", "GPT-6.3 Astra", "not scored yet"],
    ["1", "GPT-6.2 Sol", "0.640"],
    ["2", "Claude Fable 5.2", "≈ 0.609"],
    ["3", "Claude Opus 5.5", "0.297"],
  ]);
  await expect.element(list.getByText(/BenchCAD, read 15 Dec 2026\. Close scores are a tie/)).toBeVisible();
  const chosen = list.getByRole("radio", { name: "Claude Opus 5.5, rank 3, score 0.297" });
  await expect.element(chosen).toBeChecked();
  await expect.element(chosen).toHaveFocus();
  await expect.element(list.getByRole("radio", { name: "GPT-6.3 Astra, new, not scored yet" })).not.toBeChecked();

  await list.getByText("Best", { exact: true }).click();
  expect(choose).toHaveBeenCalledExactlyOnceWith({ effort: "max" });
  await rerender(<Dock effort="max" />);
  await expect.element(list).toBeVisible(); // it stays open
  expect(rows()[1]).toEqual(["1", "Claude Fable 5.2", "0.835"]);
  expect(list.getByText("Best can take hours.").query()).toBeNull(); // it is at the message, see AssistantPanel
  await rerender(<Dock effort="medium" />);
  await expect.element(list.getByText("There are no scores for Quick.")).toBeVisible();
  expect(rows()[0]).toEqual(["Claude Fable 5.2"]);
});

test("a click on a model picks it, closes the list and goes back to the message", async () => {
  await render(<Dock />);
  await open();
  await list.getByText("GPT-6.2 Sol").click();
  expect(choose).toHaveBeenCalledExactlyOnceWith({ model: "gpt-6.2-sol" });
  expect(list.query()).toBeNull();
  await expect.element(message).toHaveFocus();
  await open();
  await list.getByText("Claude Opus 5.5").click(); // the one that is picked already
  expect(list.query()).toBeNull();
});

test("from the message with the keyboard: Tab, Enter, arrow keys, Enter", async () => {
  const { rerender } = await render(<Dock />);
  await message.click();
  await userEvent.keyboard("{Tab}{Enter}");
  await expect.element(list).toBeVisible();
  await userEvent.keyboard("{ArrowDown}");
  expect(choose).toHaveBeenCalledExactlyOnceWith({ model: "sonnet" });
  await rerender(<Dock model="sonnet" />);
  await expect.element(list).toBeVisible(); // looking through the list does not close it
  await userEvent.keyboard("{Enter}");
  expect(list.query()).toBeNull();
  await expect.element(message).toHaveFocus();
  expect(choose).toHaveBeenCalledOnce();
});

test("Enter on a model picks it when there was none, and Escape only closes", async () => {
  await render(<Dock model={null} />);
  await open();
  await userEvent.keyboard("{Escape}");
  expect(list.query()).toBeNull();
  expect(choose).not.toHaveBeenCalled();
  await expect.element(message).toHaveFocus();
  await message.click();
  await userEvent.keyboard("{Tab}{Enter}");
  await expect.element(list).toBeVisible();
  await userEvent.keyboard("{Escape}");
  await expect.element(message).toHaveFocus();
  await open();
  await userEvent.keyboard("{Enter}");
  expect(choose).toHaveBeenCalledExactlyOnceWith({ model: "gpt-6.3-astra" });
  expect(list.query()).toBeNull();
});

test("while a job runs, another choice is for the next one", async () => {
  const running = { model: "opus", effort: "high" as Effort };
  const { rerender } = await render(<Dock running={running} />);
  expect(button.element().textContent).not.toContain("Next");
  await rerender(<Dock running={running} model="gpt-6.2-sol" />);
  await expect.element(button).toHaveTextContent("Next: GPT-6.2 Sol Normal");
  await rerender(<Dock running={running} effort="max" />);
  await expect.element(button).toHaveTextContent("Next: Claude Opus 5.5 Best");
  await rerender(<Dock running={{}} model="gpt-6.2-sol" />); // after a restart nobody knows
  expect(button.element().textContent).not.toContain("Next");
});

test("the list says what is left on all plans", async () => {
  await render(<Dock />); // an older server, which knows no shares
  await open();
  for (const text of ["Left on your plans", "Claude, this week", "62% left", "41% left", "88% left"]) {
    await expect.element(list.getByText(text)).toBeVisible();
  }
  await expect.element(list.getByText("Checked 4 min ago.", { exact: true })).toBeVisible();
  expect(list.getByText(/Anything else you do/).query()).toBeNull();
  expect(list.getByText(/Change the share|Your plans/).query()).toBeNull(); // there is none to change
});

test("the list says what is left for FTC CAD at its top and keeps it there while it scrolls", async () => {
  await page.viewport(911, 480);
  await render(<Dock usage={shares()} />);
  await open();
  const summary = list.getByText("Left for FTC CAD: Claude 19% · Fable 10% · GPT 50%");
  await expect.element(summary).toBeVisible();
  const speed = list.element().querySelector(".speed")!.getBoundingClientRect();
  expect(summary.element().getBoundingClientRect().top).toBeGreaterThanOrEqual(speed.bottom);
  expect(summary.element().getBoundingClientRect().top).toBeLessThan(speed.bottom + 20);

  const box = list.element();
  expect(box.scrollHeight).toBeGreaterThan(box.clientHeight); // it scrolls inside
  box.scrollTop = box.scrollHeight;
  await vi.waitFor(() => expect(speed.top - box.querySelector(".speed")!.getBoundingClientRect().top).toBeGreaterThan(50));
  const top = box.getBoundingClientRect().top;
  const kept = summary.element().getBoundingClientRect();
  expect(kept.top).toBeGreaterThanOrEqual(top);
  expect(kept.top).toBeLessThanOrEqual(top + 2);
  // Nothing that scrolls under it shows through.
  for (const x of [box.getBoundingClientRect().left + 4, kept.left + 30, kept.right - 4]) {
    const hit = document.elementFromPoint(x, kept.top + kept.height / 2)!;
    expect(summary.element().contains(hit) || hit === summary.element()).toBe(true);
  }
  await expect.element(list.getByText("Change the share on the Jetson.")).toBeVisible();
});

test("the tooltip of 'Change the share on the Jetson.' has the command", async () => {
  await render(<Dock usage={shares()} />);
  await open();
  await expect.element(list.getByText("FTC CAD may use 50% of each limit")).toBeVisible();
  await expect.element(list.getByText("Your plans: Claude 62% left · GPT 88% left")).toBeVisible();
  const change = list.getByText("Change the share on the Jetson.");
  await expect.element(change).toBeVisible();
  expect(change.element().getAttribute("title")).toBe(COMMAND);
  expect(change.element().tabIndex).toBe(-1); // a tab stop that does nothing would only be in the way
  expect(change.element().parentElement!.textContent).toBe("Checked 4 min ago. Change the share on the Jetson.");
  expect(list.element().textContent).not.toContain("sudo"); // only Vlad can use it, on the Jetson
  expect(list.getByText(/Anything else you do/).query()).toBeNull();
});

test("at 256 pixels nothing in a share row is cut", async () => {
  await page.viewport(911, 480);
  const [claude] = plansNow() as any[];
  const usage = shares({
    claude: [
      { ...claude.limits[0], ftccad_used: 52 }, // over the share
      { ...claude.limits[1], used_percent: 94, ftccad_used: 31 }, // the plan has less left
      { window: "session", model: null, used_percent: 30, resets_at: new Date(Date.now() + 3_600_000).toISOString(), ftccad_used: 4 },
    ],
  });
  await render(<Dock usage={usage} />);
  await open();
  const box = list.element();
  box.style.width = `${256 + 2 * 12 + 2}px`; // 256 inside its padding and border
  const plans = box.querySelector(".plans")!;
  await vi.waitFor(() => expect(plans.getBoundingClientRect().width).toBe(256));
  const usedUp = list.getByText(/^Claude, this week: 0% left\. FTC CAD used 52 of its 50 · starts again /);
  await expect.element(usedUp).toBeVisible();
  await expect.element(list.getByText(/^Your plan has 6% left this week$/)).toBeVisible();
  await expect.element(list.getByText("FTC CAD used 4 of its 50")).toBeVisible();
  const right = plans.getBoundingClientRect().right;
  for (const cell of plans.querySelectorAll(":scope > p, :scope > p > *")) {
    expect(cell.scrollWidth, cell.textContent!).toBeLessThanOrEqual(cell.clientWidth);
    expect(cell.getBoundingClientRect().right, cell.textContent!).toBeLessThanOrEqual(right + 0.5);
  }
  // The row at the share is in the warning colour, as the amount of a low one, and says so in words.
  const low = list.getByText("6% left", { exact: true }).element();
  expect(getComputedStyle(usedUp.element()).color).toBe(getComputedStyle(low).color);
  expect(getComputedStyle(usedUp.element()).color).not.toBe(getComputedStyle(plans).color);
});

test("a server that knows neither ranks nor usage still gives a list", async () => {
  const plain = toModels(MODELS.map(({ cli, id, label }) => ({ cli, id, label })));
  const { rerender } = await render(<Dock models={plain} usage={null as any} />);
  await open();
  expect(rows()).toEqual(MODELS.map(({ label }) => [label]));
  expect(list.getByText(/Score|rank/i).query()).toBeNull();
  await expect.element(list.getByText("Left on your plans: usage not known")).toBeVisible();
  await rerender(<Dock models={[]} model={null} />);
  await expect.element(list.getByText("The list of models has not arrived yet.")).toBeVisible();
});

test("an old reading is grey in the short line too", async () => {
  await page.viewport(911, 480);
  const old = { ...usage, receivedAt: Date.now() - 2 * 3_600_000 };
  await render(<Dock usage={old} />);
  await open();
  const summary = list.getByText(/^Left for FTC CAD: .* · 2 h ago$/);
  await expect.element(summary).toBeVisible();
  expect(summary.element().classList.contains("old")).toBe(true);
  const amount = summary.element().querySelector("b")!;
  expect(getComputedStyle(amount).color).toBe(getComputedStyle(summary.element()).color);
});

test("in a small window it may cover the top of the block, but never the message", async () => {
  await page.viewport(911, 480);
  await render(<Dock isTall />);
  await open();
  const box = list.element().getBoundingClientRect();
  expect(box.bottom).toBeLessThanOrEqual(message.element().getBoundingClientRect().top + 1);
  expect(box.bottom).toBeGreaterThan(page.getByRole("button", { name: "Stop" }).element().getBoundingClientRect().top);
  expect(box.height).toBeGreaterThan(200);
});

test.for([
  [1366, 768],
  [911, 480],
] as const)("at %i x %i the list leaves the message free and fits the window", async ([width, height]) => {
  await page.viewport(width, height);
  await render(<Dock effort="max" />);
  await open();
  const box = list.element().getBoundingClientRect();
  const text = message.element().getBoundingClientRect();
  expect(box.bottom).toBeLessThanOrEqual(text.top + 1);
  expect(box.top).toBeGreaterThanOrEqual(document.querySelector(".assistant")!.getBoundingClientRect().top);
  expect(box.right).toBeLessThanOrEqual(width);
  expect(box.width).toBe(296);
  expect(box.height).toBeGreaterThan(200);
  // What is left is told right under the speed, also when the plans are below the cut.
  const summary = list.getByText("Left for FTC CAD: Claude 62% · Fable 41% · GPT 88%");
  await expect.element(summary).toBeVisible();
  const speed = list.element().querySelector(".speed")!.getBoundingClientRect();
  expect(summary.element().getBoundingClientRect().top).toBeGreaterThanOrEqual(speed.bottom);
  expect(summary.element().getBoundingClientRect().top).toBeLessThan(speed.bottom + 20);
  if (height > 560) {
    const stop = page.getByRole("button", { name: "Stop" }).element().getBoundingClientRect();
    expect(box.bottom).toBeLessThanOrEqual(stop.top);
    expect(list.element().scrollHeight).toBeLessThanOrEqual(list.element().clientHeight + 1);
    expect(list.element()).not.toHaveClass("cramped");
  } else {
    expect(list.element().scrollHeight).toBeGreaterThan(list.element().clientHeight);
    // Once it is shown: it opens before it is known whether all of it fits.
    await expect.element(list).toHaveClass("cramped"); // with a fade at the bottom edge
    expect(getComputedStyle(list.element(), "::after").backgroundImage).toContain("gradient");
  }
});
