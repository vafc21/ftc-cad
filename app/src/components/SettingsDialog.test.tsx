import type { ComponentProps } from "react";
import { beforeEach, expect, test, vi } from "vitest";
import { commands, page, userEvent } from "vitest/browser";
import { render } from "vitest-browser-react";
import "../App.css";
import { spokenCode } from "../lib/team";
import type { UpdateCheck } from "../lib/updates";
import type { Me } from "../lib/team";
import { JoinDialog } from "./JoinDialog";
import { SettingsDialog } from "./SettingsDialog";
import { WelcomeDialog } from "./WelcomeDialog";

type Props = ComponentProps<typeof SettingsDialog>;
const saveName = vi.fn<Props["onSaveName"]>();
const join = vi.fn();
const myCode = vi.fn<Props["onMyCode"]>();
const cancelMyCode = vi.fn<Props["onCancelMyCode"]>();
const removeMyLaptop = vi.fn<Props["onRemoveMyLaptop"]>();
const removeThisLaptop = vi.fn<Props["onRemoveThisLaptop"]>();
const close = vi.fn();
/** Stands in for the Rust command check_for_updates. */
const checkUpdates = vi.fn<() => Promise<UpdateCheck>>();
const download = vi.fn();
const callbacks = {
  onSaveName: saveName,
  onJoin: join,
  onMyCode: myCode,
  onCancelMyCode: cancelMyCode,
  onRemoveMyLaptop: removeMyLaptop,
  onRemoveThisLaptop: removeThisLaptop,
  onClose: close,
  onCheckUpdates: checkUpdates,
  onDownload: download,
};

const LAPTOP = "7a2d3b5f-9c4e-4f6a-8b8c-2d3e4f5a6b7c";
const DESKTOP = "8b3e4c6a-0d5f-4a7b-9c9d-3e4f5a6b7c8d";
const now = Date.now();
const me: Me = {
  personId: "6f1c2a4e-8b3d-4e5f-9a7b-1c2d3e4f5a6b",
  name: "Sam Lee",
  position: "builder",
  ai: false,
  isOwner: false,
  laptopId: LAPTOP,
  laptopName: "Sam's laptop",
  laptops: [
    { id: LAPTOP, name: "Sam's laptop", seenAt: new Date(now).toISOString() },
    { id: DESKTOP, name: "Sam's desktop", seenAt: null },
  ],
  codeUntil: null,
};
const joinedState: Props["state"] = { url: "http://100.104.22.23:8787", hasKey: true, name: "Sam", me };
const settings = joinedState; // for the tests of updates
const alone: Props["state"] = { url: null, hasKey: false, name: "Sam", me: null };
/** Two days from now at 10:42, by this computer's clock. */
const until = new Date(now + 2 * 86_400_000);
until.setHours(10, 42, 0, 0);
const DAYS = ["Sunday", "Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday"];

beforeEach(() => {
  saveName.mockReset().mockResolvedValue(null);
  join.mockReset();
  myCode.mockReset().mockResolvedValue({ code: "KD7F-QX3M-PW9T", name: "Sam Lee", position: "builder", expiresAt: until.toISOString() });
  cancelMyCode.mockReset().mockResolvedValue(null);
  removeMyLaptop.mockReset().mockResolvedValue(null);
  removeThisLaptop.mockReset().mockResolvedValue(null);
  close.mockReset();
  checkUpdates.mockReset().mockResolvedValue({ kind: "newest", version: "0.1.0" });
  download.mockReset();
});

const dialog = page.getByRole("dialog", { name: "Settings" });
const nameField = page.getByRole("textbox", { name: "Your name" });

test("Settings before joining has the name, which can be changed, and Join with a code", async () => {
  await render(<SettingsDialog state={alone} {...callbacks} />);
  await expect.element(dialog).toBeVisible();
  expect(dialog.element().getBoundingClientRect().width).toBe(440);
  await expect.element(nameField).toHaveValue("Sam");
  await nameField.fill("Sam L");
  await userEvent.keyboard("{Enter}");
  expect(saveName).toHaveBeenCalledExactlyOnceWith("Sam L");
  await expect.element(dialog.getByRole("status").first()).toHaveTextContent("Saved.");

  saveName.mockResolvedValue("Type your name first.");
  await nameField.fill("");
  await page.getByRole("button", { name: "Save", exact: true }).click();
  await expect.element(page.getByRole("alert")).toHaveTextContent("Type your name first.");
  await expect.element(nameField).toHaveAttribute("aria-invalid", "true");
  await expect.element(nameField).toHaveFocus();

  await page.getByRole("button", { name: "Join with a code" }).click();
  expect(join).toHaveBeenCalledOnce();
  expect(page.getByText(/add-laptop|key/).query()).toBeNull();
});

test("Settings once joined says who and where, with its three buttons, and has no key field", async () => {
  await render(<SettingsDialog state={joinedState} {...callbacks} />);
  await expect.element(page.getByText("Joined as Sam Lee · Builder, on Sam's laptop")).toBeVisible();
  for (const name of ["Add another laptop of mine", "My laptops", "Remove this laptop from the team", "Check for updates"]) {
    await expect.element(page.getByRole("button", { name })).toBeVisible();
  }
  expect(nameField.query()).toBeNull(); // the team's name is the mentors' to change now
  expect(page.getByRole("button", { name: "Join with a code" }).query()).toBeNull();
  expect(document.querySelector("input[type=password]")).toBeNull();
  expect(page.getByText(/add-laptop|laptop's key|Server address/).query()).toBeNull();
  await page.getByRole("button", { name: "Close" }).click();
  await vi.waitFor(() => expect(close).toHaveBeenCalledOnce());
});

test("Add another laptop of mine shows the code once, read one character at a time", async () => {
  await render(<SettingsDialog state={joinedState} {...callbacks} />);
  await page.getByRole("button", { name: "Add another laptop of mine" }).click();
  expect(myCode).toHaveBeenCalledOnce();
  await expect.element(page.getByText("Code for your next laptop")).toBeVisible();
  const code = page.getByText("KD7F-QX3M-PW9T");
  await expect.element(code).toBeVisible();
  await expect.element(code).toHaveAttribute("aria-label", spokenCode("KD7FQX3MPW9T"));
  const font = getComputedStyle(code.element());
  expect(font.fontFamily).toBe('ui-monospace, "Cascadia Mono", Consolas, monospace');
  expect(parseFloat(font.fontSize)).toBeGreaterThanOrEqual(20);
  await expect.element(page.getByText("Server address 100.104.22.23")).toBeVisible();
  await expect.element(page.getByText(`It works once, until ${DAYS[until.getDay()]} `, { exact: false })).toBeVisible();
  expect(page.getByText(/It works once, until/).element().textContent).toMatch(/until \w+day (10:42|10:42 AM)\.$/);
  await expect.element(page.getByText("This code won't be shown again.")).toBeVisible();

  await page.getByRole("button", { name: "Done" }).click();
  expect(code.query()).toBeNull(); // shown once
  await expect.element(page.getByRole("button", { name: "Add another laptop of mine" })).toHaveFocus();

  await page.getByRole("button", { name: "Add another laptop of mine" }).click();
  await page.getByRole("button", { name: "Cancel this code" }).click();
  expect(cancelMyCode).toHaveBeenCalledOnce();
  await expect.element(page.getByRole("button", { name: "Add another laptop of mine" })).toBeVisible();

  myCode.mockResolvedValue("Only the person themselves can make this code.");
  await page.getByRole("button", { name: "Add another laptop of mine" }).click();
  await expect.element(page.getByRole("alert")).toHaveTextContent("Only the person themselves can make this code.");
});

test("My laptops lists each with when it was seen, and Remove for the others", async () => {
  await render(<SettingsDialog state={joinedState} {...callbacks} />);
  await page.getByRole("button", { name: "My laptops" }).click();
  const list = page.getByRole("list");
  await expect.element(list.getByText(/Sam's laptop/)).toHaveTextContent("Sam's laptop (this laptop), seen now");
  await expect.element(list.getByText(/Sam's desktop/)).toHaveTextContent("Sam's desktop, never seen");
  expect(list.getByRole("button").all()).toHaveLength(1);
  await expect.element(list.getByRole("button", { name: "Remove Sam's desktop" })).toBeVisible();
  await page.getByRole("button", { name: "Done" }).click();
  await expect.element(page.getByRole("button", { name: "My laptops" })).toHaveFocus();
});

test("removing another laptop asks first, with the focus on Cancel", async () => {
  await render(<SettingsDialog state={joinedState} {...callbacks} />);
  await page.getByRole("button", { name: "My laptops" }).click();
  await page.getByRole("button", { name: "Remove Sam's desktop" }).click();
  await expect.element(page.getByText("Remove Sam's desktop? It will need a new code to join again.")).toBeVisible();
  const cancel = page.getByRole("button", { name: "Cancel" });
  await expect.element(cancel).toHaveFocus();
  await userEvent.keyboard("{Enter}"); // the default does nothing
  expect(removeMyLaptop).not.toHaveBeenCalled();
  await expect.element(page.getByRole("button", { name: "Remove Sam's desktop" })).toHaveFocus();

  removeMyLaptop.mockResolvedValueOnce("The server can't be reached.");
  await page.getByRole("button", { name: "Remove Sam's desktop" }).click();
  await page.getByRole("button", { name: "Remove", exact: true }).click();
  await expect.element(page.getByRole("alert")).toHaveTextContent("The server can't be reached.");
  await page.getByRole("button", { name: "Remove", exact: true }).click();
  expect(removeMyLaptop.mock.calls).toEqual([[DESKTOP], [DESKTOP]]);
  await expect.element(page.getByRole("button", { name: "Done" })).toHaveFocus();
  await expect.element(page.getByRole("list")).toBeVisible();
});

test("Remove this laptop asks first", async () => {
  const { rerender } = await render(<SettingsDialog state={joinedState} {...callbacks} />);
  await page.getByRole("button", { name: "Remove this laptop from the team" }).click();
  await expect
    .element(page.getByText("Remove this laptop from the team? Its unsent work stays on it. To use the team's server again, it needs a new code."))
    .toBeVisible();
  expect(removeThisLaptop).not.toHaveBeenCalled();
  await page.getByRole("button", { name: "Cancel" }).click();
  await expect.element(page.getByRole("button", { name: "Remove this laptop from the team" })).toHaveFocus();
  expect(removeThisLaptop).not.toHaveBeenCalled();

  removeThisLaptop.mockResolvedValueOnce("The server can't be reached.");
  await page.getByRole("button", { name: "Remove this laptop from the team" }).click();
  await page.getByRole("button", { name: "Remove this laptop", exact: true }).click();
  await expect.element(page.getByRole("alert")).toHaveTextContent("The server can't be reached.");
  await page.getByRole("button", { name: "Remove this laptop", exact: true }).click();
  expect(removeThisLaptop).toHaveBeenCalledTimes(2);
  await rerender(<SettingsDialog state={{ ...joinedState, hasKey: false, me: null }} {...callbacks} />);
  await expect.element(page.getByRole("button", { name: "Join with a code" })).toHaveFocus();
});

test("the owner's laptops are greyed out here, with the reason: the owner is changed on the Jetson", async () => {
  const owner: Props["state"] = { ...joinedState, me: { ...me, name: "Vlad", position: "mentor", isOwner: true } };
  await render(<SettingsDialog state={owner} {...callbacks} />);
  const removeThis = page.getByRole("button", { name: "Remove this laptop from the team" });
  await expect.element(removeThis).toHaveAttribute("aria-disabled", "true");
  await expect.element(removeThis).toHaveAccessibleDescription("The owner is changed on the Jetson.");
  await expect.element(page.getByText("The owner is changed on the Jetson.")).toBeVisible();
  removeThis.element().focus(); // still focusable, so the reason is heard
  await expect.element(removeThis).toHaveFocus();
  await userEvent.keyboard("{Enter}");
  await removeThis.click({ force: true });
  expect(page.getByText(/Remove this laptop from the team\?/).query()).toBeNull();
  // Adding a laptop stays: only removing is the Jetson's.
  await expect.element(page.getByRole("button", { name: "Add another laptop of mine" })).not.toHaveAttribute("aria-disabled", "true");

  await page.getByRole("button", { name: "My laptops" }).click();
  const removeOther = page.getByRole("button", { name: "Remove Sam's desktop" });
  await expect.element(removeOther).toHaveAttribute("aria-disabled", "true");
  await expect.element(removeOther).toHaveAccessibleDescription("The owner is changed on the Jetson.");
  await removeOther.click({ force: true });
  expect(page.getByText(/It will need a new code/).query()).toBeNull();
  expect(removeMyLaptop).not.toHaveBeenCalled();
  expect(removeThisLaptop).not.toHaveBeenCalled();
});

const checkButton = page.getByRole("button", { name: "Check for updates" });
const status = page.getByRole("dialog").getByRole("status");

test("Check for updates: a newer version is told, and Download opens its page", async () => {
  checkUpdates.mockResolvedValue({ kind: "newer", version: "0.1.1" });
  await render(<SettingsDialog state={settings} {...callbacks} />);
  await expect.element(status).toHaveTextContent("");
  await checkButton.click();
  await expect.element(status).toHaveTextContent("FTC CAD 0.1.1 is available · Download");
  await status.getByRole("button", { name: "Download" }).click();
  expect(download).toHaveBeenCalledExactlyOnceWith("0.1.1");
  expect(checkUpdates).toHaveBeenCalledOnce();
    expect(close).not.toHaveBeenCalled();
});

test("Check for updates: on the newest version, it says so", async () => {
  await render(<SettingsDialog state={settings} {...callbacks} />);
  await checkButton.click();
  await expect.element(status).toHaveTextContent("FTC CAD 0.1.0 is the newest version.");
  expect(status.getByRole("button").query()).toBeNull();
  });

test("Check for updates: when GitHub can't be reached, it says to check the internet", async () => {
  checkUpdates.mockRejectedValue("error sending request");
  await render(<SettingsDialog state={settings} {...callbacks} />);
  await checkButton.click();
  await expect.element(status).toHaveTextContent("Can't check for updates right now. Check your internet.");
  checkUpdates.mockResolvedValue({ kind: "newest", version: "0.1.0" });
  await checkButton.click(); // and once it is back
  await expect.element(status).toHaveTextContent("FTC CAD 0.1.0 is the newest version.");
});

test("Check for updates works from the keyboard, and says that it is checking", async () => {
  let answer!: (check: UpdateCheck) => void;
  checkUpdates.mockReturnValue(new Promise((resolve) => (answer = resolve)));
  await render(<SettingsDialog state={settings} {...callbacks} />);
  let tabs = 0;
  while (document.activeElement !== checkButton.element() && tabs++ < 10) await userEvent.keyboard("{Tab}");
  await expect.element(checkButton).toHaveFocus();
  await userEvent.keyboard("{Enter}");
  await expect.element(status).toHaveTextContent("Checking for updates…");
  await expect.element(checkButton).toHaveFocus();
    answer({ kind: "newer", version: "0.2.0" });
  await expect.element(status).toHaveTextContent("FTC CAD 0.2.0 is available · Download");
  await userEvent.keyboard("{Tab}");
  await expect.element(status.getByRole("button", { name: "Download" })).toHaveFocus();
  await userEvent.keyboard("{Enter}");
  expect(download).toHaveBeenCalledExactlyOnceWith("0.2.0");
});

/** WCAG contrast of two colours as the browser gives them, such as "rgb(1, 2, 3)". */
function contrast(a: string, b: string): number {
  const [x, y] = [a, b].map((colour) => {
    const [r, g, b] = colour.match(/[\d.]+/g)!.map((part) => {
      const value = Number(part) / 255;
      return value <= 0.04045 ? value / 12.92 : ((value + 0.055) / 1.055) ** 2.4;
    });
    return 0.2126 * r + 0.7152 * g + 0.0722 * b + 0.05;
  });
  return Math.max(x, y) / Math.min(x, y);
}

function backgroundOf(element: Element): string {
  const colour = getComputedStyle(element).backgroundColor;
  const isClear = colour === "transparent" || colour === "rgba(0, 0, 0, 0)";
  return isClear && element.parentElement ? backgroundOf(element.parentElement) : colour;
}

/** Inside the window, every button and text of the open dialog can be seen, and read. */
function checkFits(width: number, height: number, buttons: string[]) {
  const open = document.querySelector("dialog[open]")!;
  const box = open.getBoundingClientRect();
  expect(box.width).toBe(440);
  expect(box.top).toBeGreaterThanOrEqual(0);
  expect(box.bottom).toBeLessThanOrEqual(height);
  expect(box.left).toBeGreaterThanOrEqual(0);
  expect(box.right).toBeLessThanOrEqual(width);
  for (const name of buttons) {
    const button = page.getByRole("button", { name, exact: true }).element().getBoundingClientRect();
    expect(button.top, name).toBeGreaterThanOrEqual(box.top);
    expect(button.bottom, name).toBeLessThanOrEqual(box.bottom);
  }
  for (const element of open.querySelectorAll("*")) {
    // Nothing sticks out at the sides, and only the middle may scroll, and only up and down.
    const edges = element.getBoundingClientRect();
    if (edges.width > 0) {
      expect(edges.left, element.outerHTML).toBeGreaterThanOrEqual(box.left);
      expect(edges.right, element.outerHTML).toBeLessThanOrEqual(box.right);
    }
    const isField = element.matches("input, textarea");
    if (getComputedStyle(element).overflowX !== "visible" && !isField) {
      expect(element.scrollWidth, element.outerHTML).toBeLessThanOrEqual(element.clientWidth + 1);
    }
    const hasText = [...element.childNodes].some((node) => node.nodeType === Node.TEXT_NODE && node.textContent!.trim());
    if (!hasText) continue;
    const ratio = contrast(getComputedStyle(element).color, backgroundOf(element));
    expect(ratio, element.textContent!).toBeGreaterThanOrEqual(4.5);
  }
  expect([document.documentElement.scrollWidth, document.documentElement.scrollHeight]).toEqual([width, height]);
}

test.for(["light", "dark"] as const)(
  "at 911 x 480 in %s the name, join and settings dialogs show their buttons and nothing is cut",
  async (theme) => {
    await commands.setTheme(theme);
    await page.viewport(911, 480);
    const long = "Sam ".repeat(9) + "x";
    const welcome = await render(<WelcomeDialog name={long} onSave={async () => "Use at most 40 characters for a name."} onDone={() => {}} />);
    await page.getByRole("button", { name: "Continue" }).click();
    await expect.element(page.getByRole("alert")).toBeVisible();
    checkFits(911, 480, ["Continue"]);
    await welcome.unmount();

    const joinProps = { onLeaves: async () => "This is another server. This leaves the screen: the open change in Claw, the typed message in Arm.", onJoined: () => {}, onClose: () => {} };
    const joining = await render(
      <JoinDialog
        address="100.104.22.23"
        name="Sam"
        laptopName="Sam's laptop"
        canRename
        onCheck={async () => ({ problem: "This laptop can't reach the team's server. Is Tailscale on and signed in? Vlad can add you.", field: "address" })}
        onJoin={async () => ({ problem: "Sam has 5 laptops, the most. Remove one first." })}
        {...joinProps}
      />,
    );
    await page.getByRole("button", { name: "Change" }).click();
    await page.getByRole("textbox", { name: "Code" }).fill("KD7F-QX3M-PW9T");
    await page.getByRole("button", { name: "Check the code" }).click();
    await expect.element(page.getByRole("alert")).toBeVisible();
    checkFits(911, 480, ["Not now", "Check the code"]);
    await joining.unmount();
    await render(
      <JoinDialog
        address="100.104.22.23"
        name="Sam"
        laptopName="Sam's laptop"
        canRename
        onCheck={async () => ({ name: "Samantha Leigh-Montgomery", position: "lead" })}
        onJoin={async () => ({ problem: "Sam has 5 laptops, the most. Remove one first." })}
        {...joinProps}
      />,
    );
    await page.getByRole("textbox", { name: "Code" }).fill("KD7F-QX3M-PW9T");
    await page.getByRole("button", { name: "Check the code" }).click();
    await page.getByRole("button", { name: "Join", exact: true }).click();
    await expect.element(page.getByRole("alert")).toBeVisible();
    checkFits(911, 480, ["Back", "Join anyway"]);
    await page.getByRole("button", { name: "Join anyway" }).click();
    await expect.element(page.getByRole("alert")).toHaveTextContent(/5 laptops/);
    checkFits(911, 480, ["Back", "Join"]);
    await page.getByRole("button", { name: "Back" }).click();
    await page.getByRole("button", { name: "Not now" }).click();

    checkUpdates.mockResolvedValue({ kind: "newer", version: "10.10.10" });
    const many = { ...me, laptops: [1, 2, 3, 4, 5].map((n) => ({ id: `${n}`, name: `Laptop number ${n} of Sam`, seenAt: null })) };
    const shown = await render(<SettingsDialog state={{ ...joinedState, me: many }} {...callbacks} />);
    await page.getByRole("button", { name: "Check for updates" }).click();
    await expect.element(page.getByRole("dialog").getByText(/is available/)).toBeVisible();
    checkFits(911, 480, ["Add another laptop of mine", "My laptops", "Remove this laptop from the team", "Close"]);
    await page.getByRole("button", { name: "My laptops" }).click();
    checkFits(911, 480, ["Done"]);
    await page.getByRole("button", { name: "Remove Laptop number 2 of Sam" }).click();
    checkFits(911, 480, ["Cancel", "Remove"]);
    await page.getByRole("button", { name: "Cancel" }).click();
    await page.getByRole("button", { name: "Done" }).click();
    await page.getByRole("button", { name: "Add another laptop of mine" }).click();
    await expect.element(page.getByText("KD7F-QX3M-PW9T")).toBeVisible();
    checkFits(911, 480, ["Cancel this code", "Done"]);
    await page.getByRole("button", { name: "Done" }).click();
    await page.getByRole("button", { name: "Remove this laptop from the team" }).click();
    checkFits(911, 480, ["Cancel", "Remove this laptop"]);
    await shown.unmount();
    await render(<SettingsDialog state={alone} {...callbacks} />);
    checkFits(911, 480, ["Save", "Join with a code", "Close"]);
  },
);
