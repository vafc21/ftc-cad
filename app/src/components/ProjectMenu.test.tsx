import { beforeEach, expect, test, vi } from "vitest";
import { page, userEvent } from "vitest/browser";
import { render } from "vitest-browser-react";
import { ProjectMenu } from "./ProjectMenu";

const open = vi.fn<(id: string) => Promise<string | null>>();
const create = vi.fn<(name: string) => Promise<string | null>>();
const refresh = vi.fn();
const newRobot = vi.fn<() => Promise<void>>();
const ODD = '<b>Arm</b> "é" 🤖';
const props = {
  title: "Claw",
  version: "version 3",
  openId: "a",
  projects: [
    { id: "a", name: "Claw" },
    { id: "b", name: ODD },
  ],
  canUse: true,
  isSetUp: true,
  onOpen: open,
  onCreate: create,
  onRefresh: refresh,
  onNewRobot: newRobot,
  whyNotNewRobot: null,
};

beforeEach(() => {
  open.mockReset().mockResolvedValue(null);
  create.mockReset().mockResolvedValue(null);
  refresh.mockReset();
  newRobot.mockReset().mockResolvedValue();
});

const button = page.getByRole("button", { name: /^Claw/ }).first();
const menu = page.getByRole("dialog", { name: "Projects" });

test("the name of the project opens the list, which is asked for again", async () => {
  const { container } = await render(<ProjectMenu {...props} />);
  await expect.element(button).toHaveTextContent("Claw version 3");
  expect(refresh).not.toHaveBeenCalled();
  await button.click();
  await expect.element(menu).toBeVisible();
  await vi.waitFor(() => expect(refresh).toHaveBeenCalledOnce());
  await expect.element(menu.getByRole("button", { name: "Claw" })).toHaveAttribute("aria-current", "true");
  expect(container.querySelector("b")).toBeNull(); // names are text
  await menu.getByRole("button", { name: ODD }).click();
  expect(open).toHaveBeenCalledExactlyOnceWith("b");
  await expect.element(menu).not.toBeInTheDocument();
});

test("a project that can't be opened says why, and the menu stays", async () => {
  open.mockResolvedValue("The server can't be reached.");
  await render(<ProjectMenu {...props} />);
  await button.click();
  await menu.getByRole("button", { name: ODD }).click();
  await expect.element(page.getByRole("alert")).toHaveTextContent("The server can't be reached.");
  await expect.element(menu).toBeVisible();
});

test("New project asks for a name", async () => {
  await render(<ProjectMenu {...props} />);
  await button.click();
  const name = menu.getByRole("textbox", { name: "New project" });
  const createButton = menu.getByRole("button", { name: "Create" });
  await expect.element(createButton).toBeDisabled();
  create.mockResolvedValueOnce("The project needs a name.");
  await name.fill(ODD);
  await createButton.click();
  expect(create).toHaveBeenCalledExactlyOnceWith(ODD);
  await expect.element(page.getByRole("alert")).toHaveTextContent("The project needs a name.");
  await expect.element(name).toHaveValue(ODD);
  await name.click();
  await userEvent.keyboard("{Enter}");
  await expect.element(menu).not.toBeInTheDocument();
  await button.click();
  await expect.element(name).toHaveValue("");
  expect(page.getByRole("alert").query()).toBeNull();
});

test("without a server it says so, and nothing can be made", async () => {
  await render(<ProjectMenu {...props} projects={[]} openId={null} title="Claw" version={null} canUse={false} />);
  await button.click();
  await expect.element(menu.getByText("The list of projects is on the server, which can't be reached.")).toBeVisible();
  await expect.element(menu.getByRole("textbox", { name: "New project" })).toBeDisabled();
});

test.for([
  [true, "The list of projects is on the server, which can't be reached."],
  [false, "Set up the server in Settings to see your projects."],
] as const)("with projects from before and no server (set up: %s), it says %j", async ([isSetUp, said]) => {
  await render(<ProjectMenu {...props} canUse={false} isSetUp={isSetUp} />);
  await button.click();
  await expect.element(menu.getByRole("button", { name: "Claw" })).toBeVisible();
  await expect.element(menu.getByText(said)).toBeVisible();
  expect(menu.element().querySelectorAll("p.quiet")).toHaveLength(1);
  const name = menu.getByRole("textbox", { name: "New project" });
  await expect.element(name).toHaveAttribute("aria-disabled", "true");
  await expect.element(name).toHaveAccessibleDescription(said);
});

test("Create waits for a name, and while it makes the project, with no words of its own", async () => {
  const made = Promise.withResolvers<string | null>();
  create.mockReturnValue(made.promise);
  await render(<ProjectMenu {...props} />);
  await button.click();
  const createButton = menu.getByRole("button", { name: "Create" });
  await expect.element(createButton).toHaveAttribute("aria-disabled", "true");
  await expect.element(createButton).toHaveAccessibleDescription(""); // the field's placeholder says it
  await menu.getByRole("textbox", { name: "New project" }).fill("Intake");
  await expect.element(createButton).not.toHaveAttribute("aria-disabled");
  await createButton.click();
  await expect.element(createButton).toHaveAttribute("aria-disabled", "true");
  await expect.element(createButton).toHaveAccessibleDescription("");
  await createButton.click({ force: true });
  expect(create).toHaveBeenCalledOnce();
  made.resolve(null);
  await expect.element(menu).not.toBeInTheDocument();
});

test("the name field shows what a name looks like, which is not a project of the list", async () => {
  await render(<ProjectMenu {...props} />);
  await button.click();
  await expect.element(menu.getByRole("textbox", { name: "New project" })).toHaveAttribute("placeholder", "Name, for example Intake bracket");
});

test("a server without projects says so", async () => {
  await render(<ProjectMenu {...props} projects={[]} openId={null} version={null} />);
  await button.click();
  await expect.element(menu.getByText("There are no projects yet.")).toBeVisible();
});

test("New project says why for No position yet", async () => {
  const why = "Builders and up can make projects. Your position: No position yet.";
  await render(<ProjectMenu {...props} whyNotCreate={why} />);
  await button.click();
  const name = menu.getByRole("textbox", { name: "New project" });
  const createButton = menu.getByRole("button", { name: "Create" });
  for (const control of [name, createButton]) {
    await expect.element(control).toHaveAttribute("aria-disabled", "true");
    await expect.element(control).toHaveAccessibleDescription(why);
    await expect.element(control).not.toHaveAttribute("disabled"); // so that the keyboard reaches the reason
  }
  expect(menu.getByText(why).elements()).toHaveLength(1);
  await name.click({ force: true });
  await expect.element(name).toHaveFocus();
  await userEvent.keyboard("Intake{Enter}");
  await expect.element(name).toHaveValue("");
  await userEvent.keyboard("{Tab}");
  await expect.element(createButton).toHaveFocus();
  await userEvent.keyboard("{Enter}");
  await createButton.click({ force: true });
  expect(create).not.toHaveBeenCalled();
  await expect.element(menu).toBeVisible();
  // The projects can still be opened.
  await menu.getByRole("button", { name: ODD }).click();
  expect(open).toHaveBeenCalledExactlyOnceWith("b");
});

const newRobotButton = menu.getByRole("button", { name: "Start from a CAD file" });

test("Start from a CAD file is greyed for builders with the make_robot reason", async () => {
  const why = "Mechanical leads and mentors can make a robot project. Your position: Builder.";
  await render(<ProjectMenu {...props} whyNotNewRobot={why} />);
  await button.click();
  await expect.element(newRobotButton).toHaveAttribute("aria-disabled", "true");
  await expect.element(newRobotButton).toHaveAccessibleDescription(why);
  await expect.element(newRobotButton).not.toHaveAttribute("disabled"); // so that the keyboard reaches the reason
  expect(menu.getByText(why).elements()).toHaveLength(1);
  newRobotButton.element().focus();
  await userEvent.keyboard("{Enter}");
  await newRobotButton.click({ force: true });
  expect(newRobot).not.toHaveBeenCalled();
  await expect.element(menu).toBeVisible();
  // A builder still makes subsystem projects.
  await expect.element(menu.getByRole("textbox", { name: "New project" })).not.toHaveAttribute("aria-disabled");
});

test("offline Start from a CAD file says why as New project does", async () => {
  const said = "The list of projects is on the server, which can't be reached.";
  await render(<ProjectMenu {...props} canUse={false} />);
  await button.click();
  await expect.element(newRobotButton).toHaveAttribute("aria-disabled", "true");
  await expect.element(newRobotButton).toHaveAccessibleDescription(said);
  await expect.element(menu.getByRole("textbox", { name: "New project" })).toHaveAccessibleDescription(said);
  await newRobotButton.click({ force: true });
  expect(newRobot).not.toHaveBeenCalled();
});

test("Start from a CAD file asks for the file for a lead, says what it takes, and the menu closes", async () => {
  await render(<ProjectMenu {...props} />);
  await button.click();
  await expect.element(newRobotButton).not.toHaveAttribute("aria-disabled");
  await expect.element(newRobotButton).toHaveAccessibleDescription(/STEP, IGES, STL, OBJ, 3MF .* You can also drop the file on this window\.$/);
  await newRobotButton.click();
  expect(newRobot).toHaveBeenCalledOnce();
  await expect.element(menu).not.toBeInTheDocument();
});

test("a robot that is still opening is in the list, and no other can be started", async () => {
  const why = 'Wait until "arm" is open.';
  await render(<ProjectMenu {...props} projects={[{ id: "draft", name: "arm", note: "opening" }, ...props.projects]} whyNotNewRobot={why} />);
  await button.click();
  await expect.element(newRobotButton).toHaveAccessibleDescription(why);
  await menu.getByRole("button", { name: "arm opening" }).click();
  expect(open).toHaveBeenCalledExactlyOnceWith("draft");
});

test("Start from a CAD file waits while the file dialog is open", async () => {
  const made = Promise.withResolvers<void>();
  newRobot.mockReturnValue(made.promise);
  await render(<ProjectMenu {...props} />);
  await button.click();
  await newRobotButton.click();
  await expect.element(newRobotButton).toHaveAttribute("aria-disabled", "true");
  // Greyed with a reason that is on screen: what is open now.
  await expect.element(newRobotButton).toHaveAccessibleDescription("Pick a CAD file");
  await expect.element(menu.getByText("Pick a CAD file", { exact: true })).toBeVisible();
  await newRobotButton.click({ force: true });
  expect(newRobot).toHaveBeenCalledOnce();
  made.resolve();
  await expect.element(menu).not.toBeInTheDocument();
  await button.click();
  await expect.element(newRobotButton).not.toHaveAttribute("aria-disabled");
  expect(menu.getByText("Pick a CAD file", { exact: true }).query()).toBeNull();
});
