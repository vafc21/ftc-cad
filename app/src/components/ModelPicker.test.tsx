import { beforeEach, expect, test, vi } from "vitest";
import { page } from "vitest/browser";
import { render } from "vitest-browser-react";
import type { Effort } from "../lib/protocol";
import { MODELS } from "../testingServer";
import { ModelPicker } from "./ModelPicker";

const choose = vi.fn();
const workspace = { choose };
const state = { models: MODELS, model: "opus", effort: "high" as Effort };

beforeEach(() => void choose.mockReset());

const model = page.getByRole("combobox", { name: "Model" });
const speed = page.getByRole("combobox", { name: "Speed" });

test("nothing is picked for the user", async () => {
  await render(<ModelPicker state={{ ...state, model: null }} workspace={workspace} />);
  await expect.element(model).toHaveValue("");
  await expect.element(model).toHaveDisplayValue("Pick a model");
  expect(choose).not.toHaveBeenCalled();
  await model.selectOptions("GPT-6.2 Sol");
  expect(choose).toHaveBeenCalledExactlyOnceWith({ model: "gpt-6.2-sol" });
});

test("the choice is shown with its plain name", async () => {
  await render(<ModelPicker state={state} workspace={workspace} />);
  await expect.element(model).toHaveDisplayValue("Claude Opus 5.5");
});

test("the speeds are Quick, Normal and Best, and Best says that it is slow", async () => {
  const { rerender } = await render(<ModelPicker state={state} workspace={workspace} />);
  const note = page.getByText("Best can take hours.");
  for (const [label, effort] of [["Normal", "high"], ["Quick", "medium"], ["Best", "max"]] as const) {
    await rerender(<ModelPicker state={{ ...state, effort }} workspace={workspace} />);
    await expect.element(speed).toHaveDisplayValue(label);
    expect(note.query() !== null).toBe(label === "Best");
  }
  await speed.selectOptions("Quick");
  expect(choose).toHaveBeenCalledExactlyOnceWith({ effort: "medium" });
});
