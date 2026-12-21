import { type KeyboardEvent, useRef } from "react";
import type { ProjectInfo } from "../lib/serverClient";
import { Icon } from "./Icons";
import { WHY_ID, greyed } from "./RobotItems";

interface Props {
  projects: ProjectInfo[];
  /** Why this person may not change the robot, or `null`. */
  why: string | null;
  onAdd: (project: ProjectInfo) => void;
}

/** Arrow keys, Home and End move between the choices, and go round at the ends. */
const MOVES: Record<string, (at: number, last: number) => number> = {
  ArrowDown: (at, last) => (at >= last ? 0 : at + 1),
  ArrowUp: (at, last) => (at <= 0 ? last : at - 1),
  Home: () => 0,
  End: (_, last) => last,
};

/**
 * The button and a menu of the team's subsystem projects: the arrow keys move in it, Enter adds one. Escape,
 * Tab or a click elsewhere closes it, and the focus goes back to the button. Without subsystem projects it
 * is a small dialog that says so.
 */
export function AddSubsystem({ projects, why, onAdd }: Props) {
  const menu = useRef<HTMLDivElement>(null);
  const button = useRef<HTMLButtonElement>(null);
  const subsystems = projects.filter(({ kind }) => kind === "subsystem");
  const isMenu = subsystems.length > 0;

  function close() {
    menu.current?.hidePopover();
    button.current?.focus();
  }

  function onKeyDown(event: KeyboardEvent) {
    if (event.key === "Escape" || event.key === "Tab") {
      event.preventDefault();
      return close();
    }
    const move = MOVES[event.key];
    const choices = [...menu.current!.querySelectorAll<HTMLElement>("[role=menuitem]")];
    if (!move || choices.length === 0) return;
    event.preventDefault();
    choices[move(choices.indexOf(document.activeElement as HTMLElement), choices.length - 1)].focus();
  }

  return (
    <>
      <button type="button" className="add-subsystem" ref={button} popoverTarget={why === null ? "add-subsystem" : undefined}
        aria-haspopup={isMenu ? "menu" : "dialog"} {...greyed(why !== null, WHY_ID)}>
        <Icon name="plus" />Add a subsystem
      </button>
      <div
        className="menu add-menu"
        id="add-subsystem"
        popover="auto"
        role={isMenu ? "menu" : "dialog"}
        aria-label="Add a subsystem"
        tabIndex={-1}
        ref={menu}
        onToggle={(event) => {
          if (event.newState === "open") (menu.current!.querySelector<HTMLElement>("[role=menuitem]") ?? menu.current!).focus();
        }}
        onKeyDown={onKeyDown}
      >
        {isMenu ? (
          <ul role="none">
            {subsystems.map((project) => (
              <li role="none" key={project.id}>
                <button
                  type="button"
                  role="menuitem"
                  tabIndex={-1}
                  onClick={() => {
                    close();
                    onAdd(project);
                  }}
                >
                  <Icon name="layers" />
                  <span>{project.name}</span>
                </button>
              </li>
            ))}
          </ul>
        ) : (
          <p className="quiet">There are no subsystem projects yet.</p>
        )}
      </div>
    </>
  );
}
