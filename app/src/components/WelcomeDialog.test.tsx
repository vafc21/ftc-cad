import { beforeEach, expect, test, vi } from "vitest";
import { page, userEvent } from "vitest/browser";
import { render } from "vitest-browser-react";
import "../App.css";
import { WelcomeDialog } from "./WelcomeDialog";

/** Stands in for the workspace's saveName: the Rust sentence, or null. */
const save = vi.fn<(name: string) => Promise<string | null>>();
const done = vi.fn();

beforeEach(() => {
  save.mockReset().mockResolvedValue(null);
  done.mockReset();
});

const dialog = page.getByRole("dialog", { name: "Welcome to FTC CAD" });
const field = page.getByRole("textbox", { name: "What's your name?" });
const continueButton = page.getByRole("button", { name: "Continue" });

test("the name is asked first, with the focus in the field, and Enter continues", async () => {
  await render(<WelcomeDialog name="" onSave={save} onDone={done} />);
  await expect.element(dialog).toBeVisible();
  await expect.element(field).toHaveFocus();
  await expect.element(page.getByText("Next, you'll join your team.")).toBeVisible();
  await userEvent.keyboard("Sam");
  await expect.element(page.getByText('This laptop will be called "Sam\'s laptop".')).toBeVisible();
  await userEvent.keyboard("{Enter}");
  expect(save).toHaveBeenCalledExactlyOnceWith("Sam");
  await vi.waitFor(() => expect(done).toHaveBeenCalledOnce());
});

test("Continue with an empty field says 'Type your name first.' at once", async () => {
  save.mockReturnValue(new Promise(() => {})); // Rust is never asked
  await render(<WelcomeDialog name="" onSave={save} onDone={done} />);
  await field.fill("   ");
  await continueButton.click();
  const problem = page.getByRole("alert");
  await expect.element(problem).toHaveTextContent("Type your name first.");
  expect(save).not.toHaveBeenCalled();
  await expect.element(field).toHaveAttribute("aria-invalid", "true");
  await expect.element(field).toHaveAccessibleDescription(/Type your name first\./);
  await expect.element(field).toHaveFocus();
  const below = problem.element().getBoundingClientRect().top - field.element().getBoundingClientRect().bottom;
  expect(below).toBeGreaterThanOrEqual(0);
  expect(below).toBeLessThan(30);
  expect(page.getByText(/This laptop will be called/).query()).toBeNull(); // not "'s laptop"

  // A sentence from Rust goes to the same place.
  save.mockResolvedValue("Use at most 40 characters for a name.");
  await field.fill("x".repeat(41));
  await expect.element(page.getByRole("alert")).not.toBeInTheDocument(); // typing clears it
  await continueButton.click();
  await expect.element(page.getByRole("alert")).toHaveTextContent("Use at most 40 characters for a name.");
  expect(done).not.toHaveBeenCalled();
});

test("Escape does nothing, and the dialog's text is its description", async () => {
  await render(<WelcomeDialog name="" onSave={save} onDone={done} />);
  await expect.element(dialog).toHaveAccessibleDescription(/Next, you'll join your team\./);
  await userEvent.keyboard("{Escape}");
  await userEvent.keyboard("{Escape}"); // Chrome lets a second Escape through without a press in between
  await new Promise((resolve) => setTimeout(resolve, 100));
  await expect.element(dialog).toBeVisible();
  await expect.element(field).toHaveFocus();
  await userEvent.keyboard("Ana");
  await expect.element(dialog).toHaveAccessibleDescription(/This laptop will be called "Ana's laptop"\./);
  expect(done).not.toHaveBeenCalled();
});

test("a name that comes later fills the field, unless something was typed", async () => {
  const { rerender } = await render(<WelcomeDialog name="" onSave={save} onDone={done} />);
  await rerender(<WelcomeDialog name="Vlad" onSave={save} onDone={done} />);
  await expect.element(field).toHaveValue("Vlad");
  await expect.element(page.getByText('This laptop will be called "Vlad\'s laptop".')).toBeVisible();

  await field.fill("Sam");
  await rerender(<WelcomeDialog name="Ms. Rivera" onSave={save} onDone={done} />);
  await expect.element(field).toHaveValue("Sam");
});

test("Continue reads Saving… and can't be pressed twice", async () => {
  let answer!: (problem: null) => void;
  save.mockReturnValue(new Promise((resolve) => (answer = resolve)));
  await render(<WelcomeDialog name="Sam" onSave={save} onDone={done} />);
  await continueButton.click();
  const saving = page.getByRole("button", { name: "Saving…" });
  await expect.element(saving).toHaveAttribute("aria-disabled", "true");
  await saving.click({ force: true }); // greyed out, but it can still be pressed
  expect(save).toHaveBeenCalledOnce();
  answer(null);
  await vi.waitFor(() => expect(done).toHaveBeenCalledOnce());
});
