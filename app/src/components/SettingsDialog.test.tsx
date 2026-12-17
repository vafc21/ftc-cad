import type { ComponentProps } from "react";
import { beforeEach, expect, test, vi } from "vitest";
import { page, userEvent } from "vitest/browser";
import { render } from "vitest-browser-react";
import { SettingsDialog } from "./SettingsDialog";

const save = vi.fn<ComponentProps<typeof SettingsDialog>["onSave"]>();
const close = vi.fn();
const settings = { url: "http://100.101.102.103:8787", hasKey: true, keepsKey: true };

beforeEach(() => {
  save.mockReset().mockResolvedValue(null);
  close.mockReset();
});

const address = page.getByRole("textbox", { name: "Server address" });
const key = page.getByLabelText("This laptop's key");
const saveButton = page.getByRole("button", { name: "Save" });

test("the first time it asks for the address and the key", async () => {
  await render(
    <SettingsDialog settings={{ url: null, hasKey: false, keepsKey: true }} onSave={save} onClose={close} />,
  );
  await expect.element(page.getByRole("dialog", { name: "Settings" })).toBeVisible();
  await expect.element(address).toHaveFocus();
  await address.fill("100.101.102.103");
  await expect.element(key).toHaveAttribute("type", "password");
  await key.fill("a-key");
  await expect.element(page.getByText(/add-laptop/)).toBeVisible();
  await saveButton.click();
  expect(save).toHaveBeenCalledExactlyOnceWith("100.101.102.103", "a-key", false);
  await vi.waitFor(() => expect(close).toHaveBeenCalled());
});

test("a saved key is not shown, and stays if nothing is entered", async () => {
  await render(<SettingsDialog settings={settings} onSave={save} onClose={close} />);
  await expect.element(address).toHaveValue("http://100.101.102.103:8787");
  await expect.element(key).toHaveValue("");
  await expect.element(page.getByText(/keep the saved one/)).toBeVisible();
  await userEvent.keyboard("{Enter}");
  expect(save).toHaveBeenCalledExactlyOnceWith("http://100.101.102.103:8787", "", false);
});

test("what is wrong is told, and the dialog stays open", async () => {
  save.mockResolvedValue({ problem: "That is not a key." });
  await render(<SettingsDialog settings={settings} onSave={save} onClose={close} />);
  await key.fill("two words");
  await saveButton.click();
  await expect.element(page.getByRole("alert")).toHaveTextContent("That is not a key.");
  await expect.element(saveButton).toBeEnabled();
  expect(close).not.toHaveBeenCalled();
});

test("what leaves the screen has to be confirmed", async () => {
  save.mockResolvedValueOnce({ question: "This leaves the screen: the open change in Claw." });
  await render(<SettingsDialog settings={settings} onSave={save} onClose={close} />);
  await address.fill("100.64.0.9");
  await saveButton.click();
  await expect.element(page.getByRole("alert")).toHaveTextContent("the open change in Claw");
  expect(close).not.toHaveBeenCalled();
  await address.fill("100.64.0.10"); // another address is another question
  await expect.element(saveButton).toBeVisible();
  save.mockResolvedValueOnce({ question: "This leaves the screen: the open change in Claw." });
  await saveButton.click();
  await page.getByRole("button", { name: "Save anyway" }).click();
  expect(save.mock.calls).toEqual([
    ["100.64.0.9", "", false],
    ["100.64.0.10", "", false],
    ["100.64.0.10", "", true],
  ]);
  await vi.waitFor(() => expect(close).toHaveBeenCalled());
});

test("Cancel and Escape change nothing", async () => {
  await render(<SettingsDialog settings={settings} onSave={save} onClose={close} />);
  await page.getByRole("button", { name: "Cancel" }).click();
  await vi.waitFor(() => expect(close).toHaveBeenCalledOnce());
  await render(<SettingsDialog key="again" settings={settings} onSave={save} onClose={close} />);
  await address.fill("other");
  await userEvent.keyboard("{Escape}");
  await vi.waitFor(() => expect(close).toHaveBeenCalledTimes(2));
  expect(save).not.toHaveBeenCalled();
});

test("where the key is not kept, it says so", async () => {
  const { rerender } = await render(<SettingsDialog settings={settings} onSave={save} onClose={close} />);
  const note = page.getByText(/forgets the key/);
  expect(note.query()).toBeNull();
  await rerender(<SettingsDialog settings={{ ...settings, keepsKey: false }} onSave={save} onClose={close} />);
  await expect.element(note).toBeVisible();
});
