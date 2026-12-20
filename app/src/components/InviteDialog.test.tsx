import type { ComponentProps } from "react";
import { afterEach, beforeEach, expect, test, vi } from "vitest";
import { page, userEvent } from "vitest/browser";
import { render } from "vitest-browser-react";
import "../App.css";
import { type NewCode, dayTime, inviteMessage, spokenCode } from "../lib/team";
import { InviteDialog } from "./InviteDialog";

type Props = ComponentProps<typeof InviteDialog>;
const invite = vi.fn<NonNullable<Props["onInvite"]>>();
const close = vi.fn();

const now = Date.now();
/** Two days from now at 10:42, by this computer's clock. */
const until = new Date(now + 2 * 86_400_000);
until.setHours(10, 42, 0, 0);
const made: NewCode = { code: "KD7F-QX3M-PW9T", name: "Ana Cruz", position: "lead", expiresAt: until.toISOString() };

beforeEach(() => {
  invite.mockReset().mockResolvedValue(made);
  close.mockReset();
});

afterEach(() => {
  vi.restoreAllMocks();
});

const dialog = page.getByRole("dialog");
const nameField = page.getByRole("textbox", { name: "Name" });
const makeButton = page.getByRole("button", { name: /Make the code|Making a code…/ });

test("Invite someone: Builder is picked first, and the code is shown once with the server's address", async () => {
  let answer!: (made: NewCode) => void;
  invite.mockReturnValueOnce(new Promise((resolve) => (answer = resolve)));
  await render(<InviteDialog address="100.104.22.23" owner="Vlad" onInvite={invite} onClose={close} />);
  await expect.element(dialog).toHaveAccessibleName("Invite someone");
  expect(dialog.element().getBoundingClientRect().width).toBe(440);
  await expect.element(nameField).toHaveFocus();

  // Never an invite without a position: the server refuses it.
  expect(page.getByRole("radio").all().map((radio) => radio.element().getAttribute("value"))).toEqual(["builder", "lead", "mentor"]);
  expect(page.getByRole("radio", { name: "No position yet" }).query()).toBeNull();
  await expect.element(page.getByRole("radio", { name: "Builder" })).toBeChecked();
  await expect.element(page.getByRole("radio", { name: "Builder" })).toHaveAccessibleDescription("can share and ask for approval");
  await expect.element(page.getByRole("radio", { name: "Mechanical lead" })).toHaveAccessibleDescription("also approves");
  await expect.element(page.getByRole("radio", { name: "Mentor" })).toHaveAccessibleDescription("also runs the team");
  await expect.element(page.getByText("The AI starts off. Only Vlad can switch it on.")).toBeVisible();
  await expect.element(page.getByText("Their laptop must be on Tailscale first. Vlad sets that up.")).toBeVisible();
  await nameField.fill("Ana Cruz");
  await expect.element(page.getByText("Ana's laptop must be on Tailscale first. Vlad sets that up.")).toBeVisible();

  await page.getByRole("radio", { name: "Mechanical lead" }).click();
  expect(invite).not.toHaveBeenCalled();
  await makeButton.click();
  await expect.element(makeButton).toHaveTextContent("Making a code…");
  await expect.element(makeButton).toHaveAttribute("aria-disabled", "true");
  await makeButton.click({ force: true }); // a second press does nothing
  expect(invite).toHaveBeenCalledExactlyOnceWith("Ana Cruz", "lead");
  answer(made);

  await expect.element(dialog).toHaveAccessibleName("Invite for Ana Cruz");
  await expect.element(page.getByRole("heading", { name: "Invite for Ana Cruz" })).toHaveFocus();
  await expect.element(page.getByText("Mechanical lead", { exact: true })).toBeVisible();
  await expect.element(page.getByText("Code", { exact: true })).toBeVisible();
  const code = page.getByRole("img", { name: spokenCode("KD7FQX3MPW9T") });
  await expect.element(code).toHaveTextContent("KD7F-QX3M-PW9T");
  const font = getComputedStyle(code.element());
  expect(font.fontFamily).toBe('ui-monospace, "Cascadia Mono", Consolas, monospace');
  expect(parseFloat(font.fontSize)).toBeGreaterThanOrEqual(20);
  await expect.element(page.getByText("Server address", { exact: true })).toBeVisible();
  await expect.element(page.getByText("100.104.22.23", { exact: true })).toBeVisible();
  await expect.element(page.getByText(`It works once, until ${dayTime(until.getTime(), Date.now())}.`)).toBeVisible();
  await expect.element(page.getByText('Ana opens FTC CAD and picks "Join with a code".')).toBeVisible();
  await expect.element(page.getByText("This code won't be shown again.")).toBeVisible();

  await page.getByRole("button", { name: "Done" }).click();
  await vi.waitFor(() => expect(close).toHaveBeenCalledOnce());
});

test("the AI line names the owner, or says 'the owner' when not known", async () => {
  const first = await render(<InviteDialog address="100.104.22.23" owner="Ms. Rivera" onInvite={invite} onClose={close} />);
  await expect.element(page.getByText("The AI starts off. Only Ms. Rivera can switch it on.")).toBeVisible();
  await first.unmount();
  await render(<InviteDialog address="100.104.22.23" owner={null} onInvite={invite} onClose={close} />);
  await expect.element(page.getByText("The AI starts off. Only the owner can switch it on.")).toBeVisible();
});

test("a refused invite says why, and the next press tries again", async () => {
  invite.mockResolvedValueOnce("There is already a Ana Cruz on the team. Add a last name or an initial.");
  await render(<InviteDialog address="100.104.22.23" owner="Vlad" onInvite={invite} onClose={close} />);
  await nameField.fill("Ana Cruz");
  await makeButton.click();
  await expect.element(page.getByRole("alert")).toHaveTextContent("There is already a Ana Cruz on the team. Add a last name or an initial.");
  await expect.element(makeButton).toHaveTextContent("Make the code");
  await makeButton.click();
  await expect.element(dialog).toHaveAccessibleName("Invite for Ana Cruz");
  expect(invite.mock.calls).toEqual([["Ana Cruz", "builder"], ["Ana Cruz", "builder"]]);
});

test("Enter in the Name field makes the code", async () => {
  await render(<InviteDialog address="100.104.22.23" owner="Vlad" onInvite={invite} onClose={close} />);
  await nameField.fill("Ana Cruz");
  await userEvent.keyboard("{Enter}");
  await vi.waitFor(() => expect(invite).toHaveBeenCalledExactlyOnceWith("Ana Cruz", "builder"));
  await expect.element(dialog).toHaveAccessibleName("Invite for Ana Cruz");
});

test("inviting a name already on the team points to a code for another laptop, in the team's spelling", async () => {
  invite.mockResolvedValue("There is already a sam lee on the team. Add a last name or an initial.");
  await render(<InviteDialog address="100.104.22.23" owner="Vlad" people={["Ana Cruz", "Sam Lee"]} onInvite={invite} onClose={close} />);
  await nameField.fill("  sam  LEE ");
  await userEvent.keyboard("{Enter}");
  await expect
    .element(page.getByRole("alert"))
    .toHaveTextContent(
      "Sam Lee is already on the team. For another laptop of theirs, pick Sam Lee in the list and press New code for another laptop. For a different person, add a last name or an initial.",
    );
  // Any other refusal is the server's own sentence.
  invite.mockResolvedValue("There are 10 invites waiting, the most. Cancel one first.");
  await nameField.fill("Jo Diaz");
  await makeButton.click();
  await expect.element(page.getByRole("alert")).toHaveTextContent("There are 10 invites waiting, the most. Cancel one first.");
});

test("closing before Done asks nothing, by Cancel or by Escape", async () => {
  const first = await render(<InviteDialog address="100.104.22.23" owner="Vlad" onInvite={invite} onClose={close} />);
  await page.getByRole("button", { name: "Cancel" }).click();
  await vi.waitFor(() => expect(close).toHaveBeenCalledOnce());
  await first.unmount();

  await render(<InviteDialog address="100.104.22.23" owner="Vlad" onInvite={invite} onClose={close} />);
  await nameField.fill("Ana Cruz");
  await makeButton.click();
  await expect.element(page.getByRole("img")).toBeVisible();
  await userEvent.keyboard("{Escape}");
  await vi.waitFor(() => expect(close).toHaveBeenCalledTimes(2));
  expect(page.getByRole("dialog", { name: /Are you sure/ }).query()).toBeNull();
});

test("Copy invite message copies the one message and says Copied for 2 seconds", async () => {
  const copy = vi.spyOn(navigator.clipboard, "writeText").mockResolvedValue();
  await render(<InviteDialog address="100.104.22.23" owner="Vlad" onInvite={invite} onClose={close} />);
  await nameField.fill("Ana Cruz");
  await makeButton.click();
  const status = dialog.getByRole("status");
  await expect.element(status).toHaveTextContent("");
  await page.getByRole("button", { name: "Copy invite message" }).click();
  const copied = Date.now();
  expect(copy).toHaveBeenCalledExactlyOnceWith(inviteMessage("Ana Cruz", "100.104.22.23", made.code, until.getTime(), Date.now()));
  expect(copy.mock.calls[0][0]).toMatch(/^FTC CAD invite for Ana Cruz: server 100\.104\.22\.23, code KD7F-QX3M-PW9T, works once until \w+day (10:42|10:42 AM)\.$/);
  await expect.element(status).toHaveTextContent("Copied");
  await expect.poll(() => status.element().textContent, { timeout: 4000, interval: 50 }).toBe("");
  expect(Date.now() - copied).toBeGreaterThanOrEqual(1900);
  expect(Date.now() - copied).toBeLessThan(3000);
});

test("a code made from the Team screen starts with the code, under its own title", async () => {
  const code: NewCode = { ...made, name: "Sam Lee", position: "builder" };
  await render(<InviteDialog address="100.104.22.23" onInvite={invite} made={{ code, title: "Code for another laptop of Sam Lee" }} onClose={close} />);
  await expect.element(dialog).toHaveAccessibleName("Code for another laptop of Sam Lee");
  await expect.element(page.getByRole("img", { name: spokenCode("KD7FQX3MPW9T") })).toBeVisible();
  await expect.element(page.getByText('Sam opens FTC CAD and picks "Join with a code".')).toBeVisible();
  expect(nameField.query()).toBeNull();
  expect(invite).not.toHaveBeenCalled();
});
