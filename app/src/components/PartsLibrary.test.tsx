import { clearMocks } from "@tauri-apps/api/mocks";
import type { ReactNode } from "react";
import { afterEach, beforeEach, expect, test, vi } from "vitest";
import { commands, page, userEvent } from "vitest/browser";
import { render as renderAlone } from "vitest-browser-react";
import "../App.css";
import { type FileItem, MAX_ITEMS, writeRobot } from "../lib/robot";
import * as robotFiles from "../lib/robotFiles";
import { ServerClient, UNREACHABLE } from "../lib/serverClient";
import { type PartsLibrary, partsOf } from "../state/parts";
import { RobotEditor } from "../state/robot";
import { answer, inWideFont, plateGlb } from "../testing";
import { CHANNEL, CORE_HEX, type FakePart, FakeServer, json } from "../testingServer";
import { Viewer } from "../view/Viewer";
import { RobotDesign } from "./RobotDesign";

const WHY = "Mechanical leads and mentors can change the robot. Your position: Builder.";
const ROBOT_PROJECT = "33333333-3333-4333-8333-333333333333";
const ROBOT_SHA = "ab".repeat(32);
const robot: FileItem = {
  id: "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa",
  kind: "file",
  file: ROBOT_SHA,
  name: "Robot 12-20-26",
  at: [0, 0, 0],
  turn: [0, 0, 0],
};
const REPORT = { units: "mm", total_size: [60, 40, 6], solids: 1, parts: [], parts_cut: 0 };
const SERVO: FakePart = {
  key: "rev:rev-41-1097",
  vendor: "rev",
  name: "Smart Robot Servo",
  sku: "REV-41-1097",
  url: "https://www.revrobotics.com/rev-41-1097/",
  files: [{ name: "REV-41-1097.STEP", file: "c3".repeat(32), bytes: 300_000 }],
  offers: [{ name: "REV-41-1097.STEP", file: "c3".repeat(32), bytes: 300_000 }],
};

let server: FakeServer;
let editor: RobotEditor;
let library: PartsLibrary;
let plate: ArrayBuffer;
/** The STEP files this laptop has converted. */
let onLaptop: Set<string>;
const openPage = vi.fn();
/** Holds back the engine's convert. */
let converting: Promise<void>;

beforeEach(async () => {
  await commands.setTheme("light");
  await page.viewport(1280, 800);
  localStorage.clear();
  plate = await plateGlb();
  onLaptop = new Set([ROBOT_SHA]);
  converting = Promise.resolve();
  openPage.mockReset().mockResolvedValue(null);
  server = new FakeServer();
  server.parts = [SERVO, CHANNEL, CORE_HEX];
  server.install(async (command, args) => {
    if (command === "robot_file_state") return onLaptop.has(args.sha256) ? "ready" : "missing";
    if (command === "download_file") return null;
    if (command === "convert_robot_file") {
      args.onStage.onmessage("model");
      await converting;
      onLaptop.add(args.sha256);
      return REPORT;
    }
    if (command === "robot_file_model") return answer(JSON.stringify(REPORT), plate);
    if (command === "open_part_page") return openPage(args.url);
    throw new Error(`unexpected command ${command}`);
  });
  const client = new ServerClient({ url: server.address, key: server.key });
  editor = new RobotEditor(ROBOT_PROJECT, { files: robotFiles, projectVersion: vi.fn(), keep: vi.fn(), now: Date.now });
  editor.open({ n: 1, source: writeRobot({ robot: 1, items: [robot] }) });
  library = partsOf(ROBOT_PROJECT, editor, {
    files: robotFiles,
    searchParts: (typed, vendor) => client.searchParts(typed, vendor),
    fetchPart: client.fetchPart,
  });
});

afterEach(() => {
  clearMocks();
  localStorage.clear();
  vi.restoreAllMocks();
});

interface More {
  whyNotChange?: string | null;
  whyOffline?: string | null;
}
function design({ whyNotChange = null, whyOffline = null }: More = {}): ReactNode {
  return (
    <div className="app">
      <RobotDesign id={ROBOT_PROJECT} name="Robot" editor={editor} projects={[]} whyNotChange={whyNotChange} hasViewHelp={false}
        onViewTurned={() => {}} parts={library} whyOffline={whyOffline} />
      <aside className="assistant">
        <button type="button">Under the library</button>
      </aside>
    </div>
  );
}

const button = (name: string | RegExp) => page.getByRole("button", { name, exact: true });
const openButton = button("Add a part");
const parts = page.getByRole("dialog", { name: "Parts library" });
const search = parts.getByRole("textbox", { name: "Search for a part" });
const row = (name: string) => parts.getByRole("listitem").filter({ hasText: name });
const at = page.getByRole("region", { name: "At" });
const atX = page.getByRole("textbox", { name: "X", exact: true });
const items = () => editor.getState().doc.items as FileItem[];
const later = (ms = 60) => new Promise((resolve) => setTimeout(resolve, ms));

async function opened(more?: More) {
  const screen = await renderAlone(design(more));
  await openButton.click();
  await expect.element(parts).toBeVisible();
  return screen;
}

test("Add a part opens the library with the focus in the search, on the team's own parts", async () => {
  await opened();
  await expect.element(search).toHaveFocus();
  await expect.element(parts.getByText("2,422 goBILDA and 1,090 REV parts can be searched.")).toBeVisible();
  await expect.element(parts.getByRole("list", { name: "The team's parts" })).toBeVisible();
  await expect.element(row("Smart Robot Servo")).toHaveTextContent(/REV-41-1097.*REV.*Team has it/);
  expect(row("Core Hex Motor").query()).toBeNull();
  await expect.element(parts.getByText("Vendor files are for the team only. Don't pass them on.")).toBeVisible();
  // The library takes the assistant's place, which is not under it for the keyboard or a screen reader.
  expect(page.getByRole("button", { name: "Under the library" }).query()).toBeNull();
  await parts.getByRole("button", { name: "Close" }).click();
  await expect.element(parts).not.toBeInTheDocument();
  await expect.element(openButton).toHaveFocus();
  await expect.element(button("Under the library")).toBeVisible();
});

test("the results come as one types, with name, number, vendor and what the team has", async () => {
  await opened();
  await search.fill("motor");
  await expect.element(row("Core Hex Motor")).toHaveTextContent(/REV-41-1300.*REV/);
  await expect.element(parts.getByText("1 part", { exact: true })).toBeVisible();
  expect(row("Core Hex Motor").getByText("Team has it").query()).toBeNull();
  await search.fill("r");
  await expect.element(parts.getByText("3 parts", { exact: true })).toBeVisible();
  await parts.getByText("goBILDA", { exact: true }).first().click();
  await expect.element(parts.getByRole("radio", { name: "goBILDA" })).toBeChecked();
  await expect.element(parts.getByText("1 part", { exact: true })).toBeVisible();
  await expect.element(row("1120 Series U-Channel")).toBeVisible();
  await search.fill("flywheel");
  await expect.element(parts.getByText('No goBILDA part matches "flywheel".')).toBeVisible();
  await parts.getByText("All", { exact: true }).click();
  await expect.element(parts.getByText('No part matches "flywheel".')).toBeVisible();
});

test("a long list says how much of it is shown", async () => {
  server.parts = Array.from({ length: 60 }, (_, i) => ({ ...CHANNEL, key: `gobilda:${i}`, name: `Channel ${i}`, sku: null }));
  await opened();
  await search.fill("channel");
  await expect.element(parts.getByText("The first 50 of 60 parts. Type more to see fewer.")).toBeVisible();
});

test("one press brings a new part into the robot, picked, and the library stays for the next one", async () => {
  const fetching = Promise.withResolvers<void>();
  const engine = Promise.withResolvers<void>();
  converting = engine.promise;
  server.answerLater = () => (server.lastRequest!.url.endsWith("/parts/fetch") ? fetching.promise : Promise.resolve());
  await opened();
  await search.fill("u-channel");
  const add = button("Add 1120 Series U-Channel (11 Hole, 288 mm Length)");
  await add.click();
  const onItsWay = parts.getByRole("list", { name: "On the way" });
  await expect.element(onItsWay).toHaveTextContent(/1120 Series U-Channel.*Getting it from goBILDA · 0:0\d/);
  await expect.element(onItsWay.getByText("The first time can take a minute or two.")).toBeVisible();
  await expect.element(add).toHaveAttribute("aria-disabled", "true");
  await expect.element(add).toHaveAccessibleDescription("Getting it from goBILDA");
  fetching.resolve();
  await expect.element(onItsWay).toHaveTextContent(/Making the 3D model · 0:0\d/);
  engine.resolve();

  // It stands in the 3D view and is picked; the focus stays where the next part is added.
  await expect.element(button("1120 Series U-Channel (11 Hole, 288 mm Length) 1120-0011-0288 · 60 x 40 x 6 mm")).toHaveAttribute("aria-pressed", "true");
  await expect.element(at).toBeVisible();
  await expect.element(onItsWay).not.toBeInTheDocument();
  await expect.element(parts.getByText("It stands beside the robot. Type its place under At to move it.")).toBeVisible();
  await expect.element(add).toHaveFocus();
  await expect.element(row("1120 Series U-Channel").getByText("Team has it")).toBeVisible();
  expect(items()[1].at[0]).toBeGreaterThan(60); // clear of the robot, whose half is 30
  await expect.element(page.getByText("2 items", { exact: true })).toBeVisible();

  await add.click(); // the same part again: at once
  await expect.element(page.getByText("3 items", { exact: true })).toBeVisible();
  expect(server.requests.filter((name) => name === "POST /parts/fetch")).toHaveLength(1);

  // Closing goes on to its place, which a number replaces.
  await add.element().focus();
  await userEvent.keyboard("{Escape}");
  await expect.element(parts).not.toBeInTheDocument();
  await expect.element(atX).toHaveFocus();
  await userEvent.keyboard("7{Enter}");
  expect(items()[2].at[0]).toBe(7);
});

test("the 3D view makes sure that a new part is seen, once", async () => {
  const reveal = vi.spyOn(Viewer.prototype, "reveal");
  await opened();
  await button("Add Smart Robot Servo").click();
  await vi.waitFor(() => expect(reveal).toHaveBeenCalledExactlyOnceWith(items()[1].id));
  editor.move(items()[1].id, [500, 0, 0], [0, 0, 0]); // the user's own move leaves the view alone
  await later();
  expect(reveal).toHaveBeenCalledTimes(1);
});

test("the words about where it stands go once it is moved", async () => {
  await opened();
  await button("Add Smart Robot Servo").click();
  const hint = parts.getByText("It stands beside the robot. Type its place under At to move it.");
  await expect.element(hint).toBeVisible();
  editor.pick(null);
  await expect.element(parts.getByText("It stands beside the robot. Pick it in the list to move it.")).toBeVisible();
  editor.move(items()[1].id, [500, 0, 0], [0, 0, 0]);
  await expect.element(parts.getByText(/It stands beside the robot/)).not.toBeInTheDocument();
});

test("the keyboard alone: type, go down the list, add, and back to the search", async () => {
  await renderAlone(design());
  openButton.element().focus();
  await userEvent.keyboard("{Enter}");
  await expect.element(search).toHaveFocus();
  await userEvent.keyboard("r");
  await expect.element(parts.getByText("3 parts", { exact: true })).toBeVisible();
  await userEvent.keyboard("{Enter}"); // several match: to the first of them
  await expect.element(button("Add Smart Robot Servo")).toHaveFocus();
  await userEvent.keyboard("{ArrowDown}");
  await expect.element(button("Add 1120 Series U-Channel (11 Hole, 288 mm Length)")).toHaveFocus();
  await userEvent.keyboard("{End}");
  await expect.element(button("Add Core Hex Motor")).toHaveFocus();
  await userEvent.keyboard("{Shift>}{Tab}{/Shift}"); // the part's page
  await expect.element(button("REV: open the page of Core Hex Motor")).toHaveFocus();
  await userEvent.keyboard("{Tab}{Home}{ArrowUp}");
  await expect.element(search).toHaveFocus();
  await userEvent.keyboard("{ArrowDown}{Enter}");
  await expect.element(page.getByText("2 items", { exact: true })).toBeVisible();
  // One match is added from the search itself.
  await search.fill("core hex");
  await expect.element(parts.getByText("1 part", { exact: true })).toBeVisible();
  await userEvent.keyboard("{Enter}");
  await expect.element(page.getByText("3 items", { exact: true })).toBeVisible();
  await expect.element(search).toHaveFocus();
  // The list is one stop: Tab leaves it, however long it is.
  await search.fill("r");
  await expect.element(parts.getByText("3 parts", { exact: true })).toBeVisible();
  const inList = parts.getByRole("list", { name: "Parts" }).element().querySelectorAll('button:not([tabindex="-1"])');
  expect(inList).toHaveLength(2);
});

test("a part number that the list doesn't show is offered, and Enter gets it at once", async () => {
  server.parts = [CHANNEL];
  await opened();
  await search.fill("REV-41-1300");
  const get = button("Get REV-41-1300 from REV");
  await expect.element(get).toBeVisible();
  await expect.element(parts.getByText("The list doesn't show this part.")).toBeVisible();
  server.parts = [CHANNEL, CORE_HEX];
  await get.click();
  await expect.element(button(/^Core Hex Motor REV-41-1300 · /)).toBeVisible();
  expect(JSON.parse(server.lastRequest!.body)).toEqual({ text: "REV-41-1300" });

  // Typed and entered before any answer.
  await search.fill("1120-0011-0288");
  await userEvent.keyboard("{Enter}");
  await expect.element(button(/^1120 Series U-Channel .* 1120-0011-0288 · /)).toBeVisible();
  // A part that is listed is not offered a second time.
  await expect.element(row("1120 Series U-Channel")).toBeVisible();
  expect(parts.getByText("The list doesn't show this part.").query()).toBeNull();
});

test("a product link is offered too, and another shop's link is explained", async () => {
  server.parts = [SERVO];
  await opened();
  await search.fill("https://www.gobilda.com/5203-series-motor/");
  await button("Get the part at this link from goBILDA").click();
  await expect.element(parts.getByRole("alert")).toHaveTextContent("No part has the number https://www.gobilda.com/5203-series-motor/.");
  await search.fill("https://www.andymark.com/products/wheel");
  await expect
    .element(parts.getByText("Only goBILDA and REV links work here. For another shop, save its STEP file and use Import."))
    .toBeVisible();
  expect(server.requests.some((name) => name.includes("andymark"))).toBe(false);
});

test("a part with several files asks which one", async () => {
  const left = { name: "Left.STEP", file: "d1".repeat(32), bytes: 1_200_000 };
  const right = { name: "Right.STEP", file: "d2".repeat(32), bytes: 34_000 };
  server.parts = [{ ...CORE_HEX, offers: [left, right] }];
  await opened();
  await search.fill("core");
  await button("Add Core Hex Motor").click();
  await expect.element(parts.getByText("This part has 2 files. Which one?")).toBeVisible();
  await expect.element(button("Left.STEP, 1.2 MB")).toHaveFocus();
  await button("Right.STEP, 34 kB").click();
  await expect.element(button(/^Core Hex Motor, Right REV-41-1300 · /)).toBeVisible();
  expect(items()[1].file).toBe(right.file);
});

test("closing doesn't stop a part on its way, and its failure can be tried again there", async () => {
  const fetching = Promise.withResolvers<void>();
  const refusal = "goBILDA doesn't answer right now. Try again in a few minutes.";
  let refuses = true;
  server.intercept = (request) => (request === "POST /parts/fetch" && refuses ? json(503, { error: refusal }) : null);
  await opened();
  await search.fill("channel");
  await expect.element(row("1120 Series")).toBeVisible();
  server.holdBack = fetching.promise; // a refusal is not held back by answerLater
  await button("Add 1120 Series U-Channel (11 Hole, 288 mm Length)").click();
  await expect.element(parts.getByText(/^Getting it from goBILDA/)).toBeVisible();
  await parts.getByRole("button", { name: "Close" }).click();
  await expect.element(parts).not.toBeInTheDocument();
  const under = page.getByRole("main").getByRole("list", { name: "On the way" });
  await expect.element(under).toHaveTextContent(/1120 Series U-Channel.*Getting it from goBILDA/);
  fetching.resolve();
  await expect.element(under.getByRole("alert")).toHaveTextContent(refusal);
  refuses = false;
  await under.getByRole("button", { name: "Try again" }).click();
  await expect.element(page.getByText("2 items", { exact: true })).toBeVisible();
  await expect.element(under).not.toBeInTheDocument();
  await expect.element(atX).toHaveFocus(); // its place can be typed at once
});

test("a failed part can be put away", async () => {
  server.parts = [{ ...CORE_HEX, offers: [] }];
  await opened();
  await search.fill("core");
  await button("Add Core Hex Motor").click();
  await expect.element(parts.getByRole("alert")).toHaveTextContent("This part's page has no STEP file.");
  await button("Dismiss Core Hex Motor").click();
  await expect.element(parts.getByRole("alert")).not.toBeInTheDocument();
  await expect.element(search).toHaveFocus();
  expect(items()).toHaveLength(1);
});

test("an older server is said to need its update, not to have failed", async () => {
  server.parts = null;
  await opened();
  await expect.element(parts.getByText("The team's server needs its update before it can find parts.")).toBeVisible();
  expect(parts.getByRole("alert").query()).toBeNull();
  expect(parts.getByRole("button", { name: "Try again" }).query()).toBeNull();
  await search.fill("REV-41-1300"); // nor does it get a part
  await userEvent.keyboard("{Enter}");
  await later(400);
  expect(server.requests).not.toContain("POST /parts/fetch");
  expect(parts.getByRole("alert").query()).toBeNull();
});

test("a search that failed says why, and Try again searches again", async () => {
  server.intercept = () => json(500, { error: "The parts list can't be read." });
  await opened();
  await expect.element(parts.getByRole("alert")).toHaveTextContent("The parts list can't be read.");
  server.intercept = () => null;
  await parts.getByRole("button", { name: "Try again" }).click();
  await expect.element(row("Smart Robot Servo")).toBeVisible();
  expect(parts.getByRole("alert").query()).toBeNull();
});

test("without the server only the parts on this laptop can be used", async () => {
  const screen = await opened();
  await button("Add Smart Robot Servo").click();
  await expect.element(page.getByText("2 items", { exact: true })).toBeVisible();
  server.isUp = false;
  await screen.rerender(design({ whyOffline: UNREACHABLE }));
  await expect.element(parts.getByText(`${UNREACHABLE} Only parts already on this laptop can be used.`)).toBeVisible();
  await expect.element(parts.getByRole("list", { name: "Parts on this laptop" })).toBeVisible();
  await button("Add Smart Robot Servo").click();
  await expect.element(page.getByText("3 items", { exact: true })).toBeVisible();
  await search.fill("REV-41-1300"); // what is not here can't be got
  await expect.element(row("Smart Robot Servo")).not.toBeInTheDocument();
  expect(button("Get REV-41-1300 from REV").query()).toBeNull();
  await expect.element(parts.getByText("No part on this laptop matches.")).toBeVisible();

  server.isUp = true;
  await screen.rerender(design()); // it is back: the search is done after all
  await expect.element(row("Core Hex Motor")).toBeVisible();
});

test("without the server and without parts it says so", async () => {
  await opened({ whyOffline: "Turn on Tailscale to reach the server." });
  await expect
    .element(parts.getByText("Turn on Tailscale to reach the server. Only parts already on this laptop can be used, and it has none yet."))
    .toBeVisible();
});

test("who may not change the robot sees why, before and after the library opened", async () => {
  const screen = await renderAlone(design({ whyNotChange: WHY }));
  await expect.element(openButton).toHaveAttribute("aria-disabled", "true");
  await expect.element(openButton).toHaveAccessibleDescription(WHY);
  (openButton.element() as HTMLElement).click();
  await later();
  expect(parts.query()).toBeNull();

  await screen.rerender(design());
  await openButton.click();
  await expect.element(row("Smart Robot Servo")).toBeVisible();
  await screen.rerender(design({ whyNotChange: WHY })); // the position was changed meanwhile
  const add = button("Add Smart Robot Servo");
  await expect.element(add).toHaveAccessibleDescription(WHY);
  (add.element() as HTMLElement).click();
  await search.click();
  await userEvent.keyboard("{Enter}");
  await later();
  expect(items()).toHaveLength(1);
});

test("a full robot greys Add with the reason", async () => {
  converting = new Promise(() => {}); // nothing is drawn: 200 models take the test browser many seconds
  const many = Array.from({ length: MAX_ITEMS }, () => ({ ...robot, id: crypto.randomUUID(), file: "ee".repeat(32) }));
  editor.open({ n: 2, source: writeRobot({ robot: 1, items: many }) });
  await opened();
  const full = "This robot has 200 items, the most it can have. Remove one first.";
  await expect.element(parts.getByText(full)).toBeVisible();
  await expect.element(button("Add Smart Robot Servo")).toHaveAccessibleDescription(full);
});

test("the vendor's page opens through Rust, and only on the vendor's site", async () => {
  server.parts = [SERVO, { ...CHANNEL, files: CHANNEL.offers, url: "https://evil.example/1120" }];
  await opened();
  await button("REV: open the page of Smart Robot Servo").click();
  expect(openPage).toHaveBeenCalledExactlyOnceWith("https://www.revrobotics.com/rev-41-1097/");
  await expect.element(row("1120 Series")).toHaveTextContent("goBILDA");
  expect(row("1120 Series").getByRole("button").all()).toHaveLength(1); // only Add
});

test("while the library is closed, a part on its way leaves the 3D view most of a small window", async () => {
  await page.viewport(720, 420);
  await opened();
  await button("Add Smart Robot Servo").click();
  await expect.element(parts.getByText(/^It stands beside the robot/)).toBeVisible();
  await search.fill("core");
  await expect.element(row("Core Hex Motor")).toBeVisible();
  server.holdBack = new Promise(() => {});
  await button("Add Core Hex Motor").click();
  await expect.element(parts.getByText(/^Getting it from REV/)).toBeVisible();
  await userEvent.keyboard("{Escape}");
  const strip = page.getByRole("main").getByRole("list", { name: "On the way" });
  await expect.element(strip).toBeVisible();
  expect(document.querySelector(".on-the-way")!.getBoundingClientRect().height).toBeLessThan(40);
  expect(document.querySelector(".robot-view")!.getBoundingClientRect().height).toBeGreaterThan(200);
});

const isInside = (element: Element, width: number, height: number) => {
  const { left, right, top, bottom } = element.getBoundingClientRect();
  return left >= 0 && right <= width && top >= 0 && bottom <= height;
};

test.for([
  [1280, 800, "light", ""],
  [911, 480, "dark", ""],
  [720, 420, "light", ""],
  [720, 420, "dark", " in a wide font"],
] as const)("fits %i x %i in %s%s, with a part on its way and one that failed", async ([width, height, theme, font]) => {
  if (font) inWideFont();
  await commands.setTheme(theme);
  await page.viewport(width, height);
  const long = "5203 Series Yellow Jacket Planetary Gear Motor (19.2:1 Ratio, 24 mm Length 8 mm REX Shaft, 312 RPM, 3.3-5V Encoder)";
  server.parts = Array.from({ length: 20 }, (_, i) => ({ ...CHANNEL, key: `gobilda:${i}`, name: `${long} ${i}`, sku: `5203-2402-00${10 + i}`, offers: [] }));
  await opened();
  await search.fill("motor");
  await expect.element(parts.getByText("20 parts", { exact: true })).toBeVisible();
  await button(`Add ${long} 0`).click();
  await expect.element(parts.getByRole("alert")).toBeVisible();
  server.holdBack = new Promise(() => {});
  await button(`Add ${long} 1`).click();
  await expect.element(parts.getByText(/^Getting it from goBILDA/)).toBeVisible();

  const root = document.documentElement;
  expect([root.scrollWidth, root.scrollHeight]).toEqual([width, height]);
  const box = parts.element();
  expect(box.scrollWidth).toBe(box.clientWidth);
  const note = parts.getByText("Vendor files are for the team only. Don't pass them on.");
  for (const element of [box, search.element(), parts.getByRole("button", { name: "Close" }).element(), note.element()]) {
    expect(isInside(element, width, height), element.outerHTML.slice(0, 80)).toBe(true);
  }
  // The list scrolls inside, and at least one whole part can be read.
  const list = parts.getByRole("list", { name: "Parts" }).element();
  expect(list.scrollHeight).toBeGreaterThan(list.clientHeight);
  expect(list.clientHeight).toBeGreaterThan(list.querySelector("li")!.clientHeight * 0.9);
  expect(isInside(openButton.element(), width, height)).toBe(true);
});
