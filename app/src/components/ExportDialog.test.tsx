import { StrictMode, useState } from "react";
import { beforeEach, expect, test, vi } from "vitest";
import { commands, page, userEvent } from "vitest/browser";
import { render } from "vitest-browser-react";
import "../App.css";
import { ExportDialog } from "./ExportDialog";

const exported = vi.fn<(whole: boolean) => void>();
const closed = vi.fn();

beforeEach(async () => {
  exported.mockReset();
  closed.mockReset();
  await commands.setTheme("light");
  await page.viewport(1366, 768);
});

const dialog = page.getByRole("dialog", { name: "Export STEP" });
const choices = page.getByRole("radiogroup", { name: "Export STEP" });
const only = page.getByRole("radio", { name: "Only my new parts" });
const whole = page.getByRole("radio", { name: "The whole robot with my new parts" });
const button = (name: string) => page.getByRole("button", { name, exact: true });
const ONLY_HELP = "The subsystems you placed, at their places on the robot.";
const WHOLE_HELP = "This can take a few minutes.";

/** As the robot screen opens it: from its Export STEP button, which gets the focus back. */
function Harness({ hasSubsystems = true }: { hasSubsystems?: boolean }) {
  const [isOpen, setIsOpen] = useState(false);
  return (
    <div className="app">
      <button type="button" id="export-step" onClick={() => setIsOpen(true)}>
        Export STEP
      </button>
      {isOpen && (
        <ExportDialog
          hasSubsystems={hasSubsystems}
          onExport={(choice) => {
            setIsOpen(false);
            exported(choice);
          }}
          onClose={() => {
            setIsOpen(false);
            closed();
            document.getElementById("export-step")?.focus();
          }}
        />
      )}
    </div>
  );
}

async function opened(hasSubsystems = true) {
  await render(
    <StrictMode>
      <Harness hasSubsystems={hasSubsystems} />
    </StrictMode>,
  );
  await button("Export STEP").click();
  await expect.element(dialog).toBeVisible();
}

test("the two choices with Only my new parts first and chosen", async () => {
  await opened();
  expect(dialog.element().getBoundingClientRect().width).toBe(440);
  await expect.element(choices).toBeVisible();
  expect(choices.getByRole("radio").all().map((radio) => radio.element().getAttribute("value"))).toEqual(["only", "whole"]);
  await expect.element(only).toBeChecked();
  await expect.element(only).toHaveFocus();
  await expect.element(only).toHaveAccessibleDescription(ONLY_HELP);
  await expect.element(whole).toHaveAccessibleDescription(WHOLE_HELP);
  await expect.element(page.getByText(ONLY_HELP)).toBeVisible();
  await expect.element(button("Export")).toHaveClass("primary");
  await expect.element(button("Cancel")).toBeVisible();

  await button("Export").click();
  await vi.waitFor(() => expect(exported).toHaveBeenCalledExactlyOnceWith(false)); // once the dialog has closed
  await expect.element(dialog).not.toBeInTheDocument();
});

test("whole robot says it takes a few minutes", async () => {
  await opened();
  await whole.click();
  await expect.element(whole).toBeChecked();
  await expect.element(page.getByText(WHOLE_HELP)).toBeVisible();
  expect(exported).not.toHaveBeenCalled();
  await button("Export").click();
  await vi.waitFor(() => expect(exported).toHaveBeenCalledExactlyOnceWith(true));
});

test('Only my new parts is greyed without subsystems, with "Add a subsystem first."', async () => {
  await opened(false);
  await expect.element(whole).toBeChecked();
  await expect.element(whole).toHaveFocus();
  await expect.element(only).not.toBeChecked();
  await expect.element(only).toHaveAttribute("aria-disabled", "true");
  await expect.element(only).toHaveAccessibleDescription(`${ONLY_HELP} Add a subsystem first.`);
  await expect.element(page.getByText("Add a subsystem first.")).toBeVisible();

  // Still reached, so the reason is heard, but never chosen: not by a click, not by the arrows.
  (only.element() as HTMLElement).click();
  await expect.element(only).not.toBeChecked();
  await expect.element(whole).toBeChecked();
  whole.element().focus();
  await userEvent.keyboard("{ArrowUp}");
  await expect.element(only).toHaveFocus();
  await expect.element(only).not.toBeChecked();
  await expect.element(whole).toBeChecked();
  await button("Export").click();
  await vi.waitFor(() => expect(exported).toHaveBeenCalledExactlyOnceWith(true));
});

test("Escape and Cancel close it and the focus goes back to Export STEP", async () => {
  await opened();
  await userEvent.keyboard("{Escape}");
  await vi.waitFor(() => expect(closed).toHaveBeenCalledOnce());
  await expect.element(dialog).not.toBeInTheDocument();
  await expect.element(button("Export STEP")).toHaveFocus();

  await button("Export STEP").click();
  await button("Cancel").click();
  await vi.waitFor(() => expect(closed).toHaveBeenCalledTimes(2));
  await expect.element(dialog).not.toBeInTheDocument();
  await expect.element(button("Export STEP")).toHaveFocus();
  expect(exported).not.toHaveBeenCalled();
});

test("the focus stays inside", async () => {
  await opened();
  const inside = () => dialog.element().contains(document.activeElement);
  for (let i = 0; i < 6; i++) {
    await userEvent.keyboard("{Tab}");
    // Past the last button the browser's own controls may take it, never the page behind.
    expect(document.activeElement === document.body || inside()).toBe(true);
  }
  await expect.element(button("Export STEP")).not.toHaveFocus();
  for (let i = 0; i < 6; i++) {
    await userEvent.keyboard("{Shift>}{Tab}{/Shift}");
    expect(document.activeElement === document.body || inside()).toBe(true);
  }
});

test("arrow keys move between the choices and change nothing until Export", async () => {
  await opened();
  await userEvent.keyboard("{ArrowDown}");
  await expect.element(whole).toHaveFocus();
  await expect.element(whole).toBeChecked();
  await userEvent.keyboard("{ArrowUp}");
  await expect.element(only).toBeChecked();
  await userEvent.keyboard("{ArrowDown}");
  expect(exported).not.toHaveBeenCalled();
  expect(closed).not.toHaveBeenCalled();
  await expect.element(dialog).toBeVisible();
  await button("Export").click();
  await vi.waitFor(() => expect(exported).toHaveBeenCalledExactlyOnceWith(true));
});

test("it fits at 150 % with its buttons in view, dark too", async () => {
  await commands.setTheme("dark");
  await page.viewport(911, 480);
  await opened(false);
  for (const name of ["Export", "Cancel"]) {
    const { bottom, right } = button(name).element().getBoundingClientRect();
    expect(bottom).toBeLessThanOrEqual(480);
    expect(right).toBeLessThanOrEqual(911);
  }
  const { bottom } = page.getByText("Add a subsystem first.").element().getBoundingClientRect();
  expect(bottom).toBeLessThanOrEqual(button("Export").element().getBoundingClientRect().top);
});
