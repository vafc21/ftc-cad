import type { ComponentProps } from "react";
import { beforeEach, expect, test, vi } from "vitest";
import { page, userEvent } from "vitest/browser";
import { render } from "vitest-browser-react";
import "../App.css";
import type { UpdateCheck } from "../lib/updates";
import { SettingsDialog } from "./SettingsDialog";

const save = vi.fn<ComponentProps<typeof SettingsDialog>["onSave"]>();
const close = vi.fn();
/** Stands in for the Rust command check_for_updates. */
const checkUpdates = vi.fn<() => Promise<UpdateCheck>>();
const download = vi.fn();
const updates = { onCheckUpdates: checkUpdates, onDownload: download };
const settings = { url: "http://100.101.102.103:8787", hasKey: true, keepsKey: true, connection: "on" as const };

beforeEach(() => {
  save.mockReset().mockResolvedValue(null);
  close.mockReset();
  checkUpdates.mockReset().mockResolvedValue({ kind: "newest", version: "0.1.0" });
  download.mockReset();
});

const address = page.getByRole("textbox", { name: "Server address" });
const key = page.getByLabelText("This laptop's key");
const saveButton = page.getByRole("button", { name: "Save" });

test("the first time it asks for the address and the key", async () => {
  await render(
    <SettingsDialog settings={{ url: null, hasKey: false, keepsKey: true, connection: "none" }} onSave={save} onClose={close} {...updates} />,
  );
  await expect.element(page.getByRole("dialog", { name: "Settings" })).toBeVisible();
  await expect.element(address).toHaveFocus();
  expect(address.element().getAttribute("placeholder")).toBeNull(); // the help line says what goes there
  await address.fill("100.101.102.103");
  await expect.element(key).toHaveAttribute("type", "password");
  await key.fill("a-key");
  await expect.element(page.getByText(/add-laptop/)).toBeVisible();
  await saveButton.click();
  expect(save).toHaveBeenCalledExactlyOnceWith("100.101.102.103", "a-key", false);
  await vi.waitFor(() => expect(close).toHaveBeenCalled());
});

test("a saved key is not shown, and stays if nothing is entered", async () => {
  await render(<SettingsDialog settings={settings} onSave={save} onClose={close} {...updates} />);
  await expect.element(address).toHaveValue("http://100.101.102.103:8787");
  await expect.element(key).toHaveValue("");
  await expect.element(page.getByText(/keep the saved one/)).toBeVisible();
  await userEvent.keyboard("{Enter}");
  expect(save).toHaveBeenCalledExactlyOnceWith("http://100.101.102.103:8787", "", false);
});

test("what is wrong is told under its field, and the dialog stays open", async () => {
  save.mockResolvedValue({ problem: "That is not a key.", field: "key" });
  await render(<SettingsDialog settings={settings} onSave={save} onClose={close} {...updates} />);
  await key.fill("two words");
  await saveButton.click();
  const problem = page.getByRole("alert");
  await expect.element(problem).toHaveTextContent("That is not a key.");
  await expect.element(saveButton).toBeEnabled();
  expect(close).not.toHaveBeenCalled();
  await expect.element(key).toHaveAttribute("aria-invalid", "true");
  await expect.element(key).toHaveAccessibleDescription(/That is not a key\./);
  await expect.element(address).not.toHaveAttribute("aria-invalid", "true");
  const below = (field: Element) => problem.element().getBoundingClientRect().top - field.getBoundingClientRect().bottom;
  expect(below(key.element())).toBeGreaterThanOrEqual(0);
  expect(below(key.element())).toBeLessThan(30);
  expect(getComputedStyle(key.element()).borderColor).not.toBe(getComputedStyle(address.element()).borderColor);

  save.mockResolvedValue({ problem: "Enter the server's Tailscale IP.", field: "address" });
  await address.fill("jetson");
  await saveButton.click();
  await expect.element(address).toHaveAttribute("aria-invalid", "true");
  await expect.element(address).toHaveAccessibleDescription(/Tailscale IP/);
  await expect.element(key).not.toHaveAttribute("aria-invalid", "true");
});

test("Save reads Checking… while the key is checked with the server", async () => {
  let answer!: (value: null) => void;
  save.mockReturnValue(new Promise((resolve) => (answer = resolve)));
  await render(<SettingsDialog settings={settings} onSave={save} onClose={close} {...updates} />);
  await key.fill("a-new-key");
  await saveButton.click();
  const checking = page.getByRole("button", { name: "Checking…" });
  await expect.element(checking).toBeDisabled();
  answer(null);
  await vi.waitFor(() => expect(close).toHaveBeenCalled());
});

test("after a wrong key, the hint says that the saved one no longer works", async () => {
  await render(<SettingsDialog settings={{ ...settings, connection: "bad_key" }} onSave={save} onClose={close} {...updates} />);
  await expect.element(page.getByText("The saved key no longer works. Enter a new one.")).toBeVisible();
  expect(page.getByText(/keep the saved one/).query()).toBeNull();
});

test("what leaves the screen has to be confirmed", async () => {
  save.mockResolvedValueOnce({ question: "This leaves the screen: the open change in Claw." });
  await render(<SettingsDialog settings={settings} onSave={save} onClose={close} {...updates} />);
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
  await render(<SettingsDialog settings={settings} onSave={save} onClose={close} {...updates} />);
  await page.getByRole("button", { name: "Cancel" }).click();
  await vi.waitFor(() => expect(close).toHaveBeenCalledOnce());
  await render(<SettingsDialog key="again" settings={settings} onSave={save} onClose={close} {...updates} />);
  await address.fill("other");
  await userEvent.keyboard("{Escape}");
  await vi.waitFor(() => expect(close).toHaveBeenCalledTimes(2));
  expect(save).not.toHaveBeenCalled();
});

test("where the key is not kept, it says so", async () => {
  const { rerender } = await render(<SettingsDialog settings={settings} onSave={save} onClose={close} {...updates} />);
  const note = page.getByText(/forgets the key/);
  expect(note.query()).toBeNull();
  await rerender(<SettingsDialog settings={{ ...settings, keepsKey: false }} onSave={save} onClose={close} {...updates} />);
  await expect.element(note).toBeVisible();
});

const checkButton = page.getByRole("button", { name: "Check for updates" });
const status = page.getByRole("dialog").getByRole("status");

test("Check for updates: a newer version is told, and Download opens its page", async () => {
  checkUpdates.mockResolvedValue({ kind: "newer", version: "0.1.1" });
  await render(<SettingsDialog settings={settings} onSave={save} onClose={close} {...updates} />);
  await expect.element(status).toHaveTextContent("");
  await checkButton.click();
  await expect.element(status).toHaveTextContent("FTC CAD 0.1.1 is available · Download");
  await status.getByRole("button", { name: "Download" }).click();
  expect(download).toHaveBeenCalledExactlyOnceWith("0.1.1");
  expect(checkUpdates).toHaveBeenCalledOnce();
  expect(save).not.toHaveBeenCalled();
  expect(close).not.toHaveBeenCalled();
});

test("Check for updates: on the newest version, it says so", async () => {
  await render(<SettingsDialog settings={settings} onSave={save} onClose={close} {...updates} />);
  await checkButton.click();
  await expect.element(status).toHaveTextContent("FTC CAD 0.1.0 is the newest version.");
  expect(status.getByRole("button").query()).toBeNull();
  expect(save).not.toHaveBeenCalled();
});

test("Check for updates: when GitHub can't be reached, it says to check the internet", async () => {
  checkUpdates.mockRejectedValue("error sending request");
  await render(<SettingsDialog settings={settings} onSave={save} onClose={close} {...updates} />);
  await checkButton.click();
  await expect.element(status).toHaveTextContent("Can't check for updates right now. Check your internet.");
  checkUpdates.mockResolvedValue({ kind: "newest", version: "0.1.0" });
  await checkButton.click(); // and once it is back
  await expect.element(status).toHaveTextContent("FTC CAD 0.1.0 is the newest version.");
});

test("Check for updates works from the keyboard, and says that it is checking", async () => {
  let answer!: (check: UpdateCheck) => void;
  checkUpdates.mockReturnValue(new Promise((resolve) => (answer = resolve)));
  await render(<SettingsDialog settings={settings} onSave={save} onClose={close} {...updates} />);
  await expect.element(address).toHaveFocus();
  let tabs = 0;
  while (document.activeElement !== checkButton.element() && tabs++ < 10) await userEvent.keyboard("{Tab}");
  await expect.element(checkButton).toHaveFocus();
  await userEvent.keyboard("{Enter}");
  await expect.element(status).toHaveTextContent("Checking for updates…");
  await expect.element(checkButton).toHaveFocus();
  expect(save).not.toHaveBeenCalled();
  answer({ kind: "newer", version: "0.2.0" });
  await expect.element(status).toHaveTextContent("FTC CAD 0.2.0 is available · Download");
  await userEvent.keyboard("{Tab}");
  await expect.element(status.getByRole("button", { name: "Download" })).toHaveFocus();
  await userEvent.keyboard("{Enter}");
  expect(download).toHaveBeenCalledExactlyOnceWith("0.2.0");
});
