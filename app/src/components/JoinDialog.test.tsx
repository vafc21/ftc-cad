import type { ComponentProps } from "react";
import { beforeEach, expect, test, vi } from "vitest";
import { page, userEvent } from "vitest/browser";
import { render } from "vitest-browser-react";
import "../App.css";
import type { Joined } from "../state/workspace";
import { JoinDialog } from "./JoinDialog";

type Props = ComponentProps<typeof JoinDialog>;
const check = vi.fn<Props["onCheck"]>();
const leaves = vi.fn<Props["onLeaves"]>();
const join = vi.fn<Props["onJoin"]>();
const joined = vi.fn();
const close = vi.fn();
const callbacks = { onCheck: check, onLeaves: leaves, onJoin: join, onJoined: joined, onClose: close };

const CANT_REACH = "This laptop can't reach the team's server. Is Tailscale on and signed in? Vlad can add you.";
const WRONG_CODE = "This code isn't right. Check it, or ask a mentor for a new one.";
const NOT_A_CODE = "A code has 12 letters and numbers, like KD7F-QX3M-PW9T. Check what you typed.";

beforeEach(() => {
  check.mockReset().mockResolvedValue({ name: "Sam Lee", position: "builder" });
  leaves.mockReset().mockResolvedValue(null);
  join.mockReset().mockResolvedValue({ name: "Sam Lee", position: "builder", laptopName: "Sam's laptop" });
  joined.mockReset();
  close.mockReset();
});

const dialog = page.getByRole("dialog", { name: "Join your team" });
const address = page.getByRole("textbox", { name: "Server address" });
const code = page.getByRole("textbox", { name: "Code" });
const checkButton = page.getByRole("button", { name: "Check the code" });
const joinButton = page.getByRole("button", { name: "Join", exact: true });

async function opened(props: Partial<Props> = {}) {
  return render(<JoinDialog address="" name="Sam" laptopName="Sam's laptop" canRename {...callbacks} {...props} />);
}
async function checked(props: Partial<Props> = {}) {
  await opened(props);
  await address.fill("100.104.22.23");
  await code.fill("KD7F-QX3M-PW9T");
  await checkButton.click();
  await expect.element(page.getByText("This code is for:")).toBeVisible();
}

test("the first step asks for the address and the code, and says what each is", async () => {
  await opened();
  await expect.element(dialog).toBeVisible();
  await expect.element(address).toHaveFocus();
  await expect.element(address).toHaveAccessibleDescription("The address a mentor gave you.");
  await expect.element(code).toHaveAccessibleDescription("12 letters and numbers.");
  await expect.element(page.getByText("Laptop name: Sam's laptop")).toBeVisible();
  await expect.element(page.getByRole("button", { name: "Not now" })).toBeVisible();
  expect(dialog.element().getBoundingClientRect().width).toBe(440);
});

test("Check the code shows who it is for, and the 'You typed' line only when the names differ", async () => {
  await checked();
  expect(check).toHaveBeenCalledExactlyOnceWith("100.104.22.23", "KD7F-QX3M-PW9T");
  expect(join).not.toHaveBeenCalled(); // checking does not use the code up
  await expect.element(page.getByText("Sam Lee · Builder")).toBeVisible();
  await expect.element(page.getByText('You typed "Sam" at the start. The team will call you Sam Lee.')).toBeVisible();
  await expect.element(page.getByText("Not you? Don't join. Ask the mentor.")).toBeVisible();
  expect(address.query()).toBeNull();

  await page.getByRole("button", { name: "Back" }).click();
  await expect.element(code).toHaveValue("KD7F-QX3M-PW9T"); // nothing typed is lost
  await expect.element(code).toHaveFocus();
  check.mockResolvedValue({ name: "Sam", position: "lead" });
  await checkButton.click();
  await expect.element(page.getByText("Sam · Mechanical lead")).toBeVisible();
  expect(page.getByText(/You typed/).query()).toBeNull();
});

test("on 'This code is for', the focus is on Join, which reads who it is for, so Enter joins", async () => {
  await checked();
  await expect.element(joinButton).toHaveFocus();
  await expect.element(joinButton).toHaveClass("primary");
  await expect.element(joinButton).toHaveAccessibleDescription(/This code is for: Sam Lee · Builder/);
  await userEvent.keyboard("{Enter}");
  await vi.waitFor(() => expect(join).toHaveBeenCalledOnce());
  expect(joined).toHaveBeenCalledExactlyOnceWith("You joined as Sam Lee, Builder, on Sam's laptop.");
});

test("a code for someone whose name shares no word with the typed one warns, and Back is the main button", async () => {
  check.mockResolvedValue({ name: "Ana Cruz", position: "builder" });
  await opened({ name: "Sam" });
  await address.fill("100.104.22.23");
  await code.fill("KD7F-QX3M-PW9T");
  await checkButton.click();
  const warning = page.getByText("This code is for Ana Cruz. Is that you?");
  await expect.element(warning).toBeVisible();
  expect(page.getByText(/You typed/).query()).toBeNull();
  const back = page.getByRole("button", { name: "Back" });
  await expect.element(back).toHaveFocus();
  await expect.element(back).toHaveClass("primary");
  await expect.element(joinButton).not.toHaveClass("primary");
  await expect.element(back).toHaveAccessibleDescription(/This code is for Ana Cruz\. Is that you\?/);
  await userEvent.keyboard("{Enter}"); // goes back, never joins
  await expect.element(code).toHaveFocus();
  expect(join).not.toHaveBeenCalled();

  // Ana herself can still join: Join is there, only not the main button.
  await checkButton.click();
  await joinButton.click();
  await vi.waitFor(() => expect(join).toHaveBeenCalledOnce());
});

test("a name that shares a word with the code's, in any case, gets the calm line", async () => {
  check.mockResolvedValue({ name: "Sam Lee", position: "builder" });
  await opened({ name: "sam l." });
  await address.fill("100.104.22.23");
  await code.fill("KD7F-QX3M-PW9T");
  await checkButton.click();
  await expect.element(page.getByText('You typed "sam l." at the start. The team will call you Sam Lee.')).toBeVisible();
  expect(page.getByText(/Is that you\?/).query()).toBeNull();
  await expect.element(joinButton).toHaveFocus();
});

test("the laptop's name can be changed before joining, and goes with the join", async () => {
  await opened();
  await page.getByRole("button", { name: "Change" }).click();
  const name = page.getByRole("textbox", { name: "Laptop name" });
  await expect.element(name).toHaveFocus();
  await expect.element(name).toHaveValue("Sam's laptop");
  await name.fill("Sam's desktop");
  await address.fill("100.104.22.23");
  await code.fill("KD7F-QX3M-PW9T");
  await checkButton.click();
  join.mockResolvedValue({ name: "Sam Lee", position: "builder", laptopName: "Sam's desktop" });
  await joinButton.click();
  expect(join).toHaveBeenCalledExactlyOnceWith("100.104.22.23", "KD7F-QX3M-PW9T", "Sam's desktop");
  expect(joined).toHaveBeenCalledExactlyOnceWith("You joined as Sam Lee, Builder, on Sam's desktop.");
});

test("a laptop that joined before keeps its name: there is nothing to change", async () => {
  await opened({ laptopName: "Vlad's laptop", canRename: false, address: "100.104.22.23" });
  await expect.element(address).toHaveValue("100.104.22.23");
  await expect.element(page.getByText("Laptop name: Vlad's laptop")).toBeVisible();
  expect(page.getByRole("button", { name: "Change" }).query()).toBeNull();
});

test("Join says who joined and closes", async () => {
  await checked();
  await joinButton.click();
  // Not changed here: the workspace picks the name, so that one from another server never goes along.
  expect(join).toHaveBeenCalledExactlyOnceWith("100.104.22.23", "KD7F-QX3M-PW9T", undefined);
  expect(joined).toHaveBeenCalledExactlyOnceWith("You joined as Sam Lee, Builder, on Sam's laptop.");
  await vi.waitFor(() => expect(close).toHaveBeenCalledOnce());
});

test("who joined is said as the server answered, also when it named the laptop otherwise", async () => {
  join.mockResolvedValue({ name: "Sam Lee", position: "lead", laptopName: "Sam's laptop 2" });
  await checked();
  await joinButton.click();
  expect(joined).toHaveBeenCalledExactlyOnceWith("You joined as Sam Lee, Mechanical lead, on Sam's laptop 2.");
});

test("Join reads Joining… while the join is out, and a second press starts nothing", async () => {
  let answer!: (joined: Joined) => void;
  join.mockReturnValue(new Promise((resolve) => (answer = resolve)));
  await checked();
  await joinButton.click();
  const joining = page.getByRole("button", { name: "Joining…" });
  await expect.element(joining).toHaveAttribute("aria-disabled", "true");
  await expect.element(joining).toHaveFocus(); // the focus stays on it
  await joining.click({ force: true }); // greyed out, but it can still be pressed
  await userEvent.keyboard("{Enter}");
  expect(join).toHaveBeenCalledOnce();
  answer({ name: "Sam Lee", position: "builder", laptopName: "Sam's laptop" });
  await vi.waitFor(() => expect(joined).toHaveBeenCalledOnce());
});

test("a problem shows under its field and is read out", async () => {
  check.mockResolvedValue({ problem: CANT_REACH, field: "address" });
  await opened();
  await address.fill("100.104.22.23");
  await code.fill("KD7F-QX3M-PW9T");
  await checkButton.click();
  const problem = page.getByRole("alert");
  await expect.element(problem).toHaveTextContent(CANT_REACH);
  await expect.element(address).toHaveAttribute("aria-invalid", "true");
  await expect.element(address).toHaveAccessibleDescription(/Is Tailscale on and signed in\?/);
  await expect.element(address).toHaveFocus();
  await expect.element(code).not.toHaveAttribute("aria-invalid", "true");
  const below = (field: Element) => problem.element().getBoundingClientRect().top - field.getBoundingClientRect().bottom;
  expect(below(address.element())).toBeGreaterThanOrEqual(0);
  expect(below(address.element())).toBeLessThan(30);
  expect(getComputedStyle(address.element()).borderColor).not.toBe(getComputedStyle(code.element()).borderColor);

  check.mockResolvedValue({ problem: WRONG_CODE, field: "code" });
  await checkButton.click();
  await expect.element(page.getByRole("alert")).toHaveTextContent(WRONG_CODE);
  await expect.element(code).toHaveAttribute("aria-invalid", "true");
  await expect.element(code).toHaveFocus();
  await expect.element(address).not.toHaveAttribute("aria-invalid", "true");

  // From the join too: back to the first step, under its field.
  check.mockResolvedValue({ name: "Sam Lee", position: "builder" });
  join.mockResolvedValue({ problem: "This code was already used.", field: "code" });
  await checkButton.click();
  await joinButton.click();
  await expect.element(page.getByRole("alert")).toHaveTextContent("This code was already used.");
  await expect.element(code).toHaveFocus();

  // A problem of no field stays where it was found.
  join.mockResolvedValue({ problem: "Sam has 5 laptops, the most. Remove one first." });
  await checkButton.click();
  await joinButton.click();
  await expect.element(page.getByRole("alert")).toHaveTextContent("Sam has 5 laptops, the most. Remove one first.");
  await expect.element(joinButton).toBeVisible();
  expect(joined).not.toHaveBeenCalled();
});

test("Not now leaves the laptop working alone", async () => {
  await opened();
  await page.getByRole("button", { name: "Not now" }).click();
  await vi.waitFor(() => expect(close).toHaveBeenCalledOnce());
  expect(check).not.toHaveBeenCalled();
  expect(join).not.toHaveBeenCalled();
  await opened();
  await userEvent.keyboard("{Escape}");
  await vi.waitFor(() => expect(close).toHaveBeenCalledTimes(2));
});

test("the code field takes small letters, spaces and no dashes", async () => {
  await opened();
  await address.fill("100.104.22.23");
  await expect.element(code).toHaveAttribute("spellcheck", "false");
  await expect.element(code).toHaveAttribute("autocomplete", "off");
  await code.fill("kd7f qx3m pw9t");
  await checkButton.click();
  expect(check).toHaveBeenLastCalledWith("100.104.22.23", "kd7f qx3m pw9t");
  await page.getByRole("button", { name: "Back" }).click();
  await code.fill("KD7FQX3MPW9T");
  await checkButton.click();
  expect(check).toHaveBeenLastCalledWith("100.104.22.23", "KD7FQX3MPW9T");

  // What can't be a code is told at once, without a wrong try at the server, and not as a wrong code.
  await page.getByRole("button", { name: "Back" }).click();
  await code.fill("KD7F-QX3M");
  await checkButton.click();
  await expect.element(page.getByRole("alert")).toHaveTextContent(NOT_A_CODE);
  await expect.element(code).toHaveFocus();
  await expect.element(code).toHaveAccessibleDescription(/Check what you typed\./);
  expect(check).toHaveBeenCalledTimes(2);
});

test("a pasted invite message fills both fields, whichever gets it", async () => {
  const message = "FTC CAD invite for Sam Lee: server 100.104.22.23, code KD7F–QX3M–PW9T, works once until Monday 3:42 AM.";
  for (const field of [code, address]) {
    const shown = await opened();
    await field.fill(message);
    await expect.element(address).toHaveValue("100.104.22.23");
    await expect.element(code).toHaveValue("KD7F-QX3M-PW9T");
    await checkButton.click();
    expect(check).toHaveBeenLastCalledWith("100.104.22.23", "KD7F-QX3M-PW9T");
    await shown.unmount();
  }
  // A code pasted with its comma reads too.
  await opened();
  await address.fill("100.104.22.23,");
  await code.fill("KD7F-QX3M-PW9T,");
  await checkButton.click();
  expect(check).toHaveBeenLastCalledWith("100.104.22.23,", "KD7F-QX3M-PW9T,");
  await expect.element(page.getByText("This code is for:")).toBeVisible();
});

test("joining another server asks first what would leave the screen", async () => {
  const question = "This is another server. This leaves the screen: the open change in Claw.";
  leaves.mockResolvedValue(question);
  await checked();
  await joinButton.click();
  await expect.element(page.getByRole("alert")).toHaveTextContent(question);
  expect(leaves).toHaveBeenCalledExactlyOnceWith("100.104.22.23");
  expect(join).not.toHaveBeenCalled();
  await page.getByRole("button", { name: "Join anyway" }).click();
  expect(join).toHaveBeenCalledOnce();
  await vi.waitFor(() => expect(joined).toHaveBeenCalledOnce());
});
