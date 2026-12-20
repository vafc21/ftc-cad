import { clearMocks } from "@tauri-apps/api/mocks";
import { type ComponentProps, StrictMode, useState, useSyncExternalStore } from "react";
import { afterEach, beforeEach, expect, test, vi } from "vitest";
import { commands, page, userEvent } from "vitest/browser";
import { render } from "vitest-browser-react";
import "../App.css";
import reports from "../lib/fixtures/reports.json";
import { type Me, type Member, type NewCode, dayTime, seenText } from "../lib/team";
import { Workspace } from "../state/workspace";
import { CLAW, FakeServer, json, savedSettings } from "../testingServer";
import { TeamScreen } from "./TeamScreen";

type Props = ComponentProps<typeof TeamScreen>;
type Actions = Props["actions"];
const actions = {
  refreshTeam: vi.fn<Actions["refreshTeam"]>(),
  changes: vi.fn<Actions["changes"]>(),
  invite: vi.fn<Actions["invite"]>(),
  newCode: vi.fn<Actions["newCode"]>(),
  cancelCode: vi.fn<Actions["cancelCode"]>(),
  setPosition: vi.fn<Actions["setPosition"]>(),
  rename: vi.fn<Actions["rename"]>(),
  aiOff: vi.fn<Actions["aiOff"]>(),
  removePerson: vi.fn<Actions["removePerson"]>(),
  removeLaptop: vi.fn<Actions["removeLaptop"]>(),
};
const close = vi.fn();

const DAY = 86_400_000;
const now = Date.now();
const iso = (time: number) => new Date(time).toISOString();
/** Noon, some days ago, by this computer's calendar. */
function daysAgo(days: number): number {
  const at = new Date(now - days * DAY);
  at.setHours(12, 0, 0, 0);
  return at.getTime();
}
const DAYS = ["Sunday", "Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday"];
const weekday = (time: number) => DAYS[new Date(time).getDay()];
/** Two days from now at 10:42. */
const until = new Date(now + 2 * DAY);
until.setHours(10, 42, 0, 0);

/** Ids as the server makes them. */
const uuid = (n: number) => `6f1c2a4e-8b3d-4e5f-9a7b-${String(n).padStart(12, "0")}`;
const [VLAD, RIVERA, ANA, SAM, KIM, JO] = [1, 2, 3, 4, 5, 6].map(uuid);
const [VLAD_LAPTOP, RIVERA_LAPTOP, SAM_LAPTOP, SAM_DESKTOP, JO_LAPTOP] = [11, 12, 13, 14, 15].map(uuid);
const vlad: Member = {
  id: VLAD,
  name: "Vlad",
  position: "mentor",
  isOwner: true,
  ai: true,
  seenAt: iso(now),
  laptops: [{ id: VLAD_LAPTOP, name: "Vlad's laptop", seenAt: iso(now) }],
  code: null,
  ranOut: false,
};
const rivera: Member = {
  id: RIVERA,
  name: "Ms. Rivera",
  position: "mentor",
  isOwner: false,
  ai: false,
  seenAt: iso(now - 5 * 60_000),
  laptops: [{ id: RIVERA_LAPTOP, name: "Ms. Rivera's laptop", seenAt: iso(now - 5 * 60_000) }],
  code: null,
  ranOut: false,
};
const ana: Member = {
  id: ANA,
  name: "Ana Cruz",
  position: "lead",
  isOwner: false,
  ai: false,
  seenAt: null,
  laptops: [],
  code: { forNewPerson: true, expiresAt: until.toISOString() },
  ranOut: false,
};
const sam: Member = {
  id: SAM,
  name: "Sam Lee",
  position: "builder",
  isOwner: false,
  ai: false,
  seenAt: iso(daysAgo(3)),
  laptops: [
    { id: SAM_LAPTOP, name: "Sam's laptop", seenAt: iso(daysAgo(3)) },
    { id: SAM_DESKTOP, name: "Sam's desktop", seenAt: iso(daysAgo(4)) },
  ],
  code: null,
  ranOut: false,
};
const kim: Member = { id: KIM, name: "Kim Park", position: "builder", isOwner: false, ai: false, seenAt: null, laptops: [], code: null, ranOut: true };
const jo: Member = {
  id: JO,
  name: "Jo Diaz",
  position: "builder",
  isOwner: false,
  ai: true,
  seenAt: iso(daysAgo(1)),
  laptops: [{ id: JO_LAPTOP, name: "Jo's laptop", seenAt: iso(daysAgo(1)) }],
  code: null,
  ranOut: false,
};
const meOf = ({ id, name, position, ai, isOwner }: Member): Me => ({ personId: id, name, position, ai: !!ai, isOwner, laptopName: `${name}'s laptop` });
const URL = "http://100.104.22.23:8787";
const mentorState: Props["state"] = {
  url: URL,
  hasKey: true,
  me: meOf(vlad),
  team: { isMentor: true, people: [vlad, rivera, ana, sam, kim, jo] },
};
/** As the server sends it to everyone else: names and positions only. */
const plain = ({ id, name, position, isOwner }: Member): Member => ({ id, name, position, isOwner });
const builderState: Props["state"] = {
  url: URL,
  hasKey: true,
  me: meOf(sam),
  team: { isMentor: false, people: [vlad, rivera, ana, sam].map(plain) },
};
const madeCode: NewCode = { code: "KD7F-QX3M-PW9T", name: "Kim Park", position: "builder", expiresAt: until.toISOString() };

beforeEach(async () => {
  await commands.setTheme("light");
  await page.viewport(1366, 768);
  actions.refreshTeam.mockReset().mockResolvedValue();
  actions.changes.mockReset().mockResolvedValue([]);
  actions.invite.mockReset().mockResolvedValue({ ...madeCode, name: "Ana Cruz" });
  actions.newCode.mockReset().mockResolvedValue(madeCode);
  for (const change of [actions.cancelCode, actions.setPosition, actions.rename, actions.aiOff, actions.removePerson, actions.removeLaptop]) {
    change.mockReset().mockResolvedValue(null);
  }
  close.mockReset();
});

afterEach(() => {
  vi.restoreAllMocks();
});

const screen = page.getByRole("dialog", { name: "Team" });
const list = page.getByRole("listbox");
const row = (name: string) => page.getByRole("option", { name: new RegExp(`^${name.replace(".", "\\.")}[ ,]`) });
const strip = page.getByRole("region");
const button = (name: string) => page.getByRole("button", { name, exact: true });

async function opened(state = mentorState) {
  const shown = await render(<TeamScreen state={state} actions={actions} onClose={close} />);
  await expect.element(screen).toBeVisible();
  return shown;
}
async function picked(name: string) {
  await row(name).click();
  await expect.element(row(name)).toHaveAttribute("aria-selected", "true");
}
/** The text that `aria-describedby` points to. */
const reasonOf = (element: Element) =>
  (element.getAttribute("aria-describedby") ?? "")
    .split(" ")
    .map((id) => document.getElementById(id)?.textContent ?? "")
    .join(" ");

/** A button that has an open promise, and the way to answer it. */
function later<T>() {
  let answer!: (value: T) => void;
  const promise = new Promise<T>((resolve) => (answer = resolve));
  return { promise, answer };
}

test("a mentor sees name, position, AI and when seen, and each row reads in full", async () => {
  await opened();
  expect(actions.refreshTeam).toHaveBeenCalledOnce();
  for (const name of ["What changed", "Invite someone", "Close"]) await expect.element(button(name)).toBeVisible();
  expect(page.getByRole("option").all()).toHaveLength(6);
  await expect.element(row("Vlad")).toHaveAccessibleName("Vlad (owner), Mentor, AI on, seen now");
  await expect.element(row("Ms. Rivera")).toHaveAccessibleName(`Ms. Rivera, Mentor, AI off, ${seenText(rivera.seenAt!, Date.now())}`);
  await expect.element(row("Ana Cruz")).toHaveAccessibleName("Ana Cruz, Mechanical lead, AI off, invite waiting");
  await expect.element(row("Sam Lee")).toHaveAccessibleName(`Sam Lee, Builder, AI off, seen ${weekday(daysAgo(3))}`);
  await expect.element(row("Kim Park")).toHaveAccessibleName("Kim Park, Builder, AI off, invite ran out");
  await expect.element(row("Jo Diaz")).toHaveAccessibleName(`Jo Diaz, Builder, AI on, seen ${weekday(daysAgo(1))}`);
  // What the eye reads is the same.
  const cells = (name: string) => [...row(name).element().children].map((cell) => cell.textContent);
  expect(cells("Vlad")).toEqual(["Vlad (owner)", "Mentor", "AI on", "seen now"]);
  expect(cells("Sam Lee")).toEqual(["Sam Lee", "Builder", "AI off", `seen ${weekday(daysAgo(3))}`]);
  expect(cells("Ana Cruz")).toEqual(["Ana Cruz", "Mechanical lead", "AI off", "invite waiting"]);
  await picked("Sam Lee");
  await expect.element(strip).toHaveAccessibleName("Sam Lee · Builder");
  await expect.element(strip.getByText(/^2 laptops:/)).toHaveTextContent(
    `2 laptops: Sam's laptop (${weekday(daysAgo(3))}), Sam's desktop (${weekday(daysAgo(4))})`,
  );
  for (const name of ["Change position...", "Laptops...", "New code for another laptop", "Rename...", "Remove Sam from the team"]) {
    await expect.element(strip.getByRole("button", { name, exact: true })).toBeVisible();
  }
});

test("everyone else sees only names and positions, and who approves", async () => {
  await opened(builderState);
  await expect.element(page.getByText("Mentors and mechanical leads approve what goes into the robot.")).toBeVisible();
  await expect.element(row("Vlad")).toHaveAccessibleName("Vlad (owner), Mentor");
  await expect.element(row("Ana Cruz")).toHaveAccessibleName("Ana Cruz, Mechanical lead");
  await expect.element(row("Sam Lee")).toHaveAccessibleName("Sam Lee, Builder");
  expect(screen.getByText(/AI|seen|invite/).query()).toBeNull();
  expect(screen.getByRole("button").all().map((found) => found.element().getAttribute("aria-label") ?? found.element().textContent)).toEqual(["Close"]);
  expect(strip.query()).toBeNull();
});

test("Up and Down move by person, Tab goes into the strip, Escape closes and the focus goes back to Team", async () => {
  function Harness() {
    const [isOpen, setIsOpen] = useState(false);
    return (
      <div className="app">
        <button type="button" onClick={() => setIsOpen(true)}>
          Team
        </button>
        {isOpen && <TeamScreen state={mentorState} actions={actions} onClose={() => setIsOpen(false)} />}
      </div>
    );
  }
  await render(<StrictMode><Harness /></StrictMode>); // as the app runs, which starts everything twice
  await button("Team").click();
  await expect.element(row("Vlad")).toHaveFocus();
  await expect.element(row("Vlad")).toHaveAttribute("aria-selected", "true");
  await userEvent.keyboard("{ArrowDown}");
  await expect.element(row("Ms. Rivera")).toHaveFocus();
  await expect.element(row("Ms. Rivera")).toHaveAttribute("aria-selected", "true");
  await expect.element(row("Vlad")).toHaveAttribute("aria-selected", "false");
  await expect.element(strip).toHaveAccessibleName("Ms. Rivera · Mentor");
  await userEvent.keyboard("{ArrowDown}{ArrowDown}");
  await expect.element(row("Sam Lee")).toHaveFocus();
  await userEvent.keyboard("{ArrowUp}");
  await expect.element(row("Ana Cruz")).toHaveFocus();
  await userEvent.keyboard("{End}");
  await expect.element(row("Jo Diaz")).toHaveFocus();
  await userEvent.keyboard("{ArrowDown}"); // the last stays
  await expect.element(row("Jo Diaz")).toHaveFocus();
  await userEvent.keyboard("{Home}");
  await expect.element(row("Vlad")).toHaveFocus();
  await userEvent.keyboard("{ArrowDown}{ArrowDown}{ArrowDown}");
  await expect.element(strip).toHaveAccessibleName("Sam Lee · Builder");
  // One stop for the whole list: Tab goes on into the strip, and back to the picked person.
  await userEvent.keyboard("{Tab}");
  await expect.element(strip.getByRole("button", { name: "Change position..." })).toHaveFocus();
  await userEvent.keyboard("{Shift>}{Tab}{/Shift}");
  await expect.element(row("Sam Lee")).toHaveFocus();
  await userEvent.keyboard("{Escape}");
  await expect.element(screen).not.toBeInTheDocument();
  await expect.element(button("Team")).toHaveFocus();
});

test("moving through the position choices changes nothing until Change position", async () => {
  await opened();
  await picked("Sam Lee");
  await strip.getByRole("button", { name: "Change position..." }).click();
  const step = page.getByRole("dialog", { name: "Sam Lee's position" });
  await expect.element(step).toBeVisible();
  expect(step.getByRole("radio").all().map((radio) => radio.element().getAttribute("value"))).toEqual(["none", "builder", "lead", "mentor"]);
  await expect.element(step.getByRole("radio", { name: "No position yet" })).toHaveAccessibleDescription("can look and try things");
  await expect.element(step.getByRole("radio", { name: "Mentor" })).toHaveAccessibleDescription("also runs the team");
  const builder = step.getByRole("radio", { name: "Builder" });
  await expect.element(builder).toBeChecked();
  await expect.element(builder).toHaveFocus();
  await userEvent.keyboard("{ArrowDown}{ArrowDown}{ArrowUp}");
  await expect.element(step.getByRole("radio", { name: "Mechanical lead" })).toBeChecked();
  expect(actions.setPosition).not.toHaveBeenCalled();

  // Escape is the step's Cancel: the Team screen stays.
  await userEvent.keyboard("{Escape}");
  await expect.element(step).not.toBeInTheDocument();
  await expect.element(screen).toBeVisible();
  expect(close).not.toHaveBeenCalled();
  await expect.element(strip.getByRole("button", { name: "Change position..." })).toHaveFocus();
  expect(actions.setPosition).not.toHaveBeenCalled();

  const answer = later<string | null>();
  actions.setPosition.mockReturnValueOnce(answer.promise);
  await strip.getByRole("button", { name: "Change position..." }).click();
  await step.getByRole("radio", { name: "Mechanical lead" }).click();
  expect(actions.setPosition).not.toHaveBeenCalled();
  const change = step.getByRole("button", { name: /Change position|Changing…/ });
  await change.click();
  await expect.element(change).toHaveTextContent("Changing…");
  await expect.element(change).toHaveAttribute("aria-disabled", "true");
  await change.click({ force: true });
  expect(actions.setPosition).toHaveBeenCalledExactlyOnceWith(SAM, "lead");
  answer.answer(null);
  await expect.element(step).not.toBeInTheDocument();
  await expect.element(screen.getByRole("status")).toHaveTextContent("Sam Lee is now a Mechanical lead.");
  await expect.element(strip.getByRole("button", { name: "Change position..." })).toHaveFocus();

  actions.setPosition.mockResolvedValueOnce("The team needs at least one mentor.");
  await strip.getByRole("button", { name: "Change position..." }).click();
  await step.getByRole("radio", { name: "Mentor" }).click();
  await step.getByRole("button", { name: "Change position" }).click();
  await expect.element(step.getByRole("alert")).toHaveTextContent("The team needs at least one mentor.");
  await step.getByRole("button", { name: "Cancel" }).click();
  await expect.element(step).not.toBeInTheDocument();
});

test("the AI is text: Switch off for others, 'Only Vlad can switch it on.', and the owner's line", async () => {
  await opened();
  expect(page.getByRole("switch").query()).toBeNull();
  expect(page.getByRole("checkbox").query()).toBeNull();
  await expect.element(strip.getByText("AI: on. The owner's AI is set on the Jetson.")).toBeVisible();
  expect(strip.getByRole("button", { name: /Switch/ }).query()).toBeNull();

  await picked("Sam Lee");
  await expect.element(strip.getByText("AI: off. Only Vlad can switch it on.")).toBeVisible();
  expect(page.getByRole("button", { name: /Switch/ }).query()).toBeNull();

  await picked("Jo Diaz");
  await expect.element(strip.getByText("AI: on", { exact: true })).toBeVisible();
  const switchOff = strip.getByRole("button", { name: "Switch off" });
  // Only the owner can switch it on again, so it asks first, with the focus on Cancel.
  await switchOff.click();
  const asked = page.getByRole("dialog", { name: "Switch the AI off for Jo Diaz?" });
  await expect.element(asked).toBeVisible();
  await expect.element(asked).toHaveAccessibleDescription("Only Vlad can switch it on again, on the Jetson.");
  await expect.element(asked.getByRole("button", { name: "Cancel" })).toHaveFocus();
  await userEvent.keyboard("{Enter}");
  await expect.element(asked).not.toBeInTheDocument();
  await expect.element(switchOff).toHaveFocus();
  await switchOff.click();
  await userEvent.keyboard("{Escape}");
  await expect.element(asked).not.toBeInTheDocument();
  await expect.element(screen).toBeVisible();
  expect(actions.aiOff).not.toHaveBeenCalled();

  const answer = later<string | null>();
  actions.aiOff.mockReturnValueOnce(answer.promise);
  await switchOff.click();
  const sure = asked.getByRole("button", { name: /^Switch off$|Switching off…/ });
  await sure.click();
  await expect.element(sure).toHaveTextContent("Switching off…");
  await expect.element(sure).toHaveAttribute("aria-disabled", "true");
  await sure.click({ force: true });
  expect(actions.aiOff).toHaveBeenCalledExactlyOnceWith(JO);
  answer.answer(null);
  await expect.element(asked).not.toBeInTheDocument();
  await expect.element(screen.getByRole("status")).toHaveTextContent("The AI is off for Jo Diaz.");
  expect(page.getByRole("button", { name: /Switch on/ }).query()).toBeNull();
});

test("a refused AI switch says why in the question, and names 'the owner' when not known", async () => {
  const team = [{ ...vlad, isOwner: false }, rivera, jo];
  await opened({ url: URL, hasKey: true, me: meOf(rivera), team: { isMentor: true, people: team } });
  await picked("Jo Diaz");
  await strip.getByRole("button", { name: "Switch off" }).click();
  const asked = page.getByRole("dialog", { name: "Switch the AI off for Jo Diaz?" });
  await expect.element(asked).toHaveAccessibleDescription("Only the owner can switch it on again, on the Jetson.");
  actions.aiOff.mockResolvedValueOnce("Only mentors can change the team. Your position: Builder.");
  await asked.getByRole("button", { name: "Switch off" }).click();
  await expect.element(asked.getByRole("alert")).toHaveTextContent("Only mentors can change the team. Your position: Builder.");
});

test("only the owner switches the AI on, named from the team list, or 'the owner' when not known", async () => {
  // The owner is Ms. Rivera here, not Vlad.
  const team = [{ ...rivera, isOwner: true }, { ...vlad, isOwner: false }, sam];
  const { rerender } = await opened({ url: URL, hasKey: true, me: meOf(vlad), team: { isMentor: true, people: team } });
  await picked("Sam Lee");
  await expect.element(strip.getByText("AI: off. Only Ms. Rivera can switch it on.")).toBeVisible();
  expect(screen.getByText(/Only Vlad/).query()).toBeNull();
  await button("Invite someone").click();
  await expect.element(page.getByText("The AI starts off. Only Ms. Rivera can switch it on.")).toBeVisible();
  await userEvent.keyboard("{Escape}");

  // No owner in the list.
  await rerender(<TeamScreen state={{ url: URL, hasKey: true, me: meOf(vlad), team: { isMentor: true, people: [{ ...vlad, isOwner: false }, sam] } }} actions={actions} onClose={close} />);
  await picked("Sam Lee");
  await expect.element(strip.getByText("AI: off. Only the owner can switch it on.")).toBeVisible();
});

test("the owner's strip has no Rename, Remove, Laptops or new code", async () => {
  await opened();
  await expect.element(strip).toHaveAccessibleName("Vlad (owner) · Mentor");
  await expect.element(strip.getByText("The owner is changed on the Jetson.")).toBeVisible();
  await expect.element(strip.getByText("1 laptop: Vlad's laptop (now)")).toBeVisible();
  for (const name of [/Rename/, /Remove/, /Laptops/, /code/]) expect(strip.getByRole("button", { name }).query()).toBeNull();
  const change = strip.getByRole("button", { name: "Change position..." });
  await expect.element(change).toHaveAttribute("aria-disabled", "true");
  expect(reasonOf(change.element())).toBe("The owner is changed on the Jetson.");
  await change.click({ force: true });
  expect(page.getByRole("dialog", { name: /position/ }).query()).toBeNull();
});

test("removing asks first, with what stays", async () => {
  const { rerender } = await opened();
  await picked("Sam Lee");
  const remove = strip.getByRole("button", { name: "Remove Sam from the team" });
  await remove.click();
  const step = page.getByRole("dialog", { name: "Remove Sam Lee from the team?" });
  await expect.element(step).toBeVisible();
  await expect.element(step.getByText("Sam's 2 laptops stop working. Sam's versions, requests and approvals stay in History.")).toBeVisible();
  await expect.element(step).toHaveAccessibleDescription("Sam's 2 laptops stop working. Sam's versions, requests and approvals stay in History.");
  await expect.element(step.getByRole("button", { name: "Cancel" })).toHaveFocus();
  await userEvent.keyboard("{Enter}");
  await expect.element(step).not.toBeInTheDocument();
  await expect.element(remove).toHaveFocus();
  await remove.click();
  await userEvent.keyboard("{Escape}");
  await expect.element(step).not.toBeInTheDocument();
  await expect.element(screen).toBeVisible();
  await expect.element(remove).toHaveFocus();
  expect(actions.removePerson).not.toHaveBeenCalled();

  const answer = later<string | null>();
  actions.removePerson.mockReturnValueOnce(answer.promise);
  await remove.click();
  const sure = step.getByRole("button", { name: /Remove Sam Lee|Removing…/ });
  await sure.click();
  await expect.element(sure).toHaveTextContent("Removing…");
  await expect.element(sure).toHaveAttribute("aria-disabled", "true");
  await expect.element(sure).toHaveAccessibleDescription(""); // its label says it
  expect(actions.removePerson).toHaveBeenCalledExactlyOnceWith(SAM);
  answer.answer(null);
  await expect.element(step).not.toBeInTheDocument();
  await expect.element(screen.getByRole("status")).toHaveTextContent("Sam Lee is no longer on the team.");
  await rerender(<TeamScreen state={{ ...mentorState, team: { isMentor: true, people: [vlad, rivera, ana, kim, jo] } }} actions={actions} onClose={close} />);
  await expect.element(row("Kim Park")).toHaveAttribute("aria-selected", "true");
  await expect.element(row("Kim Park")).toHaveFocus();
});

test("an invite waiting shows when it runs out and Cancel invite; one that ran out shows New code", async () => {
  await opened();
  await picked("Ana Cruz");
  await expect.element(strip).toHaveAccessibleName("Ana Cruz · Mechanical lead");
  await expect.element(strip.getByText(`Runs out ${dayTime(until.getTime(), Date.now())}`, { exact: true })).toBeVisible();
  const answer = later<string | null>();
  actions.cancelCode.mockReturnValueOnce(answer.promise);
  const cancel = strip.getByRole("button", { name: /Cancel invite|Cancelling…/ });
  await cancel.click();
  await expect.element(cancel).toHaveTextContent("Cancelling…");
  expect(actions.cancelCode).toHaveBeenCalledExactlyOnceWith(ANA);
  answer.answer(null);
  await expect.element(screen.getByRole("status")).toHaveTextContent("The invite for Ana Cruz is cancelled.");

  await picked("Kim Park");
  await expect.element(strip.getByText("No laptop yet. The invite ran out.")).toBeVisible();
  const made = later<NewCode | string>();
  actions.newCode.mockReturnValueOnce(made.promise);
  const newCode = strip.getByRole("button", { name: /^New code$|Making a code…/ });
  await newCode.click();
  await expect.element(newCode).toHaveTextContent("Making a code…");
  await expect.element(newCode).toHaveAttribute("aria-disabled", "true");
  await expect.element(newCode).toHaveAccessibleDescription(""); // its label says it
  made.answer(madeCode);
  const code = page.getByRole("dialog", { name: "Invite for Kim Park" });
  await expect.element(code).toBeVisible();
  await expect.element(code.getByRole("img")).toHaveTextContent("KD7F-QX3M-PW9T");
  await expect.element(code.getByText("100.104.22.23", { exact: true })).toBeVisible();
  expect(actions.newCode).toHaveBeenCalledExactlyOnceWith(KIM);
  await userEvent.keyboard("{Escape}"); // the code's step closes, not the Team screen
  await expect.element(code).not.toBeInTheDocument();
  await expect.element(screen).toBeVisible();
  await expect.element(strip.getByRole("button", { name: "New code" })).toHaveFocus();

  actions.newCode.mockResolvedValueOnce("Only Jo Diaz or the Jetson can make a code for another laptop of Jo Diaz.");
  await picked("Sam Lee");
  await strip.getByRole("button", { name: "New code for another laptop" }).click();
  await expect.element(screen.getByRole("alert")).toHaveTextContent("Only Jo Diaz or the Jetson can make a code for another laptop of Jo Diaz.");
  // The sentence was about Sam: it goes when someone else is picked.
  await picked("Kim Park");
  expect(screen.getByRole("alert").query()).toBeNull();
});

test("a person with the AI on gets a new code only from themselves or the Jetson, and it says so", async () => {
  await opened();
  await picked("Jo Diaz");
  const newCode = strip.getByRole("button", { name: "New code for another laptop" });
  await expect.element(newCode).toHaveAttribute("aria-disabled", "true");
  expect(reasonOf(newCode.element())).toBe("Only Jo Diaz or the Jetson can make a code for another laptop of Jo Diaz.");
  await newCode.click({ force: true });
  expect(actions.newCode).not.toHaveBeenCalled();
});

test("the last mentor's own Change position is not available and says why", async () => {
  const alone: Props["state"] = { url: URL, hasKey: true, me: meOf(rivera), team: { isMentor: true, people: [rivera, sam] } };
  const { rerender } = await opened(alone);
  await expect.element(strip).toHaveAccessibleName("Ms. Rivera · Mentor");
  const change = strip.getByRole("button", { name: "Change position..." });
  await expect.element(change).toHaveAttribute("aria-disabled", "true");
  expect(reasonOf(change.element())).toBe("The team needs at least one mentor.");
  await expect.element(strip.getByText("The team needs at least one mentor.")).toBeVisible();
  await change.click({ force: true });
  expect(page.getByRole("dialog", { name: /position/ }).query()).toBeNull();
  const remove = strip.getByRole("button", { name: "Remove Ms. Rivera from the team" });
  await expect.element(remove).toHaveAttribute("aria-disabled", "true");
  expect(reasonOf(remove.element())).toBe("The team needs at least one mentor.");
  const rename = strip.getByRole("button", { name: "Rename..." });
  await expect.element(rename).toHaveAttribute("aria-disabled", "true");
  expect(reasonOf(rename.element())).toBe("Ask a mentor or the Jetson to change your name.");

  // With another mentor, it can be changed.
  await rerender(<TeamScreen state={{ ...alone, team: { isMentor: true, people: [vlad, rivera, sam] } }} actions={actions} onClose={close} />);
  await picked("Ms. Rivera");
  await expect.element(change).not.toHaveAttribute("aria-disabled", "true");
  await change.click();
  await expect.element(page.getByRole("dialog", { name: "Ms. Rivera's position" })).toBeVisible();
});

test("What changed lists the changes newest first", async () => {
  const newer = now - 3 * DAY;
  const older = now - 4 * DAY;
  actions.changes.mockResolvedValue([
    { at: iso(newer), text: "Ms. Rivera made Sam Lee a Builder" },
    { at: iso(older), text: "Vlad (on the Jetson) switched the AI on for Ana Cruz" },
  ]);
  await opened();
  await button("What changed").click();
  const step = page.getByRole("dialog", { name: "What changed" });
  await expect.element(step.getByRole("listitem").first()).toBeVisible();
  expect(step.getByRole("listitem").all().map((item) => item.element().textContent)).toEqual([
    `Ms. Rivera made Sam Lee a Builder, ${dayTime(newer, Date.now())}`,
    `Vlad (on the Jetson) switched the AI on for Ana Cruz, ${dayTime(older, Date.now())}`,
  ]);
  await userEvent.keyboard("{Escape}");
  await expect.element(step).not.toBeInTheDocument();
  await expect.element(screen).toBeVisible();
  await expect.element(button("What changed")).toHaveFocus();

  actions.changes.mockRejectedValueOnce(new Error("The server can't be reached."));
  await button("What changed").click();
  await expect.element(step.getByRole("alert")).toHaveTextContent("The server can't be reached.");
});

test("Laptops lists each laptop with when it was seen, and removing one asks first", async () => {
  await opened();
  await picked("Sam Lee");
  await strip.getByRole("button", { name: "Laptops..." }).click();
  const step = page.getByRole("dialog", { name: "Laptops of Sam Lee" });
  await expect.element(step.getByText(/Sam's laptop,/)).toHaveTextContent(`Sam's laptop, seen ${weekday(daysAgo(3))}`);
  await step.getByRole("button", { name: "Remove Sam's desktop" }).click();
  const sure = page.getByRole("dialog", { name: "Remove Sam's desktop? It will need a new code to join again." });
  await expect.element(sure.getByRole("button", { name: "Cancel" })).toHaveFocus();
  await userEvent.keyboard("{Escape}");
  await expect.element(sure).not.toBeInTheDocument();
  await expect.element(step).toBeVisible();
  await expect.element(step.getByRole("button", { name: "Remove Sam's desktop" })).toHaveFocus();
  expect(actions.removeLaptop).not.toHaveBeenCalled();
  await step.getByRole("button", { name: "Remove Sam's desktop" }).click();
  await sure.getByRole("button", { name: "Remove", exact: true }).click();
  expect(actions.removeLaptop).toHaveBeenCalledExactlyOnceWith(SAM_DESKTOP);
  await expect.element(sure).not.toBeInTheDocument();
  await expect.element(step.getByRole("button", { name: "Done" })).toHaveFocus();
});

test("removing the laptop in use, or oneself, says so first, with the focus on Cancel", async () => {
  const me = { ...meOf(rivera), laptopId: RIVERA_LAPTOP };
  await opened({ url: URL, hasKey: true, me, team: { isMentor: true, people: [vlad, rivera, sam] } });
  const warned = page.getByText("This is the laptop you're using. It will stop working at once.");
  await picked("Ms. Rivera");
  await strip.getByRole("button", { name: "Laptops..." }).click();
  const step = page.getByRole("dialog", { name: "Laptops of Ms. Rivera" });
  await expect.element(step.getByText(/Ms\. Rivera's laptop/)).toHaveTextContent(/^Ms\. Rivera's laptop \(this laptop\), seen /);
  await step.getByRole("button", { name: "Remove Ms. Rivera's laptop" }).click();
  const sure = page.getByRole("dialog", { name: "Remove Ms. Rivera's laptop? It will need a new code to join again." });
  await expect.element(sure.getByText("This is the laptop you're using. It will stop working at once.")).toBeVisible();
  // Read out with the question, for a screen reader that starts on Cancel.
  await expect.element(sure).toHaveAccessibleDescription("This is the laptop you're using. It will stop working at once.");
  await expect.element(sure.getByRole("button", { name: "Cancel" })).toHaveFocus();
  await userEvent.keyboard("{Escape}{Escape}");
  await expect.element(step).not.toBeInTheDocument();

  await strip.getByRole("button", { name: "Remove Ms. Rivera from the team" }).click();
  const removing = page.getByRole("dialog", { name: "Remove Ms. Rivera from the team?" });
  await expect.element(removing.getByText("This is you. The laptop you're using will stop working at once.")).toBeVisible();
  await expect
    .element(removing)
    .toHaveAccessibleDescription(
      "Ms. Rivera's laptop stops working. Ms. Rivera's versions, requests and approvals stay in History. This is you. The laptop you're using will stop working at once.",
    );
  await expect.element(removing.getByRole("button", { name: "Cancel" })).toHaveFocus();
  await userEvent.keyboard("{Escape}");
  expect(actions.removePerson).not.toHaveBeenCalled();
  expect(actions.removeLaptop).not.toHaveBeenCalled();

  // Someone else's laptops: no such words.
  await picked("Sam Lee");
  await strip.getByRole("button", { name: "Laptops..." }).click();
  expect(page.getByText(/this laptop/).query()).toBeNull();
  await page.getByRole("button", { name: "Remove Sam's desktop" }).click();
  expect(warned.query()).toBeNull();
  await userEvent.keyboard("{Escape}{Escape}");
  await strip.getByRole("button", { name: "Remove Sam from the team" }).click();
  expect(page.getByText(/This is you/).query()).toBeNull();
});

/** A real workspace and a fake server, with this laptop's person a mentor next to Vlad. */
async function realTeam(people: Member[]) {
  const server = new FakeServer();
  server.projects = [{ id: CLAW, name: "Claw", versions: ["claw 1"] }];
  Object.assign(server.person, { person_id: RIVERA, name: "Ms. Rivera", is_owner: false, ai: false });
  const person = (member: Member) => ({
    id: member.id,
    name: member.name,
    position: member.position,
    is_owner: member.isOwner,
    ai: member.ai,
    seen_at: member.seenAt,
    laptops: member.laptops!.map(({ id, name, seenAt }) => ({ id, name, seen_at: seenAt })),
    code: null,
    ran_out: false,
  });
  server.team = { is_mentor: true, people: people.map(person) };
  const settings = { ...savedSettings(server), name: "Ms. Rivera" };
  server.install((command) => (command === "load_settings" ? settings : null));
  const workspace = new Workspace({
    runDesign: vi.fn().mockResolvedValue({ report: reports.plate, glb: new ArrayBuffer() }),
    takePictures: vi.fn(),
  });
  workspace.start();
  await vi.waitFor(() => expect(workspace.getState().me?.position).toBe("mentor"));
  function Screen() {
    const state = useSyncExternalStore(workspace.subscribe, workspace.getState);
    return <TeamScreen state={state} actions={workspace} onClose={close} />;
  }
  await render(<Screen />);
  return { server, workspace, person };
}

test("a press refused because the list was out of date shows the new list", async () => {
  const { server, workspace, person } = await realTeam([vlad, rivera, sam]);
  try {
    await picked("Sam Lee");
    // Another mentor removed Sam a moment ago.
    server.team = { is_mentor: true, people: [vlad, rivera].map(person) };
    server.intercept = (request) => (request.startsWith("POST /team/") ? json(404, { error: "Nobody like that is on the team." }) : null);
    await strip.getByRole("button", { name: "New code for another laptop" }).click();
    await expect.element(screen.getByRole("alert")).toHaveTextContent("Nobody like that is on the team.");
    await expect.element(row("Sam Lee")).not.toBeInTheDocument();
    expect(page.getByRole("option").all()).toHaveLength(2);
    await expect.element(page.getByRole("option", { selected: true })).toHaveFocus();
  } finally {
    workspace.stop();
    clearMocks();
  }
});

test("a mentor who stops being one sees the plain list at once", async () => {
  const server = new FakeServer();
  server.projects = [{ id: CLAW, name: "Claw", versions: ["claw 1"] }];
  Object.assign(server.person, { person_id: RIVERA, name: "Ms. Rivera", is_owner: false, ai: false });
  const person = (member: Member) => ({
    id: member.id,
    name: member.name,
    position: member.position,
    is_owner: member.isOwner,
    ai: member.ai,
    seen_at: member.seenAt,
    laptops: member.laptops!.map(({ id, name, seenAt }) => ({ id, name, seen_at: seenAt })),
    code: null,
    ran_out: false,
  });
  server.team = { is_mentor: true, people: [vlad, rivera, sam].map(person) };
  const settings = { ...savedSettings(server), name: "Ms. Rivera" };
  server.install((command) => (command === "load_settings" ? settings : null));
  const workspace = new Workspace({
    runDesign: vi.fn().mockResolvedValue({ report: reports.plate, glb: new ArrayBuffer() }),
    takePictures: vi.fn(),
  });
  workspace.start();
  try {
    await vi.waitFor(() => expect(workspace.getState().me?.position).toBe("mentor"));
    function Screen() {
      const state = useSyncExternalStore(workspace.subscribe, workspace.getState);
      return <TeamScreen state={state} actions={workspace} onClose={close} />;
    }
    await render(<Screen />);
    await picked("Sam Lee");
    await expect.element(strip).toHaveAccessibleName("Sam Lee · Builder");

    // Another mentor made this one a Mechanical lead. The server knows; the message is on its way.
    const refused = "Only mentors can change the team. Your position: Mechanical lead.";
    server.intercept = (request) => (request === "GET /team" ? "silent" : request.startsWith("POST /team/") ? json(403, { error: refused }) : null);
    await strip.getByRole("button", { name: "New code for another laptop" }).click();
    await expect.element(screen.getByRole("alert")).toHaveTextContent(refused);

    server.sendMe({ position: "lead" });
    // At once, without waiting for the list (which doesn't come).
    await expect.element(page.getByText("Mentors and mechanical leads approve what goes into the robot.")).toBeVisible();
    expect(strip.query()).toBeNull();
    for (const name of ["What changed", "Invite someone", "Change position...", "New code for another laptop", "Rename..."]) {
      expect(page.getByRole("button", { name }).query()).toBeNull();
    }
    await expect.element(row("Sam Lee")).toHaveAccessibleName("Sam Lee, Builder");
    await expect.element(row("Vlad")).toHaveAccessibleName("Vlad (owner), Mentor");
    expect(screen.getByText(/AI|seen/).query()).toBeNull();
    await expect.element(row("Sam Lee")).toHaveFocus();
  } finally {
    workspace.stop();
    clearMocks();
  }
});

// ---- on a small screen, in both themes ----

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

/** A colour of the theme, as the browser writes it. */
function themeColour(name: string): string {
  const probe = document.createElement("div");
  probe.style.color = `var(${name})`;
  document.body.append(probe);
  const colour = getComputedStyle(probe).color;
  probe.remove();
  return colour;
}

/** Every text of the topmost dialog can be read, nothing sticks out at its sides, and its buttons are inside it. */
function checkFits(dialog: Element, buttons: string[]) {
  const box = dialog.getBoundingClientRect();
  expect(box.top).toBeGreaterThanOrEqual(0);
  expect(box.bottom).toBeLessThanOrEqual(480);
  expect(box.left).toBeGreaterThanOrEqual(0);
  expect(box.right).toBeLessThanOrEqual(911);
  for (const name of buttons) {
    const found = page.getByRole("button", { name, exact: true }).elements().find((element) => dialog.contains(element));
    expect(found, name).toBeDefined();
    const edges = found!.getBoundingClientRect();
    expect(edges.top, name).toBeGreaterThanOrEqual(box.top);
    expect(edges.bottom, name).toBeLessThanOrEqual(box.bottom);
    // Not hidden under the end of a box that scrolls.
    for (let parent = found!.parentElement; parent && parent !== dialog; parent = parent.parentElement) {
      if (getComputedStyle(parent).overflowY === "visible") continue;
      const clip = parent.getBoundingClientRect();
      expect(edges.bottom, name).toBeLessThanOrEqual(clip.bottom + 1);
      expect(edges.top, name).toBeGreaterThanOrEqual(clip.top - 1);
    }
  }
  for (const element of dialog.querySelectorAll("*")) {
    if (element.closest("dialog") !== dialog) continue; // a step on top is checked by itself
    if (element.closest(".for-readers")) continue; // only for screen readers
    const edges = element.getBoundingClientRect();
    if (edges.width > 0) {
      expect(edges.left, element.outerHTML).toBeGreaterThanOrEqual(box.left);
      expect(edges.right, element.outerHTML).toBeLessThanOrEqual(box.right);
    }
    if (getComputedStyle(element).overflowX !== "visible" && !element.matches("input")) {
      expect(element.scrollWidth, element.outerHTML).toBeLessThanOrEqual(element.clientWidth + 1);
    }
    const hasText = [...element.childNodes].some((node) => node.nodeType === Node.TEXT_NODE && node.textContent!.trim());
    if (!hasText) continue;
    const ratio = contrast(getComputedStyle(element).color, backgroundOf(element));
    expect(ratio, element.textContent!).toBeGreaterThanOrEqual(4.5);
  }
  expect([document.documentElement.scrollWidth, document.documentElement.scrollHeight]).toEqual([911, 480]);
}

const topmost = () => [...document.querySelectorAll("dialog[open]")].at(-1)!;

test.for(["light", "dark"] as const)(
  "at 911 x 480 in %s, with 15 people the list scrolls, shows 5 rows, and the strip and the invite buttons are not cut",
  async (theme) => {
    await commands.setTheme(theme);
    await page.viewport(911, 480);
    const others = Array.from({ length: 9 }, (_, n): Member => ({ ...jo, id: uuid(100 + n), name: `Builder number ${n + 1}`, ai: false }));
    const many = { ...mentorState, team: { isMentor: true, people: [vlad, rivera, ana, sam, kim, jo, ...others] } };
    actions.changes.mockResolvedValue(
      Array.from({ length: 30 }, (_, n) => ({ at: iso(now - n * 3_600_000), text: `Ms. Rivera made Builder number ${n} a Builder` })),
    );
    await opened(many);
    expect(page.getByRole("option").all()).toHaveLength(15);
    const box = screen.element().getBoundingClientRect();
    // Over the 3D view: below the top bar, above the bottom line, beside the assistant.
    expect([box.left, box.top, box.width, box.height]).toEqual([0, 44, 631, 406]);

    for (const [name, buttons] of [
      ["Sam Lee", ["Change position...", "Laptops...", "New code for another laptop", "Rename...", "Remove Sam from the team"]],
      ["Vlad", ["Change position..."]],
      ["Ana Cruz", ["Change position...", "Cancel invite", "Rename...", "Remove Ana from the team"]],
      ["Jo Diaz", ["Switch off", "New code for another laptop"]],
    ] as const) {
      await picked(name);
      const rows = list.element();
      const rowHeight = row(name).element().getBoundingClientRect().height;
      expect(rows.clientHeight, name).toBeGreaterThanOrEqual(5 * rowHeight - 1);
      expect(rows.scrollHeight).toBeGreaterThan(rows.clientHeight);
      checkFits(screen.element(), ["What changed", "Invite someone", "Close", ...buttons]);
    }

    await picked("Sam Lee");
    await strip.getByRole("button", { name: "Change position..." }).click();
    checkFits(topmost(), ["Cancel", "Change position"]);
    await userEvent.keyboard("{Escape}");
    await strip.getByRole("button", { name: "Laptops..." }).click();
    await page.getByRole("button", { name: "Remove Sam's desktop" }).click();
    checkFits(topmost(), ["Cancel", "Remove"]);
    await userEvent.keyboard("{Escape}");
    checkFits(topmost(), ["Done"]);
    await userEvent.keyboard("{Escape}");
    await strip.getByRole("button", { name: "Rename..." }).click();
    checkFits(topmost(), ["Cancel", "Rename"]);
    await userEvent.keyboard("{Escape}");
    await strip.getByRole("button", { name: "Remove Sam from the team" }).click();
    checkFits(topmost(), ["Cancel", "Remove Sam Lee"]);
    await userEvent.keyboard("{Escape}");
    await button("What changed").click();
    await expect.element(page.getByRole("listitem").first()).toBeVisible();
    checkFits(topmost(), ["Close"]);
    await userEvent.keyboard("{Escape}");

    await button("Invite someone").click();
    await page.getByRole("textbox", { name: "Name" }).fill("Ana Cruz");
    expect(topmost().getBoundingClientRect().width).toBe(440);
    checkFits(topmost(), ["Cancel", "Make the code"]);
    await page.getByRole("button", { name: "Make the code" }).click();
    await expect.element(page.getByRole("img")).toBeVisible();
    checkFits(topmost(), ["Copy invite message", "Done"]);
  },
);

test.for(["light", "dark"] as const)("the picked row is marked in words and in the selected colour in %s", async (theme) => {
  await commands.setTheme(theme);
  await opened();
  await picked("Sam Lee");
  const selected = row("Sam Lee").element();
  expect(page.getByRole("option").all().filter((option) => option.element().getAttribute("aria-selected") === "true")).toHaveLength(1);
  await expect.element(row("Vlad")).toHaveAttribute("aria-selected", "false");
  const style = getComputedStyle(selected);
  expect(style.borderLeftStyle).toBe("solid");
  expect(style.borderLeftWidth).toBe("2px");
  expect(style.borderLeftColor).toBe(themeColour("--accent"));
  expect(style.backgroundColor).toBe(themeColour("--control"));
  // Not the same on the others.
  const other = getComputedStyle(row("Vlad").element());
  expect(other.borderLeftColor).not.toBe(themeColour("--accent"));
  expect(other.backgroundColor).not.toBe(themeColour("--control"));
  // The mark can be seen against the list, and the text read on it.
  expect(contrast(style.borderLeftColor, backgroundOf(list.element()))).toBeGreaterThanOrEqual(3);
  for (const cell of selected.children) expect(contrast(getComputedStyle(cell).color, style.backgroundColor)).toBeGreaterThanOrEqual(4.5);
});
